"""GSAM 接口蓝图：``/api/gsam/*``（Java 后端仍在用的无前缀路径见 ``app.py`` 兼容别名）。

业务逻辑与 ``gsam_cpu/gsam_service.py`` 一致，差别只有：
  * 路由挂到 ``/api/gsam`` 命名空间（同时保留 ``/api/preannotate*`` 旧路径）；
  * 引擎依赖按需导入、权重按需加载，缺依赖时返回 503 而不是启动失败。
"""

from __future__ import annotations

import tempfile
import time
import traceback
import zipfile
from pathlib import Path
from typing import Any

from flask import Blueprint, current_app, jsonify, request

from .common import (
    MAX_EXPANDED_BYTES,
    MAX_FAILURE_ENTRIES,
    MAX_UPLOAD_BYTES,
    decode_image,
    read_max_points,
    read_paths,
    read_threshold,
    resolve_image,
    select_image_entries,
)
from .engines import EngineUnavailable, ServiceState

bp = Blueprint("gsam", __name__)


def _state() -> ServiceState:
    return current_app.extensions["algorithm_service"]


def _defaults() -> Any:
    return _state().gsam_defaults


@bp.get("/health")
def health():
    status = _state().gsam.status()
    return jsonify(
        success=True,
        status="ok",
        service="gsam",
        modelLoaded=status["loaded"],
        available=status["available"],
        error=status.get("error"),
        device=status["device"],
        useSam=status["useSam"],
        engineDir=status["engineDir"],
    )


@bp.post("/preannotate")
def preannotate():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(success=False, message="请求体必须是 JSON 对象"), 400
    try:
        holder = _state().gsam
        defaults = _defaults()
        image = resolve_image(payload)
        text_prompt = payload.get("textPrompt")
        if not isinstance(text_prompt, str) or not text_prompt.strip():
            raise ValueError("textPrompt 必须是非空字符串")
        box_threshold = read_threshold(payload, "boxThreshold", defaults.box_threshold)
        text_threshold = read_threshold(payload, "textThreshold", defaults.text_threshold)
        max_points = read_max_points(payload, defaults.max_points)

        engine = holder.ensure_loaded()
        started = time.time()
        result = engine.preannotate(
            image=image,
            text_prompt=text_prompt.strip(),
            box_threshold=box_threshold,
            text_threshold=text_threshold,
            max_points=max_points,
        )
        result["elapsedMs"] = int((time.time() - started) * 1000)
        result["device"] = engine.device
        return jsonify(result)
    except EngineUnavailable as exc:
        return jsonify(success=False, message=str(exc)), 503
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except FileNotFoundError as exc:
        return jsonify(success=False, message=str(exc)), 500
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return jsonify(success=False, message=f"预标注执行失败：{exc}"), 500


@bp.post("/preannotate-zip")
def preannotate_zip():
    """整包批处理：multipart 上传 ZIP（字段名 file），逐图预标注后一次性返回。"""
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        return jsonify(success=False, message="缺少 ZIP 文件字段 file"), 400
    temp_path: Path | None = None
    try:
        holder = _state().gsam
        defaults = _defaults()
        text_prompt = request.form.get("textPrompt")
        if not isinstance(text_prompt, str) or not text_prompt.strip():
            raise ValueError("textPrompt 必须是非空字符串")
        box_threshold = read_threshold(request.form, "boxThreshold", defaults.box_threshold)
        text_threshold = read_threshold(request.form, "textThreshold", defaults.text_threshold)
        max_points = read_max_points(request.form, defaults.max_points)
        wanted_paths = read_paths(request.form.get("paths"))

        # 分块上传时请求流不可 seek，先落盘临时文件再交给 zipfile（同时限制上传总量）
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as temp_file:
            temp_path = Path(temp_file.name)
            uploaded = 0
            while True:
                chunk = upload.stream.read(1024 * 1024)
                if not chunk:
                    break
                uploaded += len(chunk)
                if uploaded > MAX_UPLOAD_BYTES:
                    raise ValueError("ZIP 上传超过 8 GB 限制")
                temp_file.write(chunk)
        if uploaded == 0:
            raise ValueError("ZIP 文件内容为空")

        started = time.time()
        engine = holder.ensure_loaded()
        images: list[dict[str, Any]] = []
        failures: list[dict[str, str]] = []
        total = 0
        with zipfile.ZipFile(temp_path) as zip_file:
            selected, missing = select_image_entries(zip_file, wanted_paths)
            total = len(selected) + len(missing)
            if total == 0:
                raise ValueError("ZIP 压缩包中没有可识别的图片文件")
            for path in missing:
                failures.append({"path": path, "message": "ZIP 中不存在该图片"})
            expanded = 0
            for info, name in selected:
                try:
                    data = zip_file.read(info)
                    expanded += len(data)
                    if expanded > MAX_EXPANDED_BYTES:
                        raise ValueError("ZIP 解压后超过 10 GB 限制")
                    result = engine.preannotate(
                        image=decode_image(data),
                        text_prompt=text_prompt.strip(),
                        box_threshold=box_threshold,
                        text_threshold=text_threshold,
                        max_points=max_points,
                    )
                    images.append(
                        {
                            "path": name,
                            "imageWidth": result["imageWidth"],
                            "imageHeight": result["imageHeight"],
                            "objects": result["objects"],
                        }
                    )
                except ValueError as exc:
                    # 单图解码/尺寸问题不影响其余图片
                    if str(exc).startswith("ZIP 解压后超过"):
                        raise
                    failures.append({"path": name, "message": str(exc)})
                except Exception as exc:  # noqa: BLE001
                    traceback.print_exc()
                    failures.append({"path": name, "message": str(exc)})
        return jsonify(
            success=True,
            total=total,
            processed=len(images),
            failed=len(failures),
            failures=failures[:MAX_FAILURE_ENTRIES],
            images=images,
            device=engine.device,
            elapsedMs=int((time.time() - started) * 1000),
        )
    except EngineUnavailable as exc:
        return jsonify(success=False, message=str(exc)), 503
    except zipfile.BadZipFile as exc:
        return jsonify(success=False, message=f"ZIP 文件无效：{exc}"), 400
    except ValueError as exc:
        return jsonify(success=False, message=str(exc)), 400
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return jsonify(success=False, message=f"批量预标注执行失败：{exc}"), 500
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
