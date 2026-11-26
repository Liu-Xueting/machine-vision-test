"""算法模型接口（迁移自 YoloAlgorithmModelController）。

路径：/algorithm/model/*
"""

from __future__ import annotations

import json
import traceback
from typing import Any

from flask import Blueprint, request

from .auth import current_user
from .common import fmt_time, like, next_id, page_args, tenant_id
from .db import execute, get_db, query_all, query_one
from .response import fail, ok, page
from .training_status import TrainingStatus
from . import training

bp = Blueprint("backend_models", __name__)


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


def _vo(row: dict[str, Any]) -> dict[str, Any]:
    ds = query_one("SELECT name FROM yolo_dataset WHERE id=%s", (row.get("dataset_id"),)) if row.get("dataset_id") else None
    return {
        "id": str(row["id"]),
        "name": row.get("name") or "",
        "description": row.get("description"),
        "datasetId": str(row["dataset_id"]) if row.get("dataset_id") else None,
        "datasetName": ds.get("name") if ds else None,
        "orderNum": row.get("order_num") or 0,
        "status": row.get("status") or "0",
        "trainingStatus": row.get("training_status") or TrainingStatus.NOT_TRAINED.value,
        "trainingCount": row.get("training_count") or 0,
        "trainingProgress": row.get("training_progress") or 0,
        "trainingMessage": row.get("training_message"),
        "trainingStartedAt": fmt_time(row.get("training_started_at")),
        "trainingFinishedAt": fmt_time(row.get("training_finished_at")),
        "weightsPath": row.get("weights_path"),
        "resumeCheckpointPath": row.get("resume_checkpoint_path"),
        "classLabelIds": _jload(row.get("class_label_ids"), []),
        "createTime": fmt_time(row.get("create_time")),
    }


@bp.get("/algorithm/model/list")
def model_list():
    if r := _require_login():
        return r
    pn, ps, offset = page_args()
    name, dataset_id = request.args.get("name") or "", request.args.get("datasetId") or ""
    status, ts = request.args.get("status") or "", request.args.get("trainingStatus") or ""
    where, params = ["tenant_id=%s"], [tenant_id()]
    if name:
        where.append("name LIKE %s")
        params.append(like(name))
    if dataset_id:
        where.append("dataset_id=%s")
        params.append(dataset_id)
    if status:
        where.append("status=%s")
        params.append(status)
    if ts:
        # 训练完成兼容历史别名：筛选 SUCCESS/COMPLETED 时两者都命中
        if ts in TrainingStatus.success():
            where.append("training_status IN (%s,%s)")
            params.extend([TrainingStatus.SUCCESS.value, TrainingStatus.COMPLETED.value])
        else:
            where.append("training_status=%s")
            params.append(ts)
    w = " AND ".join(where)
    total = query_one(f"SELECT COUNT(*) AS c FROM yolo_algorithm_model WHERE {w}", tuple(params))["c"]
    rows = query_all(
        f"SELECT * FROM yolo_algorithm_model WHERE {w} ORDER BY order_num ASC, create_time DESC LIMIT %s OFFSET %s",
        tuple(params + [ps, offset]),
    )
    return page([_vo(r) for r in rows], total)


@bp.get("/algorithm/model/options")
def model_options():
    if r := _require_login():
        return r
    rows = query_all(
        "SELECT * FROM yolo_algorithm_model WHERE tenant_id=%s AND status='0' ORDER BY order_num ASC, name ASC",
        (tenant_id(),),
    )
    return ok([_vo(r) for r in rows])


@bp.get("/algorithm/model/<model_id>")
def model_get(model_id: str):
    if r := _require_login():
        return r
    row = query_one("SELECT * FROM yolo_algorithm_model WHERE id=%s", (model_id,))
    if not row:
        return fail("模型不存在或已删除", 400)
    return ok(_vo(row))


@bp.post("/algorithm/model")
def model_add():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return fail("模型名称不能为空", 400)
    mid = str(next_id())
    try:
        execute(
            "INSERT INTO yolo_algorithm_model(id,tenant_id,name,description,dataset_id,order_num,status,training_status,training_count,training_progress,create_by,create_time) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,0,0,%s,NOW())",
            (mid, tenant_id(), name, data.get("description"), data.get("datasetId") or None,
             int(data.get("orderNum") or 0), data.get("status") or "0", TrainingStatus.NOT_TRAINED.value,
             (current_user() or {}).get("sub")),
        )
    except Exception as exc:
        return fail(str(exc), 500)
    return ok()


@bp.put("/algorithm/model")
def model_update():
    if r := _require_login():
        return r
    data = request.get_json(silent=True) or {}
    mid = data.get("id")
    if not mid:
        return fail("模型ID不能为空", 400)
    name = (data.get("name") or "").strip()
    if not name:
        return fail("模型名称不能为空", 400)
    try:
        execute(
            "UPDATE yolo_algorithm_model SET name=%s,description=%s,dataset_id=%s,order_num=%s,status=%s,update_by=%s,update_time=NOW() WHERE id=%s",
            (name, data.get("description"), data.get("datasetId") or None, int(data.get("orderNum") or 0),
             data.get("status") or "0", (current_user() or {}).get("sub"), mid),
        )
    except Exception as exc:
        return fail(str(exc), 500)
    return ok()


@bp.delete("/algorithm/model/<ids>")
def model_delete(ids: str):
    if r := _require_login():
        return r
    id_list = [x for x in ids.split(",") if x.strip()]
    if not id_list:
        return fail("模型ID不能为空", 400)
    ph = ",".join(["%s"] * len(id_list))
    try:
        rows = query_all(f"SELECT id,training_status FROM yolo_algorithm_model WHERE id IN ({ph})", tuple(id_list))
        if any(r_["training_status"] in TrainingStatus.active() for r_ in rows):
            return fail("训练中的模型不能删除", 400)
        execute(f"DELETE FROM yolo_algorithm_model WHERE id IN ({ph})", tuple(id_list))
    except Exception as exc:
        return fail(str(exc), 500)
    return ok()


def _training_classes(row: dict[str, Any], dataset_id: Any) -> list[str]:
    """类别顺序：已有 class_label_ids 在前，数据集新增标签追加在后。"""
    classes = [str(x) for x in _jload(row.get("class_label_ids"), [])]
    if dataset_id:
        for r_ in query_all(
            "SELECT label_id FROM yolo_dataset_label_relation WHERE dataset_id=%s "
            "ORDER BY (SELECT order_num FROM yolo_target_label WHERE id=label_id), label_id",
            (dataset_id,),
        ):
            lid = str(r_["label_id"])
            if lid not in classes:
                classes.append(lid)
    return classes


@bp.post("/algorithm/model/<model_id>/train")
def model_train(model_id: str):
    if r := _require_login():
        return r
    row = query_one("SELECT * FROM yolo_algorithm_model WHERE id=%s", (model_id,))
    if not row:
        return fail("模型不存在或已删除", 400)
    data = request.get_json(silent=True) or {}
    dataset_id = data.get("datasetId") or row.get("dataset_id")
    if not dataset_id:
        return fail("请先为模型绑定训练数据集", 400)
    classes = _training_classes(row, dataset_id)
    if not classes:
        return fail("数据集未关联任何标签", 400)
    err = training.start("model", str(model_id), [str(dataset_id)], classes, data)
    if err:
        return fail(err, 400)
    return ok()


@bp.post("/algorithm/model/<model_id>/train/stop")
def model_train_stop(model_id: str):
    if r := _require_login():
        return r
    err = training.stop("model", str(model_id))
    if err:
        return fail(err, 400)
    return ok()


@bp.post("/algorithm/model/<model_id>/train/resume")
def model_train_resume(model_id: str):
    if r := _require_login():
        return r
    row = query_one("SELECT * FROM yolo_algorithm_model WHERE id=%s", (model_id,))
    if not row:
        return fail("模型不存在或已删除", 400)
    if row.get("training_status") != TrainingStatus.PAUSED.value:
        return fail("只有已暂停的训练可以续训", 400)
    ds = row.get("dataset_id")
    classes = _jload(row.get("class_label_ids"), [])
    if not ds or not classes:
        return fail("缺少续训所需的类别或数据集信息", 400)
    err = training.start("model", str(model_id), [str(ds)], [str(x) for x in classes], {},
                         resume=True, checkpoint=row.get("resume_checkpoint_path"))
    if err:
        return fail(err, 400)
    return ok()


@bp.post("/algorithm/model/inference")
def model_inference():
    """单帧推理：multipart file + algorithmIds（算法配置ID，逗号分隔）。"""
    if r := _require_login():
        return r
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return fail("缺少图片文件字段 file", 400)
    raw_ids = request.form.get("algorithmIds") or request.args.get("algorithmIds") or ""
    algo_ids = [x.strip() for x in raw_ids.split(",") if x.strip()]
    if not algo_ids:
        return fail("请至少选择一个算法", 400)
    try:
        image_bytes = upload.read()
        if not image_bytes:
            return fail("图片内容为空", 400)
        from flask import current_app
        from ..common import decode_image
        from ..engines import import_yolo_onnx
        state = current_app.extensions["algorithm_service"]
        frame = decode_image(image_bytes)
        module = import_yolo_onnx(state.yolo.directory)

        specs: list[Any] = []
        allowed: set[str] = set()
        algo_names: dict[str, str] = {}
        algo_conf: dict[str, float] = {}
        # 算法 -> 所属场景：类别阈值按场景隔离，结果需要按检测来源的场景过滤
        algo_scene: dict[str, str] = {}
        for aid in algo_ids:
            cfg = query_one("SELECT * FROM yolo_algorithm_config WHERE id=%s", (aid,))
            if not cfg:
                continue
            algo_names[aid] = cfg.get("name") or ""
            algo_conf[aid] = float(cfg.get("confidence") or 0.25)
            cfg_labels = [str(x) for x in _jload(cfg.get("label_ids"), [])]
            allowed.update(cfg_labels)
            scene_id = cfg.get("scene_id")
            scene = query_one("SELECT * FROM yolo_scene WHERE id=%s", (scene_id,)) if scene_id else None
            if not scene:
                continue
            weights = scene.get("weights_path")
            if not weights:
                weights = str(training.SCENES_DIR / str(scene_id) / "best.pt")
            from pathlib import Path
            if not Path(weights).is_absolute():
                weights = str(training.SCENES_DIR / weights)
            if not Path(weights).is_file():
                continue
            scene_labels = [str(x) for x in _jload(scene.get("class_label_ids"), [])]
            algo_scene[str(aid)] = str(scene_id)
            spec = module.ModelSpec.from_config({
                # id 用于回溯检测结果来自哪个算法（即哪个场景）
                "id": str(aid),
                "weights": weights,
                "labelIds": scene_labels or cfg_labels,
                "name": cfg.get("name") or str(aid),
                # 算法配置的 NMS IOU 必须传给模型，否则只会用全局默认值（0.7），重叠框会大量保留
                "iou": float(cfg["iou"]) if cfg.get("iou") is not None else None,
                "threshold": algo_conf[aid],
                "imgsz": int(cfg.get("imgsz") or state.yolo.imgsz),
            })
            specs.append(spec)
        if not specs:
            return ok([])
        detections = module.infer_frame(
            frame, specs,
            confidence=min(algo_conf.values()) if algo_conf else state.yolo.confidence,
            iou=state.yolo.iou, imgsz=state.yolo.imgsz, overlap=state.yolo.overlap,
            active_label_ids=list(allowed) or None,
            center_dist=state.yolo.center_dist, cross_model_only=True, device=state.yolo.device,
        )
        label_names: dict[str, str] = {}
        # 每个类别可配置独立的识别阈值（场景管理 → 类别配置 → 阈值）：
        # 少数类被多数类高置信误报淹没时，可提高多数类阈值、降低少数类阈值来纠正。
        # 阈值按场景隔离：key = (场景ID, 标签ID)；检测结果按来源算法所属场景取阈值
        label_thresholds: dict[tuple[str, str], float] = {}
        scene_ids = list(dict.fromkeys(algo_scene.values()))
        if allowed:
            ph = ",".join(["%s"] * len(allowed))
            for lr in query_all(f"SELECT id,name FROM yolo_target_label WHERE id IN ({ph})", tuple(allowed)):
                label_names[str(lr["id"])] = lr.get("name") or ""
        if allowed and scene_ids:
            ph_scene = ",".join(["%s"] * len(scene_ids))
            ph_label = ",".join(["%s"] * len(allowed))
            for cfg in query_all(
                f"SELECT scene_id,label_id,threshold FROM yolo_label_analysis_config "
                f"WHERE scene_id IN ({ph_scene}) AND label_id IN ({ph_label})",
                tuple(scene_ids) + tuple(allowed),
            ):
                if cfg.get("threshold") is not None:
                    label_thresholds[(str(cfg["scene_id"]), str(cfg["label_id"]))] = float(cfg["threshold"])
        result = []
        for d in detections:
            lid = str(d.label_id) if getattr(d, "label_id", None) is not None else ""
            if allowed and lid not in allowed:
                continue
            confidence = float(d.confidence)
            model_id = getattr(d, "model_id", None) or ""
            threshold = label_thresholds.get((algo_scene.get(str(model_id), ""), lid))
            if threshold is not None and confidence < threshold:
                continue
            result.append({
                "modelId": str(model_id),
                "modelName": algo_names.get(str(model_id)) or getattr(d, "model_name", None) or "",
                "labelId": lid,
                "labelName": label_names.get(lid, "") or getattr(d, "class_name", None) or "",
                # 模型原始类别下标/名称，便于排查“类别顺序错位”问题
                "classIndex": int(getattr(d, "class_index", -1)),
                "className": getattr(d, "class_name", None),
                "centerX": round(float(d.center_x), 6),
                "centerY": round(float(d.center_y), 6),
                "boxWidth": round(float(d.box_width), 6),
                "boxHeight": round(float(d.box_height), 6),
                "confidence": round(confidence, 6),
            })
        return ok(result)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return fail(f"推理失败：{exc}", 500)
