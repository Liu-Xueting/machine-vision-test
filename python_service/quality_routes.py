"""图片质量筛选接口蓝图：``/api/quality/*``。

接收新上传 ZIP，用 BRISQUE 计算每张图片质量分数，把分数高于阈值的图片返回给前端，
供用户在重复检测之后再次弹窗选择是否从导入中剔除。
"""

from __future__ import annotations

import tempfile
import time
import traceback
import zipfile
from pathlib import Path
from typing import Any

from flask import Blueprint, current_app, jsonify, request

from .common import MAX_UPLOAD_BYTES, read_paths

bp = Blueprint("quality", __name__)


def _settings() -> Any:
    return current_app.extensions["algorithm_service"].quality


def _save_upload(upload) -> Path:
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
        from .quality_core import _import_brisque
        _import_brisque()
        available, error = True, None
    except Exception as exc:  # noqa: BLE001
        available, error = False, str(exc)
    return jsonify(
        success=True,
        status="ok",
        service="image-quality",
        available=available,
        error=error,
        threshold=settings.threshold,
    )


@bp.post("/detect")
def detect():
    """multipart/form-data：file（新 ZIP，必填）+ threshold（可选）+ excludePaths（可选）。"""
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return jsonify(success=False, message="缺少 ZIP 文件字段 file"), 400

    temp_path: Path | None = None
    try:
        settings = _settings()
        try:
            threshold = float(request.form.get("threshold") or settings.threshold)
        except (TypeError, ValueError) as exc:
            raise ValueError("threshold 必须是数字") from exc
        if not 0 <= threshold <= 100:
            raise ValueError("threshold 必须在 0 到 100 之间")
        excluded = read_paths(request.form.get("excludePaths")) or []

        temp_path = _save_upload(upload)
        started = time.time()
        from .quality_core import assess_quality
        result = assess_quality(temp_path, threshold=threshold, exclude_paths=excluded)
        result["elapsedMs"] = int((time.time() - started) * 1000)
        return jsonify(result)
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except RuntimeError as exc:
        # quality_core 把依赖缺失归一为 RuntimeError，映射为 503
        return jsonify(success=False, message=str(exc)), 503
    except zipfile.BadZipFile as exc:
        return jsonify(success=False, message=f"ZIP 文件无效：{exc}"), 400
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return jsonify(success=False, message=f"质量筛选失败：{exc}"), 500
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
