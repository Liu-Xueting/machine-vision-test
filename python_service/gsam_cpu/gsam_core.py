"""GroundingDINO + SAM 预标注核心逻辑，供 HTTP 服务与脚本复用。

流程：GroundingDINO 文本提示检测 -> SAM 用检测框做分割 -> 从掩码提取外边缘轮廓点。
坐标输出只有归一化（0-1）一种形式，用于 YOLO 框、边缘轮廓点与前端缩放。
"""

from __future__ import annotations

import base64
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import torch
from PIL import Image

from groundingdino.datasets.transforms import Compose, Normalize, RandomResize, ToTensor
from groundingdino.util.inference import load_model, predict
from segment_anything import SamPredictor, sam_model_registry

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DINO_CONFIG = BASE_DIR / "config" / "groundingdino_swint_ogc.py"
DEFAULT_DINO_WEIGHTS = BASE_DIR / "weights" / "groundingdino_swint_ogc.pth"
DEFAULT_SAM_CHECKPOINT = BASE_DIR / "weights" / "sam_vit_b_01ec64.pth"

DEFAULT_BOX_THRESHOLD = 0.25
DEFAULT_TEXT_THRESHOLD = 0.25
DEFAULT_MAX_POINTS = 64
MAX_EDGE_POINTS = 1000
MIN_EDGE_POINTS = 3
MAX_IMAGE_BYTES = 50 * 1024 * 1024

# 与 groundingdino.util.inference.load_image 完全一致的预处理
_DINO_TRANSFORM = Compose(
    [
        RandomResize([800], max_size=1333),
        ToTensor(),
        Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
    ]
)


def resolve_device(device: str | None) -> str:
    """把 auto/cpu/cuda/mps 解析为实际可用设备；cuda 不可用时直接报错。"""
    text = (device or "auto").strip().lower()
    if text == "auto":
        return "cuda" if torch.cuda.is_available() else "cpu"
    if text == "mps":
        mps = getattr(torch.backends, "mps", None)
        if mps is None or not mps.is_available():
            raise ValueError("指定使用 MPS，但当前环境不可用")
        return "mps"
    if text.startswith("cuda"):
        if not torch.cuda.is_available():
            raise ValueError("指定使用 CUDA，但当前环境不可用（torch.cuda.is_available() 为 False）")
        return text
    if text == "cpu":
        return "cpu"
    raise ValueError(f"不支持的 device：{device}（可选 auto/cpu/cuda/mps）")


def decode_image(data: bytes) -> np.ndarray:
    """图片字节 -> BGR ndarray（imdecode 方式，兼容 Windows 中文路径读入的字节）。"""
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
    """本地图片路径 -> BGR ndarray（先读字节再解码，兼容非 ASCII 路径）。"""
    file_path = Path(path)
    if not file_path.is_file():
        raise ValueError(f"图片文件不存在：{path}")
    return decode_image(file_path.read_bytes())


def _simplify_contour(contour: np.ndarray, max_points: int) -> list[tuple[int, int]]:
    """外轮廓降采样到 max_points 个点以内（approxPolyDP 二分，均匀采样兜底）。"""
    max_points = max(int(max_points), MIN_EDGE_POINTS)
    source = contour.reshape(-1, 2)
    if len(source) <= max_points:
        candidates = source
    else:
        perimeter = cv2.arcLength(contour.reshape(-1, 1, 2), True)
        low, high = 0.0, max(float(perimeter), 1e-6)
        best: np.ndarray | None = None
        for _ in range(24):
            epsilon = (low + high) / 2
            approx = cv2.approxPolyDP(contour, epsilon, True).reshape(-1, 2)
            if len(approx) > max_points:
                low = epsilon
            else:
                best = approx
                high = epsilon
            if high - low < 1e-6:
                break
        if best is None or len(best) < MIN_EDGE_POINTS:
            step = max(1, len(source) // max_points)
            best = source[::step][:max_points]
        candidates = best
    if len(candidates) > max_points:
        step = max(1, len(candidates) // max_points)
        candidates = candidates[::step][:max_points]
    return [(int(x), int(y)) for x, y in candidates]


def extract_edge_points(mask: np.ndarray, max_points: int) -> list[tuple[int, int]]:
    """从 SAM 掩码提取面积最大连通域的边缘轮廓点（像素坐标）。"""
    mask_u8 = (mask.astype(np.uint8)) * 255
    contours, _ = cv2.findContours(mask_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return []
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) <= 0:
        return []
    return _simplify_contour(contour, max_points)


class GsamEngine:
    """封装 GroundingDINO 与 SAM 的预标注引擎（懒加载，推理串行）。"""

    def __init__(
        self,
        dino_config: str | Path = DEFAULT_DINO_CONFIG,
        dino_weights: str | Path = DEFAULT_DINO_WEIGHTS,
        sam_checkpoint: str | Path = DEFAULT_SAM_CHECKPOINT,
        device: str = "auto",
        use_sam: bool = False,
    ) -> None:
        self.dino_config = str(dino_config)
        self.dino_weights = str(dino_weights)
        self.sam_checkpoint = str(sam_checkpoint)
        self.device = resolve_device(device)
        self._use_sam = use_sam
        self._lock = threading.Lock()
        self._dino_model: Any = None
        self._sam_predictor: SamPredictor | None = None

    @property
    def loaded(self) -> bool:
        return self._dino_model is not None

    @property
    def use_sam(self) -> bool:
        return self._use_sam

    def _resolve_offline_config(self) -> Path:
        """离线加载 GroundingDINO 文本编码器（bert-base-uncased），全程不联网。

        GroundingDINO 通过 transformers.from_pretrained("bert-base-uncased") 加载文本编码器，
        离线环境会去 huggingface.co 下载而失败。解决办法（都在包内完成）：
          1. 复制 DINO 配置到临时文件，把 text_encoder_type 指向包内的 bert-base-uncased/ 目录；
          2. patch get_tokenlizer：从本地目录读 tokenizer / 用本地 config 构造空 BertModel。
        bert 的权重会被 DINO 的 checkpoint 覆盖（load_state_dict strict=False），因此这里
        用本地 config 构造空模型即可，无需 440MB 的 pytorch_model.bin。

        若包内没有 bert-base-uncased/config.json，则原样返回配置（联网环境/HF 缓存自行处理）。
        """
        config = Path(self.dino_config)
        bert_dir = BASE_DIR / "bert-base-uncased"
        if not (bert_dir / "config.json").is_file():
            return config

        # --- patch 文本编码器加载：本地 tokenizer + 本地 config 构造空 BertModel ---
        try:
            from groundingdino.util import get_tokenlizer as _gt
            from transformers import BertConfig, BertModel, BertTokenizer

            _bert_dir = str(bert_dir.resolve())

            def _local_tokenizer(text_encoder_type):
                return BertTokenizer.from_pretrained(_bert_dir, local_files_only=True)

            def _local_lm(text_encoder_type):
                # 用本地 config 构造空模型；权重随后被 DINO checkpoint 覆盖
                cfg = BertConfig.from_pretrained(_bert_dir, local_files_only=True)
                return BertModel(cfg)

            _gt.get_tokenlizer = _local_tokenizer
            _gt.get_pretrained_language_model = _local_lm
        except Exception:
            # patch 失败不阻断，仍尝试用改写的 config（本地路径）加载
            pass

        # --- 改写配置里的 text_encoder_type 为本地 bert 目录 ---
        try:
            text = config.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            text = config.read_text(encoding="gbk")
        new_text = re.sub(
            r'^(text_encoder_type\s*=\s*)["\'][^"\']+["\']',
            lambda m: m.group(1) + repr(str(bert_dir.resolve())).replace("'", '"'),
            text,
            flags=re.MULTILINE,
        )
        if new_text == text:
            return config  # 没有匹配到 text_encoder_type，保持原样
        temp = Path(tempfile.gettempdir()) / f"groundingdino_offline_config_{os.getpid()}.py"
        temp.write_text(new_text, encoding="utf-8")
        return temp

    def load(self) -> None:
        """加载模型（幂等，线程安全）。"""
        with self._lock:
            if self._dino_model is not None:
                return
            required_files = [
                (self.dino_config, "GroundingDINO 配置"),
                (self.dino_weights, "GroundingDINO 权重"),
            ]
            if self._use_sam:
                required_files.append((self.sam_checkpoint, "SAM 权重"))
            for file_path, description in required_files:
                if not Path(file_path).is_file():
                    raise FileNotFoundError(f"{description}文件不存在：{file_path}")
            # 离线环境：把 config 里的 text_encoder_type 指向包内的本地 bert 目录，
            # 避免 transformers 去 huggingface.co 下载 bert-base-uncased。
            config_path = self._resolve_offline_config()
            dino_model = load_model(str(config_path), self.dino_weights, device=self.device)
            self._dino_model = dino_model
            if self._use_sam:
                sam = sam_model_registry["vit_b"](checkpoint=self.sam_checkpoint)
                sam.to(device=self.device)
                self._sam_predictor = SamPredictor(sam)

    def preannotate(
        self,
        image: np.ndarray,
        text_prompt: str,
        box_threshold: float = DEFAULT_BOX_THRESHOLD,
        text_threshold: float = DEFAULT_TEXT_THRESHOLD,
        max_points: int = DEFAULT_MAX_POINTS,
    ) -> dict[str, Any]:
        """对单张 BGR 图片执行检测+分割，返回可直接序列化为 JSON 的结果。"""
        self.load()
        with self._lock:
            return self._run(image, text_prompt, box_threshold, text_threshold, max_points)

    def _run(
        self,
        image: np.ndarray,
        text_prompt: str,
        box_threshold: float,
        text_threshold: float,
        max_points: int,
    ) -> dict[str, Any]:
        height, width = image.shape[:2]
        if height <= 0 or width <= 0:
            raise ValueError("图片尺寸无效")

        image_rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        pil_image = Image.fromarray(image_rgb)
        image_tensor = _DINO_TRANSFORM(pil_image, None)[0]

        boxes, logits, phrases = predict(
            model=self._dino_model,
            image=image_tensor,
            caption=text_prompt,
            box_threshold=box_threshold,
            text_threshold=text_threshold,
            device=self.device,
        )

        result: dict[str, Any] = {
            "success": True,
            "imageWidth": width,
            "imageHeight": height,
            "objects": [],
        }
        if boxes is None or len(boxes) == 0:
            return result

        if self._use_sam:
            assert self._sam_predictor is not None
            self._sam_predictor.set_image(image_rgb)

        boxes_cxcywh = boxes.detach().cpu().numpy() if hasattr(boxes, "detach") else np.asarray(boxes)
        scores = logits.detach().cpu().numpy() if hasattr(logits, "detach") else np.asarray(logits)

        for index, (box_cxcywh, score, phrase) in enumerate(zip(boxes_cxcywh, scores, phrases)):
            cx, cy, box_w, box_h = (float(value) for value in box_cxcywh)
            x1 = max(0.0, min(width - 1.0, (cx - box_w / 2) * width))
            y1 = max(0.0, min(height - 1.0, (cy - box_h / 2) * height))
            x2 = max(0.0, min(width, (cx + box_w / 2) * width))
            y2 = max(0.0, min(height, (cy + box_h / 2) * height))
            if x2 - x1 < 1 or y2 - y1 < 1:
                continue

            points_pixel: list[tuple[int, int]] = []
            mask_box = None
            if self._use_sam:
                try:
                    masks, mask_scores, _ = self._sam_predictor.predict(
                        box=np.array([x1, y1, x2, y2], dtype=np.float32)[None, :],
                        multimask_output=False,
                    )
                    mask = masks[0]
                    mask_box = cv2.boundingRect((mask.astype(np.uint8)) * 255)
                    points_pixel = extract_edge_points(mask, max_points)
                except Exception:  # noqa: BLE001
                    # SAM 失败时退化为仅返回检测框（前端画矩形）
                    points_pixel = []
            else:
                # 默认只输出矩形：直接用 DINO 检测框的 4 个角点，不跑 SAM
                points_pixel = [(int(x1), int(y1)), (int(x2), int(y1)), (int(x2), int(y2)), (int(x1), int(y2))]

            if mask_box is not None and mask_box[2] > 0 and mask_box[3] > 0:
                mx, my, mw, mh = mask_box
                box_x1, box_y1 = float(mx), float(my)
                box_x2, box_y2 = float(mx + mw), float(my + mh)
            else:
                box_x1, box_y1, box_x2, box_y2 = x1, y1, x2, y2

            center_x = round((box_x1 + box_x2) / 2 / width, 6)
            center_y = round((box_y1 + box_y2) / 2 / height, 6)
            norm_w = round((box_x2 - box_x1) / width, 6)
            norm_h = round((box_y2 - box_y1) / height, 6)
            # 舍入后仍保证框完整位于 [0,1] 内，避免 Java 侧校验拒绝
            norm_w = min(norm_w, 2 * center_x, 2 * (1 - center_x))
            norm_h = min(norm_h, 2 * center_y, 2 * (1 - center_y))
            if norm_w <= 0 or norm_h <= 0 or center_x < 0 or center_x > 1 or center_y < 0 or center_y > 1:
                continue

            result["objects"].append(
                {
                    "index": index,
                    "label": str(phrase).strip(),
                    "score": round(float(score), 6),
                    "box": {
                        "centerX": center_x,
                        "centerY": center_y,
                        "boxWidth": norm_w,
                        "boxHeight": norm_h,
                    },
                    "points": [
                        {"x": round(min(max(px / width, 0.0), 1.0), 6), "y": round(min(max(py / height, 0.0), 1.0), 6)}
                        for px, py in points_pixel
                    ],
                }
            )
        return result
