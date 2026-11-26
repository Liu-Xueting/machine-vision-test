"""场景管理接口（迁移自 YoloSceneController）。

路径：/algorithm/scene/*
标签分析配置接口在 label_analysis.py（/algorithm/label-analysis/*）。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from flask import Blueprint, request

from .auth import current_user
from .common import fmt_time, like, next_id, page_args, tenant_id
from .db import execute, get_db, query_all, query_one
from .response import fail, ok, page
from .training_status import TrainingStatus
from . import training

bp = Blueprint("backend_scenes", __name__)


def _require_login():
    return None if current_user() else fail("未登录", 401)


def _jload(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value) if isinstance(value, str) else default
    except Exception:
        return default


def _has_weights(path: str | None) -> bool:
    if not path:
        return False
    try:
        p = Path(path)
        if not p.is_absolute():
            p = training.SCENES_DIR / p
        return p.is_file()
    except Exception:
        return False


def _scene_labels(scene_id: Any, class_label_ids: list[str]) -> list[dict[str, Any]]:
    """场景的类别列表；类别配置（检测类型/阈值）只读取本场景自己的记录。"""
    if not class_label_ids:
        return []
    ph = ",".join(["%s"] * len(class_label_ids))
    labels = {str(r["id"]): r for r in query_all(f"SELECT id,name,color FROM yolo_target_label WHERE id IN ({ph})", tuple(class_label_ids))}
    configs = {str(r["label_id"]): r for r in query_all(
        f"SELECT label_id,analysis_type,threshold FROM yolo_label_analysis_config WHERE scene_id=%s AND label_id IN ({ph})",
        (str(scene_id), *class_label_ids),
    )}
    result = []
    for i, lid in enumerate(class_label_ids):
        label = labels.get(str(lid))
        cfg = configs.get(str(lid))
        item = {
            "labelId": lid,
            "name": (label.get("name") if label else None) or f"#{lid}",
            "color": label.get("color") if label else None,
            "classIndex": i,
        }
        if cfg:
            item["analysisType"] = cfg.get("analysis_type")
            item["threshold"] = float(cfg["threshold"]) if cfg.get("threshold") is not None else None
        result.append(item)
    return result


def _vo(row: dict[str, Any], detail: bool = False) -> dict[str, Any]:
    class_ids = [str(x) for x in _jload(row.get("class_label_ids"), [])]
    vo = {
        "id": str(row["id"]),
        "name": row.get("name") or "",
        "description": row.get("description"),
        "weightsPath": row.get("weights_path"),
        "classCount": len(class_ids),
        "classLabelIds": class_ids,
        "hasWeights": _has_weights(row.get("weights_path")),
        "lastDatasetId": str(row["last_dataset_id"]) if row.get("last_dataset_id") else None,
        "lastDatasetIds": row.get("last_dataset_ids"),
        "trainingStatus": row.get("training_status") or TrainingStatus.IDLE.value,
        "trainingProgress": row.get("training_progress") or 0,
        "trainingMessage": row.get("training_message"),
        "trainingCount": row.get("training_count") or 0,
        "resumeCheckpointPath": row.get("resume_checkpoint_path"),
        "status": row.get("status") or "0",
        "orderNum": row.get("order_num") or 0,
        "createTime": fmt_time(row.get("create_time")),
    }
    if detail:
        vo["labels"] = _scene_labels(row["id"], class_ids)
    return vo


@bp.get("/algorithm/scene/list")
def scene_list():
    if r := _require_login():
        return r
    pn, ps, offset = page_args()
    name, status = request.args.get("name") or "", request.args.get("status") or ""
    where, params = ["tenant_id=%s"], [tenant_id()]
    if name:
        where.append("name LIKE %s")
        params.append(like(name))
    if status:
        where.append("status=%s")
        params.append(status)
    w = " AND ".join(where)
    total = query_one(f"SELECT COUNT(*) AS c FROM yolo_scene WHERE {w}", tuple(params))["c"]
    rows = query_all(
        f"SELECT * FROM yolo_scene WHERE {w} ORDER BY order_num ASC, create_time DESC LIMIT %s OFFSET %s",
        tuple(params + [ps, offset]),
    )
    return page([_vo(r) for r in rows], total)


@bp.get("/algorithm/scene/options")
def scene_options():
    if r := _require_login():
        return r
    rows = query_all(
        "SELECT * FROM yolo_scene WHERE tenant_id=%s AND status='0' ORDER BY order_num ASC, name ASC", (tenant_id(),)
    )
    vos = []
    for row in rows:
        vo = _vo(row)
        vo["labels"] = _scene_labels(vo["id"], vo["classLabelIds"])
        vos.append(vo)
    return ok(vos)


@bp.get("/algorithm/scene/<scene_id>")
def scene_get(scene_id: str):
    if r := _require_login():
        return r
    row = query_one("SELECT * FROM yolo_scene WHERE id=%s", (scene_id,))
    if not row:
        return fail("场景不存在或已删除", 400)
    return ok(_vo(row, detail=True))


@bp.post("/algorithm/scene")
def scene_add():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return fail("场景名称不能为空", 400)
    if query_one("SELECT id FROM yolo_scene WHERE name=%s", (name,)):
        return fail("场景名称已存在", 400)
    init_type = (data.get("initType") or "DEFAULT").upper()
    if init_type not in ("DEFAULT", "COPY"):
        return fail("初始化方式无效", 400)
    source = None
    if init_type == "COPY":
        source = query_one("SELECT * FROM yolo_scene WHERE id=%s", (data.get("sourceSceneId"),))
        if not source:
            return fail("请选择要复制的源场景", 400)
        if not _has_weights(source.get("weights_path")):
            return fail("源场景暂无可用权重，无法复制", 400)
    sid = str(next_id())
    conn = get_db()
    try:
        class_ids = _jload(source.get("class_label_ids"), []) if source else []
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO yolo_scene(id,tenant_id,name,description,class_label_ids,training_status,training_progress,training_count,status,order_num,create_by,create_time) "
                "VALUES(%s,%s,%s,%s,%s,%s,0,0,%s,%s,%s,NOW())",
                (sid, tenant_id(), name, data.get("description"), json.dumps(class_ids, ensure_ascii=False),
                 TrainingStatus.IDLE.value, data.get("status") or "0", int(data.get("orderNum") or 0), (current_user() or {}).get("sub")),
            )
        root = training.scene_dir(sid, name)
        root.mkdir(parents=True, exist_ok=True)
        if source:
            src = Path(source["weights_path"])
            if not src.is_absolute():
                src = training.SCENES_DIR / src
            dst = root / "best.pt"
            shutil.copyfile(src, dst)
            execute("UPDATE yolo_scene SET weights_path=%s WHERE id=%s", (str(dst), sid))
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    return ok()


@bp.put("/algorithm/scene")
def scene_update():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    sid = data.get("id")
    if not sid:
        return fail("场景ID不能为空", 400)
    row = query_one("SELECT * FROM yolo_scene WHERE id=%s", (sid,))
    if not row:
        return fail("场景不存在或已删除", 400)
    if row.get("training_status") in TrainingStatus.active():
        return fail("场景训练期间不能修改场景", 400)
    name = (data.get("name") or "").strip()
    if not name:
        return fail("场景名称不能为空", 400)
    dup = query_one("SELECT id FROM yolo_scene WHERE name=%s AND id<>%s", (name, sid))
    if dup:
        return fail("场景名称已存在", 400)
    try:
        execute(
            "UPDATE yolo_scene SET name=%s,description=%s,order_num=%s,status=%s,update_by=%s,update_time=NOW() WHERE id=%s",
            (name, data.get("description"), int(data.get("orderNum") or 0), data.get("status") or row.get("status") or "0",
             (current_user() or {}).get("sub"), sid),
        )
    except Exception as exc:
        return fail(str(exc), 500)
    return ok()


@bp.delete("/algorithm/scene/<ids>")
def scene_delete(ids: str):
    """删除场景。

    场景被算法配置引用时：
    - 默认不删除，返回 200 + ``data.boundConfigs``（引用它的算法配置列表），由前端弹窗让用户确认；
    - 带 ``unbind=1`` 时先把这些算法配置的场景绑定清空，再删除场景（同一事务）。
    """
    if r := _require_login():
        return r
    id_list = [x for x in ids.split(",") if x.strip()]
    if not id_list:
        return fail("场景ID不能为空", 400)
    unbind = request.args.get("unbind") == "1"
    ph = ",".join(["%s"] * len(id_list))
    conn = get_db()
    try:
        rows = query_all(f"SELECT id,name,training_status FROM yolo_scene WHERE id IN ({ph})", tuple(id_list))
        if len(rows) != len(set(id_list)):
            return fail("部分场景不存在或无权删除", 400)
        if any(r_["training_status"] in TrainingStatus.active() for r_ in rows):
            return fail("训练中的场景不能删除", 400)
        bound = query_all(
            f"SELECT id,name FROM yolo_algorithm_config WHERE scene_id IN ({ph}) ORDER BY id",
            tuple(id_list),
        )
        if bound and not unbind:
            return ok({"boundConfigs": [{"id": str(b["id"]), "name": b.get("name") or ""} for b in bound]})
        with conn.cursor() as cur:
            if bound:
                cur.execute(f"UPDATE yolo_algorithm_config SET scene_id=NULL WHERE scene_id IN ({ph})", tuple(id_list))
            cur.execute(f"DELETE FROM yolo_scene WHERE id IN ({ph})", tuple(id_list))
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    try:
        for row in rows:
            sid = str(row["id"])
            # 删除带场景名的新目录，以及历史纯 ID 目录
            shutil.rmtree(training.scene_dir(sid, row.get("name")), ignore_errors=True)
            shutil.rmtree(training.SCENES_DIR / sid, ignore_errors=True)
    except Exception as exc:
        return fail(str(exc), 500)
    return ok()


@bp.post("/algorithm/scene/<scene_id>/train")
def scene_train(scene_id: str):
    if r := _require_login():
        return r
    row = query_one("SELECT * FROM yolo_scene WHERE id=%s", (scene_id,))
    if not row:
        return fail("场景不存在或已删除", 400)
    data = request.get_json(silent=True) or {}
    requested_ds = data.get("datasetIds") or ([data["datasetId"]] if data.get("datasetId") else [])
    requested_ds = [str(x) for x in requested_ds if x]
    if not requested_ds:
        return fail("请先选择训练数据集", 400)

    # 全量训练：本次数据集 + 场景历史数据集合并，避免只用新数据集覆盖旧类别。
    history_ds = _jload(row.get("last_dataset_ids"), [])
    if not history_ds and row.get("last_dataset_id"):
        history_ds = [str(row["last_dataset_id"])]
    ds_ids = list(dict.fromkeys([str(x) for x in history_ds if x] + requested_ds))

    # 类别顺序：场景已有类别保持原下标在前，本次新增类别追加到末尾
    # （ultralytics 重建检测头时旧类别位置不变，避免标签错位）。
    existing_cls = [str(x) for x in _jload(row.get("class_label_ids"), [])]
    requested_cls = [str(x) for x in (data.get("labelIds") or [])]
    class_ids = list(dict.fromkeys(existing_cls + requested_cls))
    if not class_ids:
        return fail("请先选择训练类别", 400)

    conn = get_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE yolo_scene SET last_dataset_id=%s,last_dataset_ids=%s,pending_class_label_ids=%s,"
                "training_status=%s,training_progress=0,training_message='正在启动训练',"
                "training_count=training_count+1,training_finished_at=NULL,update_time=NOW() WHERE id=%s",
                (ds_ids[0], json.dumps(ds_ids, ensure_ascii=False), json.dumps(class_ids, ensure_ascii=False),
                 TrainingStatus.PENDING.value, scene_id),
            )
        conn.commit()
    except Exception as exc:
        conn.rollback()
        return fail(str(exc), 500)
    err = training.start("scene", str(scene_id), ds_ids, class_ids, data)
    if err:
        return fail(err, 400)
    return ok()


@bp.post("/algorithm/scene/<scene_id>/train/stop")
def scene_train_stop(scene_id: str):
    if r := _require_login():
        return r
    err = training.stop("scene", str(scene_id))
    if err:
        return fail(err, 400)
    return ok()


@bp.post("/algorithm/scene/<scene_id>/train/resume")
def scene_train_resume(scene_id: str):
    if r := _require_login():
        return r
    err = training.resume("scene", str(scene_id))
    if err:
        return fail(err, 400)
    return ok()
