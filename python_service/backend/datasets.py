"""训练数据集接口（迁移自 YoloDatasetController）。

路径：/algorithm/dataset/*
数据集 ZIP 存放目录与 Java 侧保持一致：server/data/datasets（可用 DATASET_STORAGE_PATH 覆盖）。
"""

from __future__ import annotations

import io
import json
import mimetypes
import os
import shutil
import tempfile
import time
import traceback
import uuid
import zipfile
from pathlib import Path
from typing import Any

from flask import Blueprint, Response, current_app, request, send_file

from ..common import is_image, normalize_entry_name, read_paths
from .auth import current_user
from .common import fmt_time, like, next_id, page_args, tenant_id
from .db import execute, get_db, query_all, query_one
from .response import fail, ok, page

bp = Blueprint("backend_datasets", __name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASETS_DIR = Path(os.environ.get("DATASET_STORAGE_PATH", str(REPO_ROOT / "server" / "data" / "datasets")))

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")


# --------------------------------------------------------------------------- #
# 通用工具
# --------------------------------------------------------------------------- #
def _require_login():
    return None if current_user() else fail("未登录", 401)


def _archive_path(rel: str | None) -> Path:
    if not rel:
        raise ValueError("该数据集尚未导入 ZIP 文件")
    root = DATASETS_DIR.resolve()
    path = (root / rel).resolve()
    if root not in path.parents and path != root:
        raise ValueError("数据集文件路径无效")
    return path


def _require_zip_upload():
    """取 multipart 中的 ZIP 文件；兼容常见字段名，并在缺失时返回诊断信息。"""
    upload = None
    for name in ("file", "archive", "zip", "upload", "zipFile"):
        candidate = request.files.get(name)
        if candidate is not None and candidate.filename:
            upload = candidate
            break
    if upload is None:
        detail = (
            f"content-type={request.content_type!r}, "
            f"files={list(request.files.keys())}, form={list(request.form.keys())}, "
            f"body-length={request.content_length}"
        )
        return None, fail(f"缺少 ZIP 文件字段 file（{detail}）", 400)
    return upload, None


def _dataset_row(dataset_id: Any) -> dict[str, Any]:
    row = query_one("SELECT * FROM yolo_dataset WHERE id=%s", (dataset_id,))
    if not row:
        raise ValueError("数据集不存在或已删除")
    return row


def _label_vo(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row.get("name") or "",
        "promptEn": row.get("prompt_en"),
        "value": row.get("value") or "",
        "color": row.get("color") or "",
        "orderNum": row.get("order_num") or 0,
    }


def _dataset_vo(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "name": row.get("name") or "",
        "description": row.get("description"),
        "dataType": row.get("data_type") or "small",
        "imageCount": int(row.get("image_count") or 0),
        "orderNum": int(row.get("order_num") or 0),
        "labelIds": [],
        "labels": [],
        "createTime": fmt_time(row.get("create_time")),
    }


def _attach_labels(vos: list[dict[str, Any]]) -> None:
    if not vos:
        return
    ids = [v["id"] for v in vos]
    ph = ",".join(["%s"] * len(ids))
    rels = query_all(f"SELECT dataset_id,label_id FROM yolo_dataset_label_relation WHERE dataset_id IN ({ph})", tuple(ids))
    label_ids_by_ds: dict[str, list[str]] = {}
    label_ids: list[str] = []
    for r in rels:
        did, lid = str(r["dataset_id"]), str(r["label_id"])
        label_ids_by_ds.setdefault(did, []).append(lid)
        label_ids.append(lid)
    by_id: dict[str, dict[str, Any]] = {}
    if label_ids:
        lph = ",".join(["%s"] * len(label_ids))
        for row in query_all(
            f"SELECT * FROM yolo_target_label WHERE id IN ({lph}) ORDER BY order_num ASC, name ASC",
            tuple(label_ids),
        ):
            by_id[str(row["id"])] = _label_vo(row)
    for v in vos:
        lids = label_ids_by_ds.get(str(v["id"]), [])
        v["labelIds"] = lids
        v["labels"] = [by_id[x] for x in lids if x in by_id]


def _parse_points(raw: Any) -> list[dict[str, float]] | None:
    if raw is None or raw == "":
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return None
    if not isinstance(data, list):
        return None
    pts = []
    for pair in data:
        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
            pts.append({"x": float(pair[0]), "y": float(pair[1])})
    return pts or None


def _annotation_vo(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "labelId": str(row["label_id"]),
        "centerX": float(row["center_x"]),
        "centerY": float(row["center_y"]),
        "boxWidth": float(row["box_width"]),
        "boxHeight": float(row["box_height"]),
        "points": _parse_points(row.get("points")),
    }


def _list_image_paths(archive: Path) -> list[str]:
    if not archive.is_file():
        raise ValueError(f"数据集 ZIP 文件不存在：{archive}（请确认数据文件已随包部署，或设置 DATASET_STORAGE_PATH）")
    result: list[str] = []
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = normalize_entry_name(info.filename)
            if is_image(name):
                result.append(name)
    return result


def _find_entry(zf: zipfile.ZipFile, image_path: str):
    name = normalize_entry_name(image_path)
    if not is_image(name):
        raise ValueError("指定文件不是支持的图片格式")
    try:
        info = zf.getinfo(name)
        if not info.is_dir():
            return info
    except KeyError:
        pass
    for info in zf.infolist():
        if not info.is_dir() and name == normalize_entry_name(info.filename):
            return info
    return None


def _save_upload(upload, suffix: str = ".zip") -> Path:
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
        path = Path(tf.name)
        total = 0
        while True:
            chunk = upload.stream.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            tf.write(chunk)
    if total == 0:
        path.unlink(missing_ok=True)
        raise ValueError("ZIP 文件内容为空")
    return path


def _validate_dataset(data: dict[str, Any]) -> str | None:
    name = (data.get("name") or "").strip()
    if not name or len(name) > 100:
        return "数据集名称不能为空且不能超过 100 个字符"
    desc = data.get("description")
    if desc and len(str(desc)) > 500:
        return "数据集描述不能超过 500 个字符"
    if data.get("dataType") not in ("small", "large"):
        return "数据类型仅支持小模型或大模型"
    try:
        if int(data.get("orderNum") or 0) < 0:
            return "显示顺序不能小于 0"
    except (TypeError, ValueError):
        return "显示顺序必须为数字"
    return None


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
@bp.get("/algorithm/dataset/list")
def dataset_list():
    if r := _require_login():
        return r
    pn, ps, offset = page_args()
    name = request.args.get("name") or ""
    data_type = request.args.get("dataType") or ""
    label_id = request.args.get("labelId") or ""
    where, params = ["tenant_id=%s"], [tenant_id()]
    if name:
        where.append("name LIKE %s")
        params.append(like(name))
    if data_type:
        where.append("data_type=%s")
        params.append(data_type)
    if label_id:
        ids = [str(r_["dataset_id"]) for r_ in query_all(
            "SELECT dataset_id FROM yolo_dataset_label_relation WHERE label_id=%s", (label_id,)
        )]
        if not ids:
            return page([], 0)
        ph = ",".join(["%s"] * len(ids))
        where.append(f"id IN ({ph})")
        params += ids
    w = " AND ".join(where)
    total = query_one(f"SELECT COUNT(*) AS c FROM yolo_dataset WHERE {w}", tuple(params))["c"]
    rows = query_all(
        f"SELECT * FROM yolo_dataset WHERE {w} ORDER BY order_num ASC, create_time DESC LIMIT %s OFFSET %s",
        tuple(params + [ps, offset]),
    )
    vos = [_dataset_vo(r_) for r_ in rows]
    _attach_labels(vos)
    return page(vos, total)


@bp.get("/algorithm/dataset/options")
def dataset_options():
    if r := _require_login():
        return r
    rows = query_all(
        "SELECT * FROM yolo_dataset WHERE tenant_id=%s ORDER BY order_num ASC, name ASC", (tenant_id(),)
    )
    vos = [_dataset_vo(r_) for r_ in rows]
    _attach_labels(vos)
    return ok(vos)


@bp.get("/algorithm/dataset/<dataset_id>")
def dataset_get(dataset_id: str):
    if r := _require_login():
        return r
    row = query_one("SELECT * FROM yolo_dataset WHERE id=%s", (dataset_id,))
    if not row:
        return fail("数据集不存在或已删除", 400)
    vo = _dataset_vo(row)
    _attach_labels([vo])
    return ok(vo)


@bp.get("/algorithm/dataset/<dataset_id>/images")
def dataset_images(dataset_id: str):
    if r := _require_login():
        return r
    try:
        row = _dataset_row(dataset_id)
        if not row.get("archive_path"):
            return page([], 0)
        names = _list_image_paths(_archive_path(row["archive_path"]))
    except ValueError as exc:
        return fail(str(exc), 400)
    except Exception as exc:
        return fail(f"读取数据集 ZIP 失败：{exc}", 500)
    pn, ps, _ = page_args()
    ps = max(1, min(ps, 100))
    start = (pn - 1) * ps
    chunk = names[start:start + ps]
    rows = [{"imagePath": n, "name": n.rsplit("/", 1)[-1]} for n in chunk]
    return page(rows, len(names))


@bp.get("/algorithm/dataset/<dataset_id>/image")
def dataset_image(dataset_id: str):
    if r := _require_login():
        return r
    image_path = request.args.get("path") or ""
    if not image_path:
        return fail("图片路径不能为空", 400)
    try:
        row = _dataset_row(dataset_id)
        archive = _archive_path(row["archive_path"])
        with zipfile.ZipFile(archive) as zf:
            info = _find_entry(zf, image_path)
            if info is None:
                return fail("数据集图片不存在", 400)
            data = zf.read(info)
    except ValueError as exc:
        return fail(str(exc), 400)
    except zipfile.BadZipFile as exc:
        return fail(f"ZIP 文件无效：{exc}", 400)
    except Exception as exc:
        return fail(f"读取图片失败：{exc}", 500)
    name = normalize_entry_name(image_path).rsplit("/", 1)[-1]
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return Response(data, mimetype=ctype, headers={"Content-Disposition": f"inline; filename*=UTF-8''{name}"})


@bp.delete("/algorithm/dataset/<dataset_id>/images")
def dataset_delete_images(dataset_id: str):
    if r := _require_login():
        return r
    paths = request.args.getlist("imagePaths")
    paths = [p for p in paths if p and p.strip()]
    if not paths:
        return fail("图片路径不能为空", 400)
    try:
        removing = {normalize_entry_name(p) for p in paths if is_image(normalize_entry_name(p))}
    except ValueError as exc:
        return fail(str(exc), 400)
    if not removing:
        return ok(0)
    conn = get_db()
    temp_path: Path | None = None
    new_path: Path | None = None
    try:
        row = _dataset_row(dataset_id)
        source = _archive_path(row["archive_path"])
        DATASETS_DIR.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(suffix=".delete", dir=str(DATASETS_DIR))
        os.close(fd)
        temp_path = Path(tmp)
        deleted = 0
        with zipfile.ZipFile(source) as zf, zipfile.ZipFile(temp_path, "w", zipfile.ZIP_DEFLATED) as out:
            for info in zf.infolist():
                name = normalize_entry_name(info.filename)
                if not info.is_dir() and name in removing:
                    deleted += 1
                    continue
                out.writestr(info, zf.read(info))
        if deleted == 0:
            temp_path.unlink(missing_ok=True)
            return ok(0)
        new_name = f"{uuid.uuid4()}.zip"
        new_path = DATASETS_DIR / new_name
        os.replace(temp_path, new_path)
        temp_path = None
        ph = ",".join(["%s"] * len(removing))
        with conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM yolo_dataset_image_annotation WHERE dataset_id=%s AND image_path IN ({ph})",
                tuple([dataset_id] + list(removing)),
            )
            cur.execute(
                "UPDATE yolo_dataset SET archive_path=%s, image_count=GREATEST(0, image_count-%s), update_by=%s, update_time=NOW() WHERE id=%s",
                (new_name, deleted, (current_user() or {}).get("sub"), dataset_id),
            )
        conn.commit()
        # 删除旧 ZIP（若与新路径不同）
        try:
            if source.resolve() != new_path.resolve() and source.is_file():
                source.unlink()
        except OSError:
            pass
        return ok(deleted)
    except ValueError as exc:
        conn.rollback()
        return fail(str(exc), 400)
    except Exception as exc:
        conn.rollback()
        traceback.print_exc()
        return fail(f"删除图片失败：{exc}", 500)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# 标注
# --------------------------------------------------------------------------- #
@bp.get("/algorithm/dataset/<dataset_id>/annotations")
def dataset_annotations(dataset_id: str):
    if r := _require_login():
        return r
    image_path = request.args.get("imagePath") or ""
    if not image_path:
        return fail("图片路径不能为空", 400)
    try:
        name = normalize_entry_name(image_path)
        row = _dataset_row(dataset_id)
        archive = _archive_path(row["archive_path"])
        with zipfile.ZipFile(archive) as zf:
            if _find_entry(zf, name) is None:
                return fail("数据集图片不存在", 400)
    except ValueError as exc:
        return fail(str(exc), 400)
    except Exception as exc:
        return fail(f"读取数据集 ZIP 失败：{exc}", 500)
    rows = query_all(
        "SELECT * FROM yolo_dataset_image_annotation WHERE dataset_id=%s AND image_path=%s ORDER BY id ASC",
        (dataset_id, name),
    )
    return ok([_annotation_vo(r_) for r_ in rows])


@bp.put("/algorithm/dataset/<dataset_id>/annotations")
def dataset_save_annotations(dataset_id: str):
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    image_path = data.get("imagePath") or ""
    if not image_path:
        return fail("图片路径不能为空", 400)
    boxes = data.get("boxes") or []
    if not isinstance(boxes, list):
        return fail("boxes 必须是数组", 400)
    conn = get_db()
    try:
        name = normalize_entry_name(image_path)
        row = _dataset_row(dataset_id)
        archive = _archive_path(row["archive_path"])
        with zipfile.ZipFile(archive) as zf:
            if _find_entry(zf, name) is None:
                return fail("数据集图片不存在", 400)
        valid_labels = {str(r_["label_id"]) for r_ in query_all(
            "SELECT label_id FROM yolo_dataset_label_relation WHERE dataset_id=%s", (dataset_id,)
        )}
        uid = (current_user() or {}).get("sub")
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM yolo_dataset_image_annotation WHERE dataset_id=%s AND image_path=%s",
                (dataset_id, name),
            )
            for box in boxes:
                if not isinstance(box, dict):
                    continue
                lid = str(box.get("labelId") or "")
                if lid not in valid_labels:
                    raise ValueError("标注标签不属于当前数据集")
                vals = []
                for key in ("centerX", "centerY", "boxWidth", "boxHeight"):
                    v = box.get(key)
                    try:
                        f = float(v)
                    except (TypeError, ValueError):
                        raise ValueError(f"标注框 {key} 必须为数字")
                    vals.append(round(f, 8))
                cx, cy, bw, bh = vals
                if bw <= 0 or bh <= 0 or cx - bw / 2 < -1e-6 or cy - bh / 2 < -1e-6 or cx + bw / 2 > 1 + 1e-6 or cy + bh / 2 > 1 + 1e-6:
                    raise ValueError("标注框必须完整位于图片范围内")
                pts = box.get("points") or []
                pts_json = None
                if pts:
                    norm = []
                    for p in pts:
                        norm.append([round(float(p.get("x")), 8), round(float(p.get("y")), 8)])
                    pts_json = json.dumps(norm)
                cur.execute(
                    "INSERT INTO yolo_dataset_image_annotation(id,tenant_id,dataset_id,image_path,label_id,center_x,center_y,box_width,box_height,points,create_by,create_time) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
                    (next_id(), tenant_id(), dataset_id, name, lid, cx, cy, bw, bh, pts_json, uid),
                )
        conn.commit()
    except ValueError as exc:
        conn.rollback()
        return fail(str(exc), 400)
    except Exception as exc:
        conn.rollback()
        traceback.print_exc()
        return fail(f"保存标注失败：{exc}", 500)
    return ok()


# --------------------------------------------------------------------------- #
# GSAM 预标注（复用已有引擎）
# --------------------------------------------------------------------------- #
def _gsam_objects_to_vo(objects: list[dict[str, Any]], label_id: Any) -> list[dict[str, Any]]:
    vos = []
    for obj in objects or []:
        box = obj.get("box") or {}
        try:
            vo = {
                "labelId": str(label_id),
                "centerX": float(box.get("centerX") or 0),
                "centerY": float(box.get("centerY") or 0),
                "boxWidth": float(box.get("boxWidth") or 0),
                "boxHeight": float(box.get("boxHeight") or 0),
            }
        except (TypeError, ValueError):
            continue
        pts = obj.get("points")
        if pts:
            vo["points"] = [{"x": float(p.get("x")), "y": float(p.get("y"))} for p in pts if isinstance(p, dict)]
        vos.append(vo)
    return vos


def _run_gsam(image_bytes: bytes, text_prompt: str, box_threshold, text_threshold, max_points):
    from flask import current_app
    from ..common import decode_image
    from ..engines import EngineUnavailable

    state = current_app.extensions["algorithm_service"]
    defaults = state.gsam_defaults
    bt = float(box_threshold) if box_threshold not in (None, "") else defaults.box_threshold
    tt = float(text_threshold) if text_threshold not in (None, "") else defaults.text_threshold
    mp = int(max_points) if max_points not in (None, "") else defaults.max_points
    engine = state.gsam.ensure_loaded()
    result = engine.preannotate(
        image=decode_image(image_bytes),
        text_prompt=text_prompt,
        box_threshold=bt,
        text_threshold=tt,
        max_points=mp,
    )
    return result


def _label_prompt(label_id: Any) -> str:
    row = query_one("SELECT name, prompt_en FROM yolo_target_label WHERE id=%s", (label_id,))
    if not row:
        raise ValueError("所选标签不存在")
    return (row.get("prompt_en") or row.get("name") or "").strip() or str(label_id)


@bp.post("/algorithm/dataset/<dataset_id>/gsam-pre-annotations")
def dataset_gsam_preannotate(dataset_id: str):
    if r := _require_login():
        return r
    try:
        image_path = request.args.get("imagePath") or ""
        label_id = request.args.get("labelId") or ""
        if not image_path or not label_id:
            return fail("图片路径和标注标签不能为空", 400)
        row = _dataset_row(dataset_id)
        archive = _archive_path(row["archive_path"])
        with zipfile.ZipFile(archive) as zf:
            info = _find_entry(zf, image_path)
            if info is None:
                return fail("数据集图片不存在", 400)
            data = zf.read(info)
        prompt = request.args.get("textPrompt") or _label_prompt(label_id)
        from ..engines import EngineUnavailable
        result = _run_gsam(
            data, prompt,
            request.args.get("boxThreshold"), request.args.get("textThreshold"), request.args.get("maxPoints"),
        )
        return ok(_gsam_objects_to_vo(result.get("objects") or [], label_id))
    except ValueError as exc:
        return fail(str(exc), 400)
    except Exception as exc:
        from ..engines import EngineUnavailable
        if isinstance(exc, EngineUnavailable):
            return fail(str(exc), 503)
        traceback.print_exc()
        return fail(f"GSAM 预标注失败：{exc}", 500)


@bp.post("/algorithm/dataset/<dataset_id>/gsam-pre-annotations/batch")
def dataset_gsam_batch(dataset_id: str):
    if r := _require_login():
        return r
    temp_path: Path | None = None
    try:
        label_id = request.args.get("labelId") or ""
        if not label_id:
            return fail("标注标签不能为空", 400)
        row = _dataset_row(dataset_id)
        archive = _archive_path(row["archive_path"])
        prompt = request.args.get("textPrompt") or _label_prompt(label_id)
        overwrite = str(request.args.get("overwrite", "false")).lower() in ("1", "true", "yes")
        annotated = set()
        if not overwrite:
            annotated = {r_["image_path"] for r_ in query_all(
                "SELECT DISTINCT image_path FROM yolo_dataset_image_annotation WHERE dataset_id=%s", (dataset_id,)
            )}
        with zipfile.ZipFile(archive) as zf:
            images = [(normalize_entry_name(i.filename), i) for i in zf.infolist()
                      if not i.is_dir() and is_image(normalize_entry_name(i.filename))]
        targets = [(n, i) for n, i in images if overwrite or n not in annotated]
        total, processed, skipped, failed, objects, edge_objects, failures = len(images), 0, len(images) - len(targets), 0, 0, 0, []
        uid = (current_user() or {}).get("sub")
        started = time.time()
        conn = get_db()
        with zipfile.ZipFile(archive) as zf:
            for name, info in targets:
                try:
                    data = zf.read(info)
                    result = _run_gsam(
                        data, prompt,
                        request.args.get("boxThreshold"), request.args.get("textThreshold"), request.args.get("maxPoints"),
                    )
                    vos = _gsam_objects_to_vo(result.get("objects") or [], label_id)
                    with conn.cursor() as cur:
                        if overwrite:
                            cur.execute(
                                "DELETE FROM yolo_dataset_image_annotation WHERE dataset_id=%s AND image_path=%s",
                                (dataset_id, name),
                            )
                        for vo in vos:
                            pts = vo.get("points")
                            cur.execute(
                                "INSERT INTO yolo_dataset_image_annotation(id,tenant_id,dataset_id,image_path,label_id,center_x,center_y,box_width,box_height,points,create_by,create_time) "
                                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
                                (next_id(), tenant_id(), dataset_id, name, label_id,
                                 vo["centerX"], vo["centerY"], vo["boxWidth"], vo["boxHeight"],
                                 json.dumps([[p["x"], p["y"]] for p in pts]) if pts else None, uid),
                            )
                            objects += 1
                            if pts:
                                edge_objects += 1
                    processed += 1
                except Exception as exc:  # noqa: BLE001
                    failed += 1
                    failures.append(f"{name}: {exc}")
            conn.commit()
        from flask import current_app
        return ok({
            "total": total, "processed": processed, "skipped": skipped, "failed": failed,
            "objects": objects, "edgeObjects": edge_objects, "prompt": prompt,
            "device": current_app.extensions["algorithm_service"].gsam.status().get("device") or "unknown",
            "elapsedMs": int((time.time() - started) * 1000), "failures": failures[:20],
        })
    except ValueError as exc:
        return fail(str(exc), 400)
    except Exception as exc:
        from ..engines import EngineUnavailable
        if isinstance(exc, EngineUnavailable):
            return fail(str(exc), 503)
        traceback.print_exc()
        return fail(f"批量预标注失败：{exc}", 500)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# 写操作
# --------------------------------------------------------------------------- #
def _replace_relations(conn, dataset_id: str, label_ids: list, uid) -> None:
    ids = list(dict.fromkeys(str(x) for x in (label_ids or []) if x is not None))
    if ids:
        ph = ",".join(["%s"] * len(ids))
        cnt = query_one(f"SELECT COUNT(*) AS c FROM yolo_target_label WHERE id IN ({ph})", tuple(ids))["c"]
        if cnt != len(ids):
            raise ValueError("所选标签不存在或无权访问")
    existing = {str(r_["label_id"]) for r_ in query_all(
        "SELECT label_id FROM yolo_dataset_label_relation WHERE dataset_id=%s", (dataset_id,)
    )}
    removed = existing - set(ids)
    with conn.cursor() as cur:
        cur.execute("DELETE FROM yolo_dataset_label_relation WHERE dataset_id=%s", (dataset_id,))
        if removed:
            rph = ",".join(["%s"] * len(removed))
            cur.execute(
                f"DELETE FROM yolo_dataset_image_annotation WHERE dataset_id=%s AND label_id IN ({rph})",
                tuple([dataset_id] + list(removed)),
            )
        for lid in ids:
            cur.execute(
                "INSERT INTO yolo_dataset_label_relation(id,tenant_id,dataset_id,label_id,create_by,create_time) VALUES(%s,%s,%s,%s,%s,NOW())",
                (next_id(), tenant_id(), dataset_id, lid, uid),
            )


@bp.post("/algorithm/dataset")
def dataset_add():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    if err := _validate_dataset(data):
        return fail(err, 400)
    did = str(next_id())
    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO yolo_dataset(id,tenant_id,name,description,data_type,image_count,order_num,create_by,create_time) "
                "VALUES(%s,%s,%s,%s,%s,0,%s,%s,NOW())",
                (did, tenant_id(), (data.get("name") or "").strip(), data.get("description"),
                 data.get("dataType"), int(data.get("orderNum") or 0), (current_user() or {}).get("sub")),
            )
        _replace_relations(conn, did, data.get("labelIds"), (current_user() or {}).get("sub"))
        conn.commit()
    except ValueError as exc:
        conn.rollback()
        return fail(str(exc), 400)
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()


@bp.put("/algorithm/dataset")
def dataset_update():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    did = data.get("id")
    if not did:
        return fail("数据集ID不能为空", 400)
    if err := _validate_dataset(data):
        return fail(err, 400)
    conn = get_db()
    try:
        if not query_one("SELECT id FROM yolo_dataset WHERE id=%s", (did,)):
            return fail("数据集不存在或已删除", 400)
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE yolo_dataset SET name=%s,description=%s,data_type=%s,order_num=%s,update_by=%s,update_time=NOW() WHERE id=%s",
                ((data.get("name") or "").strip(), data.get("description"), data.get("dataType"),
                 int(data.get("orderNum") or 0), (current_user() or {}).get("sub"), did),
            )
        _replace_relations(conn, str(did), data.get("labelIds"), (current_user() or {}).get("sub"))
        conn.commit()
    except ValueError as exc:
        conn.rollback()
        return fail(str(exc), 400)
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()


@bp.put("/algorithm/dataset/<dataset_id>/labels")
def dataset_replace_labels(dataset_id: str):
    if r := _require_login():
        return r
    label_ids = request.get_json(silent=True)
    if not isinstance(label_ids, list):
        return fail("标签ID列表必须是数组", 400)
    conn = get_db()
    try:
        if not query_one("SELECT id FROM yolo_dataset WHERE id=%s", (dataset_id,)):
            return fail("数据集不存在或已删除", 400)
        if query_one("SELECT id FROM yolo_algorithm_model WHERE dataset_id=%s LIMIT 1", (dataset_id,)):
            return fail("数据集已绑定算法模型，不能修改其标签", 400)
        _replace_relations(conn, dataset_id, label_ids, (current_user() or {}).get("sub"))
        conn.commit()
    except ValueError as exc:
        conn.rollback()
        return fail(str(exc), 400)
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()


@bp.delete("/algorithm/dataset/<ids>")
def dataset_delete(ids: str):
    if r := _require_login():
        return r
    id_list = [x for x in ids.split(",") if x.strip()]
    if not id_list:
        return fail("数据集ID不能为空", 400)
    conn = get_db()
    try:
        ph = ",".join(["%s"] * len(id_list))
        rows = query_all(f"SELECT id,archive_path FROM yolo_dataset WHERE id IN ({ph})", tuple(id_list))
        if len(rows) != len(set(id_list)):
            return fail("部分数据集不存在或无权删除", 400)
        if query_one(f"SELECT id FROM yolo_algorithm_model WHERE dataset_id IN ({ph}) LIMIT 1", tuple(id_list)):
            return fail("数据集已绑定算法模型，请先删除或更换模型绑定", 400)
        with conn.cursor() as cur:
            cur.execute(f"DELETE FROM yolo_dataset_label_relation WHERE dataset_id IN ({ph})", tuple(id_list))
            cur.execute(f"DELETE FROM yolo_dataset_image_annotation WHERE dataset_id IN ({ph})", tuple(id_list))
            cur.execute(f"DELETE FROM yolo_dataset WHERE id IN ({ph})", tuple(id_list))
        conn.commit()
        for row in rows:
            if row.get("archive_path"):
                try:
                    p = _archive_path(row["archive_path"])
                    if p.is_file():
                        p.unlink()
                except Exception:
                    pass
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()


# --------------------------------------------------------------------------- #
# 导入 / 检测 / 导出
# --------------------------------------------------------------------------- #
def _inspect_archive(path: Path) -> int:
    count = 0
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = normalize_entry_name(info.filename)
            if is_image(name):
                count += 1
    return count


def _filter_zip(src: Path, dst: Path, excluded: set[str]) -> None:
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            name = normalize_entry_name(info.filename)
            if not info.is_dir() and name in excluded:
                continue
            zout.writestr(info, zin.read(info))


@bp.post("/algorithm/dataset/import/detect-duplicates")
def dataset_detect_duplicates():
    if r := _require_login():
        return r
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return fail("缺少 ZIP 文件字段 file", 400)
    new_path: Path | None = None
    old_path: Path | None = None
    filtered: Path | None = None
    try:
        settings = current_app.extensions["algorithm_service"].dedup
        new_path = _save_upload(upload)
        dataset_id = request.form.get("datasetId") or request.args.get("datasetId")
        if dataset_id:
            drow = query_one("SELECT archive_path FROM yolo_dataset WHERE id=%s", (dataset_id,))
            if drow and drow.get("archive_path"):
                src = _archive_path(drow["archive_path"])
                if src.is_file():
                    old_path = Path(tempfile.mktemp(suffix=".zip"))
                    shutil.copyfile(src, old_path)
        exclude = read_paths(request.form.get("excludePaths")) or []
        if exclude:
            filtered = Path(tempfile.mktemp(suffix=".zip"))
            _filter_zip(new_path, filtered, set(exclude))
            new_path.unlink(missing_ok=True)
            new_path = filtered
            filtered = None
        from ..dedup_core import detect_duplicates
        result = detect_duplicates(
            new_archive=new_path, old_archive=old_path,
            hash_type=settings.hash_type, threshold=settings.threshold, index_type=settings.index_type,
        )
        return ok(result)
    except ValueError as exc:
        return fail(str(exc), 400)
    except RuntimeError as exc:
        return fail(str(exc), 503)
    except zipfile.BadZipFile as exc:
        return fail(f"ZIP 文件无效：{exc}", 400)
    except Exception as exc:
        traceback.print_exc()
        return fail(f"重复检测失败：{exc}", 500)
    finally:
        for p in (new_path, old_path, filtered):
            if p is not None:
                p.unlink(missing_ok=True)


@bp.post("/algorithm/dataset/import/detect-low-quality")
def dataset_detect_low_quality():
    if r := _require_login():
        return r
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return fail("缺少 ZIP 文件字段 file", 400)
    temp_path: Path | None = None
    filtered: Path | None = None
    try:
        settings = current_app.extensions["algorithm_service"].quality
        temp_path = _save_upload(upload)
        exclude = read_paths(request.form.get("excludePaths")) or []
        if exclude:
            filtered = Path(tempfile.mktemp(suffix=".zip"))
            _filter_zip(temp_path, filtered, set(exclude))
            temp_path.unlink(missing_ok=True)
            temp_path = filtered
            filtered = None
        from ..quality_core import assess_quality
        result = assess_quality(temp_path, threshold=settings.threshold, exclude_paths=[])
        return ok(result)
    except ValueError as exc:
        return fail(str(exc), 400)
    except RuntimeError as exc:
        return fail(str(exc), 503)
    except zipfile.BadZipFile as exc:
        return fail(f"ZIP 文件无效：{exc}", 400)
    except Exception as exc:
        traceback.print_exc()
        return fail(f"质量筛选失败：{exc}", 500)
    finally:
        for p in (temp_path, filtered):
            if p is not None:
                p.unlink(missing_ok=True)


@bp.post("/algorithm/dataset/import")
def dataset_import():
    if r := _require_login():
        return r
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return fail("缺少 ZIP 文件字段 file", 400)
    upload_path: Path | None = None
    filtered: Path | None = None
    final_path: Path | None = None
    conn = get_db()
    try:
        DATASETS_DIR.mkdir(parents=True, exist_ok=True)
        upload_path = _save_upload(upload)
        exclude = read_paths(request.form.get("excludePaths")) or []
        if exclude:
            filtered = Path(tempfile.mktemp(suffix=".zip", dir=str(DATASETS_DIR)))
            _filter_zip(upload_path, filtered, set(exclude))
            upload_path.unlink(missing_ok=True)
            upload_path = filtered
            filtered = None
        image_count = _inspect_archive(upload_path)
        if image_count == 0:
            return fail("剔除重复图片后，压缩包中没有可导入的图片文件", 400)
        dataset_id = request.form.get("datasetId") or request.args.get("datasetId")
        uid = (current_user() or {}).get("sub")
        new_name = f"{uuid.uuid4()}.zip"
        final_path = DATASETS_DIR / new_name
        if dataset_id:
            drow = _dataset_row(dataset_id)
            previous = drow.get("archive_path")
            if previous and _archive_path(previous).is_file() and image_count:
                # 合并：新 ZIP 内容 + 旧 ZIP 内容（同名以新为准）
                with zipfile.ZipFile(upload_path) as znew, zipfile.ZipFile(_archive_path(previous)) as zold, \
                        zipfile.ZipFile(final_path, "w", zipfile.ZIP_DEFLATED) as zout:
                    existing = set()
                    for info in znew.infolist():
                        if not info.is_dir():
                            existing.add(normalize_entry_name(info.filename))
                        zout.writestr(info, znew.read(info))
                    for info in zold.infolist():
                        if not info.is_dir() and normalize_entry_name(info.filename) in existing:
                            continue
                        zout.writestr(info, zold.read(info))
                merged_count = image_count + len(_list_image_paths(_archive_path(previous)))
                # 合并后实际图片数重新统计更稳妥
                merged_count = len(_list_image_paths(final_path))
            else:
                shutil.copyfile(upload_path, final_path)
                merged_count = image_count
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE yolo_dataset SET archive_path=%s, image_count=%s, update_by=%s, update_time=NOW() WHERE id=%s",
                    (new_name, merged_count, uid, dataset_id),
                )
            conn.commit()
            if previous and previous != new_name:
                try:
                    old_p = _archive_path(previous)
                    if old_p.is_file():
                        old_p.unlink()
                except Exception:
                    pass
            return ok({"id": dataset_id})
        else:
            raw = request.form.get("dataset")
            data = json.loads(raw) if raw else {}
            if not isinstance(data, dict) or not data:
                return fail("请填写新数据集信息", 400)
            if err := _validate_dataset(data):
                return fail(err, 400)
            did = str(next_id())
            shutil.copyfile(upload_path, final_path)
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO yolo_dataset(id,tenant_id,name,description,data_type,image_count,archive_path,order_num,create_by,create_time) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
                    (did, tenant_id(), (data.get("name") or "").strip(), data.get("description"),
                     data.get("dataType", "small"), image_count, new_name, int(data.get("orderNum") or 0), uid),
                )
            _replace_relations(conn, did, data.get("labelIds"), uid)
            conn.commit()
            return ok({"id": did})
    except ValueError as exc:
        conn.rollback()
        return fail(str(exc), 400)
    except json.JSONDecodeError:
        conn.rollback()
        return fail("dataset 字段不是合法的 JSON", 400)
    except zipfile.BadZipFile as exc:
        conn.rollback()
        return fail(f"ZIP 文件无效：{exc}", 400)
    except Exception as exc:
        conn.rollback()
        traceback.print_exc()
        return fail(f"导入 ZIP 数据集失败：{exc}", 500)
    finally:
        for p in (upload_path, filtered):
            if p is not None:
                p.unlink(missing_ok=True)


@bp.post("/algorithm/dataset/export")
def dataset_export():
    if r := _require_login():
        return r
    ids = request.args.getlist("ids")
    ids = [x for part in ids for x in part.split(",") if x.strip()]
    where, params = ["tenant_id=%s"], [tenant_id()]
    if ids:
        ph = ",".join(["%s"] * len(ids))
        where.append(f"id IN ({ph})")
        params += ids
    rows = query_all(f"SELECT id,name,archive_path FROM yolo_dataset WHERE {' AND '.join(where)} ORDER BY id ASC", tuple(params))
    buf = io.BytesIO()
    try:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
            for row in rows:
                if not row.get("archive_path"):
                    continue
                try:
                    src = _archive_path(row["archive_path"])
                except ValueError:
                    continue
                if not src.is_file():
                    continue
                entry = f"{row['name']}-{row['id']}.zip"
                zout.write(src, entry)
    except Exception as exc:
        return fail(f"导出失败：{exc}", 500)
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name="yolo-datasets.zip")
