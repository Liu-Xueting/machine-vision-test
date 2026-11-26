"""图片质量筛选核心逻辑（基于 brisque 库）。

遍历 ZIP 内图片，用 BRISQUE 计算无参考质量分数；分数越高表示质量越差
（失真、模糊、噪点等）。把分数高于阈值的图片筛选出来，返回给前端弹窗让用户
决定是否从导入中剔除。

依赖 brisque（及其 libsvm-official / scikit-image / scipy）按需导入；
缺失时抛 RuntimeError，由路由层映射为 HTTP 503。
"""

from __future__ import annotations

import os
import threading
import zipfile
from collections import deque
from concurrent.futures import Future, ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from typing import Any

import numpy as np

from .common import MAX_EXPANDED_BYTES, is_image, normalize_entry_name

DEFAULT_THRESHOLD = 50.0
MIN_THRESHOLD = 0.0
MAX_THRESHOLD = 100.0
_BRISQUE_PATCHED = False
# 并行进程数上限：BRISQUE 为纯 CPU 计算（libsvm + scipy），不使用 GPU。
MAX_WORKERS = 8
_WORKER_ENGINE: Any = None


def _import_brisque():
    """按需导入并初始化 BRISQUE。

    对 numpy>=2 做兼容处理：brisque 0.x 把特征存成 object 数组，元素为单元素数组，
    numpy 2 禁止 float(数组)，这里 patch scale_features 把元素归一为标量。
    """
    global _BRISQUE_PATCHED
    try:
        from brisque import BRISQUE  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError(
            "brisque 未安装，请先执行：pip install brisque libsvm-official"
        ) from exc

    if not _BRISQUE_PATCHED:
        def to_scalar(value: Any) -> float:
            arr = np.asarray(value)
            return float(arr.ravel()[0]) if arr.size == 1 else float(arr)

        def patched_scale(self, features):
            min_ = self.scale_params["min_"]
            max_ = self.scale_params["max_"]
            features_flat = np.array([to_scalar(f) for f in features], dtype=np.float64)
            min_flat = np.array([to_scalar(m) for m in min_], dtype=np.float64)
            max_flat = np.array([to_scalar(m) for m in max_], dtype=np.float64)
            return -1 + (2.0 / (max_flat - min_flat) * (features_flat - min_flat))

        BRISQUE.scale_features = patched_scale
        _BRISQUE_PATCHED = True
    return BRISQUE


def _decode_rgb(data: bytes) -> np.ndarray:
    """ZIP 内图片字节 -> RGB ndarray（用 PIL，兼容 brisque 输入）。"""
    import io
    from PIL import Image
    with Image.open(io.BytesIO(data)) as image:
        return np.asarray(image.convert("RGB"))


def _worker_count() -> int:
    """并行进程数：CPU 核数与 MAX_WORKERS 取小；环境变量 QUALITY_WORKERS 可覆盖。"""
    env = os.environ.get("QUALITY_WORKERS", "").strip()
    if env.isdigit() and int(env) > 0:
        return int(env)
    return max(1, min(os.cpu_count() or 1, MAX_WORKERS))


def _init_worker() -> None:
    """子进程初始化：每个进程只加载一次 BRISQUE 模型。"""
    global _WORKER_ENGINE
    BRISQUE = _import_brisque()
    _WORKER_ENGINE = BRISQUE(url=False)


def _score_one(data: bytes) -> float:
    """子进程内对单张图片计算 BRISQUE 分数。"""
    return float(_WORKER_ENGINE.score(_decode_rgb(data)))


# 进程池按进程复用：每次检测都新建进程池，会重复启动子进程并重新加载 BRISQUE/scipy（约 2 秒/进程）。
# 池子惰性创建、整个服务共用；子进程异常崩溃时由 _reset_pool 丢弃，下次自动重建。
_POOL: ProcessPoolExecutor | None = None
_POOL_LOCK = threading.Lock()


def _get_pool() -> ProcessPoolExecutor:
    global _POOL
    with _POOL_LOCK:
        if _POOL is None:
            _POOL = ProcessPoolExecutor(max_workers=_worker_count(), initializer=_init_worker)
        return _POOL


def _reset_pool() -> None:
    global _POOL
    with _POOL_LOCK:
        if _POOL is not None:
            _POOL.shutdown(wait=False, cancel_futures=True)
            _POOL = None


def assess_quality(
    archive: Path,
    threshold: float = DEFAULT_THRESHOLD,
    exclude_paths: list[str] | None = None,
) -> dict[str, Any]:
    """对 ZIP 内图片计算 BRISQUE 分数，返回分数超阈值的图片清单。

    Args:
        archive: 新上传 ZIP
        threshold: 分数阈值，高于此值的图片视为低质量
        exclude_paths: 已在重复检测阶段决定剔除的相对路径，跳过不再评分
    """
    _import_brisque()  # 提前校验依赖，缺失时在主进程直接报错
    excluded = set(exclude_paths or [])

    low_quality: list[dict[str, Any]] = []
    total_scanned = 0
    expanded = 0
    failures: list[dict[str, str]] = []

    def settle(rel: str, data: bytes, future: Future) -> None:
        try:
            score = future.result()
            if score > threshold:
                low_quality.append({"path": rel, "score": round(score, 2), "data": data})
        except BrokenProcessPool:
            raise  # 进程池整体损坏需要外层重置，不能当作单张失败吞掉
        except Exception as exc:  # noqa: BLE001 - 单张失败不影响其余
            failures.append({"path": rel, "message": str(exc)})

    workers = _worker_count()
    # 滑动窗口：最多同时在途 workers*2 张，避免把整包图片一次性塞进内存
    window = workers * 2
    pool = _get_pool()
    try:
        with zipfile.ZipFile(archive) as zip_file:
            pending: deque[tuple[str, bytes, Future]] = deque()
            for info in zip_file.infolist():
                if info.is_dir():
                    continue
                rel = normalize_entry_name(info.filename)
                if not is_image(rel) or rel in excluded:
                    continue
                data = zip_file.read(info)
                expanded += len(data)
                if expanded > MAX_EXPANDED_BYTES:
                    raise ValueError("图片解压后总量超过 10 GB 限制")
                total_scanned += 1
                pending.append((rel, data, pool.submit(_score_one, data)))
                while len(pending) >= window:
                    settle(*pending.popleft())
            while pending:
                settle(*pending.popleft())
    except BrokenProcessPool as exc:
        # 子进程崩溃（如内存不足）：丢弃池子，下次检测自动重建
        _reset_pool()
        raise RuntimeError("质量检测子进程异常退出，请重试") from exc

    # 生成缩略图 data URL（只针对低质量图片），复用 dedup_core 的实现
    from .dedup_core import thumb_from_bytes
    for item in low_quality:
        item["thumb"] = thumb_from_bytes(item.pop("data"))

    low_quality.sort(key=lambda item: item["score"], reverse=True)
    return {
        "success": True,
        "totalScanned": total_scanned,
        "threshold": threshold,
        "lowCount": len(low_quality),
        "lowQualityPaths": [item["path"] for item in low_quality],
        "images": low_quality,
        "failures": failures[:50],
    }
