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
    parser.add_argument("--lr0", type=float, default=None, help="初始学习率（显式指定优化器时才生效）")
    # 不显式指定时 ultralytics 的 optimizer=auto 会忽略 lr0，所以这里固定优化器，保证 lr0 生效
    parser.add_argument("--optimizer", default="AdamW", help="优化器，默认 AdamW（与 lr0=0.001 匹配）")
    parser.add_argument("--batch", type=int, default=16, help="batch size，默认 16")
    # nbs 决定梯度累积：每 round(nbs/batch) 个 batch 才更新一次权重。默认 64 会让小数据集几乎不更新，
    # 所以默认与 batch 相同（每个 batch 更新一次）。
    parser.add_argument("--nbs", type=int, default=None, help="名义 batch，默认等于 --batch")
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


def _find_detect_head(model_or_model) -> object | None:
    """兼容不同 ultralytics 版本定位 Detect 头。

    有的版本 ``YOLO(...).model`` 直接是 ``DetectionModel``（真正的层在 ``.model``），
    有的版本 ``.model`` 就是层序列；这里逐个候选尝试，返回带 ``cv3`` 的检测头。
    """
    root = getattr(model_or_model, "model", model_or_model)
    candidates = [root]
    inner = getattr(root, "model", None)
    if inner is not None and inner is not root:
        candidates.append(inner)
    for obj in candidates:
        try:
            head = obj[-1]
        except Exception:
            continue
        if hasattr(head, "cv3"):
            return head
    for obj in candidates:
        if hasattr(obj, "cv3"):
            return obj
    return None


def _cls_last_convs(model_root) -> list[list]:
    """返回检测头所有分类分支的最后一层 Conv2d（输出通道 = 类别数）。

    YOLO26 等 end2end 模型同时有 ``cv3``（one2many，训练用）和 ``one2one_cv3``
    （推理实际使用）。两者都必须迁移，否则推理仍会丢失旧类别的分类权重。
    """
    head = _find_detect_head(model_root)
    if head is None:
        return []
    groups: list[list] = []
    for attr in ("cv3", "one2one_cv3"):
        seqs = getattr(head, attr, None)
        if seqs is None:
            continue
        groups.append([seq[-1] for seq in seqs])
    return groups


def _model_names_map(model_root) -> dict[int, str]:
    names = getattr(model_root, "names", None) or {}
    if isinstance(names, dict):
        return {int(key): str(value) for key, value in names.items()}
    return {index: str(value) for index, value in enumerate(names)}


def _class_pairs(old_map: dict[int, str], new_names: list[str]) -> list[tuple[int, int]]:
    """按类别名建立 (新下标, 旧下标) 对应关系。

    不依赖下标顺序：类别顺序变化、中间插入新类别都能正确对齐。
    """
    by_name: dict[str, int] = {}
    for index, name in sorted(old_map.items()):
        by_name.setdefault(name, index)
    pairs: list[tuple[int, int]] = []
    for new_index, name in enumerate(new_names):
        old_index = by_name.get(name)
        if old_index is not None:
            pairs.append((new_index, old_index))
    return pairs


def _prepare_head_transfer_base(weights: str, data_path: Path, out_path: Path) -> Path | None:
    """类别变化时，构建「新类别数 + 旧类别分类权重已按类别名迁移」的基础权重文件。

    为什么在训练前做而不是训练回调里做：ultralytics 在 ``on_pretrain_routine_end``
    之前就创建了 EMA，回调里改的权重进不了 EMA，最终保存的 best.pt 会丢失迁移结果。
    这里提前把权重写好，训练起点与 EMA 都包含旧类别知识。

    返回迁移后权重路径；无需迁移或失败时返回 None，此时按原方式训练（失败只告警）。
    """
    import copy

    import torch
    from ultralytics import YOLO
    from ultralytics.nn.tasks import DetectionModel

    names = _data_names(data_path)
    if not names:
        print("TRAIN_HEAD_TRANSFER_SKIP:reason=no_data_names", flush=True)
        return None
    try:
        root = YOLO(weights).model
        yaml_cfg = getattr(root, "yaml", None)
        if not isinstance(yaml_cfg, dict):
            print("TRAIN_HEAD_TRANSFER_SKIP:reason=no_yaml", flush=True)
            return None
        old_map = _model_names_map(root)
        old_heads = _cls_last_convs(root)
        if not old_heads:
            print("TRAIN_HEAD_TRANSFER_SKIP:reason=head_not_found", flush=True)
            return None
        if old_map and [old_map[i] for i in sorted(old_map)] == names:
            print(f"TRAIN_HEAD_TRANSFER_SKIP:reason=same_classes,nc={len(names)}", flush=True)
            return None

        if old_map:
            pairs = _class_pairs(old_map, names)
        else:
            # 旧权重没有类别名时只能退化为按下标对齐（旧版本行为）
            old_nc = int(old_heads[0][0].weight.shape[0])
            pairs = [(index, index) for index in range(min(old_nc, len(names)))]
        if not pairs:
            print("TRAIN_HEAD_TRANSFER_SKIP:reason=no_matching_classes", flush=True)
            return None

        new_model = DetectionModel(cfg=copy.deepcopy(yaml_cfg), nc=len(names), verbose=False)
        # 与 ultralytics 默认行为一致：形状匹配的权重（主干/颈部）先加载
        new_model.load(root, verbose=False)
        new_heads = _cls_last_convs(new_model)
        if len(new_heads) != len(old_heads):
            print("TRAIN_HEAD_TRANSFER_SKIP:reason=head_layout_mismatch", flush=True)
            return None

        copied = 0
        with torch.no_grad():
            for old_group, new_group in zip(old_heads, new_heads):
                for old_conv, new_conv in zip(old_group, new_group):
                    if tuple(old_conv.weight.shape[1:]) != tuple(new_conv.weight.shape[1:]):
                        continue
                    for new_index, old_index in pairs:
                        if old_index >= old_conv.weight.shape[0] or new_index >= new_conv.weight.shape[0]:
                            continue
                        new_conv.weight[new_index].copy_(old_conv.weight[old_index])
                        if old_conv.bias is not None and new_conv.bias is not None:
                            new_conv.bias[new_index].copy_(old_conv.bias[old_index])
                        copied += 1

        new_names = {index: name for index, name in enumerate(names)}
        new_model.names = dict(new_names)
        new_model.float()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        torch.save(
            {"model": new_model, "train_args": {}, "epoch": -1, "best_fitness": None,
             "ema": None, "optimizer": None, "updates": 0},
            out_path,
        )
        mapped = [names[new_index] for new_index, _ in pairs]
        new_only = [name for name in names if name not in set(mapped)]
        print(
            f"TRAIN_HEAD_TRANSFER:old_nc={len(old_map) or 'unknown'},new_nc={len(names)},"
            f"mapped={json.dumps(mapped, ensure_ascii=False)},"
            f"new_only={json.dumps(new_only, ensure_ascii=False)},copied_rows={copied}",
            flush=True,
        )
        return out_path
    except Exception as exc:  # noqa: BLE001 - 迁移失败不阻断训练，回退为普通训练
        print(f"TRAIN_HEAD_TRANSFER_SKIP:reason=error,error={exc}", flush=True)
        return None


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
        # 类别变化时，先把旧类别的分类头权重按类别名迁移到新类别数的基础权重上，
        # 再交给 ultralytics 训练（训练起点与 EMA 都包含迁移结果）。
        init_path = args.project / args.name / "weights" / "head_transfer_init.pt"
        transferred = _prepare_head_transfer_base(args.weights, args.data, init_path)
        model = YOLO(str(transferred or args.weights))
        if transferred is not None:
            try:
                init_path.unlink()
            except OSError:
                pass
        # 追加类别时旧权重只有部分类别，必须显式按本次 data.yaml 同步 names，
        # 避免旧 ckpt 的类别顺序残留导致推理时类别下标错位（如纸巾被映射成手机）。
        _sync_model_names(model, args.data)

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
    if args.resume_from is None:
        # 续训沿用 ckpt 中保存的优化器与步数设置，不能改动；新训练才显式指定
        nbs = args.nbs if args.nbs is not None else args.batch
        train_kwargs.update(optimizer=args.optimizer, batch=args.batch, nbs=nbs)
        if args.lr0 is not None:
            train_kwargs["lr0"] = args.lr0
    elif args.lr0 is not None:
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
