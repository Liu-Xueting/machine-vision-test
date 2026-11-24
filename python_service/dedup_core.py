"""数据集图片去重核心逻辑（基于 visualdedup）。

把新上传 ZIP 与旧数据集 ZIP 的图片各解压到独立临时目录，交给 visualdedup 统一扫描聚类；
再按业务规则决定每组重复图片的 keeper 与待删除图片：

* 含旧数据集图片的组：keeper 一定是旧图片（保留旧数据），该组内所有新图片都进删除候选；
* 仅含新图片的组：采用 visualdedup 推荐的 keeper，其余新图片进删除候选。

调用方应把删除候选（新 ZIP 内的相对路径）交给用户勾选，确认后在导入时剔除。
"""

from __future__ import annotations

import base64
import concurrent.futures
import io
import os
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from .common import MAX_EXPANDED_BYTES, is_image, normalize_entry_name

DEFAULT_HASH_TYPE = "phash"
DEFAULT_THRESHOLD = 8
DEFAULT_INDEX_TYPE = "multi_index"
VALID_HASH_TYPES = {"phash", "dhash", "ahash", "whash", "exact"}
VALID_INDEX_TYPES = {"multi_index", "bktree"}

# 感知哈希只需要 32x32 的灰度图，没必要按原图全分辨率解码。
# 提取阶段用 Pillow draft 让 JPEG 按 1/2、1/4、1/8 解码，再缩到上限尺寸，
# 可显著减少大图解码耗时；exact 模式必须保留原始字节，不走缩放。
HASH_MAX_SIDE = int(os.environ.get("DEDUP_HASH_MAX_SIDE", "640"))
# 提取阶段并行度（解码 + 缩放 + 落盘）
EXTRACT_WORKERS = int(os.environ.get("DEDUP_EXTRACT_WORKERS", str(min(8, os.cpu_count() or 4))))
# visualdedup 内部哈希并行度；不设则用它默认的 min(32, cpu*2)
_SCAN_WORKERS_RAW = os.environ.get("DEDUP_MAX_WORKERS", "").strip()
SCAN_WORKERS = int(_SCAN_WORKERS_RAW) if _SCAN_WORKERS_RAW.isdigit() else None


def _log(message: str) -> None:
    print(f"[dedup] {message}", flush=True)


def _import_visualdedup():
    """按需导入 visualdedup；依赖缺失时抛出可映射为 HTTP 503 的异常。"""
    try:
        from visualdedup import KeeperStrategy, VisualDedup  # type: ignore
        return VisualDedup, KeeperStrategy
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("visualdedup 未安装，请先执行：pip install visualdedup>=0.2.0") from exc


def _prepare_image(data: bytes, base: Path, suffix: str, perceptual: bool, max_side: int) -> tuple[Path, bool]:
    """把一张图写成适合哈希的小图（感知哈希模式）或原始字节。返回 (实际路径, 是否解码成功)。"""
    if not perceptual or max_side <= 0:
        target = base.with_suffix(suffix or ".jpg")
        target.write_bytes(data)
        return target, True
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            # JPEG 可用 draft 直接按低分辨率解码，避免全图解码开销；其他格式会自动忽略
            image.draft("RGB", (max_side, max_side))
            image = image.convert("RGB")
            image.thumbnail((max_side, max_side))
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=88)
        target = base.with_suffix(".jpg")
        target.write_bytes(buffer.getvalue())
        return target, True
    except Exception:  # noqa: BLE001 - 解码失败保留原文件，交给 visualdedup 处理/跳过
        target = base.with_suffix(suffix or ".jpg")
        target.write_bytes(data)
        return target, False


def _extract_images(
    zip_path: Path,
    dest_dir: Path,
    perceptual: bool = True,
    max_side: int = HASH_MAX_SIDE,
) -> tuple[dict[str, str], dict[str, int]]:
    """解压 ZIP 内图片到 dest_dir，返回 ({绝对路径: 原始相对路径}, {绝对路径: 原始字节数})。

    感知哈希模式会并行地把图片降采样成小图，显著加快后续哈希与缩略图生成；
    exact 模式或 max_side<=0 时保留原始字节，保证精确哈希语义不变。
    """
    mapping: dict[str, str] = {}
    sizes: dict[str, int] = {}
    expanded = 0
    index = 0
    workers = max(1, EXTRACT_WORKERS)
    pending: list[concurrent.futures.Future] = []

    def extract_one(data: bytes, base: Path, suffix: str, rel: str, size: int):
        target, _ok = _prepare_image(data, base, suffix, perceptual, max_side)
        return target, rel, size

    def collect(futures: list[concurrent.futures.Future]) -> None:
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            if result is None:
                continue
            target, rel, size = result
            mapping[str(target.resolve())] = rel
            sizes[str(target.resolve())] = size

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="dedup-extract")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                rel = normalize_entry_name(info.filename)
                if not is_image(rel):
                    continue
                data = archive.read(info)
                expanded += len(data)
                if expanded > MAX_EXPANDED_BYTES:
                    raise ValueError("图片解压后总量超过 10 GB 限制")
                index += 1
                base = dest_dir / f"{index:06d}"
                suffix = Path(rel).suffix.lower()
                size = int(info.file_size or len(data))
                pending.append(executor.submit(extract_one, data, base, suffix, rel, size))
                # 限制在途任务，避免一次性把大量原图读进内存
                if len(pending) >= workers * 4:
                    collect(pending)
                    pending = []
        if pending:
            collect(pending)
            pending = []
    finally:
        executor.shutdown(wait=True)
    return mapping, sizes


def _pair_distance(cluster: Any, path_a: str, path_b: str) -> int | None:
    """在 cluster 的 pairwise_matches 里找两文件间的汉明/距离值。"""
    for a, b, evidence in getattr(cluster, "pairwise_matches", []) or []:
        if {a, b} == {path_a, path_b}:
            return int(getattr(evidence, "distance", 0) or 0)
    return None


def thumb_from_bytes(data: bytes, max_side: int = 360, quality: int = 76) -> str | None:
    """图片字节 -> 缩略图 data URL；解码失败返回 None。"""
    try:
        from PIL import Image  # Pillow 可用
        with Image.open(io.BytesIO(data)) as image:
            image = image.convert("RGB")
            image.thumbnail((max_side, max_side))
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=quality)
        return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001
        return None


def _thumb_data_url(path: str, max_side: int = 360, quality: int = 76) -> str | None:
    """把图片文件转成缩略图 data URL；解码失败时返回 None。"""
    try:
        return thumb_from_bytes(Path(path).read_bytes(), max_side, quality)
    except Exception:  # noqa: BLE001 - 单张缩略图失败不影响去重结果
        return None


def detect_duplicates(
    new_archive: Path,
    old_archive: Path | None,
    hash_type: str = DEFAULT_HASH_TYPE,
    threshold: int = DEFAULT_THRESHOLD,
    index_type: str = DEFAULT_INDEX_TYPE,
) -> dict[str, Any]:
    """检测重复图片，返回分组、建议删除路径与简明统计。"""
    VisualDedup, KeeperStrategy = _import_visualdedup()
    perceptual = hash_type.lower() != "exact"
    started = time.time()
    work_dir = Path(tempfile.mkdtemp(prefix="dedup-"))
    try:
        new_dir = work_dir / "new"
        old_dir = work_dir / "old"
        new_dir.mkdir()
        old_dir.mkdir()
        new_map, new_sizes = _extract_images(new_archive, new_dir, perceptual, HASH_MAX_SIDE)
        old_map, _old_sizes = _extract_images(old_archive, old_dir, perceptual, HASH_MAX_SIDE) if old_archive else ({}, {})
        _log(
            f"提取完成 new={len(new_map)} old={len(old_map)} "
            f"耗时 {time.time() - started:.2f}s（workers={EXTRACT_WORKERS}, max_side={HASH_MAX_SIDE if perceptual else 'raw'}）"
        )
        if not new_map:
            raise ValueError("新上传 ZIP 中没有可识别的图片文件")

        engine = VisualDedup(
            cache_path=None,  # 单次请求禁用缓存，避免跨请求脏读
            hash_type=hash_type,
            threshold=threshold,
            index_type=index_type,
            max_workers=SCAN_WORKERS,
        )
        scan_started = time.time()
        clusters, summary = engine.scan([new_dir, old_dir] if old_map else [new_dir], recursive=True)
        _log(f"扫描聚类完成 clusters={len(clusters)} 耗时 {time.time() - scan_started:.2f}s")

        groups: list[dict[str, Any]] = []
        discard: set[str] = set()
        thumb_cache: dict[str, str | None] = {}

        def thumb_of(abs_path: str) -> str | None:
            if abs_path not in thumb_cache:
                thumb_cache[abs_path] = _thumb_data_url(abs_path)
            return thumb_cache[abs_path]

        for cluster in clusters:
            records = list(getattr(cluster, "records", []) or [])
            new_records = [r for r in records if getattr(r, "path", None) in new_map]
            old_records = [r for r in records if getattr(r, "path", None) in old_map]
            # 至少包含一张新图；纯旧图重复与本流程无关
            if not new_records:
                continue

            decision = getattr(cluster, "keeper_decision", None)
            reason = str(getattr(decision, "reason", "") or "") if decision else ""
            keeper_source: str
            keeper_abs: str
            keeper_path: str
            discards: list[Any]

            if old_records:
                # 旧数据集优先：keeper 取旧图；组内所有新图都建议删除
                old_records.sort(key=lambda r: (getattr(r, "width", 0) * getattr(r, "height", 0),), reverse=True)
                keeper = old_records[0]
                keeper_abs = keeper.path
                keeper_path = old_map[keeper_abs]
                keeper_source = "old"
                discards = new_records
            else:
                # 仅新图：按原始文件字节数选 keeper。感知哈希模式下文件已被降采样，
                # 不能再依赖 visualdedup 按尺寸推荐，否则可能选到较小的图。
                if new_sizes:
                    keeper = max(new_records, key=lambda r: new_sizes.get(r.path, 0))
                else:
                    recommended = getattr(decision, "keeper_path", None) if decision else None
                    keeper = next((r for r in new_records if r.path == recommended), new_records[0])
                keeper_abs = keeper.path
                keeper_path = new_map[keeper_abs]
                keeper_source = "new"
                discards = [r for r in new_records if r.path != keeper_abs]

            items: list[dict[str, Any]] = []
            for rec in discards:
                rel = new_map[rec.path]
                discard.add(rel)
                items.append(
                    {
                        "path": rel,
                        "matchedWith": keeper_path,
                        "matchType": str(getattr(cluster, "match_category", "") or ""),
                        "distance": _pair_distance(cluster, rec.path, keeper_abs),
                        "reason": reason,
                        # 缩略图只取新 ZIP 内的图片（旧图不作为展示对象）
                        "thumb": thumb_of(rec.path),
                    }
                )
            if not items:
                continue
            groups.append(
                {
                    "groupId": str(getattr(cluster, "cluster_id", "") or ""),
                    "matchType": "old_dataset" if old_records else "within_upload",
                    "keeperPath": keeper_path,
                    "keeperSource": keeper_source,
                    # 仅新图 keeper 提供缩略图；旧图 keeper 不属于新数据集，不展示
                    "keeperThumb": thumb_of(keeper_abs) if keeper_source == "new" else None,
                    "reason": reason,
                    "duplicates": items,
                }
            )

        groups.sort(key=lambda g: g["groupId"])
        _log(f"去重完成 duplicateCount={len(discard)} groups={len(groups)} 总耗时 {time.time() - started:.2f}s")
        return {
            "success": True,
            "totalNew": len(new_map),
            "totalOld": len(old_map),
            "duplicateCount": len(discard),
            "groups": groups,
            "discardPaths": sorted(discard),
            "hashType": hash_type,
            "threshold": threshold,
            "indexType": index_type,
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
