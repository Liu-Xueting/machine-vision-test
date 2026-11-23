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

import pymysql

from ..common import is_image, normalize_entry_name
from .db import default_db_config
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

PROGRESS_RE = re.compile(r"TRAIN_PROGRESS:(\d+):(\d+)")

_processes: dict[tuple[str, str], subprocess.Popen] = {}
_stop_flags: dict[tuple[str, str], bool] = {}
_run_dirs: dict[tuple[str, str], Path] = {}
_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# 独立连接（供后台线程使用，不能用 Flask g）
# --------------------------------------------------------------------------- #
def _db_write(sql: str, params: tuple | None = None) -> None:
    conn = pymysql.connect(**default_db_config())
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
        conn.commit()
    finally:
        conn.close()


def _db_one(sql: str, params: tuple | None = None) -> dict[str, Any] | None:
    conn = pymysql.connect(**default_db_config())
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            return cur.fetchone()
    finally:
        conn.close()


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
    seq = 0
    image_count = 0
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
        annotated = [n for n in names if anns.get(n)]
        if not annotated:
            continue
        names = sorted(set(annotated + [n for n in names if n not in annotated]))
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
            for a in anns.get(name, []):
                ci = cls_index.get(str(a["label_id"]))
                if ci is None:
                    raise ValueError(f"数据集中存在不属于当前类别的标注：{name}")
                lines.append("%d %.6f %.6f %.6f %.6f" % (
                    ci, float(a["center_x"]), float(a["center_y"]), float(a["box_width"]), float(a["box_height"])))
            (dest / "labels" / split / (Path(fname).stem + ".txt")).write_text("\n".join(lines), encoding="utf-8")
            image_count += 1
    if image_count < 2:
        raise ValueError("训练数据至少需要包含 2 张已标注图片")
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
    conn = pymysql.connect(**default_db_config())
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            return list(cur.fetchall())
    finally:
        conn.close()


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
         params: dict[str, Any], resume: bool, checkpoint: str | None) -> None:
    key = (kind, str(row_id))
    table = _table(kind)
    storage = _storage(kind).resolve()
    proc: subprocess.Popen | None = None
    try:
        _db_write(f"UPDATE {table} SET training_status=%s,training_message=%s,training_started_at=NOW() WHERE id=%s",
                  (TrainingStatus.RUNNING.value, "正在准备训练数据", row_id))
        run_name = "run_" + time.strftime("%Y%m%d_%H%M%S_") + f"{int(time.time() * 1000) % 1000:03d}"
        project = _storage_dir(kind, str(row_id))
        run_dir = project / run_name
        project.mkdir(parents=True, exist_ok=True)
        with _lock:
            _run_dirs[key] = run_dir
        dest = project / "train-data"
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        _prepare_training_data(dataset_ids, class_label_ids, dest)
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
               "--project", str(project), "--name", run_name]
        if params.get("exportOnnx", DEFAULTS["exportOnnx"]):
            cmd += ["--export-imgsz", str(int(params.get("imgsz") or DEFAULTS["imgsz"])), "--opset", "12"]
        else:
            cmd.append("--no-export")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        _db_write(f"UPDATE {table} SET training_message=%s WHERE id=%s", ("YOLO 训练进行中", row_id))
        # Windows 中文系统下父进程默认用 GBK 解码子进程输出，必须显式 UTF-8，
        # 否则读取日志时会抛 UnicodeDecodeError 被误判为训练失败。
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
        with _lock:
            _processes[key] = proc
        tail: list[str] = []
        for line in proc.stdout:  # type: ignore[union-attr]
            line = line.rstrip()
            tail.append(line)
            if len(tail) > 40:
                tail.pop(0)
            m = PROGRESS_RE.search(line)
            if m:
                epoch, total = int(m.group(1)), int(m.group(2))
                progress = min(99, max(0, epoch * 100 // max(total, 1)))
                _db_write(f"UPDATE {table} SET training_progress=%s,training_message=%s WHERE id=%s",
                          (progress, f"训练中：{epoch}/{total} epochs", row_id))
        proc.wait()
        stopped = _stop_flags.get(key, False)
        with _lock:
            _processes.pop(key, None)
        if stopped:
            return  # stop 端点已落 PAUSED
        if proc.returncode != 0:
            raise ValueError("YOLO 训练失败：" + (" | ".join(tail[-5:]) or f"退出码 {proc.returncode}"))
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
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)[:1000]
        _db_write(f"UPDATE {table} SET training_status=%s,training_message=%s,training_finished_at=NOW() WHERE id=%s",
                  (TrainingStatus.FAILED.value, msg, row_id))
    finally:
        # 任何异常路径（包括日志解码、DB 失败）都要回收子进程，避免留下孤儿训练进程占 GPU。
        if proc is not None and proc.poll() is None and not _stop_flags.get(key, False):
            try:
                proc.terminate()
                proc.wait(timeout=10)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        with _lock:
            _processes.pop(key, None)
            _stop_flags.pop(key, False)


def start(kind: str, row_id: str, dataset_ids: list[str], class_label_ids: list[str],
          params: dict[str, Any], resume: bool = False, checkpoint: str | None = None) -> str | None:
    """启动训练。返回 None 表示成功，否则返回错误信息。"""
    key = (kind, str(row_id))
    with _lock:
        if key in _processes and _processes[key].poll() is None:
            return "该模型/场景正在训练中"
        _stop_flags[key] = False
    t = threading.Thread(target=_run, args=(kind, str(row_id), list(dataset_ids), list(class_label_ids),
                                            dict(params), resume, checkpoint), daemon=True,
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
        _stop_flags[key] = True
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
    run_dir = _run_dirs.get(key)
    checkpoint = None
    if run_dir:
        last = run_dir / "weights" / "last.pt"
        if last.is_file():
            storage = _storage(kind).resolve()
            try:
                checkpoint = last.relative_to(storage).as_posix()
            except ValueError:
                checkpoint = str(last)
    _db_write(
        f"UPDATE {table} SET training_status=%s,training_message='训练已暂停',resume_checkpoint_path=%s WHERE id=%s",
        (TrainingStatus.PAUSED.value, checkpoint, row_id),
    )
    return None


def resume(kind: str, row_id: str) -> str | None:
    table = _table(kind)
    row = _db_one(f"SELECT training_status,resume_checkpoint_path,class_label_ids,last_dataset_id,last_dataset_ids FROM {table} WHERE id=%s", (row_id,))
    if not row:
        return "模型/场景不存在"
    if row["training_status"] != TrainingStatus.PAUSED.value:
        return "只有已暂停的训练可以续训"
    ds_ids = _jload(row.get("last_dataset_ids"), [])
    if not ds_ids and row.get("last_dataset_id"):
        ds_ids = [str(row["last_dataset_id"])]
    cls_ids = _jload(row.get("class_label_ids"), [])
    if not ds_ids or not cls_ids:
        return "缺少续训所需的类别或数据集信息"
    return start(kind, str(row_id), [str(x) for x in ds_ids], [str(x) for x in cls_ids], {},
                 resume=True, checkpoint=row.get("resume_checkpoint_path"))
