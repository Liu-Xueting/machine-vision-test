"""YOLO 接口蓝图：``/api/yolo/*``（旧的无前缀路径见 ``app.py`` 的兼容别名）。

与 ``server/yolo/yolo_service.py`` 行为一致，差别只有：
  * 路由挂到 ``/api/yolo`` 命名空间；
  * 引擎模块（``yolo_onnx`` / ``yolo_export``）按需导入，缺依赖时返回 503 而不是启动失败。
"""

from __future__ import annotations

import json
import tempfile
import time
import traceback
import zipfile
from pathlib import Path
from typing import Any

from flask import Blueprint, current_app, jsonify, request

from .common import (
    MAX_EXPANDED_BYTES,
    MAX_FAILURE_ENTRIES,
    MAX_UPLOAD_BYTES,
    decode_image,
    read_bool,
    read_float,
    read_imgsz,
    read_max_points,
    read_paths,
    read_threshold,
    resolve_image,
    select_image_entries,
)
from .engines import (
    EngineUnavailable,
    ServiceState,
    YoloSettings,
    import_yolo_export,
    import_yolo_onnx,
    yolo_status,
)
from .yolo_models import discover_models, model_descriptors, resolve_models

bp = Blueprint("yolo", __name__)


def _state() -> ServiceState:
    return current_app.extensions["algorithm_service"]


def _settings() -> YoloSettings:
    return _state().yolo


def _yolo() -> Any:
    """返回 ``yolo_onnx`` 模块；依赖缺失时抛出 ``EngineUnavailable``。"""
    return import_yolo_onnx(_settings().directory)


def _device_label(settings: YoloSettings) -> str:
    try:
        module = _yolo()
        describe = getattr(module, "describe_device", None)
        if describe is not None:
            return str(describe(settings.device))
        return module.describe_providers(module.resolve_providers(settings.device))
    except Exception:  # noqa: BLE001
        return str(settings.device or "cpu")


def _read_label_ids(payload: Any, key: str) -> list[Any] | None:
    """读取 labelId 数组：支持数组、逗号分隔字符串、JSON 数组字符串；空值返回 None。"""
    raw = payload.get(key) if isinstance(payload, dict) else None
    if raw is None or raw == "" or raw == []:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("["):
            try:
                raw = json.loads(text)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key} 必须是数组") from exc
        else:
            raw = [item.strip() for item in text.split(",") if item.strip()]
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{key} 必须是数组")
    return list(raw)


def _read_infer_params(payload: Any, settings: YoloSettings) -> dict[str, Any]:
    return {
        "confidence": read_threshold(payload, "confidence", settings.confidence),
        "iou": read_threshold(payload, "iou", settings.iou),
        "imgsz": read_imgsz(payload, settings.imgsz),
        "overlap": read_float(payload, "overlap", settings.overlap, 0.0, 1.0),
        "active_label_ids": _read_label_ids(payload, "activeLabelIds"),
        "center_dist": read_float(
            payload,
            "centerDistThreshold",
            read_float(payload, "centerDist", settings.center_dist, 0.0),
            0.0,
        ),
        "cross_model_only": read_bool(payload, "crossModelOnly", True),
        "device": settings.device,
    }


# --------------------------------------------------------------------------- #
# 结果组装（与历史响应结构完全一致）
# --------------------------------------------------------------------------- #
def _normalized_box(detection: Any) -> dict[str, float]:
    return {
        "centerX": round(detection.center_x, 6),
        "centerY": round(detection.center_y, 6),
        "boxWidth": round(detection.box_width, 6),
        "boxHeight": round(detection.box_height, 6),
    }


def _box_points(detection: Any) -> list[dict[str, float]]:
    """矩形 4 角点（归一化，左上 -> 右上 -> 右下 -> 左下），与 GSAM 默认输出一致。"""
    x1 = round(detection.x1 / detection.image_width, 6)
    y1 = round(detection.y1 / detection.image_height, 6)
    x2 = round(detection.x2 / detection.image_width, 6)
    y2 = round(detection.y2 / detection.image_height, 6)
    return [
        {"x": x1, "y": y1},
        {"x": x2, "y": y1},
        {"x": x2, "y": y2},
        {"x": x1, "y": y2},
    ]


def _to_objects(detections: list[Any]) -> list[dict[str, Any]]:
    objects: list[dict[str, Any]] = []
    for index, detection in enumerate(detections):
        objects.append(
            {
                "index": index,
                "label": detection.class_name or detection.model_name or "target",
                "score": round(detection.confidence, 6),
                "box": _normalized_box(detection),
                "points": _box_points(detection),
            }
        )
    return objects


def _infer_payload(payload: dict[str, Any]) -> tuple[Any, list[Any], int, int, int]:
    """执行单帧推理，返回 (specs, detections, width, height, elapsed_ms)。"""
    settings = _settings()
    frame = resolve_image(payload)
    specs = resolve_models(payload, settings)
    params = _read_infer_params(payload, settings)
    module = _yolo()
    started = time.time()
    detections = module.infer_frame(frame, specs, **params)
    height, width = frame.shape[:2]
    return specs, detections, width, height, int((time.time() - started) * 1000)


def _detect_response(specs: list[Any], detections: list[Any], width: int, height: int, elapsed_ms: int) -> dict[str, Any]:
    module = _yolo()
    return {
        "success": True,
        "imageWidth": width,
        "imageHeight": height,
        "elapsedMs": elapsed_ms,
        "device": _device_label(_settings()),
        "models": model_descriptors(specs),
        "total": len(detections),
        "detections": [detection.to_normalized(include_extra=True) for detection in detections],
        # 与 Java 脚本 detections.json 完全一致的精简结构，便于直接落盘
        "javaDetections": module.detections_to_java(detections),
        # 与 GSAM API 同形的对象列表（label/score/box/points）
        "objects": _to_objects(detections),
    }


# --------------------------------------------------------------------------- #
# 路由
# --------------------------------------------------------------------------- #
@bp.get("/health")
def health():
    settings = _settings()
    status = yolo_status(settings)
    return jsonify(
        success=True,
        status="ok",
        service="yolo-onnx",
        modelLoaded=bool(settings.default_specs) or status["loadedModels"] > 0,
        loadedModels=status["loadedModels"],
        available=status["available"],
        error=status.get("error"),
        defaultModels=status["defaultModels"],
        device=status["device"],
        storagePath=status["storagePath"],
        defaultConfidence=settings.confidence,
        filterOverlap=settings.overlap,
        filterCenterDistThreshold=settings.center_dist,
    )


@bp.get("/models")
def models():
    settings = _settings()
    storage_path = Path(settings.storage_path)
    discovered = discover_models(storage_path)
    return jsonify(
        success=True,
        storagePath=str(storage_path),
        total=len(discovered),
        models=[
            {
                "modelId": item["modelId"],
                "name": item["name"],
                "weights": str(item["pt"] or item["onnx"]),
                "onnx": str(item["onnx"]) if item["onnx"] else None,
                "relativePath": item["relativePath"],
            }
            for item in discovered
        ],
    )


@bp.post("/infer")
def infer():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(success=False, message="请求体必须是 JSON 对象"), 400
    try:
        specs, detections, width, height, elapsed_ms = _infer_payload(payload)
        return jsonify(_detect_response(specs, detections, width, height, elapsed_ms))
    except EngineUnavailable as exc:
        return jsonify(success=False, message=str(exc)), 503
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except FileNotFoundError as exc:
        return jsonify(success=False, message=str(exc)), 500
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return jsonify(success=False, message=f"推理执行失败：{exc}"), 500


@bp.post("/infer-upload")
def infer_upload():
    """multipart/form-data，字段 file 直接上传一帧图片；其余参数用表单字段。"""
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return jsonify(success=False, message="缺少图片文件字段 file"), 400
    payload: dict[str, Any] = {key: request.form.get(key) for key in request.form.keys()}
    try:
        module = _yolo()
        data = upload.read()
        if len(data) > module.MAX_IMAGE_BYTES:
            raise ValueError("图片不能超过 50 MB")
        frame = decode_image(data)
        settings = _settings()
        specs = resolve_models(payload, settings)
        params = _read_infer_params(payload, settings)
        started = time.time()
        detections = module.infer_frame(frame, specs, **params)
        height, width = frame.shape[:2]
        return jsonify(_detect_response(specs, detections, width, height, int((time.time() - started) * 1000)))
    except EngineUnavailable as exc:
        return jsonify(success=False, message=str(exc)), 503
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except FileNotFoundError as exc:
        return jsonify(success=False, message=str(exc)), 500
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return jsonify(success=False, message=f"推理执行失败：{exc}"), 500


@bp.post("/preannotate")
def preannotate():
    """与 GSAM ``/api/preannotate`` 同形：输入 imagePath/imageBase64(+textPrompt)，输出归一化 objects。"""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(success=False, message="请求体必须是 JSON 对象"), 400
    try:
        settings = _settings()
        # textPrompt 为 GSAM 文本提示；YOLO 类别由模型固定，这里接受但不参与检测
        text_prompt = payload.get("textPrompt")
        if text_prompt is not None and not isinstance(text_prompt, str):
            raise ValueError("textPrompt 必须是字符串")
        box_threshold = read_threshold(payload, "boxThreshold", settings.confidence)
        read_threshold(payload, "textThreshold", 0.25)  # 兼容校验，YOLO 不使用
        read_max_points(payload, 64)
        specs, detections, width, height, elapsed_ms = _infer_payload({**payload, "confidence": box_threshold})
        return jsonify(
            success=True,
            imageWidth=width,
            imageHeight=height,
            elapsedMs=elapsed_ms,
            device=_device_label(settings),
            objects=_to_objects(detections),
        )
    except EngineUnavailable as exc:
        return jsonify(success=False, message=str(exc)), 503
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except FileNotFoundError as exc:
        return jsonify(success=False, message=str(exc)), 500
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return jsonify(success=False, message=f"预标注执行失败：{exc}"), 500


@bp.post("/preannotate-zip")
def preannotate_zip():
    """与 GSAM ``/api/preannotate-zip`` 同形：multipart 上传 ZIP，逐图检测后一次性返回。"""
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return jsonify(success=False, message="缺少 ZIP 文件字段 file"), 400
    temp_path: Path | None = None
    try:
        settings = _settings()
        module = _yolo()
        form = request.form
        box_threshold = read_threshold(form, "boxThreshold", settings.confidence)
        read_threshold(form, "textThreshold", 0.25)
        read_max_points(form, 64)
        wanted_paths = read_paths(form.get("paths"))
        payload: dict[str, Any] = {key: form.get(key) for key in form.keys()}
        payload["confidence"] = box_threshold
        specs = resolve_models(payload, settings)
        params = _read_infer_params(payload, settings)

        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as temp_file:
            temp_path = Path(temp_file.name)
            uploaded = 0
            while True:
                chunk = upload.stream.read(1024 * 1024)
                if not chunk:
                    break
                uploaded += len(chunk)
                if uploaded > MAX_UPLOAD_BYTES:
                    raise ValueError("ZIP 上传超过 8 GB 限制")
                temp_file.write(chunk)
        if uploaded == 0:
            raise ValueError("ZIP 文件内容为空")

        started = time.time()
        images: list[dict[str, Any]] = []
        failures: list[dict[str, str]] = []
        with zipfile.ZipFile(temp_path) as zip_file:
            selected, missing = select_image_entries(zip_file, wanted_paths)
            if len(selected) + len(missing) == 0:
                raise ValueError("ZIP 压缩包中没有可识别的图片文件")
            for path in missing:
                failures.append({"path": path, "message": "ZIP 中不存在该图片"})
            expanded = 0
            for info, name in selected:
                try:
                    data = zip_file.read(info)
                    expanded += len(data)
                    if expanded > MAX_EXPANDED_BYTES:
                        raise ValueError("ZIP 解压后超过 10 GB 限制")
                    frame = decode_image(data)
                    detections = module.infer_frame(frame, specs, **params)
                    height, width = frame.shape[:2]
                    images.append(
                        {
                            "path": name,
                            "imageWidth": width,
                            "imageHeight": height,
                            "objects": _to_objects(detections),
                        }
                    )
                except ValueError as exc:
                    if str(exc).startswith("ZIP 解压后超过"):
                        raise
                    failures.append({"path": name, "message": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    failures.append({"path": name, "message": str(exc)})
        return jsonify(
            success=True,
            total=len(selected) + len(missing),
            processed=len(images),
            failed=len(failures),
            failures=failures[:MAX_FAILURE_ENTRIES],
            images=images,
            device=_device_label(settings),
            elapsedMs=int((time.time() - started) * 1000),
        )
    except EngineUnavailable as exc:
        return jsonify(success=False, message=str(exc)), 503
    except zipfile.BadZipFile as exc:
        return jsonify(success=False, message=f"ZIP 文件无效：{exc}"), 400
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except FileNotFoundError as exc:
        return jsonify(success=False, message=str(exc)), 500
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return jsonify(success=False, message=f"批量预标注执行失败：{exc}"), 500
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


@bp.post("/export")
def export():
    """PT -> ONNX（训练完成后由 Java 或运维调用）。"""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(success=False, message="请求体必须是 JSON 对象"), 400
    try:
        settings = _settings()
        pt_path = payload.get("ptPath") or payload.get("weights")
        if not isinstance(pt_path, str) or not pt_path.strip():
            raise ValueError("缺少 ptPath")
        size = read_imgsz({**payload, "imgsz": payload.get("exportImgsz")}, payload.get("imgsz") or settings.imgsz)
        opset = int(payload.get("opset") or 12)
        exporter = import_yolo_export(settings.directory)

        started = time.time()
        onnx_path = exporter.export_onnx(
            pt_path.strip(),
            imgsz=int(size or settings.imgsz or 640),
            opset=opset,
            half=bool(payload.get("half", False)),
            dynamic=bool(payload.get("dynamic", False)),
            device=str(payload.get("device") or "cpu"),
        )
        return jsonify(
            success=True,
            ptPath=str(Path(pt_path).resolve()),
            onnxPath=str(onnx_path),
            elapsedMs=int((time.time() - started) * 1000),
        )
    except EngineUnavailable as exc:
        return jsonify(success=False, message=str(exc)), 503
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except FileNotFoundError as exc:
        return jsonify(success=False, message=str(exc)), 500
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return jsonify(success=False, message=f"ONNX 导出失败：{exc}"), 500
