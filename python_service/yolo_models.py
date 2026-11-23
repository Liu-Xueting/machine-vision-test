"""YOLO 模型目录发现与请求级模型解析。

逻辑与 ``server/yolo/yolo_service.py`` 保持一致（``discover_models`` / ``load_models_file`` /
``_resolve_models``），仅把 import 改成延迟获取 ``ModelSpec``，避免启动即依赖 onnxruntime。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .engines import EngineUnavailable, YoloSettings, import_yolo_onnx


def discover_models(storage_path: Path) -> list[dict[str, Any]]:
    """扫描模型存储目录，返回 ``{modelId, name, pt, onnx, relativePath}`` 列表。

    约定目录结构：``<storage>/<模型ID>/<训练批次>/weights/{best.pt,best.onnx}``。
    """
    results: list[dict[str, Any]] = []
    if not storage_path.is_dir():
        return results
    for pt in sorted(storage_path.rglob("best.pt")):
        onnx = pt.with_suffix(".onnx")
        relative = pt.relative_to(storage_path)
        parts = relative.parts
        model_id = parts[0] if len(parts) > 1 else pt.parent.parent.name
        results.append(
            {
                "modelId": model_id,
                "name": parts[-3] if len(parts) >= 3 else model_id,
                "pt": pt,
                "onnx": onnx if onnx.is_file() else None,
                "relativePath": str(relative),
            }
        )
    for onnx in sorted(storage_path.rglob("*.onnx")):
        if onnx.name == "best.onnx" and any(item["onnx"] == onnx for item in results):
            continue
        relative = onnx.relative_to(storage_path)
        parts = relative.parts
        model_id = parts[0] if len(parts) > 1 else onnx.parent.name
        results.append(
            {
                "modelId": model_id,
                "name": onnx.stem,
                "pt": None,
                "onnx": onnx,
                "relativePath": str(relative),
            }
        )
    return results


def model_descriptors(specs: list[Any]) -> list[dict[str, Any]]:
    """模型条目的对外描述（health / infer 响应里的 models 字段）。"""
    descriptors: list[dict[str, Any]] = []
    for spec in specs:
        weights = Path(spec.weights)
        if spec.onnx:
            onnx: Path | None = Path(spec.onnx)
        elif weights.suffix.lower() == ".onnx":
            onnx = weights
        else:
            onnx = weights.with_suffix(".onnx")
        descriptors.append(
            {
                "id": spec.id,
                "name": spec.name,
                "weights": spec.weights,
                "onnx": str(onnx) if onnx and Path(str(onnx)).is_file() else None,
                "labelIds": spec.label_ids,
            }
        )
    return descriptors


def parse_models_value(raw: Any) -> list[dict[str, Any]] | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("models 必须是 JSON 数组或对象") from exc
    if isinstance(raw, dict):
        raw = raw.get("models", [raw])
    if not isinstance(raw, list) or not raw:
        raise ValueError("models 必须是非空数组")
    return raw


def load_models_file(path: str | Path, yolo_dir: str | Path) -> list[Any]:
    """读取 Java 生成的 models.json（``id/name/weights/labelIds``）。"""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"models 配置文件不存在：{file_path}")
    spec_cls = _spec_class(yolo_dir)
    raw = json.loads(file_path.read_text(encoding="utf-8"))
    raw_models = parse_models_value(raw)
    if not raw_models:
        raise ValueError(f"models 配置文件内容为空：{file_path}")
    return [spec_cls.from_config(entry) for entry in raw_models]


def build_model_spec(weights: str, yolo_dir: str | Path, name: str | None = None) -> Any:
    spec_cls = _spec_class(yolo_dir)
    return spec_cls(weights=str(Path(weights).resolve()), name=name or Path(weights).stem)


def _spec_class(yolo_dir: str | Path):
    try:
        return import_yolo_onnx(yolo_dir).ModelSpec
    except EngineUnavailable:
        raise


def resolve_models(payload: dict[str, Any], settings: YoloSettings) -> list[Any]:
    """优先级：payload.models > payload.modelPath > payload.modelId > 启动默认模型。"""
    spec_cls = _spec_class(settings.directory)

    raw_models = parse_models_value(payload.get("models") or payload.get("modelsJson"))
    if raw_models:
        return [spec_cls.from_config(entry) for entry in raw_models]

    model_path = payload.get("modelPath") or payload.get("weights") or payload.get("model")
    if model_path:
        if not isinstance(model_path, str):
            raise ValueError("modelPath 必须是字符串")
        return [
            spec_cls.from_config(
                {
                    "weights": model_path,
                    "labelIds": payload.get("labelIds") or [],
                    "classNames": payload.get("classNames"),
                    "threshold": payload.get("modelThreshold"),
                    "imgsz": payload.get("modelImgsz"),
                }
            )
        ]

    model_id = payload.get("modelId")
    if model_id is not None and str(model_id).strip():
        discovered = discover_models(Path(settings.storage_path))
        wanted = str(model_id).strip()
        matches = [item for item in discovered if str(item["modelId"]) == wanted or item["name"] == wanted]
        if not matches:
            raise ValueError(f"在模型存储目录中找不到模型：{wanted}")
        best = matches[0]
        # 优先 .pt：是否复用同目录 .onnx 由 ModelSpec.prefer_onnx 按设备自动决定
        weights = best.get("pt") or best.get("onnx")
        if not weights:
            raise ValueError(f"模型 {wanted} 没有可用的 .onnx/.pt 权重")
        return [
            spec_cls(
                id=best["modelId"],
                name=best["name"],
                weights=str(weights),
            )
        ]

    if settings.default_specs:
        return list(settings.default_specs)
    raise ValueError("缺少模型参数，请提供 models / modelPath / modelId，或启动服务时指定 --model / --models-file")
