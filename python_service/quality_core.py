"""图片质量筛选核心逻辑（基于 brisque 库）。

遍历 ZIP 内图片，用 BRISQUE 计算无参考质量分数；分数越高表示质量越差
（失真、模糊、噪点等）。把分数高于阈值的图片筛选出来，返回给前端弹窗让用户
决定是否从导入中剔除。

依赖 brisque（及其 libsvm-official / scikit-image / scipy）按需导入；
缺失时抛 RuntimeError，由路由层映射为 HTTP 503。
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import numpy as np

from .common import MAX_EXPANDED_BYTES, is_image, normalize_entry_name

DEFAULT_THRESHOLD = 50.0
MIN_THRESHOLD = 0.0
MAX_THRESHOLD = 100.0
_BRISQUE_PATCHED = False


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
    BRISQUE = _import_brisque()
    # 初始化一次模型（加载默认 SVM 模型），全量图片复用
    engine = BRISQUE(url=False)
    excluded = set(exclude_paths or [])

    low_quality: list[dict[str, Any]] = []
    total_scanned = 0
    expanded = 0
    failures: list[dict[str, str]] = []
    with zipfile.ZipFile(archive) as zip_file:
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
            try:
                image = _decode_rgb(data)
                score = float(engine.score(image))
                if score > threshold:
                    low_quality.append({"path": rel, "score": round(score, 2), "data": data})
            except Exception as exc:  # noqa: BLE001 - 单张失败不影响其余
                failures.append({"path": rel, "message": str(exc)})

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
