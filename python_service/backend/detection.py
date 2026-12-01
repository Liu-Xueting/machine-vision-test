"""检测历史（/algorithm/detection/*）。

取流推理命中目标时，把这一帧画面与目标信息落库；图片存磁盘、记录存数据库，
前端在「检测历史」中按时间/视频源查看，并可回看当时的画面与检测框。
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Blueprint, Response, request, send_file

from .auth import current_user, decode_token
from .common import fmt_time, next_id, page_args, tenant_id
from .db import execute, query_all, query_one
from .response import fail, ok, page

bp = Blueprint("backend_detection", __name__)


def storage_root() -> Path:
    configured = os.environ.get("YOLO_DETECTION_STORAGE_PATH", "").strip()
    if configured:
        return Path(configured)
    base = os.environ.get("TMPDIR") or tempfile.gettempdir()
    return Path(base) / "detections"


def _require_login():
    return None if current_user() else fail("未登录", 401)


def save_record(
    tenant: str,
    video_source_id: Any,
    video_name: str,
    jpeg: bytes,
    width: int,
    height: int,
    detections: list[dict[str, Any]],
    algo_ids: list[str],
) -> str | None:
    """保存一帧命中画面与目标信息；返回记录 ID，失败返回 None（不阻断推理）。"""
    try:
        record_id = str(next_id())
        day = datetime.now().strftime("%Y%m%d")
        relative = f"{day}/{record_id}.jpg"
        target = storage_root() / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(jpeg)

        label_names = sorted({str(d.get("labelName") or d.get("labelId") or "") for d in detections if d})
        execute(
            "INSERT INTO yolo_detection_record(id,tenant_id,video_source_id,video_name,image_path,image_width,"
            "image_height,target_count,label_names,detections,algo_ids,detected_at,create_time) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW(),NOW())",
            (
                record_id, tenant or "000000", video_source_id, video_name, relative, int(width), int(height),
                len(detections), ",".join(name for name in label_names if name)[:500],
                json.dumps(detections, ensure_ascii=False), ",".join(algo_ids)[:500],
            ),
        )
        return record_id
    except Exception:  # noqa: BLE001 - 记录失败不影响取流与推理
        import traceback

        traceback.print_exc()
        return None


def _vo(row: dict[str, Any], detail: bool = False) -> dict[str, Any]:
    vo = {
        "id": str(row["id"]),
        "videoSourceId": str(row["video_source_id"]) if row.get("video_source_id") else None,
        "videoName": row.get("video_name") or "",
        "imagePath": row.get("image_path"),
        "imageWidth": row.get("image_width") or 0,
        "imageHeight": row.get("image_height") or 0,
        "targetCount": row.get("target_count") or 0,
        "labelNames": row.get("label_names") or "",
        "detectedAt": fmt_time(row.get("detected_at")),
    }
    if detail:
        try:
            vo["detections"] = json.loads(row.get("detections") or "[]")
        except (TypeError, ValueError):
            vo["detections"] = []
    return vo


@bp.get("/algorithm/detection/list")
def detection_list():
    if r := _require_login():
        return r
    pn, ps, offset = page_args()
    where, params = ["tenant_id=%s"], [tenant_id()]
    video_id = request.args.get("videoId") or ""
    label = request.args.get("labelName") or ""
    begin = request.args.get("beginTime") or ""
    end = request.args.get("endTime") or ""
    if video_id:
        where.append("video_source_id=%s")
        params.append(video_id)
    if label:
        where.append("label_names LIKE %s")
        params.append(f"%{label}%")
    if begin:
        where.append("detected_at >= %s")
        params.append(begin)
    if end:
        where.append("detected_at <= %s")
        params.append(end)
    w = " AND ".join(where)
    total = query_one(f"SELECT COUNT(*) AS c FROM yolo_detection_record WHERE {w}", tuple(params))["c"]
    rows = query_all(
        f"SELECT * FROM yolo_detection_record WHERE {w} ORDER BY detected_at DESC LIMIT %s OFFSET %s",
        tuple(params + [ps, offset]),
    )
    return page([_vo(r) for r in rows], total)


def _record(record_id: str) -> dict[str, Any] | None:
    return query_one(
        "SELECT * FROM yolo_detection_record WHERE id=%s AND tenant_id=%s", (record_id, tenant_id())
    )


@bp.get("/algorithm/detection/<record_id>")
def detection_get(record_id: str):
    if r := _require_login():
        return r
    row = _record(record_id)
    if not row:
        return fail("记录不存在", 400)
    return ok(_vo(row, detail=True))


@bp.get("/algorithm/detection/<record_id>/image")
def detection_image(record_id: str):
    """回看图片：<img> 无法携带认证头，额外接受 ?token=。"""
    if not (current_user() or (request.args.get("token") and decode_token(request.args.get("token")))):
        return fail("未登录", 401)
    row = _record(record_id)
    if not row:
        return fail("记录不存在", 404)
    path = storage_root() / str(row.get("image_path") or "")
    if not path.is_file():
        return fail("图片已丢失", 404)
    return send_file(path, mimetype="image/jpeg", conditional=True, max_age=60)


def _dataset_dir() -> Path:
    """数据集 ZIP 目录（与 datasets 模块保持一致，延迟导入避免循环依赖）。"""
    from .datasets import DATASETS_DIR

    return DATASETS_DIR


def _ensure_label_relation(dataset_id: str, label_ids: set[str], uid: Any) -> None:
    if not label_ids:
        return
    ph = ",".join(["%s"] * len(label_ids))
    existing = {
        str(r["label_id"])
        for r in query_all(
            f"SELECT label_id FROM yolo_dataset_label_relation WHERE dataset_id=%s AND label_id IN ({ph})",
            (dataset_id, *label_ids),
        )
    }
    for lid in label_ids - existing:
        execute(
            "INSERT INTO yolo_dataset_label_relation(id,tenant_id,dataset_id,label_id,create_by,create_time) "
            "VALUES(%s,%s,%s,%s,%s,NOW())",
            (next_id(), tenant_id(), dataset_id, lid, uid),
        )


@bp.post("/algorithm/detection/import-dataset")
def detection_import_dataset():
    """把选中的检测记录导入数据集：图片写入 ZIP，检测框直接转成标注（免手工标注）。

    请求体：{ids:[...], datasetId?: "已存在的数据集", datasetName?: "新建数据集名称"}
    返回：{datasetId, datasetName, imported, skipped, labelIds}
    """
    if r := _require_login():
        return r
    body = request.get_json(silent=True) or {}
    ids = [str(x) for x in (body.get("ids") or []) if str(x).strip()]
    if not ids:
        return fail("请选择要导入的检测记录", 400)
    dataset_id = str(body.get("datasetId") or "").strip()
    dataset_name = (body.get("datasetName") or "").strip()

    ph = ",".join(["%s"] * len(ids))
    rows = query_all(
        f"SELECT * FROM yolo_detection_record WHERE id IN ({ph}) AND tenant_id=%s ORDER BY detected_at ASC",
        tuple(ids + [tenant_id()]),
    )
    if not rows:
        return fail("记录不存在或无权访问", 400)

    import zipfile

    uid = (current_user() or {}).get("sub")
    created_dataset = False
    try:
        if dataset_id:
            drow = query_one("SELECT * FROM yolo_dataset WHERE id=%s AND tenant_id=%s", (dataset_id, tenant_id()))
            if not drow:
                return fail("数据集不存在", 400)
            archive_rel = drow.get("archive_path")
            if not archive_rel:
                return fail("该数据集没有 ZIP 文件，无法追加图片，请先导入一个 ZIP 或新建数据集", 400)
        else:
            if not dataset_name:
                return fail("请选择已有数据集或填写新数据集名称", 400)
            dataset_id = str(next_id())
            archive_rel = f"{uuid.uuid4()}.zip"
            execute(
                "INSERT INTO yolo_dataset(id,tenant_id,name,description,data_type,image_count,archive_path,"
                "order_num,create_by,create_time) VALUES(%s,%s,%s,%s,%s,0,%s,0,%s,NOW())",
                (dataset_id, tenant_id(), dataset_name, "由检测历史导入", "small", archive_rel, uid),
            )
            created_dataset = True

        archive = _dataset_dir() / str(archive_rel)
        archive.parent.mkdir(parents=True, exist_ok=True)
        imported = 0
        skipped = 0
        label_ids: set[str] = set()
        with zipfile.ZipFile(archive, "a", zipfile.ZIP_DEFLATED) as zf:
            names = set(zf.namelist())
            for row in rows:
                image_file = storage_root() / str(row.get("image_path") or "")
                if not image_file.is_file():
                    skipped += 1
                    continue
                entry = f"detection_{row['id']}.jpg"
                if entry in names:
                    skipped += 1
                    continue
                zf.writestr(entry, image_file.read_bytes())
                names.add(entry)
                imported += 1
                try:
                    detections = json.loads(row.get("detections") or "[]")
                except (TypeError, ValueError):
                    detections = []
                for det in detections:
                    lid = det.get("labelId")
                    if lid is None or str(lid).strip() == "":
                        continue
                    execute(
                        "INSERT INTO yolo_dataset_image_annotation(id,tenant_id,dataset_id,image_path,label_id,"
                        "center_x,center_y,box_width,box_height,create_by,create_time) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
                        (
                            next_id(), tenant_id(), dataset_id, entry, str(lid),
                            float(det.get("centerX") or 0), float(det.get("centerY") or 0),
                            float(det.get("boxWidth") or 0), float(det.get("boxHeight") or 0), uid,
                        ),
                    )
                    label_ids.add(str(lid))
        if imported == 0:
            if created_dataset:
                execute("DELETE FROM yolo_dataset WHERE id=%s", (dataset_id,))
            return fail("没有可导入的图片（可能已导入过或图片已丢失）", 400)

        execute(
            "UPDATE yolo_dataset SET image_count=image_count+%s, update_by=%s, update_time=NOW() WHERE id=%s",
            (imported, uid, dataset_id),
        )
        _ensure_label_relation(dataset_id, label_ids, uid)
        return ok({
            "datasetId": dataset_id,
            "datasetName": dataset_name or None,
            "imported": imported,
            "skipped": skipped,
            "labelIds": sorted(label_ids),
        })
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        return fail(f"导入数据集失败：{exc}", 500)


@bp.delete("/algorithm/detection/<ids>")
def detection_delete(ids: str):
    if r := _require_login():
        return r
    id_list = [x for x in ids.split(",") if x.strip()]
    if not id_list:
        return fail("记录ID不能为空", 400)
    ph = ",".join(["%s"] * len(id_list))
    rows = query_all(
        f"SELECT id,image_path FROM yolo_detection_record WHERE id IN ({ph}) AND tenant_id=%s",
        tuple(id_list + [tenant_id()]),
    )
    if len(rows) != len(set(id_list)):
        return fail("部分记录不存在或无权删除", 400)
    execute(f"DELETE FROM yolo_detection_record WHERE id IN ({ph})", tuple(id_list))
    for row in rows:
        try:
            (storage_root() / str(row.get("image_path") or "")).unlink(missing_ok=True)
        except OSError:
            pass
    return ok()
