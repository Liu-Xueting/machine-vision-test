"""数据集图片去重核心逻辑（基于 visualdedup）。

把新上传 ZIP 与旧数据集 ZIP 的图片各解压到独立临时目录，交给 visualdedup 统一扫描聚类；
再按业务规则决定每组重复图片的 keeper 与待删除图片：

* 含旧数据集图片的组：keeper 一定是旧图片（保留旧数据），该组内所有新图片都进删除候选；
* 仅含新图片的组：采用 visualdedup 推荐的 keeper，其余新图片进删除候选。

调用方应把删除候选（新 ZIP 内的相对路径）交给用户勾选，确认后在导入时剔除。
"""

from __future__ import annotations

import base64
import io
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from .common import MAX_EXPANDED_BYTES, is_image, normalize_entry_name

DEFAULT_HASH_TYPE = "phash"
DEFAULT_THRESHOLD = 8
DEFAULT_INDEX_TYPE = "multi_index"
VALID_HASH_TYPES = {"phash", "dhash", "ahash", "whash", "exact"}
VALID_INDEX_TYPES = {"multi_index", "bktree"}


def _import_visualdedup():
    """按需导入 visualdedup；依赖缺失时抛出可映射为 HTTP 503 的异常。"""
    try:
        from visualdedup import KeeperStrategy, VisualDedup  # type: ignore
        return VisualDedup, KeeperStrategy
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("visualdedup 未安装，请先执行：pip install visualdedup>=0.2.0") from exc


def _extract_images(zip_path: Path, dest_dir: Path) -> dict[str, str]:
    """解压 ZIP 内所有图片到 dest_dir，返回 {解压后的绝对路径: 原始相对路径}。

    文件名用递增序号，避免不同子目录下的同名图片互相覆盖；原始相对路径单独记录，
    用于把 visualdedup 返回的绝对路径映射回 ZIP entry 名。
    """
    mapping: dict[str, str] = {}
    expanded = 0
    index = 0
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
            target = dest_dir / f"{index:06d}{Path(rel).suffix.lower()}"
            target.write_bytes(data)
            mapping[str(target.resolve())] = rel
    return mapping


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
    work_dir = Path(tempfile.mkdtemp(prefix="dedup-"))
    try:
        new_dir = work_dir / "new"
        old_dir = work_dir / "old"
        new_dir.mkdir()
        old_dir.mkdir()
        new_map = _extract_images(new_archive, new_dir)
        old_map = _extract_images(old_archive, old_dir) if old_archive else {}
        if not new_map:
            raise ValueError("新上传 ZIP 中没有可识别的图片文件")

        engine = VisualDedup(
            cache_path=None,  # 单次请求禁用缓存，避免跨请求脏读
            hash_type=hash_type,
            threshold=threshold,
            index_type=index_type,
        )
        clusters, summary = engine.scan([new_dir, old_dir] if old_map else [new_dir], recursive=True)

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
                # 仅新图：优先采用 visualdedup 推荐的 keeper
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
