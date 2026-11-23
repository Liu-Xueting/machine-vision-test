"""引擎装配层：把 ``gsam_cpu`` 与 ``server/yolo`` 的现有实现接入同一进程。

设计要点：

* **单一实现来源**：不复制 ``gsam_core.py`` / ``yolo_onnx.py`` / ``yolo_export.py``，
  通过 sys.path 注入后按需导入，训练/推理 CLI（``yolo_train.py`` / ``yolo_infer.py``）继续可用。
* **按需加载**：两个引擎都延迟导入/加载。服务器上只装了 YOLO 依赖时服务仍可启动，
  访问 GSAM 接口会返回 503 并说明缺少什么，反之亦然。
* **线程安全**：GSAM 引擎构造/加载加锁（与原 ``gsam_service.py`` 启动即加载的行为等价）。
"""

from __future__ import annotations

import importlib
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
REPO_ROOT = BASE_DIR.parent

# 统一服务部署目录为 ``python_service/``，引擎实现作为其子目录（gsam_cpu/、yolo/）存放。
DEFAULT_GSAM_DIR = BASE_DIR / "gsam_cpu"
DEFAULT_YOLO_DIR = BASE_DIR / "yolo"
DEFAULT_STORAGE_PATH = REPO_ROOT / "server" / "data" / "algorithm-models"


class EngineUnavailable(RuntimeError):
    """引擎依赖缺失或初始化失败；路由层统一映射为 HTTP 503。"""


def _ensure_sys_path(directory: str | Path) -> None:
    resolved = str(Path(directory).resolve())
    if resolved not in sys.path:
        sys.path.insert(0, resolved)


def _import_module(name: str, directory: str | Path, label: str) -> ModuleType:
    _ensure_sys_path(directory)
    try:
        return importlib.import_module(name)
    except Exception as exc:  # noqa: BLE001 - 依赖缺失/版本冲突都归一为引擎不可用
        raise EngineUnavailable(f"{label} 引擎不可用（{directory}）：{exc}") from exc


def import_yolo_onnx(yolo_dir: str | Path) -> ModuleType:
    return _import_module("yolo_onnx", yolo_dir, "YOLO")


def import_yolo_export(yolo_dir: str | Path) -> ModuleType:
    return _import_module("yolo_export", yolo_dir, "YOLO 导出")


def import_gsam_core(gsam_dir: str | Path) -> ModuleType:
    return _import_module("gsam_core", gsam_dir, "GSAM")


# --------------------------------------------------------------------------- #
# 配置对象
# --------------------------------------------------------------------------- #
@dataclass
class YoloSettings:
    """YOLO 推理服务的运行配置（字段与原 ``yolo_service.py`` 的 config dict 对应）。"""

    directory: Path = DEFAULT_YOLO_DIR
    storage_path: Path = DEFAULT_STORAGE_PATH
    device: str = "auto"
    confidence: float = 0.25
    iou: float = 0.7
    imgsz: int | None = 640
    overlap: float = 0.7
    center_dist: float = 50.0
    default_specs: list[Any] = field(default_factory=list)


@dataclass
class GsamSettings:
    """GSAM 引擎配置；dino/sam 路径为空时按 ``gsam_dir`` 下的约定目录推导。"""

    directory: Path = DEFAULT_GSAM_DIR
    device: str = "auto"
    use_sam: bool = False
    dino_config: Path | None = None
    dino_weights: Path | None = None
    sam_checkpoint: Path | None = None

    def resolved(self) -> "GsamSettings":
        directory = Path(self.directory)
        return GsamSettings(
            directory=directory,
            device=self.device,
            use_sam=self.use_sam,
            dino_config=Path(self.dino_config) if self.dino_config else directory / "config" / "groundingdino_swint_ogc.py",
            dino_weights=Path(self.dino_weights) if self.dino_weights else directory / "weights" / "groundingdino_swint_ogc.pth",
            sam_checkpoint=Path(self.sam_checkpoint) if self.sam_checkpoint else directory / "weights" / "sam_vit_b_01ec64.pth",
        )


@dataclass
class GsamDefaults:
    """请求未显式传参时使用的默认阈值。"""

    box_threshold: float = 0.25
    text_threshold: float = 0.25
    max_points: int = 64


@dataclass
class DedupSettings:
    """图片去重默认参数（visualdedup）。"""

    hash_type: str = "phash"
    threshold: int = 8
    index_type: str = "multi_index"


@dataclass
class QualitySettings:
    """图片质量筛选默认参数（BRISQUE）。"""

    threshold: float = 50.0


@dataclass
class ServiceState:
    """挂在 ``app.extensions`` 上的共享状态，供各蓝图读取。"""

    yolo: YoloSettings
    gsam: "GsamEngineHolder"
    gsam_defaults: GsamDefaults
    dedup: DedupSettings = field(default_factory=DedupSettings)
    quality: QualitySettings = field(default_factory=QualitySettings)


# --------------------------------------------------------------------------- #
# GSAM 引擎（延迟加载）
# --------------------------------------------------------------------------- #
class GsamEngineHolder:
    """封装 ``gsam_core.GsamEngine``：首次请求时导入依赖并加载权重。"""

    def __init__(self, settings: GsamSettings) -> None:
        self.settings = settings.resolved()
        self._lock = threading.Lock()
        self._engine: Any = None

    @property
    def loaded(self) -> bool:
        return self._engine is not None

    def ensure_loaded(self) -> Any:
        engine = self._engine
        if engine is not None:
            return engine
        with self._lock:
            if self._engine is None:
                core = import_gsam_core(self.settings.directory)
                try:
                    engine = core.GsamEngine(
                        dino_config=str(self.settings.dino_config),
                        dino_weights=str(self.settings.dino_weights),
                        sam_checkpoint=str(self.settings.sam_checkpoint),
                        device=self.settings.device,
                        use_sam=self.settings.use_sam,
                    )
                    engine.load()
                except EngineUnavailable:
                    raise
                except Exception as exc:  # noqa: BLE001
                    raise EngineUnavailable(f"GSAM 模型加载失败：{exc}") from exc
                self._engine = engine
            return self._engine

    def preannotate(self, **kwargs: Any) -> dict[str, Any]:
        return self.ensure_loaded().preannotate(**kwargs)

    def status(self, probe: bool = True) -> dict[str, Any]:
        """健康检查用的状态摘要；``probe=True`` 时只验证依赖可导入，不加载权重。"""
        status: dict[str, Any] = {
            "available": False,
            "loaded": self._engine is not None,
            "device": self.settings.device,
            "useSam": self.settings.use_sam,
            "engineDir": str(self.settings.directory),
        }
        if self._engine is not None:
            status["available"] = True
            status["device"] = self._engine.device
            return status
        if not probe:
            return status
        try:
            core = import_gsam_core(self.settings.directory)
            status["available"] = True
            status["device"] = core.resolve_device(self.settings.device)
        except Exception as exc:  # noqa: BLE001
            status["error"] = str(exc)
        return status


# --------------------------------------------------------------------------- #
# YOLO 状态摘要
# --------------------------------------------------------------------------- #
def yolo_status(settings: YoloSettings) -> dict[str, Any]:
    """健康检查用的 YOLO 状态；不加载任何权重，只统计已缓存模型。"""
    from .yolo_models import model_descriptors  # 延迟导入，避免循环依赖

    status: dict[str, Any] = {
        "available": False,
        "loadedModels": 0,
        "device": settings.device,
        "storagePath": str(settings.storage_path),
        "engineDir": str(settings.directory),
        "defaultModels": model_descriptors(settings.default_specs),
    }
    try:
        module = import_yolo_onnx(settings.directory)
    except EngineUnavailable as exc:
        status["error"] = str(exc)
        return status
    status["available"] = True
    status["loadedModels"] = module.loaded_model_count()
    try:
        status["device"] = module.describe_providers(module.resolve_providers(settings.device))
    except Exception:  # noqa: BLE001 - 设备探测失败不影响健康检查其余字段
        pass
    return status
