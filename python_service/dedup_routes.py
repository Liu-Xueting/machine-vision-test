"""数据集图片去重接口蓝图：``/api/dedup/*``。

接收新上传 ZIP 与可选旧数据集 ZIP，调用 visualdedup 检测重复图片，
返回分组与建议删除的新 ZIP 相对路径列表，供前端弹窗让用户勾选后剔除。
"""

from __future__ import annotations

import tempfile
import time
import traceback
import zipfile
from pathlib import Path
from typing import Any

from flask import Blueprint, current_app, jsonify, request

from .common import MAX_UPLOAD_BYTES
from .dedup_core import (
    DEFAULT_HASH_TYPE,
    DEFAULT_INDEX_TYPE,
    DEFAULT_THRESHOLD,
    VALID_HASH_TYPES,
    VALID_INDEX_TYPES,
    detect_duplicates,
)

bp = Blueprint("dedup", __name__)


def _settings() -> Any:
    return current_app.extensions["algorithm_service"].dedup


def _save_upload(upload) -> Path:
    """分块落盘上传文件，返回临时文件路径（调用方负责删除）。"""
    suffix = Path(upload.filename or "").suffix or ".zip"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as temp_file:
        path = Path(temp_file.name)
        total = 0
        while True:
            chunk = upload.stream.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_UPLOAD_BYTES:
                path.unlink(missing_ok=True)
                raise ValueError("ZIP 上传超过 8 GB 限制")
            temp_file.write(chunk)
    if total == 0:
        path.unlink(missing_ok=True)
        raise ValueError("ZIP 文件内容为空")
    return path


@bp.get("/health")
def health():
    settings = _settings()
    try:
        from .dedup_core import _import_visualdedup
        _import_visualdedup()
        available, error = True, None
    except Exception as exc:  # noqa: BLE001
        available, error = False, str(exc)
    return jsonify(
        success=True,
        status="ok",
        service="dataset-dedup",
        available=available,
        error=error,
        hashType=settings.hash_type,
        threshold=settings.threshold,
        indexType=settings.index_type,
    )


@bp.post("/detect")
def detect():
    """multipart/form-data：file（新 ZIP，必填）+ oldFile（旧 ZIP，可选）。"""
    new_upload = request.files.get("file")
    if new_upload is None or not new_upload.filename:
        return jsonify(success=False, message="缺少 ZIP 文件字段 file"), 400

    new_path: Path | None = None
    old_path: Path | None = None
    try:
        settings = _settings()
        hash_type = str(request.form.get("hashType") or settings.hash_type).strip().lower()
        if hash_type not in VALID_HASH_TYPES:
            raise ValueError(f"hashType 必须是 {sorted(VALID_HASH_TYPES)} 之一")
        try:
            threshold = int(request.form.get("threshold") or settings.threshold)
        except (TypeError, ValueError) as exc:
            raise ValueError("threshold 必须是整数") from exc
        if not 0 <= threshold <= 64:
            raise ValueError("threshold 必须在 0 到 64 之间")
        index_type = str(request.form.get("indexType") or settings.index_type).strip().lower()
        if index_type not in VALID_INDEX_TYPES:
            raise ValueError(f"indexType 必须是 {sorted(VALID_INDEX_TYPES)} 之一")

        new_path = _save_upload(new_upload)
        old_upload = request.files.get("oldFile")
        if old_upload is not None and old_upload.filename:
            old_path = _save_upload(old_upload)

        started = time.time()
        result = detect_duplicates(
            new_archive=new_path,
            old_archive=old_path,
            hash_type=hash_type,
            threshold=threshold,
            index_type=index_type,
        )
        result["elapsedMs"] = int((time.time() - started) * 1000)
        return jsonify(result)
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except RuntimeError as exc:
        # dedup_core 把依赖缺失归一为 RuntimeError，映射为 503
        return jsonify(success=False, message=str(exc)), 503
    except zipfile.BadZipFile as exc:
        return jsonify(success=False, message=f"ZIP 文件无效：{exc}"), 400
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return jsonify(success=False, message=f"重复检测失败：{exc}"), 500
    finally:
        if new_path is not None:
            new_path.unlink(missing_ok=True)
        if old_path is not None:
            old_path.unlink(missing_ok=True)
