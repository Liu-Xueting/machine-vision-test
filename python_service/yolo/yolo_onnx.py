"""YOLO ONNX 推理核心：预处理（letterbox）-> ONNX 推理 -> 后处理（解码/NMS/过滤）。

设计目标：
- 与 `yolo_infer.py`（Java 后端调用的脚本）以及新增的 Flask 服务共用同一套推理逻辑；
- 输入的 frame 为 OpenCV BGR ndarray（图片、视频帧均可），输出归一化 cxcywh 检测结果；
- 权重为 `.pt` 时优先使用同目录同名 `.onnx`（训练后由 `train.py` / `yolo_train.py` 导出），
  ONNX 不存在或不可用时自动回退到 ultralytics 的 PyTorch 推理，保证旧流程不中断。

坐标约定：
- 原始图片/帧：像素坐标（BGR），宽高取自 ndarray；
- 服务/Java 输出：归一化 cxcywh（0~1），字段为 centerX / centerY / boxWidth / boxHeight / confidence。
"""

from __future__ import annotations

import ast
import base64
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import cv2
import numpy as np

DEFAULT_IMGSZ = 640
DEFAULT_CONFIDENCE = 0.25
DEFAULT_IOU = 0.5
# 多个激活模型按模型并行推理的默认并发度（可用环境变量 YOLO_INFER_WORKERS 覆盖）
DEFAULT_INFER_WORKERS = 4

_CUDA_AVAILABLE: bool | None = None


def cuda_available() -> bool:
    """当前 Python 环境是否能用 CUDA（结果缓存，避免每帧探测）。"""
    global _CUDA_AVAILABLE
    if _CUDA_AVAILABLE is None:
        try:
            import torch

            _CUDA_AVAILABLE = bool(torch.cuda.is_available())
        except Exception:  # noqa: BLE001 - 没有 torch 时按 CPU 处理
            _CUDA_AVAILABLE = False
    return _CUDA_AVAILABLE


def _env_flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _prefer_onnx_default() -> bool | None:
    """推理后端默认值：None = 按设备自动选择（有 CUDA 用 .pt+FP16，否则优先 .onnx）。

    环境变量 ``YOLO_PREFER_ONNX=1/0`` 可强制指定；模型配置里的 ``preferOnnx`` 优先级更高。
    """
    flag = os.environ.get("YOLO_PREFER_ONNX", "").strip().lower()
    if flag:
        return flag in {"1", "true", "yes", "on"}
    return None
# 与算法参考实现 config.yaml 的 algorithm.filter_overlap / filter_center_dist_threshold 对齐
DEFAULT_FILTER_OVERLAP = 0.7
DEFAULT_FILTER_CENTER_DIST = 50.0
MAX_IMAGE_BYTES = 50 * 1024 * 1024
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")


# --------------------------------------------------------------------------- #
# 图片 / JSON 辅助
# --------------------------------------------------------------------------- #
def decode_image_bytes(data: bytes) -> np.ndarray:
    """图片字节 -> BGR ndarray（先 imdecode，兼容 Windows 非 ASCII 路径）。"""
    if not data:
        raise ValueError("图片内容为空")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("图片不能超过 50 MB")
    buffer = np.frombuffer(data, dtype=np.uint8)
    image = cv2.imdecode(buffer, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("图片解码失败，请确认格式为 JPG/JPEG/PNG/BMP/WEBP/TIF")
    return image


def load_image_file(path: str | Path) -> np.ndarray:
    file_path = Path(path)
    if not file_path.is_file():
        raise ValueError(f"图片文件不存在：{path}")
    return decode_image_bytes(file_path.read_bytes())


def decode_base64_image(payload: str) -> np.ndarray:
    """base64 字符串（允许带 data URL 前缀）-> BGR ndarray。"""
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
    return decode_image_bytes(data)


def _parse_names(raw: str | None) -> list[str] | None:
    """解析 ONNX 元数据里的 names（Ultralytics 写的是 Python dict 字面量，也可能是 JSON）。"""
    if not raw:
        return None
    value: Any = None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        try:
            value = ast.literal_eval(raw)
        except (TypeError, ValueError, SyntaxError):
            return None
    if isinstance(value, dict):
        try:
            keys = sorted(value, key=lambda item: int(item))
        except (TypeError, ValueError):
            keys = sorted(value)
        return [str(value[key]) for key in keys]
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return None


def _parse_imgsz(raw: Any) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return int(raw)
    text = str(raw).strip()
    if not text:
        return None
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        try:
            value = ast.literal_eval(text)
        except (TypeError, ValueError, SyntaxError):
            value = text
    if isinstance(value, (list, tuple)) and value:
        try:
            return int(value[-1])
        except (TypeError, ValueError):
            return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# 模型配置
# --------------------------------------------------------------------------- #
@dataclass
class ModelSpec:
    """一个模型条目；兼容 Java 生成的 models.json（id/name/weights/labelIds）。"""

    id: Any = None
    name: str = ""
    weights: str = ""
    label_ids: list[Any] = field(default_factory=list)
    class_names: list[str] | None = None
    threshold: float | None = None
    iou: float | None = None
    imgsz: int | None = None
    onnx: str | None = None
    # None = 按设备自动（CUDA 用 .pt+FP16，CPU 优先 .onnx）；True/False 强制指定
    prefer_onnx: bool | None = field(default_factory=_prefer_onnx_default)

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> "ModelSpec":
        if not isinstance(config, dict):
            raise ValueError("models 中的每一项必须是 JSON 对象")
        weights = config.get("weights") or config.get("modelPath") or config.get("path") or ""
        if not isinstance(weights, str) or not weights.strip():
            raise ValueError("模型配置缺少 weights 路径")
        raw_labels = config.get("labelIds")
        label_ids: list[Any] = []
        if isinstance(raw_labels, list):
            label_ids = list(raw_labels)
        elif raw_labels is not None:
            raise ValueError("labelIds 必须是数组")
        names = config.get("classNames") or config.get("names") or config.get("classes")
        if isinstance(names, dict):
            names = [names[key] for key in sorted(names, key=lambda item: int(item))]
        if names is not None and not isinstance(names, list):
            raise ValueError("classNames 必须是数组")
        return cls(
            id=config.get("id"),
            name=str(config.get("name") or config.get("modelName") or ""),
            weights=weights.strip(),
            label_ids=label_ids,
            class_names=[str(item) for item in names] if names else None,
            threshold=_optional_float(config.get("threshold") or config.get("confidence")),
            iou=_optional_float(config.get("iou") or config.get("nmsIou")),
            imgsz=_optional_int(config.get("imgsz")),
            onnx=config.get("onnx"),
            prefer_onnx=_optional_bool(config.get("preferOnnx"), default=_prefer_onnx_default()),
        )


def _optional_bool(value: Any, default: bool | None = False) -> bool | None:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def _optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"无效的数值参数：{value}") from exc


def _optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"无效的整数参数：{value}") from exc


# --------------------------------------------------------------------------- #
# 预处理
# --------------------------------------------------------------------------- #
@dataclass
class LetterboxInfo:
    ratio: float
    pad_x: float
    pad_y: float
    input_size: int


def letterbox(image: np.ndarray, imgsz: int = DEFAULT_IMGSZ, color: int = 114) -> tuple[np.ndarray, LetterboxInfo]:
    """等比例缩放 + 居中灰边填充到 imgsz×imgsz（与 ultralytics 预处理一致）。"""
    if image is None or image.size == 0:
        raise ValueError("帧内容为空")
    height, width = image.shape[:2]
    if height <= 0 or width <= 0:
        raise ValueError("帧尺寸无效")
    imgsz = int(imgsz)
    if imgsz < 32:
        raise ValueError("imgsz 必须 >= 32")
    ratio = min(imgsz / height, imgsz / width)
    new_width, new_height = int(round(width * ratio)), int(round(height * ratio))
    resized = cv2.resize(image, (max(new_width, 1), max(new_height, 1)), interpolation=cv2.INTER_LINEAR)
    pad_w = (imgsz - resized.shape[1]) / 2
    pad_h = (imgsz - resized.shape[0]) / 2
    top, bottom = int(round(pad_h - 0.1)), int(round(pad_h + 0.1))
    left, right = int(round(pad_w - 0.1)), int(round(pad_w + 0.1))
    padded = cv2.copyMakeBorder(resized, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(color, color, color))
    if padded.shape[0] != imgsz or padded.shape[1] != imgsz:
        padded = cv2.resize(padded, (imgsz, imgsz), interpolation=cv2.INTER_LINEAR)
    return padded, LetterboxInfo(ratio=ratio, pad_x=float(left), pad_y=float(top), input_size=imgsz)


def preprocess(image: np.ndarray, imgsz: int = DEFAULT_IMGSZ, half: bool = False) -> tuple[np.ndarray, LetterboxInfo]:
    """BGR frame -> NCHW RGB float32/float16 张量（未归一化以外的后续运算在 decode 完成）。"""
    padded, info = letterbox(image, imgsz)
    rgb = cv2.cvtColor(padded, cv2.COLOR_BGR2RGB)
    tensor = rgb.transpose(2, 0, 1)[None]
    tensor = tensor.astype(np.float16 if half else np.float32) / np.float32(255.0)
    return np.ascontiguousarray(tensor), info


# --------------------------------------------------------------------------- #
# 后处理
# --------------------------------------------------------------------------- #
def xywh2xyxy(boxes: np.ndarray) -> np.ndarray:
    converted = np.empty_like(boxes)
    converted[:, 0] = boxes[:, 0] - boxes[:, 2] / 2
    converted[:, 1] = boxes[:, 1] - boxes[:, 3] / 2
    converted[:, 2] = boxes[:, 0] + boxes[:, 2] / 2
    converted[:, 3] = boxes[:, 1] + boxes[:, 3] / 2
    return converted


def nms(boxes: np.ndarray, scores: np.ndarray, classes: np.ndarray, iou_threshold: float = DEFAULT_IOU) -> np.ndarray:
    """按类别分组的贪心 NMS，返回保留索引（按置信度从高到低）。"""
    if len(boxes) == 0:
        return np.empty((0,), dtype=np.int64)
    keep: list[int] = []
    for class_index in np.unique(classes):
        indices = np.where(classes == class_index)[0]
        order = indices[np.argsort(scores[indices])[::-1]]
        while order.size:
            current = int(order[0])
            keep.append(current)
            if order.size == 1:
                break
            rest = order[1:]
            xx1 = np.maximum(boxes[current, 0], boxes[rest, 0])
            yy1 = np.maximum(boxes[current, 1], boxes[rest, 1])
            xx2 = np.minimum(boxes[current, 2], boxes[rest, 2])
            yy2 = np.minimum(boxes[current, 3], boxes[rest, 3])
            inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
            area_current = max((boxes[current, 2] - boxes[current, 0]) * (boxes[current, 3] - boxes[current, 1]), 1e-9)
            area_rest = np.clip(boxes[rest, 2] - boxes[rest, 0], 0, None) * np.clip(
                boxes[rest, 3] - boxes[rest, 1], 0, None
            )
            union = area_current + area_rest - inter
            iou = inter / np.clip(union, 1e-9, None)
            order = rest[iou <= iou_threshold]
    return np.asarray(sorted(keep, key=lambda item: scores[item], reverse=True), dtype=np.int64)


@dataclass
class Detection:
    """单条检测结果（像素坐标 + 归一化辅助）。"""

    model_id: Any = None
    model_name: str = ""
    class_index: int = 0
    class_name: str = ""
    label_id: Any = None
    confidence: float = 0.0
    x1: float = 0.0
    y1: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    image_width: int = 1
    image_height: int = 1

    @property
    def center_x(self) -> float:
        return (self.x1 + self.x2) / (2 * self.image_width)

    @property
    def center_y(self) -> float:
        return (self.y1 + self.y2) / (2 * self.image_height)

    @property
    def box_width(self) -> float:
        return (self.x2 - self.x1) / self.image_width

    @property
    def box_height(self) -> float:
        return (self.y2 - self.y1) / self.image_height

    @property
    def label_key(self) -> tuple[Any, ...]:
        return ("label", self.label_id) if self.label_id is not None else ("class", self.class_name or self.class_index)

    def to_normalized(self, include_extra: bool = True) -> dict[str, Any]:
        """Java / 前端使用的归一化 cxcywh 结果。"""
        values: dict[str, Any] = {
            "centerX": _round(self.center_x),
            "centerY": _round(self.center_y),
            "boxWidth": _round(self.box_width),
            "boxHeight": _round(self.box_height),
            "confidence": _round(self.confidence),
        }
        if include_extra:
            values.update(
                {
                    "modelId": self.model_id,
                    "modelName": self.model_name,
                    "classIndex": self.class_index,
                    "className": self.class_name,
                    "labelId": self.label_id,
                    "box": dict(values),
                    "pixelBox": {
                        "left": _round(self.x1, 2),
                        "top": _round(self.y1, 2),
                        "right": _round(self.x2, 2),
                        "bottom": _round(self.y2, 2),
                    },
                }
            )
        return values


def _round(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def _looks_like_nms_output(output: np.ndarray) -> bool:
    """判断导出时内嵌了 NMS：shape (N,6) 且列语义为 x1y1x2y2,conf,cls。"""
    if output.ndim != 2 or output.shape[1] != 6 or output.shape[0] <= output.shape[1]:
        return False
    confidence = output[:, 4]
    classes = output[:, 5]
    if np.any(~np.isfinite(confidence)) or np.any(confidence < -1e-6) or np.any(confidence > 1 + 1e-6):
        return False
    if np.any(np.abs(classes - np.round(classes)) > 1e-3):
        return False
    if len(confidence) > 2 and np.any(np.diff(confidence) > 1e-4):
        return False
    return True


def decode_predictions(
    output: np.ndarray,
    info: LetterboxInfo,
    image_width: int,
    image_height: int,
    confidence: float,
    iou: float,
    class_names: list[str] | None,
    num_classes: int | None,
) -> list[tuple[int, float, np.ndarray]]:
    """原始 ONNX 输出 -> [(class_index, score, xyxy 像素框)]（已映射回原图）。"""
    if output is None:
        return []
    if isinstance(output, (list, tuple)):
        output = output[0]
    output = np.asarray(output)
    if output.ndim == 3:
        output = output[0]
    if output.ndim != 2:
        raise ValueError(f"不支持的 ONNX 输出维度：{output.shape}")

    embedded_nms = _looks_like_nms_output(output)
    if embedded_nms:
        candidates = output[output[:, 4] >= confidence]
        if candidates.size == 0:
            return []
        boxes = candidates[:, :4].astype(np.float32)
        scores = candidates[:, 4].astype(np.float32)
        classes = candidates[:, 5].astype(np.int64)
    else:
        if output.shape[0] < output.shape[1]:
            output = output.T
        columns = output.shape[1]
        if columns < 5:
            raise ValueError(f"ONNX 输出列数不足：{output.shape}")
        known_classes = num_classes or len(class_names or []) or None
        if known_classes and columns == known_classes + 5:
            objectness = output[:, 4:5]
            class_scores = output[:, 5:]
        else:
            objectness = None
            class_scores = output[:, 4:]
        best_scores = class_scores.max(axis=1)
        best_classes = class_scores.argmax(axis=1)
        if objectness is not None:
            best_scores = best_scores * objectness[:, 0]
        mask = best_scores >= confidence
        if not np.any(mask):
            return []
        boxes = output[mask, :4].astype(np.float32)
        boxes = xywh2xyxy(boxes)
        scores = best_scores[mask].astype(np.float32)
        classes = best_classes[mask].astype(np.int64)
        keep = nms(boxes, scores, classes, iou)
        boxes, scores, classes = boxes[keep], scores[keep], classes[keep]

    if len(boxes) == 0:
        return []
    # letterbox 反变换：去 padding -> 除缩放比例 -> 裁剪到原图
    boxes = boxes.copy()
    boxes[:, [0, 2]] = (boxes[:, [0, 2]] - info.pad_x) / info.ratio
    boxes[:, [1, 3]] = (boxes[:, [1, 3]] - info.pad_y) / info.ratio
    boxes[:, [0, 2]] = np.clip(boxes[:, [0, 2]], 0, image_width)
    boxes[:, [1, 3]] = np.clip(boxes[:, [1, 3]], 0, image_height)

    results: list[tuple[int, float, np.ndarray]] = []
    for box, score, class_index in zip(boxes, scores, classes):
        x1, y1, x2, y2 = (float(value) for value in box)
        if x2 - x1 < 1e-3 or y2 - y1 < 1e-3:
            continue
        results.append((int(class_index), float(score), np.array([x1, y1, x2, y2], dtype=np.float32)))
    return results


def filter_detections(
    detections: Sequence[Detection],
    overlap: float = DEFAULT_FILTER_OVERLAP,
    center_dist: float = DEFAULT_FILTER_CENTER_DIST,
    cross_model_only: bool = True,
) -> list[Detection]:
    """跨模型去重：同类目标中，重叠率过高或中心距离过近的只保留置信度最高的一条。

    重叠率 = 交集 / 两框中较小面积（与参考实现 filter_overlap 语义一致）；
    中心距离使用像素单位（参考实现 filter_center_dist_threshold=50）。
    """
    kept: list[Detection] = []
    for detection in sorted(detections, key=lambda item: item.confidence, reverse=True):
        duplicate = False
        for other in kept:
            if cross_model_only and detection.model_id == other.model_id:
                continue
            if detection.label_key != other.label_key:
                continue
            inter_w = max(0.0, min(detection.x2, other.x2) - max(detection.x1, other.x1))
            inter_h = max(0.0, min(detection.y2, other.y2) - max(detection.y1, other.y1))
            intersection = inter_w * inter_h
            area_a = max((detection.x2 - detection.x1) * (detection.y2 - detection.y1), 1e-9)
            area_b = max((other.x2 - other.x1) * (other.y2 - other.y1), 1e-9)
            ratio = intersection / min(area_a, area_b)
            distance = float(
                np.hypot(
                    (detection.center_x - other.center_x) * detection.image_width,
                    (detection.center_y - other.center_y) * detection.image_height,
                )
            )
            if ratio >= overlap or distance <= center_dist:
                duplicate = True
                break
        if not duplicate:
            kept.append(detection)
    return kept


# --------------------------------------------------------------------------- #
# ONNX 会话
# --------------------------------------------------------------------------- #
_SESSION_CACHE: dict[tuple[str, int, str, int, int], "OnnxYoloModel"] = {}
_SESSION_LOCK = threading.Lock()


def file_version(path: Path) -> tuple[int, int]:
    """模型文件版本标记（mtime 纳秒 + 字节大小）。

    训练会覆盖场景目录下同名 best.pt / best.onnx，缓存键必须带版本号，
    否则推理服务会一直用内存里的旧模型（表现为重训后仍返回旧结果）。
    """
    stat = path.stat()
    return int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))), int(stat.st_size)


def resolve_providers(device: str | None) -> list[str]:
    """auto/cpu/cuda/tensorrt -> onnxruntime providers 列表。"""
    try:
        import onnxruntime as ort
    except ImportError as exc:  # pragma: no cover - 运行环境缺依赖时给出明确提示
        raise RuntimeError("未安装 onnxruntime，请先执行 pip install onnxruntime") from exc

    available = set(ort.get_available_providers())
    text = (device or "auto").strip().lower()
    if text in {"cuda", "gpu", "gpuonnx"}:
        if "CUDAExecutionProvider" not in available:
            raise ValueError("指定使用 CUDA，但 onnxruntime 未安装 CUDAExecutionProvider")
        return ["CUDAExecutionProvider", "CPUExecutionProvider"]
    if text == "tensorrt":
        if "TensorrtExecutionProvider" not in available:
            raise ValueError("指定使用 TensorRT，但 onnxruntime 未安装 TensorrtExecutionProvider")
        return ["TensorrtExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider"]
    if text == "cpu":
        return ["CPUExecutionProvider"]
    providers = ["CPUExecutionProvider"]
    if "CUDAExecutionProvider" in available:
        providers.insert(0, "CUDAExecutionProvider")
    return providers


def describe_providers(providers: Sequence[str]) -> str:
    if "CUDAExecutionProvider" in providers:
        return "cuda"
    if "TensorrtExecutionProvider" in providers:
        return "tensorrt"
    return "cpu"


def resolve_onnx_path(spec: ModelSpec, device: str | None = None) -> Path | None:
    """选择实际使用的 ONNX 文件；.pt 权重会查找同目录同名 .onnx。

    ``spec.prefer_onnx`` 为 None 时按设备决定：CUDA 可用时用 .pt（GPU+FP16 更快），
    否则优先复用同目录 .onnx（CPU 上通常更快）。
    """
    if spec.onnx:
        explicit = Path(spec.onnx)
        return explicit if explicit.is_file() else None
    weights = Path(spec.weights)
    if weights.suffix.lower() == ".onnx":
        return weights if weights.is_file() else None
    prefer = spec.prefer_onnx
    if prefer is None:
        torch_device = resolve_torch_device(device)
        prefer = torch_device is None or torch_device == "cpu"
    if not prefer:
        return None
    candidate = weights.with_suffix(".onnx")
    return candidate if candidate.is_file() else None


class OnnxYoloModel:
    """单个 ONNX 模型的加载、推理与解码。实例按 (路径, imgsz, providers) 缓存复用。"""

    def __init__(self, onnx_path: str | Path, imgsz: int | None = None, device: str | None = "auto"):
        try:
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("未安装 onnxruntime，请先执行 pip install onnxruntime") from exc

        self.path = Path(onnx_path)
        if not self.path.is_file():
            raise FileNotFoundError(f"ONNX 模型不存在：{self.path}")
        self.providers = resolve_providers(device)

        metadata: dict[str, str] = {}
        session: Any = None
        error: Exception | None = None
        # 依次尝试：指定 providers -> CPU，兼容部分算子不支持 CUDA 的模型
        for providers in (self.providers, ["CPUExecutionProvider"]):
            try:
                options = ort.SessionOptions()
                options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                session = ort.InferenceSession(str(self.path), sess_options=options, providers=providers)
                self.providers = providers
                break
            except Exception as exc:  # noqa: BLE001
                error = exc
        if session is None:
            raise RuntimeError(f"加载 ONNX 模型失败：{error}")

        self.session = session
        self.device = describe_providers(self.providers)
        self.input = session.get_inputs()[0]
        self.input_name = self.input.name
        self.input_type = str(self.input.type)
        try:
            metadata = session.get_modelmeta().custom_metadata_map or {}
        except Exception:  # noqa: BLE001
            metadata = {}

        self.class_names = _parse_names(metadata.get("names"))
        self.num_classes = len(self.class_names) if self.class_names else None
        input_shape = list(self.input.shape)
        shape_imgsz = None
        if len(input_shape) == 4:
            candidates = [dim for dim in input_shape[2:] if isinstance(dim, int) and dim >= 32]
            if candidates:
                shape_imgsz = int(max(candidates))
        self.imgsz = int(imgsz or _parse_imgsz(metadata.get("imgsz")) or shape_imgsz or DEFAULT_IMGSZ)
        self.task = metadata.get("task", "detect")
        self.stride = metadata.get("stride")

    def predict(
        self,
        frame: np.ndarray,
        confidence: float = DEFAULT_CONFIDENCE,
        iou: float = DEFAULT_IOU,
        imgsz: int | None = None,
    ) -> list[tuple[int, float, np.ndarray]]:
        if frame is None or getattr(frame, "size", 0) == 0:
            raise ValueError("帧内容为空")
        height, width = frame.shape[:2]
        tensor, info = preprocess(frame, imgsz or self.imgsz, half="float16" in self.input_type)
        outputs = self.session.run(None, {self.input_name: tensor})
        if not outputs:
            return []
        return decode_predictions(
            outputs[0],
            info=info,
            image_width=width,
            image_height=height,
            confidence=confidence,
            iou=iou,
            class_names=self.class_names,
            num_classes=self.num_classes,
        )

    def class_name(self, class_index: int) -> str:
        if self.class_names and 0 <= class_index < len(self.class_names):
            return self.class_names[class_index]
        return f"class_{class_index}"


def get_onnx_model(onnx_path: str | Path, imgsz: int | None = None, device: str | None = "auto") -> OnnxYoloModel:
    path = Path(onnx_path).resolve()
    mtime, size = file_version(path)
    key = (str(path).lower(), int(imgsz or 0), (device or "auto").strip().lower(), mtime, size)
    with _SESSION_LOCK:
        model = _SESSION_CACHE.get(key)
        if model is None:
            # 同名权重被重新训练覆盖：丢弃该路径的旧版本会话，避免内存中堆积过期模型
            for stale in [k for k in _SESSION_CACHE if k[0] == key[0]]:
                _SESSION_CACHE.pop(stale, None)
            model = OnnxYoloModel(path, imgsz=imgsz, device=device)
            _SESSION_CACHE[key] = model
        return model


def loaded_model_count() -> int:
    with _SESSION_LOCK:
        return len(_SESSION_CACHE)


# --------------------------------------------------------------------------- #
# Ultralytics（PT）推理
# --------------------------------------------------------------------------- #
# 说明：ultralytics 当前版本并未对外提供多模型集成推理（`YOLO([a, b])` 不被接受，
# nn.tasks.Ensemble 只是未被任何调用点使用的遗留代码），且不同模型的类别集、标签映射、
# 阈值各不相同，按类下标合并会串标签。因此多模型仍按模型逐个推理：
#   * .pt 权重按路径缓存（不再每帧重复加载）；
#   * 每个模型一把锁，不同模型可以真正并行，同一模型不会被并发调用破坏内部 predictor 状态；
#   * GPU 上自动使用 CUDA + FP16。
_PT_CACHE: dict[str, Any] = {}
_PT_CACHE_LOCK = threading.Lock()
_PT_MODEL_LOCKS: dict[str, threading.Lock] = {}
_PT_MODEL_LOCKS_GUARD = threading.Lock()


def _pt_cache_key(weights: str | Path) -> str:
    path = Path(weights).resolve()
    try:
        mtime, size = file_version(path)
    except OSError:
        return str(path).lower()
    return f"{str(path).lower()}|{mtime}|{size}"


def _pt_model_lock(key: str) -> threading.Lock:
    with _PT_MODEL_LOCKS_GUARD:
        lock = _PT_MODEL_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PT_MODEL_LOCKS[key] = lock
        return lock


def _get_pt_model(weights: str) -> Any:
    from ultralytics import YOLO

    path = Path(weights)
    key = _pt_cache_key(path)
    with _PT_CACHE_LOCK:
        model = _PT_CACHE.get(key)
        if model is None:
            if not path.is_file():
                raise FileNotFoundError(f"模型权重不存在：{weights}")
            # 同一权重文件换了版本（重训覆盖）：清理旧模型对象，避免内存泄漏
            prefix = f"{str(path.resolve()).lower()}|"
            for stale in [k for k in _PT_CACHE if k.startswith(prefix) and k != key]:
                _PT_CACHE.pop(stale, None)
            model = YOLO(weights)
            _PT_CACHE[key] = model
        return model


def resolve_torch_device(device: str | None = "auto") -> str | None:
    """把服务配置的 device 映射为 ultralytics 的 device 参数（auto/cuda -> "0"）。"""
    text = (device or "auto").strip().lower()
    if text in {"", "auto", "gpu", "cuda"}:
        return "0" if cuda_available() else None
    if text.startswith("cuda:"):
        return text.split(":", 1)[1] or "0"
    return text


def _use_half(device: str | None) -> bool:
    torch_device = resolve_torch_device(device)
    return torch_device is not None and torch_device != "cpu"


def _precision_kwargs(device: str | None) -> dict[str, Any]:
    """GPU 上用 FP16 推理；8.4 起 `half` 改名为 `quantize`，按版本适配避免弃用告警。"""
    if not _use_half(device):
        return {}
    try:
        import ultralytics

        parts = str(ultralytics.__version__).split(".")
        if (int(parts[0]), int(parts[1])) >= (8, 4):
            return {"quantize": "fp16"}
    except Exception:  # noqa: BLE001 - 版本解析失败时退回旧参数名
        pass
    return {"half": True}


def describe_device(device: str | None = "auto") -> str:
    """报告实际推理设备（.pt 走 torch，有 CUDA 即 cuda）。"""
    torch_device = resolve_torch_device(device)
    if torch_device is None or torch_device == "cpu":
        return "cpu"
    return "cuda"


def _predict_with_ultralytics(
    spec: ModelSpec,
    frame: np.ndarray,
    confidence: float,
    iou: float,
    imgsz: int | None,
    device: str | None = "auto",
) -> list[Detection]:
    try:
        from ultralytics import YOLO  # noqa: F401
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("未安装 ultralytics，无法对 .pt 权重推理") from exc

    height, width = frame.shape[:2]
    model = _get_pt_model(spec.weights)
    lock = _pt_model_lock(_pt_cache_key(spec.weights))
    with lock:
        predict_kwargs: dict[str, Any] = {
            "source": frame,
            "conf": confidence,
            "iou": iou,
            "imgsz": int(imgsz or spec.imgsz or DEFAULT_IMGSZ),
            "device": resolve_torch_device(device),
            "verbose": False,
        }
        predict_kwargs.update(_precision_kwargs(device))
        results = model.predict(**predict_kwargs)
        # 立即取回结果，避免共享模型对象的 predictor 状态被并发调用覆盖
        boxes = [
            (
                result.boxes.xyxy.cpu().tolist(),
                result.boxes.cls.cpu().tolist(),
                result.boxes.conf.cpu().tolist(),
                result.names if isinstance(result.names, dict) else {},
            )
            for result in results
            if result.boxes is not None
        ]
    detections: list[Detection] = []
    for xyxy, classes, scores, names in boxes:
        for box, class_index, score in zip(xyxy, classes, scores):
            index = int(class_index)
            class_name = str(names.get(index, f"class_{index}"))
            label_id = spec.label_ids[index] if 0 <= index < len(spec.label_ids) else None
            x1, y1, x2, y2 = (float(value) for value in box)
            left, top = max(0.0, min(x1, x2)), max(0.0, min(y1, y2))
            right, bottom = min(float(width), max(x1, x2)), min(float(height), max(y1, y2))
            if right - left < 1e-3 or bottom - top < 1e-3:
                continue
            detections.append(
                Detection(
                    model_id=spec.id,
                    model_name=spec.name,
                    class_index=index,
                    class_name=class_name,
                    label_id=label_id,
                    confidence=float(score),
                    x1=left,
                    y1=top,
                    x2=right,
                    y2=bottom,
                    image_width=width,
                    image_height=height,
                )
            )
    return detections


# --------------------------------------------------------------------------- #
# 多模型并行调度
# --------------------------------------------------------------------------- #
_INFER_EXECUTOR: ThreadPoolExecutor | None = None
_INFER_EXECUTOR_SIZE = 0
_INFER_EXECUTOR_LOCK = threading.Lock()


def resolve_infer_workers(workers: int | None = None, model_count: int = 1, device: str | None = None) -> int:
    """并发度：显式参数 > 环境变量 YOLO_INFER_WORKERS > 默认值；不会超过模型数量。

    默认值按设备决定：GPU 上多个小模型并发能提升利用率（默认 4）；CPU 上单个模型前向
    已经占满核数，并发只会互相抢占，因此默认串行（1）。
    """
    if workers is None:
        raw = os.environ.get("YOLO_INFER_WORKERS", "").strip()
        if raw.isdigit():
            workers = int(raw)
        else:
            torch_device = resolve_torch_device(device)
            on_gpu = torch_device is not None and torch_device != "cpu"
            workers = DEFAULT_INFER_WORKERS if on_gpu else 1
    return max(1, min(int(workers), max(1, int(model_count))))


def _infer_executor(size: int) -> ThreadPoolExecutor:
    """复用线程池，避免每帧创建线程；需要更大并发时重建。"""
    global _INFER_EXECUTOR, _INFER_EXECUTOR_SIZE
    with _INFER_EXECUTOR_LOCK:
        if _INFER_EXECUTOR is None or _INFER_EXECUTOR_SIZE < size:
            if _INFER_EXECUTOR is not None:
                _INFER_EXECUTOR.shutdown(wait=False)
            _INFER_EXECUTOR = ThreadPoolExecutor(max_workers=size, thread_name_prefix="yolo-infer")
            _INFER_EXECUTOR_SIZE = size
        return _INFER_EXECUTOR


def _infer_one(
    spec: ModelSpec,
    frame: np.ndarray,
    confidence: float,
    iou: float,
    imgsz: int | None,
    device: str,
) -> list[Detection]:
    """单个模型推理：ONNX 会话只读、.pt 按模型加锁，因此可被不同线程并发调用。"""
    height, width = frame.shape[:2]
    spec_confidence = spec.threshold if spec.threshold is not None else confidence
    spec_iou = spec.iou if spec.iou is not None else iou
    onnx_path = resolve_onnx_path(spec, device)
    if onnx_path is None:
        weight_path = Path(spec.weights)
        if not weight_path.is_file():
            raise FileNotFoundError(f"模型权重不存在：{spec.weights}")
        return _predict_with_ultralytics(spec, frame, spec_confidence, spec_iou, spec.imgsz or imgsz, device)

    model = get_onnx_model(onnx_path, imgsz=spec.imgsz or imgsz, device=device)
    predictions = model.predict(
        frame,
        confidence=spec_confidence,
        iou=spec_iou,
        imgsz=spec.imgsz or imgsz,
    )
    class_names = spec.class_names or model.class_names
    detections: list[Detection] = []
    for class_index, score, box in predictions:
        if class_names and 0 <= class_index < len(class_names):
            class_name = str(class_names[class_index])
        else:
            class_name = model.class_name(class_index)
        label_id = spec.label_ids[class_index] if 0 <= class_index < len(spec.label_ids) else None
        x1, y1, x2, y2 = (float(value) for value in box)
        detections.append(
            Detection(
                model_id=spec.id,
                model_name=spec.name,
                class_index=class_index,
                class_name=class_name,
                label_id=label_id,
                confidence=score,
                x1=x1,
                y1=y1,
                x2=x2,
                y2=y2,
                image_width=width,
                image_height=height,
            )
        )
    return detections


# --------------------------------------------------------------------------- #
# 统一入口
# --------------------------------------------------------------------------- #
def normalize_label_id(value: Any) -> str:
    """统一 labelId 的字面形式：数字与数字字符串等价（1 / "1" / 1.0 都归一为 "1"）。"""
    if isinstance(value, bool):
        return str(value)
    text = str(value).strip()
    if text.isdigit():
        return str(int(text))
    try:
        number = float(text)
    except (TypeError, ValueError):
        return text
    return str(int(number)) if number.is_integer() else str(number)


def infer_frame(
    frame: np.ndarray,
    specs: Sequence[ModelSpec],
    confidence: float = DEFAULT_CONFIDENCE,
    iou: float = DEFAULT_IOU,
    imgsz: int | None = None,
    overlap: float = DEFAULT_FILTER_OVERLAP,
    center_dist: float = DEFAULT_FILTER_CENTER_DIST,
    cross_model_only: bool = True,
    device: str = "auto",
    workers: int | None = None,
    active_label_ids: Sequence[Any] | None = None,
) -> list[Detection]:
    """一帧图像 -> 多模型推理 -> 跨模型去重 -> 检测列表。

    ``active_label_ids``：只保留映射后 labelId 属于该集合的检测（场景化单模型时用于"只保留
    激活类别"）；为空/None 表示不过滤。

    多模型调度：GPU 上默认按模型并行（线程池，默认并发度 4）；CPU 上默认串行（单个模型的
    前向已经占满核数，并发只会互相抢占）。可用 ``workers`` 参数或环境变量
    ``YOLO_INFER_WORKERS`` 强制指定，上限为模型数量。不同模型互不阻塞；同一个模型内部串行，
    避免并发破坏 ultralytics predictor 状态。结果按模型顺序合并后统一去重，因此并行不改变
    输出内容与顺序。

    去重语义：只有 **同一个标签**（labelId 相同）且框重叠/中心距超阈值时，才在不同模型间
    保留置信度最高的一条；标签不同的检测（哪怕框完全重合）都会各自保留。
    """
    if not specs:
        raise ValueError("至少需要一个模型配置")
    if not 0 <= confidence <= 1:
        raise ValueError("confidence 必须在 0 到 1 之间")
    if not 0 <= iou <= 1:
        raise ValueError("iou 必须在 0 到 1 之间")
    if frame is None or getattr(frame, "size", 0) == 0:
        raise ValueError("帧内容为空")

    spec_list = list(specs)
    worker_count = resolve_infer_workers(workers, len(spec_list), device)
    if worker_count <= 1 or len(spec_list) == 1:
        groups = [_infer_one(spec, frame, confidence, iou, imgsz, device) for spec in spec_list]
    else:
        executor = _infer_executor(worker_count)
        futures = [
            executor.submit(_infer_one, spec, frame, confidence, iou, imgsz, device) for spec in spec_list
        ]
        groups = [future.result() for future in futures]

    detections = [detection for group in groups for detection in group]
    if active_label_ids:
        allowed = {normalize_label_id(value) for value in active_label_ids}
        detections = [
            detection
            for detection in detections
            if detection.label_id is not None and normalize_label_id(detection.label_id) in allowed
        ]
    # 单模型（场景化）时没有跨模型重复，NMS 已处理模型内部重复，直接返回，省掉 O(n^2) 去重
    if len(spec_list) == 1:
        return detections
    return filter_detections(detections, overlap=overlap, center_dist=center_dist, cross_model_only=cross_model_only)


def detections_to_java(detections: Sequence[Detection]) -> list[dict[str, Any]]:
    """输出 Java `YoloAlgorithmRuntimeServiceImpl` 期望的 detections.json 结构。

    原有字段（modelId/labelId/centerX/centerY/boxWidth/boxHeight/confidence）保持不变，
    额外附带 className（模型真实类别名），供 Java 在未配置标签映射时展示具体名称。
    """
    results: list[dict[str, Any]] = []
    for detection in detections:
        if detection.label_id is None:
            continue
        results.append(
            {
                "modelId": detection.model_id,
                "labelId": detection.label_id,
                "className": detection.class_name,
                "centerX": _round(detection.center_x),
                "centerY": _round(detection.center_y),
                "boxWidth": _round(detection.box_width),
                "boxHeight": _round(detection.box_height),
                "confidence": _round(detection.confidence),
            }
        )
    return results


def json_default(value: Any) -> Any:
    """json.dumps 的兜底转换（numpy 标量 / Path）。"""
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")
