"""Java 后端调用的 YOLO 推理脚本（保持原有 CLI 与 detections.json 契约）。

Java 侧调用方式不变：
  python yolo_infer.py --image image.jpg --models models.json --confidence 0.25 --output detections.json

行为：
- 权重为 `.pt` 且同目录存在同名 `.onnx` 时，优先用 ONNX Runtime 推理（训练后自动导出）；
  ONNX 缺失/加载失败时自动回退 ultralytics PT 推理，旧流程不受影响；
- 权重直接传 `.onnx` 时始终走 ONNX；
- 输出仍是归一化 cxcywh 的 JSON 数组（modelId/labelId/className/centerX/centerY/boxWidth/boxHeight/confidence）。
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

from yolo_onnx import (
    DEFAULT_FILTER_CENTER_DIST,
    DEFAULT_FILTER_OVERLAP,
    DEFAULT_IMGSZ,
    DEFAULT_IOU,
    ModelSpec,
    detections_to_java,
    infer_frame,
    load_image_file,
    json_default,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="YOLO 推理（ONNX 优先，PT 回退）")
    parser.add_argument("--image", required=True, type=Path)
    parser.add_argument("--models", required=True, type=Path)
    parser.add_argument("--confidence", required=True, type=float)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--imgsz", type=int, default=None, help=f"推理尺寸，默认 {DEFAULT_IMGSZ} 或模型元数据")
    parser.add_argument("--iou", type=float, default=DEFAULT_IOU, help="NMS IoU 阈值，默认 0.7")
    parser.add_argument("--overlap", type=float, default=DEFAULT_FILTER_OVERLAP, help="跨模型重叠去重阈值，默认 0.7")
    parser.add_argument(
        "--center-dist",
        type=float,
        default=DEFAULT_FILTER_CENTER_DIST,
        help="跨模型中心距离去重阈值（像素），默认 50",
    )
    parser.add_argument("--device", default="auto", help="ONNX 设备：auto/cpu/cuda/tensorrt，默认 auto")
    parser.add_argument("--no-onnx", action="store_true", help="禁用 ONNX，强制使用 ultralytics PT 推理")
    parser.add_argument(
        "--filter-scope",
        choices=("models", "all"),
        default="models",
        help="去重范围：models=仅跨模型（默认），all=同一模型内也去重",
    )
    return parser.parse_args(argv)


def load_model_specs(path: Path, prefer_onnx: bool) -> list[ModelSpec]:
    if not path.is_file():
        raise FileNotFoundError(f"模型配置不存在：{path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        raw = raw.get("models", [raw])
    if not isinstance(raw, list) or not raw:
        raise ValueError("模型配置必须是非空 JSON 数组")
    specs: list[ModelSpec] = []
    for entry in raw:
        spec = ModelSpec.from_config(entry)
        if not prefer_onnx:  # --no-onnx：强制走 .pt（spec.prefer_onnx 为 None 表示按设备自动）
            spec.prefer_onnx = False
        if not spec.label_ids:
            raise ValueError(f"模型 {spec.id or spec.name or spec.weights} 缺少 labelIds")
        specs.append(spec)
    return specs


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)

    if not args.image.is_file() or not args.models.is_file():
        raise FileNotFoundError("The inference image or active model configuration does not exist.")
    if not 0 <= args.confidence <= 1:
        raise ValueError("Confidence threshold must be between 0 and 1.")
    if not 0 <= args.iou <= 1:
        raise ValueError("IoU threshold must be between 0 and 1.")

    specs = load_model_specs(args.models, prefer_onnx=not args.no_onnx)
    frame = load_image_file(args.image)

    infer_kwargs = dict(
        confidence=args.confidence,
        iou=args.iou,
        imgsz=args.imgsz,
        overlap=args.overlap,
        center_dist=args.center_dist,
        cross_model_only=args.filter_scope == "models",
        device=args.device,
    )
    try:
        detections = infer_frame(frame, specs, **infer_kwargs)
    except Exception as exc:  # noqa: BLE001
        # ONNX 可用性/算子兼容问题不应阻断旧流程：整批回退 PT 再试一次
        has_pt = any(Path(spec.weights).suffix.lower() != ".onnx" for spec in specs)
        if args.no_onnx or not has_pt:
            raise
        print(f"[WARN] ONNX 推理失败，回退 ultralytics PT：{exc}", file=sys.stderr, flush=True)
        traceback.print_exc(file=sys.stderr)
        for spec in specs:
            spec.prefer_onnx = False
        detections = infer_frame(frame, specs, **infer_kwargs)

    payload = detections_to_java(detections)
    args.output.write_text(json.dumps(payload, default=json_default), encoding="utf-8")
    print(f"detections={len(payload)} output={args.output}", flush=True)


if __name__ == "__main__":
    main()
