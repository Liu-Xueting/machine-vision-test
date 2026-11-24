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
import json
import os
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


def _data_names(data_path: Path) -> list[str]:
    """读取 data.yaml 的 names，按索引顺序返回。"""
    try:
        import yaml

        cfg = yaml.safe_load(Path(data_path).read_text(encoding="utf-8")) or {}
        names = cfg.get("names")
        if isinstance(names, dict):
            try:
                keys = sorted(names, key=lambda key: int(key))
            except Exception:
                keys = sorted(names)
            return [str(names[key]) for key in keys]
        if isinstance(names, list):
            return [str(item) for item in names]
    except Exception:
        pass
    return []


def _sync_model_names(model: YOLO, data_path: Path) -> None:
    """把模型的类别名/顺序强制对齐到本次 data.yaml，避免旧权重的类别顺序残留。

    追加类别时 base 权重可能只有旧的几个类别，ultralytics 重建检测头后若 names
    仍沿用旧 ckpt，推理按场景 class_label_ids 映射就会出现“纸巾被识别成手机”。
    """
    names = _data_names(data_path)
    if not names:
        return
    mapping = {index: name for index, name in enumerate(names)}
    try:
        if getattr(model, "model", None) is not None:
            model.model.names = dict(mapping)
        model.names = dict(mapping)  # type: ignore[attr-defined]
    except Exception:
        pass
    print(f"TRAIN_NAMES:{json.dumps(mapping, ensure_ascii=False)}", flush=True)


def _install_head_transfer(model: YOLO, data_path: Path) -> None:
    """类别数增加时，保留旧类别的检测头分类权重，避免重建检测头把旧类知识清零。

    ultralytics 在 nc 变化时会重建 Detect 头；这里在 ``on_pretrain_routine_end``
    回调里把旧头的分类通道按索引复制到新头的前 old_nc 个通道，新增类别保持初始化值。
    失败只告警，不影响正常训练。
    """
    names = _data_names(data_path)
    if not names:
        return
    try:
        head = model.model[-1]
        old_nc = int(getattr(head, "nc", 0) or 0)
        if old_nc <= 0 or len(names) <= old_nc:
            return
        old_layers = []
        for seq in head.cv3:
            layer = seq[-1]
            old_layers.append(
                (layer.weight.detach().clone(), None if layer.bias is None else layer.bias.detach().clone())
            )
    except Exception:
        return

    def transfer(trainer) -> None:
        try:
            import torch

            new_head = trainer.model.model[-1]
            for (old_weight, old_bias), seq in zip(old_layers, new_head.cv3):
                layer = seq[-1]
                n_old = int(old_weight.shape[0])
                n_new = int(layer.weight.shape[0])
                if n_new <= n_old or tuple(old_weight.shape[1:]) != tuple(layer.weight.shape[1:]):
                    continue
                with torch.no_grad():
                    layer.weight[:n_old].copy_(old_weight)
                    if old_bias is not None and layer.bias is not None:
                        layer.bias[:n_old].copy_(old_bias)
            print(f"TRAIN_HEAD_TRANSFER:old_nc={old_nc},new_nc={len(names)}", flush=True)
        except Exception as exc:  # noqa: BLE001 - 迁移失败不阻断训练
            print(f"[WARN] 检测头权重迁移失败：{exc}", flush=True)

    try:
        model.add_callback("on_pretrain_routine_end", transfer)
    except Exception as exc:  # noqa: BLE001 - 旧版本回调名不支持时忽略
        print(f"[WARN] 注册检测头权重迁移回调失败：{exc}", flush=True)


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
        # 追加类别时旧权重只有部分类别，必须显式按本次 data.yaml 同步 names，
        # 避免旧 ckpt 的类别顺序残留导致推理时类别下标错位（如纸巾被映射成手机）。
        _sync_model_names(model, args.data)
        # 类别数增加时迁移旧类别的检测头权重，避免重建检测头后旧类知识被清零。
        _install_head_transfer(model, args.data)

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
        # 默认生成混淆矩阵等图表（<run>/confusion_matrix.png、results.csv）。
        # 如磁盘紧张可设 YOLO_TRAIN_PLOTS=0 关闭。
        plots=os.environ.get("YOLO_TRAIN_PLOTS", "1") != "0",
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
    try:
        final_names = {int(key): str(value) for key, value in (model.names or {}).items()}
        print(f"TRAIN_NAMES_FINAL:{json.dumps(final_names, ensure_ascii=False)}", flush=True)
    except Exception:
        pass
    # 输出每类 mAP（来自训练结束时的验证指标），便于确认少数类是否真的学到了
    try:
        box = model.trainer.metrics.box
        names = model.names or {}
        per_class = {}
        for index, ap in enumerate(box.maps):
            per_class[str(names.get(index, index))] = round(float(ap), 4)
        print(f"TRAIN_PER_CLASS_AP:{json.dumps(per_class, ensure_ascii=False)}", flush=True)
    except Exception:
        pass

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
