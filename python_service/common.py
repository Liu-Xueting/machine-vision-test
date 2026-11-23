"""各引擎共用的图片读取、ZIP 解析与参数校验。

统一收敛一处，避免多条接口的校验规则漂移：坐标/阈值校验措辞、ZIP 路径规范化规则、
50 MB 图片上限等均保持一致。
"""

from __future__ import annotations

import base64
import json
import re
import zipfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")
MAX_IMAGE_BYTES = 50 * 1024 * 1024
MIN_EDGE_POINTS = 3
MAX_EDGE_POINTS = 1000
MAX_UPLOAD_BYTES = 8 * 1024 * 1024 * 1024  # ZIP 上传体上限 8 GB
MAX_EXPANDED_BYTES = 10 * 1024 * 1024 * 1024  # 单次批处理解压总量上限 10 GB
MAX_FAILURE_ENTRIES = 50  # 响应里最多回传的失败明细条数


# --------------------------------------------------------------------------- #
# 请求参数校验
# --------------------------------------------------------------------------- #
def _lookup(payload: Any, key: str, default: Any) -> Any:
    raw = payload.get(key, default)
    if raw is None or raw == "":
        return default
    return raw


def read_threshold(payload: Any, key: str, default: float) -> float:
    raw = _lookup(payload, key, default)
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} 必须是数字") from exc
    if not 0 <= value <= 1:
        raise ValueError(f"{key} 必须在 0 到 1 之间")
    return value


def read_float(
    payload: Any,
    key: str,
    default: float,
    minimum: float = 0.0,
    maximum: float | None = None,
) -> float:
    raw = _lookup(payload, key, default)
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} 必须是数字") from exc
    if value < minimum or (maximum is not None and value > maximum):
        raise ValueError(f"{key} 超出允许范围")
    return value


def read_imgsz(payload: Any, default: int | None) -> int | None:
    raw = payload.get("imgsz", payload.get("imageSize", default))
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("imgsz 必须是整数") from exc
    if value < 32 or value > 4096:
        raise ValueError("imgsz 必须在 32 到 4096 之间")
    return value


def read_bool(payload: Any, key: str, default: bool) -> bool:
    raw = payload.get(key, default)
    if isinstance(raw, bool):
        return raw
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def read_max_points(payload: Any, default: int) -> int:
    raw = _lookup(payload, "maxPoints", default)
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("maxPoints 必须是整数") from exc
    if value < MIN_EDGE_POINTS or value > MAX_EDGE_POINTS:
        raise ValueError(f"maxPoints 必须在 {MIN_EDGE_POINTS} 到 {MAX_EDGE_POINTS} 之间")
    return value


# --------------------------------------------------------------------------- #
# 图片读取（坐标统一走归一化，输入支持字节 / base64 / 本地路径）
# --------------------------------------------------------------------------- #
def decode_image(data: bytes) -> np.ndarray:
    """图片字节 -> BGR ndarray（先读字节再 imdecode，兼容 Windows 中文路径）。"""
    if not data:
        raise ValueError("图片内容为空")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("图片不能超过 50 MB")
    buffer = np.frombuffer(data, dtype=np.uint8)
    image = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("图片解码失败，请确认格式为 JPG/JPEG/PNG/BMP/WEBP/TIF")
    return image


def decode_base64_image(payload: str) -> np.ndarray:
    """base64 字符串（允许带 data URL 前缀）-> BGR ndarray。"""
    if not isinstance(payload, str):
        raise ValueError("imageBase64 必须是字符串")
    text = payload.strip()
    if text.startswith("data:"):
        comma = text.find(",")
        if comma < 0:
            raise ValueError("data URL 格式无效")
        text = text[comma + 1 :]
    text = "".join(text.split())
    if not text:
        raise ValueError("图片 base64 内容为空")
    try:
        data = base64.b64decode(text, validate=False)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("图片 base64 解码失败") from exc
    return decode_image(data)


def load_image_file(path: str | Path) -> np.ndarray:
    """本地图片路径 -> BGR ndarray。"""
    file_path = Path(path)
    if not file_path.is_file():
        raise ValueError(f"图片文件不存在：{path}")
    return decode_image(file_path.read_bytes())


def resolve_image(payload: dict[str, Any]) -> np.ndarray:
    """imagePath / imageBase64 / frameBase64 三选一，解析为 BGR ndarray。"""
    image_path = payload.get("imagePath")
    image_base64 = payload.get("imageBase64") or payload.get("frameBase64")
    if image_path and image_base64:
        raise ValueError("imagePath 与 imageBase64 只能提供一个")
    if image_path:
        if not isinstance(image_path, str) or not image_path.strip():
            raise ValueError("imagePath 必须是非空字符串")
        return load_image_file(image_path.strip())
    if image_base64:
        return decode_base64_image(image_base64)
    raise ValueError("缺少图片参数，请提供 imagePath / imageBase64 / frameBase64")


# --------------------------------------------------------------------------- #
# ZIP 批处理辅助
# --------------------------------------------------------------------------- #
def read_paths(raw: Any) -> list[str] | None:
    """解析可选的 paths 字段（JSON 字符串数组），为 None 时处理 ZIP 内全部图片。"""
    if raw is None or not str(raw).strip():
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("paths 必须是 JSON 字符串数组") from exc
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise ValueError("paths 必须是 JSON 字符串数组")
    return [item.strip() for item in value]


def normalize_entry_name(name: str) -> str:
    """与 Java 侧 validateEntryName 保持一致的 ZIP 路径规范化，防止穿越与绝对路径。"""
    if not name or not name.strip():
        raise ValueError("ZIP 中包含无效的文件路径")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise ValueError(f"ZIP 中包含不安全的文件路径：{name}")
    directory = normalized.endswith("/")
    segments: list[str] = []
    for segment in normalized.split("/"):
        if not segment:
            continue
        if segment == "..":
            raise ValueError(f"ZIP 中包含不安全的文件路径：{name}")
        if segment != ".":
            segments.append(segment)
    if not segments:
        raise ValueError("ZIP 中包含无效的文件路径")
    return "/".join(segments) + ("/" if directory else "")


def is_image(name: str) -> bool:
    return name.lower().endswith(IMAGE_EXTENSIONS)


def select_image_entries(zip_file: zipfile.ZipFile, wanted: list[str] | None):
    """列出 ZIP 内图片条目；给了 paths 时只挑选指定图片，并报告缺失项。"""
    entries: list[tuple[zipfile.ZipInfo, str]] = []
    for info in zip_file.infolist():
        if info.is_dir():
            continue
        name = normalize_entry_name(info.filename)
        if is_image(name):
            entries.append((info, name))
    if wanted is None:
        return entries, []
    by_name: dict[str, zipfile.ZipInfo] = {}
    for info, name in entries:
        by_name.setdefault(name, info)
    selected: list[tuple[zipfile.ZipInfo, str]] = []
    missing: list[str] = []
    seen: set[str] = set()
    for path in wanted:
        info = by_name.get(path)
        if info is None:
            missing.append(path)
        elif path not in seen:
            seen.add(path)
            selected.append((info, path))
    return selected, missing
