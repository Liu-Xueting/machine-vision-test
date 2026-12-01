"""算法 Python 统一服务入口：一个进程、一个端口，同时暴露 YOLO 与 GSAM 两组接口。

接口分组（推荐调用方式）::

    GET  /                      服务信息与路由清单
    GET  /api/health            合并健康检查（分别汇报 yolo / gsam 状态）
    GET  /api/yolo/health       YOLO 健康检查
    GET  /api/yolo/models       模型存储目录下的可用权重
    POST /api/yolo/infer        单帧推理（JSON：imagePath / imageBase64 / frameBase64）
    POST /api/yolo/infer-upload 单帧推理（multipart，字段 file）
    POST /api/yolo/preannotate  单图预标注（与 GSAM 同形响应）
    POST /api/yolo/preannotate-zip  整包批量预标注（multipart ZIP）
    POST /api/yolo/export       PT -> ONNX 导出
    GET  /api/gsam/health       GSAM 健康检查
    POST /api/gsam/preannotate  单图预标注（GroundingDINO [+ SAM]）
    POST /api/gsam/preannotate-zip  整包批量预标注

为兼容既有调用方，默认同时注册历史路径：``/api/models``、``/api/infer``、
``/api/infer-upload``、``/api/export``（YOLO）与 ``/api/preannotate``、
``/api/preannotate-zip``（GSAM，Java 后端当前使用）。``--no-legacy-aliases`` 可关闭。

启动::

    python -m python_service --host 127.0.0.1 --port 8080 --device auto
    python -m python_service --preload gsam --use-sam
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, request

from . import __version__
from .backend import init_db
from .backend.auth import bp as backend_auth_bp
from .backend.labels import bp as backend_labels_bp
from .backend.configs import bp as backend_configs_bp
from .backend.label_analysis import bp as backend_label_analysis_bp
from .backend.datasets import bp as backend_datasets_bp
from .backend.models import bp as backend_models_bp
from .backend.scenes import bp as backend_scenes_bp
from .backend.video import bp as backend_video_bp
from .backend.detection import bp as backend_detection_bp
from .common import MAX_UPLOAD_BYTES
from .dedup_routes import bp as dedup_bp
from .engines import (
    DEFAULT_GSAM_DIR,
    DEFAULT_STORAGE_PATH,
    DEFAULT_YOLO_DIR,
    DedupSettings,
    EngineUnavailable,
    GsamDefaults,
    GsamEngineHolder,
    GsamSettings,
    QualitySettings,
    ServiceState,
    YoloSettings,
    import_yolo_onnx,
    yolo_status,
)
from .gsam_routes import bp as gsam_bp
from .quality_routes import bp as quality_bp
from .yolo_models import build_model_spec, load_models_file
from .yolo_routes import bp as yolo_bp

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080

SERVICE_NAME = "algorithm-python"

#: 旧路径 -> 蓝图视图，保持既有调用方（Java 后端 / 运维脚本）不改代码即可迁移。
LEGACY_ALIASES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("/api/models", "yolo.models", ("GET",)),
    ("/api/infer", "yolo.infer", ("POST",)),
    ("/api/infer-upload", "yolo.infer_upload", ("POST",)),
    ("/api/export", "yolo.export", ("POST",)),
    ("/api/preannotate", "gsam.preannotate", ("POST",)),
    ("/api/preannotate-zip", "gsam.preannotate_zip", ("POST",)),
)


def dedup_status(settings: DedupSettings) -> dict[str, Any]:
    """图片去重状态；只探测 visualdedup 是否可导入，不做扫描。"""
    status: dict[str, Any] = {
        "available": False,
        "hashType": settings.hash_type,
        "threshold": settings.threshold,
        "indexType": settings.index_type,
    }
    try:
        from .dedup_core import _import_visualdedup
        _import_visualdedup()
        status["available"] = True
    except Exception as exc:  # noqa: BLE001
        status["error"] = str(exc)
    return status


def quality_status(settings: QualitySettings) -> dict[str, Any]:
    """图片质量筛选状态；只探测 brisque 是否可导入，不做评分。"""
    status: dict[str, Any] = {
        "available": False,
        "threshold": settings.threshold,
    }
    try:
        from .quality_core import _import_brisque
        _import_brisque()
        status["available"] = True
    except Exception as exc:  # noqa: BLE001
        status["error"] = str(exc)
    return status


# --------------------------------------------------------------------------- #
# Flask 应用
# --------------------------------------------------------------------------- #
def create_app(state: ServiceState, legacy_aliases: bool = True) -> Flask:
    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    app.extensions["algorithm_service"] = state

    @app.after_request
    def add_cors_headers(response):
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        return response

    app.register_blueprint(yolo_bp, url_prefix="/api/yolo")
    app.register_blueprint(gsam_bp, url_prefix="/api/gsam")
    app.register_blueprint(dedup_bp, url_prefix="/api/dedup")
    app.register_blueprint(quality_bp, url_prefix="/api/quality")

    # 新 Python 后端（承接原 Java RuoYi 接口），挂载在无前缀根路径
    init_db(app)
    app.register_blueprint(backend_auth_bp)
    app.register_blueprint(backend_labels_bp)
    app.register_blueprint(backend_configs_bp)
    app.register_blueprint(backend_label_analysis_bp)
    app.register_blueprint(backend_datasets_bp)
    app.register_blueprint(backend_models_bp)
    app.register_blueprint(backend_scenes_bp)
    app.register_blueprint(backend_video_bp)
    app.register_blueprint(backend_detection_bp)

    if legacy_aliases:
        for rule, endpoint, methods in LEGACY_ALIASES:
            app.add_url_rule(
                rule,
                f"legacy_{endpoint.replace('.', '_')}",
                app.view_functions[endpoint],
                methods=list(methods),
            )

    @app.get("/api/health")
    def health():
        yolo = yolo_status(state.yolo)
        gsam = state.gsam.status()
        dedup = dedup_status(state.dedup)
        quality = quality_status(state.quality)
        return jsonify(
            success=True,
            status="ok",
            service=SERVICE_NAME,
            version=__version__,
            devices={"yolo": yolo["device"], "gsam": gsam["device"]},
            yolo=yolo,
            gsam=gsam,
            dedup=dedup,
            quality=quality,
        )

    @app.get("/")
    def index():
        endpoints = {
            "health": "/api/health",
            "yolo": {
                "health": "/api/yolo/health",
                "models": "/api/yolo/models",
                "infer": "/api/yolo/infer",
                "inferUpload": "/api/yolo/infer-upload",
                "preannotate": "/api/yolo/preannotate",
                "preannotateZip": "/api/yolo/preannotate-zip",
                "export": "/api/yolo/export",
            },
            "gsam": {
                "health": "/api/gsam/health",
                "preannotate": "/api/gsam/preannotate",
                "preannotateZip": "/api/gsam/preannotate-zip",
            },
            "dedup": {
                "health": "/api/dedup/health",
                "detect": "/api/dedup/detect",
            },
            "quality": {
                "health": "/api/quality/health",
                "detect": "/api/quality/detect",
            },
        }
        if legacy_aliases:
            endpoints["legacy"] = [rule for rule, _endpoint, _methods in LEGACY_ALIASES]
        return jsonify(
            success=True,
            service=SERVICE_NAME,
            version=__version__,
            storagePath=str(state.yolo.storage_path),
            endpoints=endpoints,
        )

    @app.errorhandler(413)
    def payload_too_large(_error):
        return jsonify(success=False, message="上传内容超过 8 GB 限制"), 413

    @app.errorhandler(404)
    def api_not_found(_error):
        # 后端路由统一走 RuoYi 响应格式，避免前端拿到 HTML 报错
        if request.path.startswith(("/algorithm", "/auth", "/system")):
            return jsonify(code=404, msg=f"接口不存在：{request.path}", data=None), 404
        return jsonify(success=False, message=f"接口不存在：{request.path}"), 404

    @app.errorhandler(Exception)
    def unhandled_error(error):
        # 数据库连接失败等异常：返回带明确提示的 JSON，而不是 HTML 500
        from pymysql.err import OperationalError
        from werkzeug.exceptions import HTTPException

        if isinstance(error, HTTPException):
            return error  # 404/405 等交给 Flask 原有处理
        app.logger.exception("未处理异常：%s", error)
        if isinstance(error, OperationalError):
            cfg = app.extensions.get("backend_db_config", {})
            detail = (
                f"无法连接数据库 {cfg.get('user')}@{cfg.get('host')}:{cfg.get('port')}/{cfg.get('database')}，"
                f"请检查 MySQL 服务、端口、防火墙与账号密码：{error}"
            )
            if request.path.startswith(("/algorithm", "/auth", "/system")):
                return jsonify(code=500, msg=detail, data=None), 500
            return jsonify(success=False, message=detail), 500
        if request.path.startswith(("/algorithm", "/auth", "/system")):
            return jsonify(code=500, msg=f"服务内部错误：{error}", data=None), 500
        return jsonify(success=False, message=f"服务内部错误：{error}"), 500

    return app


# --------------------------------------------------------------------------- #
# 启动参数
# --------------------------------------------------------------------------- #
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="算法 Python 统一服务（YOLO 推理 + GSAM 预标注）")
    parser.add_argument(
        "--host",
        default=os.environ.get("ALGORITHM_SERVICE_HOST", DEFAULT_HOST),
        help="监听地址，默认 127.0.0.1（服务器部署用 0.0.0.0）",
    )
    parser.add_argument(
        "--port",
        default=int(os.environ.get("ALGORITHM_SERVICE_PORT", DEFAULT_PORT)),
        type=int,
        help="监听端口，默认 8080（须与前端 Vite proxy / nginx 的转发目标一致）",
    )
    parser.add_argument("--gsam-dir", default=str(DEFAULT_GSAM_DIR), help="GSAM 实现目录（gsam_core.py 所在目录）")
    parser.add_argument("--yolo-dir", default=str(DEFAULT_YOLO_DIR), help="YOLO 实现目录（yolo_onnx.py 所在目录）")
    parser.add_argument(
        "--storage-path",
        default=str(DEFAULT_STORAGE_PATH),
        help="模型存储目录（<模型ID>/<批次>/weights/best.pt|best.onnx），默认 server/data/algorithm-models",
    )
    parser.add_argument("--model", action="append", default=[], help="默认推理权重（可重复，.pt 会自动找同名 .onnx）")
    parser.add_argument("--models-file", default=None, help="默认 models.json（Java 结构：id/name/weights/labelIds）")
    parser.add_argument("--device", default="auto", help="两个引擎共用的推理设备：auto/cpu/cuda，默认 auto")
    parser.add_argument("--gsam-device", default=None, help="单独覆盖 GSAM 设备（默认跟随 --device）")
    parser.add_argument("--yolo-device", default=None, help="单独覆盖 YOLO 设备（默认跟随 --device）")
    parser.add_argument("--confidence", default=0.25, type=float, help="YOLO 默认置信度，默认 0.25")
    parser.add_argument("--iou", default=0.7, type=float, help="YOLO 默认 NMS IoU，默认 0.7")
    parser.add_argument("--imgsz", default=640, type=int, help="YOLO 默认推理尺寸，默认 640")
    parser.add_argument("--overlap", default=0.7, type=float, help="YOLO 跨模型重叠去重阈值，默认 0.7")
    parser.add_argument("--center-dist", default=50.0, type=float, help="YOLO 跨模型中心距离去重阈值（像素），默认 50")
    parser.add_argument("--box-threshold", default=0.25, type=float, help="GSAM 检测置信度默认值，默认 0.25")
    parser.add_argument("--text-threshold", default=0.25, type=float, help="GSAM 文本匹配阈值默认值，默认 0.25")
    parser.add_argument("--max-points", default=64, type=int, help="GSAM 边缘点数上限默认值，默认 64")
    parser.add_argument("--use-sam", action="store_true", default=False, help="GSAM 启用 SAM 分割输出轮廓点")
    parser.add_argument(
        "--preload",
        default="",
        help="启动时预加载引擎（yolo,gsam，逗号分隔，或 all）；默认按需加载，首次请求时初始化",
    )
    parser.add_argument(
        "--no-legacy-aliases",
        action="store_true",
        help="不注册无前缀的历史路径（/api/infer、/api/preannotate 等），只暴露 /api/yolo、/api/gsam、/api/dedup",
    )
    parser.add_argument("--dedup-hash-type", default="phash", help="去重哈希算法：phash/dhash/ahash/whash/exact，默认 phash")
    parser.add_argument("--dedup-threshold", default=8, type=int, help="去重汉明距离阈值，默认 8")
    parser.add_argument("--dedup-index-type", default="multi_index", help="去重索引：multi_index/bktree，默认 multi_index")
    parser.add_argument("--quality-threshold", default=50.0, type=float, help="BRISQUE 质量阈值，高于此值判为低质量，默认 50")
    return parser.parse_args(argv)


def build_state(args: argparse.Namespace) -> ServiceState:
    yolo_dir = Path(args.yolo_dir)
    default_specs = []
    if args.models_file:
        default_specs.extend(load_models_file(args.models_file, yolo_dir))
    for path in args.model:
        default_specs.append(build_model_spec(path, yolo_dir))

    yolo = YoloSettings(
        directory=yolo_dir,
        storage_path=Path(args.storage_path),
        device=args.yolo_device or args.device,
        confidence=args.confidence,
        iou=args.iou,
        imgsz=args.imgsz,
        overlap=args.overlap,
        center_dist=args.center_dist,
        default_specs=default_specs,
    )
    gsam = GsamEngineHolder(
        GsamSettings(
            directory=Path(args.gsam_dir),
            device=args.gsam_device or args.device,
            use_sam=args.use_sam,
        )
    )
    return ServiceState(
        yolo=yolo,
        gsam=gsam,
        gsam_defaults=GsamDefaults(
            box_threshold=args.box_threshold,
            text_threshold=args.text_threshold,
            max_points=args.max_points,
        ),
        dedup=DedupSettings(
            hash_type=args.dedup_hash_type,
            threshold=args.dedup_threshold,
            index_type=args.dedup_index_type,
        ),
        quality=QualitySettings(threshold=args.quality_threshold),
    )


def preload_engines(state: ServiceState, wanted: str) -> None:
    names = [item.strip().lower() for item in wanted.split(",") if item.strip()]
    unknown = [name for name in names if name not in {"yolo", "gsam", "all"}]
    if unknown:
        raise SystemExit(f"未知的 --preload 取值：{', '.join(unknown)}（可选 yolo/gsam/all）")
    if "yolo" in names or "all" in names:
        module = import_yolo_onnx(state.yolo.directory)
        print(f"[YOLO] 引擎就绪，已缓存模型 {module.loaded_model_count()} 个", flush=True)
    if "gsam" in names or "all" in names:
        print("[GSAM] 正在加载模型 ...", flush=True)
        started = time.time()
        engine = state.gsam.ensure_loaded()
        print(f"[GSAM] 模型加载完成，设备={engine.device}，耗时 {time.time() - started:.1f}s", flush=True)


def create_app_from_env() -> Flask:
    """无参 WSGI 工厂，供 gunicorn/waitress 使用。

    所有配置走与命令行相同的环境变量（ALGORITHM_SERVICE_HOST / GSAM_SERVICE_URL 等由
    parse_args 读取的环境变量提供；WSGI 容器只关心构造出的 app，host/port 由容器参数决定）。
    用法：``gunicorn -w 1 -b 0.0.0.0:8080 'python_service.app:create_app_from_env()'``
    """
    args = parse_args([])
    state = build_state(args)
    return create_app(state, legacy_aliases=not args.no_legacy_aliases)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    legacy_aliases = not args.no_legacy_aliases
    state = build_state(args)
    app = create_app(state, legacy_aliases=legacy_aliases)

    if args.preload:
        try:
            preload_engines(state, args.preload)
        except EngineUnavailable as exc:
            raise SystemExit(f"[preload] {exc}") from exc

    print(f"[算法服务] 已启动：http://{args.host}:{args.port}", flush=True)
    print(f"[算法服务] 模型目录：{state.yolo.storage_path}", flush=True)
    print(
        "[算法服务] 接口：/"
        " | /api/health"
        " | /api/yolo/{health,models,infer,infer-upload,preannotate,preannotate-zip,export}"
        " | /api/gsam/{health,preannotate,preannotate-zip}"
        " | /api/dedup/{health,detect}"
        " | /api/quality/{health,detect}",
        flush=True,
    )
    if legacy_aliases:
        print(
            "[算法服务] 兼容旧路径：/api/models、/api/infer、/api/infer-upload、/api/export、"
            "/api/preannotate、/api/preannotate-zip",
            flush=True,
        )
    app.run(host=args.host, port=args.port, threaded=True)


if __name__ == "__main__":
    main(sys.argv[1:])
