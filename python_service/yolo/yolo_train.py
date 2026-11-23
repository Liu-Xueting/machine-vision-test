"""Java 后端调用的 YOLO 训练脚本（保持原 CLI，训练结束后可选导出 ONNX）。

原调用方式不变：
  python yolo_train.py --data data.yaml --weights yolo11n.pt --epochs 100 --imgsz 640 --project <dir> --name <name>

新增可选参数：
  --device cpu|0       训练设备（默认 cpu，与原行为一致；有 GPU 时传 0）
  --freeze N           冻结前 N 层（默认 0，不冻结）
  --lr0 F              初始学习率（默认 ultralytics 默认值）
  --no-export          训练成功后不导出 ONNX（默认会在 best.pt 旁生成 best.onnx）
  --export-imgsz N     导出尺寸（默认与 --imgsz 相同）
  --opset N            ONNX opset（默认 12）
  --resume-from PATH   从暂停断点 last.pt 继续训练（ultralytics 原生 resume）：
                       此时忽略 --weights，用 YOLO(PATH).train(resume=True) 从 ckpt 记录的
                       epoch/optimizer 恢复并训练到 ckpt 中的总轮数；--data 仍需传入且必须存在。
                       例：python yolo_train.py --data data.yaml --resume-from best_run/weights/last.pt \
                               --epochs 100 --imgsz 640 --project <model dir> --name <run name>

训练结束后 best.pt 位于 <project>/<name>/weights/best.pt，ONNX 默认同目录 best.onnx；
导出结果以 `EXPORTED_ONNX:<path>` 打印，导出失败只打印警告，不影响训练成功状态。
"""

from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path

from ultralytics import YOLO


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="YOLO 训练 + ONNX 导出")
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--weights", default=None, help="初始权重；与 --resume-from 二选一")
    parser.add_argument("--resume-from", default=None, type=Path,
                        help="暂停断点 last.pt 路径；指定后加载该 ckpt 并 train(resume=True)")
    parser.add_argument("--epochs", required=True, type=int)
    parser.add_argument("--imgsz", required=True, type=int)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--device", default="cpu", help="训练设备，默认 cpu；GPU 传 0")
    parser.add_argument("--freeze", type=int, default=0, help="冻结前 N 层，默认 0")
    parser.add_argument("--lr0", type=float, default=None, help="初始学习率，默认由 ultralytics 决定")
    parser.add_argument("--workers", type=int, default=0, help="DataLoader 线程数，默认 0")
    parser.add_argument("--no-export", action="store_true", help="训练成功后不导出 ONNX")
    parser.add_argument("--export-imgsz", type=int, default=None, help="ONNX 导出尺寸，默认同 --imgsz")
    parser.add_argument("--opset", type=int, default=12, help="ONNX opset，默认 12")
    return parser.parse_args(argv)


def resolve_best_weights(model: YOLO, project: Path, name: str) -> Path | None:
    trainer = getattr(model, "trainer", None)
    best = getattr(trainer, "best", None) if trainer is not None else None
    if best and Path(best).is_file():
        return Path(best)
    candidate = project / name / "weights" / "best.pt"
    return candidate if candidate.is_file() else None


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)

    if not args.data.is_file():
        raise FileNotFoundError(f"Dataset configuration does not exist: {args.data}")
    if args.epochs < 1 or args.imgsz < 32:
        raise ValueError("Training epochs and image size are invalid.")
    if args.freeze < 0:
        raise ValueError("freeze must be >= 0")
    if args.resume_from is None and not args.weights:
        raise ValueError("Either --weights or --resume-from must be provided.")

    if args.resume_from is not None:
        if not args.resume_from.is_file():
            raise FileNotFoundError(f"Resume checkpoint does not exist: {args.resume_from}")
        # 原生续训：ckpt 中保存了 epoch/optimizer 与原始 data 路径，
        # ultralytics 会据此恢复并从断点轮次继续到原定总轮数。
        model = YOLO(str(args.resume_from))
    else:
        model = YOLO(args.weights)

    def report_progress(trainer) -> None:
        print(f"TRAIN_PROGRESS:{trainer.epoch + 1}:{trainer.epochs}", flush=True)

    model.add_callback("on_fit_epoch_end", report_progress)
    train_kwargs = dict(
        data=str(args.data),
        epochs=args.epochs,
        imgsz=args.imgsz,
        device=args.device,
        workers=args.workers,
        project=str(args.project),
        name=args.name,
        exist_ok=True,
        plots=False,
        verbose=True,
    )
    if args.resume_from is not None:
        # resume=True 时 epochs 由 ckpt 恢复（保持一致传参，不改变总轮数）
        train_kwargs["resume"] = True
    if args.freeze:
        train_kwargs["freeze"] = args.freeze
    if args.lr0 is not None:
        train_kwargs["lr0"] = args.lr0
    model.train(**train_kwargs)

    if args.no_export:
        return

    best = resolve_best_weights(model, args.project, args.name)
    if best is None:
        print("[WARN] 训练完成但未找到 best.pt，跳过 ONNX 导出", file=sys.stderr, flush=True)
        return
    try:
        from yolo_export import export_onnx

        onnx_path = export_onnx(
            best,
            imgsz=args.export_imgsz or args.imgsz,
            opset=args.opset,
            device="cpu" if args.device == "cpu" else args.device,
        )
        print(f"EXPORTED_ONNX:{onnx_path}", flush=True)
    except Exception as exc:  # noqa: BLE001
        # 导出失败不影响训练结果；推理脚本会在 ONNX 缺失时回退 PT
        print(f"[WARN] ONNX 导出失败（best.pt 仍可用）：{exc}", file=sys.stderr, flush=True)
        traceback.print_exc(file=sys.stderr)


if __name__ == "__main__":
    main()
