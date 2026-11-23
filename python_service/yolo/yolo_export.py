r"""PT -> ONNX 导出助手（训练后把 best.pt 转成 best.onnx，供 ONNX 推理链复用）。

用法：
  python yolo_export.py --pt D:\...\weights\best.pt --imgsz 640 --opset 12
  python yolo_export.py --pt best.pt --half --dynamic --output export.json

输出：
  - 默认在 PT 同目录生成同名 `.onnx`（ultralytics 行为）；
  - 标准输出打印 `EXPORTED_ONNX:<绝对路径>`，便于 Java/脚本解析。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def export_onnx(
    pt_path: str | Path,
    imgsz: int = 640,
    opset: int = 12,
    half: bool = False,
    dynamic: bool = False,
    simplify: bool = True,
    device: str = "cpu",
    batch: int = 1,
) -> Path:
    """用 ultralytics 把 PT 权重导出为 ONNX，返回生成的 onnx 路径。"""
    path = Path(pt_path)
    if not path.is_file():
        raise FileNotFoundError(f"PT 权重不存在：{path}")
    if path.suffix.lower() != ".pt":
        raise ValueError(f"只支持导出 .pt 权重，当前为：{path.suffix}")
    if imgsz < 32:
        raise ValueError("imgsz 必须 >= 32")
    if opset < 7:
        raise ValueError("opset 必须 >= 7")

    from ultralytics import YOLO

    model = YOLO(str(path))
    export_kwargs = dict(
        format="onnx",
        imgsz=int(imgsz),
        opset=int(opset),
        dynamic=bool(dynamic),
        simplify=bool(simplify),
        device=device,
        batch=int(batch),
    )
    if half:
        export_kwargs["half"] = True
    exported = model.export(**export_kwargs)
    onnx_path = Path(str(exported))
    if not onnx_path.is_file():
        # 部分 ultralytics 版本返回目录或相对路径
        candidate = path.with_suffix(".onnx")
        if candidate.is_file():
            onnx_path = candidate
        else:
            raise RuntimeError(f"导出完成但未找到 ONNX 文件：{exported}")
    return onnx_path.resolve()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="YOLO PT -> ONNX 导出")
    parser.add_argument("--pt", required=True, type=Path, help="best.pt 路径")
    parser.add_argument("--imgsz", type=int, default=640, help="导出输入尺寸，默认 640")
    parser.add_argument("--opset", type=int, default=12, help="ONNX opset，默认 12")
    parser.add_argument("--half", action="store_true", help="导出 FP16（需要 GPU）")
    parser.add_argument("--dynamic", action="store_true", help="动态 batch / 尺寸")
    parser.add_argument("--no-simplify", action="store_true", help="关闭 onnx-simplifier")
    parser.add_argument("--device", default="cpu", help="导出设备，默认 cpu")
    parser.add_argument("--output", type=Path, default=None, help="可选：把导出信息写入 JSON 文件")
    args = parser.parse_args(argv)

    onnx_path = export_onnx(
        args.pt,
        imgsz=args.imgsz,
        opset=args.opset,
        half=args.half,
        dynamic=args.dynamic,
        simplify=not args.no_simplify,
        device=args.device,
    )
    info = {"pt": str(Path(args.pt).resolve()), "onnx": str(onnx_path), "imgsz": args.imgsz, "opset": args.opset}
    if args.output:
        args.output.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    print(f"EXPORTED_ONNX:{onnx_path}", flush=True)


if __name__ == "__main__":
    main()
