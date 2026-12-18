"""
L3 图像特征层 (Dual-Channel Image Feature Extraction & Similarity Ranking)
-----------------------------------------------------------------------
核心设计（对应答辩 PPT P4/P5/P6）：
- 面向无标注冷启动与端算力有限场景，采用“免训练、轻量级、可解释”的双通道视觉特征：
  1. 颜色通道 (Color Channel): HSV 空间三维颜色直方图 (H:8, S:4, V:4 -> 128 维 L2 归一化向量)，
     对轻微旋转、尺度变化鲁棒，能快速锁定物品主色调。
  2. 视觉结构通道 (Visual Structure Channel): 灰度图缩放后提取多尺度空间网格梯度方向直方图
     (4x4 网格 × 8 方向 HOG-like 特征 -> 128 维 L2 归一化向量)，
     对光线明暗变化鲁棒，捕捉物品轮廓与几何纹理。
- 综合相似度：加权余弦相似度 (color_weight=0.55, visual_weight=0.45)，
  并支持在“先硬筛（类别/地点/时间）、再排序”后返回按相似度降序排列的候选列表。
"""

import io
import json
import math
from pathlib import Path
from typing import Dict, List, Tuple, Union

import cv2
import numpy as np
from PIL import Image


ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_IMAGE_SIDE = 640  # 端/服务端统一压缩边长，降低计算与存储开销


def validate_and_load_image(source: Union[str, Path, bytes]) -> np.ndarray:
    """校验并加载图片，返回 BGR 格式的 numpy 数组，同时做最大边长等比压缩。"""
    try:
        if isinstance(source, (str, Path)):
            path = Path(source)
            if not path.exists():
                raise ValueError(f"图片文件不存在: {path}")
            if path.suffix.lower() not in ALLOWED_EXTENSIONS:
                raise ValueError(f"不支持的图片格式: {path.suffix}，仅支持 JPG/PNG/WEBP")
            img_pil = Image.open(path).convert("RGB")
        elif isinstance(source, (bytes, bytearray)):
            if len(source) == 0:
                raise ValueError("上传的图片数据为空")
            img_pil = Image.open(io.BytesIO(source)).convert("RGB")
        else:
            raise ValueError("不支持的图像输入类型")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"图片解析失败，请检查文件是否为有效图像: {exc}") from exc

    w, h = img_pil.size
    if w < 16 or h < 16:
        raise ValueError("图片分辨率过低（需至少 16x16 像素）")

    # 等比压缩以降低特征计算开销
    scale = min(1.0, MAX_IMAGE_SIDE / max(w, h))
    if scale < 1.0:
        img_pil = img_pil.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)

    rgb = np.array(img_pil, dtype=np.uint8)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def extract_color_feature(bgr_img: np.ndarray) -> np.ndarray:
    """通道 1：提取中心加权 HSV 颜色直方图（128 维 L2 归一化向量）。"""
    resized = cv2.resize(bgr_img, (160, 160), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)

    # 构造中心椭圆掩膜，降低桌面/地面背景色干扰，聚焦主体物品
    mask = np.zeros((160, 160), dtype=np.uint8)
    cv2.ellipse(mask, (80, 80), (62, 62), 0, 0, 360, 255, -1)

    hist = cv2.calcHist([hsv], [0, 1, 2], mask, [8, 4, 4], [0, 180, 0, 256, 0, 256])
    vec = hist.flatten().astype(np.float32)
    norm = float(np.linalg.norm(vec))
    if norm > 1e-8:
        vec /= norm
    return vec


def extract_visual_feature(bgr_img: np.ndarray) -> np.ndarray:
    """通道 2：提取 4×4 空间网格梯度方向直方图（128 维 L2 归一化向量），对光照变化鲁棒。"""
    gray = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, (128, 128), interpolation=cv2.INTER_AREA)

    # 自适应直方图均衡化（CLAHE），增强不同光照下的边缘稳定性
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)

    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag, ang = cv2.cartToPolar(gx, gy, angleInDegrees=True)
    # 合并到 [0, 180) 无符号梯度方向，8 个 bin
    bins = np.floor((ang % 180.0) / 22.5).astype(np.int32) % 8

    cell_h, cell_w = 32, 32  # 128 / 4
    feats: List[float] = []
    for r in range(4):
        for c in range(4):
            cell_mag = mag[r * cell_h:(r + 1) * cell_h, c * cell_w:(c + 1) * cell_w]
            cell_bin = bins[r * cell_h:(r + 1) * cell_h, c * cell_w:(c + 1) * cell_w]
            hist = np.zeros(8, dtype=np.float32)
            for b in range(8):
                hist[b] = float(np.sum(cell_mag[cell_bin == b]))
            feats.extend(hist.tolist())

    vec = np.array(feats, dtype=np.float32)
    norm = float(np.linalg.norm(vec))
    if norm > 1e-8:
        vec /= norm
    return vec


def extract_dual_features(source: Union[str, Path, bytes]) -> Dict[str, List[float]]:
    """统一入口：提取双通道特征向量并返回可 JSON 序列化的字典。"""
    bgr = validate_and_load_image(source)
    color_vec = extract_color_feature(bgr)
    visual_vec = extract_visual_feature(bgr)
    return {
        "color_vec": [round(float(x), 6) for x in color_vec],
        "visual_vec": [round(float(x), 6) for x in visual_vec],
    }


def cosine_similarity(v1: List[float], v2: List[float]) -> float:
    """计算两个向量的余弦相似度，结果约束在 [0.0, 1.0]。"""
    a = np.asarray(v1, dtype=np.float32)
    b = np.asarray(v2, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-8:
        return 0.0
    score = float(np.dot(a, b) / denom)
    return max(0.0, min(1.0, score))


def compute_dual_similarity(
    query_feat: Dict[str, List[float]],
    candidate_feat: Dict[str, List[float]],
    color_weight: float = 0.55,
    visual_weight: float = 0.45,
) -> Tuple[float, float, float]:
    """返回 (综合相似度, 颜色相似度, 视觉结构相似度)，范围均为 [0.0, 1.0]。"""
    c_sim = cosine_similarity(query_feat["color_vec"], candidate_feat["color_vec"])
    v_sim = cosine_similarity(query_feat["visual_vec"], candidate_feat["visual_vec"])
    total = color_weight * c_sim + visual_weight * v_sim
    return (round(total, 4), round(c_sim, 4), round(v_sim, 4))


def serialize_features(feat: Dict[str, List[float]]) -> str:
    return json.dumps(feat, ensure_ascii=False, separators=(",", ":"))


def deserialize_features(raw: str) -> Dict[str, List[float]]:
    return json.loads(raw)
