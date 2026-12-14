"""
纯照片兜底处理引擎（Plan B）
使用 OpenCV 成熟算法：
1. 四点透视矫正（可选，将斜拍拉平为正视/俯视图）
2. 双边滤波去噪保边 + 双阈值 Canny 分级线稿提取（区分粗实线/中实线）
3. Douglas-Peucker 折线矢量化简化，转化为真实米制坐标的 View2D
"""

from typing import List, Optional, Tuple
import time
import cv2
import numpy as np

from .models import KeyPoint2D, Polyline2D, ProcessReport, View2D


def process_photo_to_view(
    image_path: str,
    ref_width_m: float = 4.0,
    quad_points: Optional[List[Tuple[float, float]]] = None,
    simplify_level: float = 1.0,
    view_title: str = "照片矫正平面/立面参考图",
) -> Tuple[List[View2D], ProcessReport]:
    """
    将单张照片转化为标准 View2D。
    - ref_width_m: 整张（或拉平后）图像宽度对应的真实世界米数
    - quad_points: 可选，4个归一化角点 [(x,y)...]（顺时针：左上、右上、右下、左下）
    - simplify_level: 线条简化强度（0.5=保留更多细节，1.0=标准手绘，2.0=极简轮廓）
    """
    t0 = time.perf_counter()
    # 兼容中文路径读取
    data = np.fromfile(image_path, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"无法读取图片文件: {image_path}")

    h, w = img.shape[:2]
    denoise_notes: List[str] = [f"原始图像分辨率 {w}×{h}"]

    # 1. 可选：四点透视矫正拉平
    if quad_points and len(quad_points) == 4:
        src = np.array([[p[0] * w, p[1] * h] for p in quad_points], dtype=np.float32)
        w_top = np.linalg.norm(src[1] - src[0])
        w_bot = np.linalg.norm(src[2] - src[3])
        h_left = np.linalg.norm(src[3] - src[0])
        h_right = np.linalg.norm(src[2] - src[1])
        dst_w = int(max(w_top, w_bot, 400))
        dst_h = int(max(h_left, h_right, 400))
        dst = np.array([[0, 0], [dst_w - 1, 0], [dst_w - 1, dst_h - 1], [0, dst_h - 1]], dtype=np.float32)
        M = cv2.getPerspectiveTransform(src, dst)
        img = cv2.warpPerspective(img, M, (dst_w, dst_h))
        denoise_notes.append(f"已执行四点透视矫正拉平 → {dst_w}×{dst_h}")

    # 统一缩放到最大边 1400px，兼顾速度与精度
    h, w = img.shape[:2]
    scale_px = 1400.0 / max(h, w)
    if scale_px < 1.0:
        img = cv2.resize(img, (int(w * scale_px), int(h * scale_px)), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]

    # 2. 双边滤波：去纹理噪点但保留结构硬边
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    smooth = cv2.bilateralFilter(gray, d=9, sigmaColor=65, sigmaSpace=65)
    denoise_notes.append("OpenCV 双边滤波保边去噪完成")

    # 自适应 Canny 阈值
    med = float(np.median(smooth))
    low_strong = int(max(30, 0.85 * med))
    high_strong = int(min(250, 1.65 * med + 40))
    edges_strong = cv2.Canny(smooth, low_strong, high_strong)

    low_med = int(max(15, 0.50 * med))
    high_med = int(min(220, 1.15 * med + 15))
    edges_med = cv2.Canny(smooth, low_med, high_med)
    # 细/中线去掉已经属于粗线的部分，避免重叠
    kernel = np.ones((3, 3), np.uint8)
    edges_strong_dil = cv2.dilate(edges_strong, kernel, iterations=1)
    edges_detail = cv2.bitwise_and(edges_med, cv2.bitwise_not(edges_strong_dil))

    # 3. 轮廓提取 + Douglas-Peucker 折线简化
    ref_width_m = max(float(ref_width_m), 0.1)
    m_per_px = ref_width_m / float(w)
    real_w_m = w * m_per_px
    real_h_m = h * m_per_px

    polylines: List[Polyline2D] = []
    min_len_px = max(14.0, 18.0 * simplify_level)
    eps_px = max(1.5, 2.8 * simplify_level)

    def extract_layer(edge_img: np.ndarray, layer: str, min_l: float) -> int:
        contours, _ = cv2.findContours(edge_img, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
        count = 0
        for cnt in contours:
            arc = cv2.arcLength(cnt, False)
            if arc < min_l:
                continue
            approx = cv2.approxPolyDP(cnt, eps_px, False)
            if len(approx) < 2:
                continue
            pts = [(float(p[0][0]) * m_per_px, float(h - p[0][1]) * m_per_px) for p in approx]
            polylines.append(Polyline2D(points=pts, layer=layer, closed=False))
            count += 1
        return count

    n_thick = extract_layer(edges_strong, "thick", min_len_px)
    n_med = extract_layer(edges_detail, "medium", min_len_px * 1.4)
    denoise_notes.append(f"提取主轮廓线 {n_thick} 条（粗实线），结构细线 {n_med} 条（中实线）")

    # 4. 生成外框四个定位关键点 + 中心点
    key_points = [
        KeyPoint2D("P1", 0.0, 0.0, "参考图左下角原点"),
        KeyPoint2D("P2", real_w_m, 0.0, "参考图右下角"),
        KeyPoint2D("P3", real_w_m, real_h_m, "参考图右上角"),
        KeyPoint2D("P4", 0.0, real_h_m, "参考图左上角"),
        KeyPoint2D("C1", real_w_m * 0.5, real_h_m * 0.5, "画面几何中心"),
    ]

    view = View2D(
        view_id="photo",
        title=view_title,
        width_m=real_w_m,
        height_m=real_h_m,
        polylines=polylines,
        key_points=key_points,
        notes=[f"已按参考宽度 {ref_width_m:.2f}m 标定比例"],
    )

    report = ProcessReport(
        source_type="photo",
        filename=image_path.split("\\")[-1].split("/")[-1],
        bbox_m=(real_w_m, real_h_m, 0.0),
        elapsed_sec=round(time.perf_counter() - t0, 2),
        denoise_summary=denoise_notes,
    )
    return [view], report
