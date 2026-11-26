"""模型 / 场景训练公共逻辑（后台线程 + 子进程调用 yolo_train.py）。

与 Java 版对齐的关键点：
  - 训练数据在 <storage>/<id>/train-data 下装配成 YOLO 目录 + data.yaml；
  - 调用 python_service/yolo/yolo_train.py，解析其 TRAIN_PROGRESS:e:t 输出更新进度；
  - 训练成功后把 best.pt 复制到 <storage>/<id>/best.pt 并落库；
  - 暂停终止子进程并落 PAUSED + last.pt 断点，续训用 --resume-from。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

from ..common import is_image, normalize_entry_name
from .db import pooled_connection
from .training_status import TrainingStatus

REPO_ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = Path(os.environ.get("YOLO_MODEL_STORAGE_PATH", str(REPO_ROOT / "server" / "data" / "algorithm-models")))
SCENES_DIR = Path(os.environ.get("YOLO_SCENE_STORAGE_PATH", str(REPO_ROOT / "server" / "data" / "scenes")))
DATASETS_DIR = Path(os.environ.get("DATASET_STORAGE_PATH", str(REPO_ROOT / "server" / "data" / "datasets")))
TRAIN_SCRIPT = REPO_ROOT / "python_service" / "yolo" / "yolo_train.py"
PYTHON_EXE = os.environ.get("YOLO_PYTHON_PATH") or sys.executable
BASE_WEIGHTS = os.environ.get("YOLO_BASE_WEIGHTS", "yolo26n.pt")

DEFAULTS = {
    "epochs": int(os.environ.get("YOLO_TRAINING_EPOCHS", "50")),
    "imgsz": int(os.environ.get("YOLO_TRAINING_IMGSZ", "640")),
    "freeze": int(os.environ.get("YOLO_TRAINING_FREEZE", "10")),
    "lr0": float(os.environ.get("YOLO_TRAINING_LR0", "0.001")),
    # 优化器与 batch：lr0 只有在显式指定优化器时才生效（ultralytics 的 auto 会忽略 lr0）
    "optimizer": os.environ.get("YOLO_TRAINING_OPTIMIZER", "AdamW"),
    "batch": int(os.environ.get("YOLO_TRAINING_BATCH", "16")),
    # 训练数据加载线程；GPU 训练时不要用 0，否则数据加载会成为瓶颈
    "workers": int(os.environ.get("YOLO_TRAINING_WORKERS", "4")),
    "exportOnnx": os.environ.get("YOLO_TRAINING_EXPORT_ONNX", "true").lower() in ("1", "true", "yes"),
}


def _resolve_training_device(requested: Any = None) -> str:
    """训练设备：请求显式指定 > 环境变量 YOLO_TRAINING_DEVICE > 自动（有 GPU 用 0，否则 cpu）。

    注意：这是训练子进程的 --device，与启动服务的 --device（推理引擎）相互独立。
    """
    text = str(requested or "").strip()
    if not text:
        text = str(os.environ.get("YOLO_TRAINING_DEVICE", "") or "").strip()
    if text:
        return text
    try:
        import torch

        return "0" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"

# 训练类别不平衡缓解：当某类训练图片数少于最多类的 1/IMBALANCE_RATIO 时，
# 复制该类训练图片（最多放大约 OVERSAMPLE_MAX 倍），避免少数类被多数类淹没。
OVERSAMPLE_MAX = float(os.environ.get("YOLO_TRAIN_OVERSAMPLE_MAX", "1"))
IMBALANCE_RATIO = float(os.environ.get("YOLO_TRAIN_IMBALANCE_RATIO", "2"))

PROGRESS_RE = re.compile(r"TRAIN_PROGRESS:(\d+):(\d+)")
# 终端控制码（ultralytics 进度条会带 \x1b[K 等）与进度条行，用于生成可读的失败原因
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
PROGRESS_BAR_RE = re.compile(r"it/s|s/it|━|╸|─")
ERROR_HINT_RE = re.compile(r"Error|error|Traceback|Killed|out of memory|CUDA|Exception", re.IGNORECASE)


def _failure_message(returncode: int, tail: list[str]) -> str:
    """把子进程退出码和输出末尾整理成可读的失败原因。"""
    if returncode < 0:
        # 负数 = 被信号终止，-9 通常是系统 OOM Killer 或被强杀，没有 Python 堆栈
        reason = f"训练进程被系统终止（信号 {-returncode}，常见原因为内存不足 OOM）"
    else:
        reason = f"训练进程异常退出（退出码 {returncode}）"
    hints = [line for line in tail if ERROR_HINT_RE.search(line)][-5:]
    if hints:
        return f"YOLO 训练失败：{reason}；{' | '.join(hints)}"
    tail_lines = tail[-3:]
    detail = f"；最后输出：{' | '.join(tail_lines)}" if tail_lines else "；无输出（进程可能在启动阶段被终止）"
    return f"YOLO 训练失败：{reason}{detail}"

_processes: dict[tuple[str, str], subprocess.Popen] = {}
# 每次训练运行一个独立的停止事件。旧运行的收尾线程只看自己的事件，
# 不会被后续的续训（重新设置标记）影响，避免把暂停误判为失败。
_stop_events: dict[tuple[str, str], threading.Event] = {}
_run_dirs: dict[tuple[str, str], Path] = {}
_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# 独立连接（供后台线程使用，不能用 Flask g）
# --------------------------------------------------------------------------- #
def _db_write(sql: str, params: tuple | None = None) -> None:
    # 训练状态会被频繁回写，复用进程级连接池，避免每次远程建连
    with pooled_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
        conn.commit()


def _db_one(sql: str, params: tuple | None = None) -> dict[str, Any] | None:
    with pooled_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            return cur.fetchone()


def _table(kind: str) -> str:
    return "yolo_algorithm_model" if kind == "model" else "yolo_scene"


def _storage(kind: str) -> Path:
    return MODELS_DIR if kind == "model" else SCENES_DIR


def _safe_dir_name(name: str | None) -> str:
    """清理场景名里不能用于目录的字符，保留中文。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", (name or "").strip())
    return cleaned[:60].strip(" ._")


def _row_name(kind: str, row_id: str) -> str | None:
    try:
        row = _db_one(f"SELECT name FROM {_table(kind)} WHERE id=%s", (row_id,))
        return (row or {}).get("name")
    except Exception:
        return None


def scene_dir_name(row_id: Any, name: str | None) -> str:
    """场景权重目录名：<场景ID>_<场景名>；场景名清洗后为空则退回纯 ID。"""
    safe = _safe_dir_name(name)
    return f"{row_id}_{safe}" if safe else str(row_id)


def scene_dir(row_id: Any, name: str | None = None) -> Path:
    """场景在 scenes 根目录下的实际目录（带场景名，便于区分）。"""
    if name is None:
        name = _row_name("scene", str(row_id))
    return SCENES_DIR.resolve() / scene_dir_name(row_id, name)


def _latest_checkpoint(kind: str, row_id: str) -> Path | None:
    """在磁盘上查找该模型/场景最近一次训练的 last.pt（不依赖内存状态或数据库字段）。"""
    dirs = [_storage_dir(kind, str(row_id)), _storage(kind).resolve() / str(row_id)]
    candidates: list[Path] = []
    for project in dirs:
        if project.is_dir():
            candidates += [p for p in project.glob("run_*/weights/last.pt") if p.is_file()]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


def _storage_dir(kind: str, row_id: str) -> Path:
    """模型/场景的训练与权重输出目录。场景带名称，模型仍用纯 ID。"""
    if kind == "scene":
        return scene_dir(row_id)
    return _storage(kind).resolve() / str(row_id)


def _jload(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value) if isinstance(value, str) else default
    except Exception:
        return default


# --------------------------------------------------------------------------- #
# 训练数据装配
# --------------------------------------------------------------------------- #
def _prepare_training_data(dataset_ids: list[str], class_label_ids: list[str], dest: Path) -> int:
    """把一个或多个数据集 ZIP + 数据库标注装配成 YOLO 目录，返回图片数。"""
    if not dataset_ids or not class_label_ids:
        raise ValueError("请先选择训练数据集和类别")
    for sub in ("images/train", "images/val", "labels/train", "labels/val"):
        (dest / sub).mkdir(parents=True, exist_ok=True)
    cls_index = {str(lid): i for i, lid in enumerate(class_label_ids)}
    class_samples = {i: 0 for i in range(len(class_label_ids))}
    # 每个类别的训练图片（图片路径, 标签路径），用于稀有类别过采样
    train_images_by_class: dict[int, list[tuple[Path, Path]]] = {i: [] for i in range(len(class_label_ids))}
    seq = 0
    image_count = 0
    background_total = 0
    for ds_id in dataset_ids:
        drow = _db_one("SELECT archive_path FROM yolo_dataset WHERE id=%s", (ds_id,))
        if not drow or not drow.get("archive_path"):
            raise ValueError(f"数据集 {ds_id} 不存在或未导入 ZIP")
        archive = (DATASETS_DIR.resolve() / drow["archive_path"]).resolve()
        if DATASETS_DIR.resolve() not in archive.parents or not archive.is_file():
            raise ValueError(f"数据集 {ds_id} 的 ZIP 文件不存在")
        anns: dict[str, list[dict[str, Any]]] = {}
        for a in _all("SELECT image_path,label_id,center_x,center_y,box_width,box_height FROM yolo_dataset_image_annotation WHERE dataset_id=%s", (ds_id,)):
            anns.setdefault(a["image_path"], []).append(a)
        with zipfile.ZipFile(archive) as zf:
            names = [normalize_entry_name(i.filename) for i in zf.infolist()
                     if not i.is_dir() and is_image(normalize_entry_name(i.filename))]
        if not names:
            continue
        # 无标注图片是合法的背景负样本（YOLO 空标签文件），全部保留参与训练；
        # 之前“整个数据集都无标注则跳过”会让纯负样本数据集被静默丢弃。
        names = sorted(set(names))
        background = sum(1 for n in names if not anns.get(n))
        background_total += background
        if background:
            print(f"[train] 数据集 {ds_id} 含 {background} 张无标注背景负样本，参与训练", flush=True)
        val_count = max(1, len(names) // 5) if len(names) >= 2 else 0
        for i, name in enumerate(names):
            seq += 1
            ext = Path(name).suffix.lower() or ".jpg"
            fname = f"image_{seq:06d}{ext}"
            split = "val" if i >= len(names) - val_count else "train"
            with zipfile.ZipFile(archive) as zf:
                info = None
                try:
                    info = zf.getinfo(name)
                except KeyError:
                    for zinfo in zf.infolist():
                        if not zinfo.is_dir() and normalize_entry_name(zinfo.filename) == name:
                            info = zinfo
                            break
                if info is None:
                    continue
                (dest / "images" / split / fname).write_bytes(zf.read(info))
            lines = []
            image_class_indexes: set[int] = set()
            for a in anns.get(name, []):
                ci = cls_index.get(str(a["label_id"]))
                if ci is None:
                    # 全量训练会合并历史数据集，历史数据集可能带有当前场景未使用的标签，
                    # 这些标注直接忽略，而不是让整个训练失败。
                    continue
                lines.append("%d %.6f %.6f %.6f %.6f" % (
                    ci, float(a["center_x"]), float(a["center_y"]), float(a["box_width"]), float(a["box_height"])))
                class_samples[ci] += 1
                image_class_indexes.add(ci)
            label_path = dest / "labels" / split / (Path(fname).stem + ".txt")
            label_path.write_text("\n".join(lines), encoding="utf-8")
            if split == "train":
                image_path = dest / "images" / split / fname
                for ci in image_class_indexes:
                    train_images_by_class[ci].append((image_path, label_path))
            image_count += 1

    # 稀有类别过采样：把少数类训练图片复制到接近多数类的数量（有上限，避免过拟合）
    if OVERSAMPLE_MAX > 1:
        counts = {ci: len(items) for ci, items in train_images_by_class.items()}
        nonempty = [count for count in counts.values() if count > 0]
        if nonempty:
            target = max(nonempty)
            for ci, items in train_images_by_class.items():
                count = counts[ci]
                if count == 0 or count >= target / max(IMBALANCE_RATIO, 1.0):
                    continue
                desired = min(target, max(count, int(round(count * OVERSAMPLE_MAX))))
                need = desired - count
                if need <= 0 or not items:
                    continue
                for n in range(need):
                    src_img, src_lbl = items[n % len(items)]
                    new_stem = f"{src_img.stem}_dup{ci}_{n:04d}"
                    dst_img = src_img.with_name(new_stem + src_img.suffix)
                    dst_lbl = src_lbl.with_name(new_stem + ".txt")
                    shutil.copyfile(src_img, dst_img)
                    shutil.copyfile(src_lbl, dst_lbl)
                    image_count += 1
                print(
                    f"[train] 类别 {class_label_ids[ci]} 训练图片过采样 {count} -> {count + need}"
                    f"（最多类 {target}）",
                    flush=True,
                )
    if image_count < 2:
        raise ValueError("训练数据至少需要包含 2 张已标注图片")
    if background_total == 0:
        # 只有目标图、没有背景负样本：模型会把相似物体也判为目标（例如单类别鼠标把手机当鼠标），
        # 验证集也不含负样本，mAP 无法反映误检。这里明确告警，提醒补充背景数据集。
        print(
            "[WARN] 训练数据不含背景负样本（无标注图片）：模型可能把其他物体误判为目标，"
            "建议增加不含任何目标的背景图数据集后重训",
            flush=True,
        )
    # 每个类别都必须有正样本，否则 ultralytics 训练/验证会报错或该类别学不到
    missing = [str(class_label_ids[i]) for i, count in class_samples.items() if count == 0]
    if missing:
        raise ValueError(
            "以下类别没有可用的已标注图片：" + "、".join(missing) +
            "。请确认场景历史数据集仍存在且包含这些类别的标注，或重新标注后再训练。"
        )
    data_yaml = dest / "data.yaml"
    data_yaml.write_text(
        "path: %s\ntrain: images/train\nval: images/val\nnc: %d\nnames:\n%s\n" % (
            str(dest.resolve()).replace("\\", "/"), len(class_label_ids),
            "\n".join(f"  {i}: {name}" for i, name in enumerate(class_label_ids)),
        ),
        encoding="utf-8",
    )
    return image_count


def _all(sql: str, params: tuple | None = None) -> list[dict[str, Any]]:
    with pooled_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            return list(cur.fetchall())


# --------------------------------------------------------------------------- #
# 训练进程
# --------------------------------------------------------------------------- #
def _resolve_weights(kind: str, row_id: str, checkpoint: str | None) -> str:
    if checkpoint:
        p = Path(checkpoint)
        if not p.is_absolute():
            p = _storage(kind).resolve() / p
        if p.is_file():
            return str(p)
        raise ValueError("续训断点文件不存在")
    # 希望从基础模型干净全量重训（不继承当前 best.pt）时设置：
    #   YOLO_TRAIN_FORCE_BASE=1
    if kind == "scene" and os.environ.get("YOLO_TRAIN_FORCE_BASE", "").strip().lower() in ("1", "true", "yes"):
        return _resolve_base_weights_path()
    best = _storage_dir(kind, row_id) / "best.pt"
    if best.is_file():
        return str(best)
    # 兼容旧布局：场景曾用纯 <场景ID> 作为目录名
    legacy = _storage(kind).resolve() / str(row_id) / "best.pt"
    if legacy.is_file():
        return str(legacy)
    # 首次训练：把基础权重解析为绝对路径。绝不能把裸文件名（如 yolo26n.pt）
    # 直接交给 ultralytics，否则它会尝试联网下载，离线服务器必然失败。
    return _resolve_base_weights_path()


def _resolve_base_weights_path() -> str:
    """解析基础权重为绝对路径。

    部署后服务器上没有 Java 的 server/ 目录，基础权重随 python_service/ 一起交付，
    放在 ``python_service/yolo/<name>``（与 yolo_train.py 同目录）。
    优先级：绝对路径 > python_service/yolo > python_service > 进程 cwd > server（兼容旧本地布局）。
    """
    configured = (BASE_WEIGHTS or "").strip()
    if not configured:
        raise ValueError("未配置基础权重 YOLO_BASE_WEIGHTS")
    direct = Path(configured)
    if direct.is_absolute() and direct.is_file():
        return str(direct)
    candidates = [
        REPO_ROOT / "python_service" / "yolo" / configured,  # 推荐：随 python_service 交付
        REPO_ROOT / "python_service" / configured,
        Path.cwd() / configured,                             # 进程工作目录
        REPO_ROOT / configured,                              # 部署根目录
        REPO_ROOT / "server" / configured,                   # 兼容旧本地 Java 布局
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate.resolve())
    # 找不到时返回配置原值，交由训练脚本/ultralytics 自行报错（离线环境通常失败并给出明确提示）
    return configured


def _run(kind: str, row_id: str, dataset_ids: list[str], class_label_ids: list[str],
         params: dict[str, Any], resume: bool, checkpoint: str | None,
         stop_event: threading.Event) -> None:
    key = (kind, str(row_id))
    table = _table(kind)
    storage = _storage(kind).resolve()
    proc: subprocess.Popen | None = None
    log_file = None
    try:
        if resume:
            # 续训保留暂停时的进度，从断点接着跑
            _db_write(
                f"UPDATE {table} SET training_status=%s,training_message=%s,training_started_at=NOW() WHERE id=%s",
                (TrainingStatus.RUNNING.value, "正在准备续训数据", row_id),
            )
        else:
            # 新训练（含追加类别重训）必须把进度归零，否则会先显示上次的 100%
            _db_write(
                f"UPDATE {table} SET training_status=%s,training_progress=0,training_message=%s,"
                f"training_started_at=NOW(),training_finished_at=NULL WHERE id=%s",
                (TrainingStatus.RUNNING.value, "正在准备训练数据", row_id),
            )
        run_name = "run_" + time.strftime("%Y%m%d_%H%M%S_") + f"{int(time.time() * 1000) % 1000:03d}"
        project = _storage_dir(kind, str(row_id))
        if resume and checkpoint:
            # 续训：ultralytics 会继续写回断点所在的 run 目录（weights/last.pt 的上两级），
            # 必须沿用该目录，否则暂停时找不到新的 last.pt，断点记录会丢失。
            ckpt_dir = Path(checkpoint).resolve().parent.parent
            project = ckpt_dir.parent
            run_name = ckpt_dir.name
        run_dir = project / run_name
        project.mkdir(parents=True, exist_ok=True)
        with _lock:
            _run_dirs[key] = run_dir
        # 每次训练的完整日志（含 TRAIN_HEAD_TRANSFER / TRAIN_PER_CLASS_AP），
        # 持久化到 run 目录，便于训练结束后回看，不必翻服务控制台。
        log_path = run_dir / "train.log"
        try:
            log_file = open(log_path, "w", encoding="utf-8")
        except Exception:
            log_file = None
        dest = project / "train-data"
        if stop_event.is_set():
            return  # 准备数据前已被暂停/取消，stop 端点已落库，不再启动
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        _prepare_training_data(dataset_ids, class_label_ids, dest)
        if stop_event.is_set():
            return  # 准备数据期间被暂停：不启动训练子进程
        data_yaml = dest / "data.yaml"
        weights = _resolve_weights(kind, row_id, checkpoint)
        if not TRAIN_SCRIPT.is_file():
            raise ValueError("未找到训练脚本 yolo_train.py")
        cmd = [PYTHON_EXE, "-u", str(TRAIN_SCRIPT),
               "--data", str(data_yaml),
               "--resume-from" if resume else "--weights", weights,
               "--epochs", str(int(params.get("epochs") or DEFAULTS["epochs"])),
               "--imgsz", str(int(params.get("imgsz") or DEFAULTS["imgsz"])),
               "--device", _resolve_training_device(params.get("device")),
               "--workers", str(int(params.get("workers") if params.get("workers") is not None else DEFAULTS["workers"])),
               "--freeze", str(int(params.get("freeze") if params.get("freeze") is not None else DEFAULTS["freeze"])),
               "--lr0", str(float(params.get("lr0") if params.get("lr0") is not None else DEFAULTS["lr0"])),
               "--optimizer", str(DEFAULTS["optimizer"]),
               "--batch", str(DEFAULTS["batch"]),
               "--project", str(project), "--name", run_name]
        if params.get("exportOnnx", DEFAULTS["exportOnnx"]):
            cmd += ["--export-imgsz", str(int(params.get("imgsz") or DEFAULTS["imgsz"])), "--opset", "12"]
        else:
            cmd.append("--no-export")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        if log_file is not None:
            log_file.write(f"# time: {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            log_file.write(f"# kind: {kind} id: {row_id} resume: {resume}\n")
            log_file.write(f"# datasets: {dataset_ids}\n# classes: {class_label_ids}\n")
            log_file.write(f"# command: {' '.join(cmd)}\n\n")
            log_file.flush()
        # 检查停止标记与启动子进程、登记进程在同一把锁内完成：stop() 要么在启动前设置标记（这里直接放弃启动），
        # 要么在启动后能拿到进程并终止它，不会出现“已暂停却仍在训练”的窗口。
        # Windows 中文系统下父进程默认用 GBK 解码子进程输出，必须显式 UTF-8，
        # 否则读取日志时会抛 UnicodeDecodeError 被误判为训练失败。
        with _lock:
            if stop_event.is_set():
                return
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                cwd=str(REPO_ROOT),
            )
            _processes[key] = proc
        _db_write(f"UPDATE {table} SET training_message=%s WHERE id=%s", ("YOLO 训练进行中", row_id))
        tail: list[str] = []
        for raw in proc.stdout:  # type: ignore[union-attr]
            line = ANSI_RE.sub("", raw).rstrip()
            if log_file is not None:
                log_file.write(line + "\n")
                log_file.flush()
            if line and not PROGRESS_BAR_RE.search(line):
                tail.append(line)
                if len(tail) > 60:
                    tail.pop(0)
            if line.startswith(
                (
                    "TRAIN_NAMES:",
                    "TRAIN_NAMES_FINAL:",
                    "TRAIN_HEAD_TRANSFER:",
                    "TRAIN_HEAD_TRANSFER_READY:",
                    "TRAIN_HEAD_TRANSFER_SKIP:",
                    "TRAIN_PER_CLASS_AP:",
                    "[WARN]",
                )
            ):
                # 类别顺序 / 检测头迁移 / 每类 mAP / 警告，打进服务日志便于排查
                print(f"[train] {line}", flush=True)
            m = PROGRESS_RE.search(line)
            if m:
                epoch, total = int(m.group(1)), int(m.group(2))
                progress = min(99, max(0, epoch * 100 // max(total, 1)))
                _db_write(f"UPDATE {table} SET training_progress=%s,training_message=%s WHERE id=%s",
                          (progress, f"训练中：{epoch}/{total} epochs", row_id))
        proc.wait()
        stopped = stop_event.is_set()
        with _lock:
            if _processes.get(key) is proc:
                _processes.pop(key, None)
        if stopped:
            return  # stop 端点已落 PAUSED
        if proc.returncode != 0:
            raise ValueError(_failure_message(proc.returncode, tail))
        best = run_dir / "weights" / "best.pt"
        if not best.is_file():
            raise ValueError("训练结束但未生成 best.pt 权重文件")
        stable = project / "best.pt"
        shutil.copyfile(best, stable)
        onnx = run_dir / "weights" / "best.onnx"
        if onnx.is_file():
            shutil.copyfile(onnx, stable.with_suffix(".onnx"))
        rel = stable.relative_to(storage).as_posix()
        pending_clear = ",pending_class_label_ids=NULL" if kind == "scene" else ""
        _db_write(
            f"UPDATE {table} SET training_status=%s,training_progress=100,training_message=%s,"
            f"weights_path=%s,class_label_ids=%s,training_finished_at=NOW(),resume_checkpoint_path=NULL{pending_clear},update_time=NOW() WHERE id=%s",
            (TrainingStatus.COMPLETED.value, "训练完成", rel, json.dumps(class_label_ids, ensure_ascii=False), row_id),
        )
        # 训练产物目录：混淆矩阵、results.csv、验证图片都在这里
        confusion = run_dir / "confusion_matrix.png"
        print(
            f"[train] 训练产物目录: {run_dir}（混淆矩阵: {confusion if confusion.is_file() else '未生成'}）",
            flush=True,
        )
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)[:1000]
        _db_write(f"UPDATE {table} SET training_status=%s,training_message=%s,training_finished_at=NOW() WHERE id=%s",
                  (TrainingStatus.FAILED.value, msg, row_id))
    finally:
        # 任何异常路径（包括日志解码、DB 失败）都要回收子进程，避免留下孤儿训练进程占 GPU。
        if proc is not None and proc.poll() is None and not stop_event.is_set():
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if log_file is not None:
            try:
                log_file.close()
            except Exception:
                pass
        with _lock:
            # 只清理本次运行自己的登记，避免误删后续续训登记的新进程/事件
            if _processes.get(key) is proc:
                _processes.pop(key, None)
            if _stop_events.get(key) is stop_event:
                _stop_events.pop(key, None)


def start(kind: str, row_id: str, dataset_ids: list[str], class_label_ids: list[str],
          params: dict[str, Any], resume: bool = False, checkpoint: str | None = None) -> str | None:
    """启动训练。返回 None 表示成功，否则返回错误信息。"""
    key = (kind, str(row_id))
    stop_event = threading.Event()
    with _lock:
        if key in _processes and _processes[key].poll() is None:
            return "该模型/场景正在训练中"
        _stop_events[key] = stop_event
    t = threading.Thread(target=_run, args=(kind, str(row_id), list(dataset_ids), list(class_label_ids),
                                            dict(params), resume, checkpoint, stop_event), daemon=True,
                         name=f"train-{kind}-{row_id}")
    t.start()
    return None


def stop(kind: str, row_id: str) -> str | None:
    key = (kind, str(row_id))
    table = _table(kind)
    row = _db_one(f"SELECT training_status FROM {table} WHERE id=%s", (row_id,))
    if not row:
        return "模型/场景不存在"
    if row["training_status"] not in TrainingStatus.active():
        return "当前没有进行中的训练"
    with _lock:
        stop_event = _stop_events.get(key)
        if stop_event is not None:
            stop_event.set()
        proc = _processes.get(key)
    if proc is not None and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=15)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    # 优先用本进程记录的 run 目录；服务重启后内存里没有，则直接扫描磁盘找最近的 last.pt
    last: Path | None = None
    run_dir = _run_dirs.get(key)
    if run_dir and (run_dir / "weights" / "last.pt").is_file():
        last = run_dir / "weights" / "last.pt"
    if last is None:
        last = _latest_checkpoint(kind, str(row_id))
    checkpoint = None
    if last is not None:
        storage = _storage(kind).resolve()
        try:
            checkpoint = last.resolve().relative_to(storage).as_posix()
        except ValueError:
            checkpoint = str(last)
    _db_write(
        f"UPDATE {table} SET training_status=%s,training_message='训练已暂停',resume_checkpoint_path=%s WHERE id=%s",
        (TrainingStatus.PAUSED.value, checkpoint, row_id),
    )
    return None


def resume(kind: str, row_id: str) -> str | None:
    table = _table(kind)
    # 场景表有 pending_class_label_ids（本次训练进行中的类别），首次训练暂停时
    # class_label_ids 还是空的，必须优先读 pending，否则续训会误判为“缺少类别”。
    columns = "training_status,resume_checkpoint_path,class_label_ids,last_dataset_id,last_dataset_ids"
    if kind == "scene":
        columns += ",pending_class_label_ids"
    row = _db_one(f"SELECT {columns} FROM {table} WHERE id=%s", (row_id,))
    if not row:
        return "模型/场景不存在"
    if row["training_status"] != TrainingStatus.PAUSED.value:
        return "只有已暂停的训练可以续训"
    ds_ids = _jload(row.get("last_dataset_ids"), [])
    if not ds_ids and row.get("last_dataset_id"):
        ds_ids = [str(row["last_dataset_id"])]
    cls_ids = _jload(row.get("class_label_ids"), [])
    if kind == "scene":
        pending = _jload(row.get("pending_class_label_ids"), [])
        if pending:
            cls_ids = pending
    if not ds_ids or not cls_ids:
        return "缺少续训所需的类别或数据集信息"
    ckpt_path: Path | None = None
    checkpoint = row.get("resume_checkpoint_path")
    if checkpoint:
        candidate = Path(checkpoint)
        if not candidate.is_absolute():
            candidate = _storage(kind).resolve() / candidate
        if candidate.is_file():
            ckpt_path = candidate
    if ckpt_path is None:
        # 数据库没记录或路径失效：从磁盘找最近一次训练的 last.pt（兼容历史暂停记录）
        ckpt_path = _latest_checkpoint(kind, str(row_id))
    if ckpt_path is None:
        return "暂停断点文件不存在，无法继续训练，请重新开始训练"
    return start(kind, str(row_id), [str(x) for x in ds_ids], [str(x) for x in cls_ids], {},
                 resume=True, checkpoint=str(ckpt_path))
