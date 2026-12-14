"""
3D 扫描模型智能降噪、地面调平、杂物剥离与多视图工程线稿提取引擎
缝合的成熟开源算法：
- trimesh: 多格式加载(.glb/.obj/.ply/.stl)、连通域分离、Taubin 保体积平滑、精确数学剖切
- scipy / numpy: 主法向加权地面倾角检测与调平、统计离群点剔除
- PyVista (VTK): 工业级离线正交投影光栅化（深度图 + 法线图），天然实现隐藏线消除 (HLR)
- OpenCV: 深度不连续(轮廓粗实线) + 法线不连续(结构中实线) 提取 + Douglas-Peucker 折线矢量化
"""

from __future__ import annotations

import math
import os
import time
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
import pyvista as pv
import trimesh

from .models import KeyPoint2D, Polyline2D, ProcessReport, View2D


def _rotation_matrix_from_vectors(vec1: np.ndarray, vec2: np.ndarray) -> np.ndarray:
    """计算将单位向量 vec1 旋转至 vec2 的 3x3 旋转矩阵（Rodrigues 公式）。"""
    a = vec1 / (np.linalg.norm(vec1) + 1e-12)
    b = vec2 / (np.linalg.norm(vec2) + 1e-12)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    s = float(np.linalg.norm(v))
    if s < 1e-8:
        return np.eye(3) if c > 0 else -np.eye(3)
    kmat = np.array([
        [0.0, -v[2], v[1]],
        [v[2], 0.0, -v[0]],
        [-v[1], v[0], 0.0],
    ])
    return np.eye(3) + kmat + (kmat @ kmat) * ((1.0 - c) / (s * s))


def _load_merged_trimesh(file_path: str) -> trimesh.Trimesh:
    """加载任意常见 3D 格式并合并为单一 Trimesh。"""
    loaded = trimesh.load(file_path, force="mesh")
    if isinstance(loaded, trimesh.Scene):
        geoms = list(loaded.geometry.values())
        if not geoms:
            raise ValueError("3D 文件中未找到有效网格数据")
        mesh = trimesh.util.concatenate(geoms)
    elif isinstance(loaded, trimesh.Trimesh):
        mesh = loaded
    else:
        raise ValueError(f"不支持的 3D 数据类型: {type(loaded)}")

    if len(mesh.vertices) == 0 or len(mesh.faces) == 0:
        raise ValueError("3D 模型为空（顶点数或面数为 0）")
    return mesh


def _detect_and_convert_up_axis(mesh: trimesh.Trimesh, file_path: str, up_axis: str = "auto") -> str:
    """
    统一转换为建筑/园林制图规范的 Z-up 坐标系（X右, Y北/后, Z上）。
    glTF/GLB（iPhone Scaniverse/Polycam 常见导出）默认是 Y-up。
    """
    ext = os.path.splitext(file_path)[1].lower()
    chosen = up_axis.lower()
    if chosen == "auto":
        if ext in (".glb", ".gltf"):
            chosen = "y"
        else:
            # 特征 1：iPhone/ARKit/ObjectCapture 导出的 OBJ 通常满足 Y_min≈0 且 X/Z 关于 0 居中
            b0, b1 = mesh.bounds[0], mesh.bounds[1]
            span = np.maximum(b1 - b0, 1e-6)
            y_grounded = abs(float(b0[1])) <= 0.04 * float(span[1]) and float(b1[1]) > 0
            z_centered = abs(float(b0[2] + b1[2])) <= 0.25 * float(span[2])
            x_centered = abs(float(b0[0] + b1[0])) <= 0.25 * float(span[0])
            if y_grounded and z_centered and x_centered:
                chosen = "y"
            else:
                # 特征 2：统计大面积面片法向在 Y 轴还是 Z 轴更集中（地板通常面积最大）
                areas = mesh.area_faces
                normals = np.abs(mesh.face_normals)
                y_score = float(areas[normals[:, 1] > 0.85].sum())
                z_score = float(areas[normals[:, 2] > 0.85].sum())
                chosen = "y" if y_score > z_score * 1.25 else "z"

    if chosen == "y":
        # 绕 X 轴旋转 +90°，将 +Y 映射到 +Z
        rot = trimesh.transformations.rotation_matrix(math.pi / 2.0, [1.0, 0.0, 0.0])
        mesh.apply_transform(rot)
        return "Y-up → Z-up（已自动转换）"
    return "Z-up（保持原坐标系）"


def _level_floor(mesh: trimesh.Trimesh) -> float:
    """
    检测底部地面主法向并将模型水平调平，使地面贴合 Z=0。
    返回校正的倾角（度）。
    """
    verts = mesh.vertices
    z_min, z_max = float(verts[:, 2].min()), float(verts[:, 2].max())
    z_span = max(z_max - z_min, 1e-4)

    face_centers_z = mesh.triangles_center[:, 2]
    face_normals = mesh.face_normals
    areas = mesh.area_faces

    # 筛选位于底部 30% 高度且法向大致朝上/朝下（与 Z 轴夹角 < 22°）的面片
    near_floor = face_centers_z <= (z_min + 0.30 * z_span)
    mostly_up = np.abs(face_normals[:, 2]) > math.cos(math.radians(22.0))
    mask = near_floor & mostly_up

    tilt_deg = 0.0
    if int(mask.sum()) >= 10:
        n_sel = face_normals[mask].copy()
        # 统一翻转到 +Z 半球
        n_sel[n_sel[:, 2] < 0] *= -1.0
        w = areas[mask][:, None]
        avg_normal = (n_sel * w).sum(axis=0)
        norm = float(np.linalg.norm(avg_normal))
        if norm > 1e-8:
            avg_normal /= norm
            cos_a = float(np.clip(avg_normal[2], -1.0, 1.0))
            tilt_deg = math.degrees(math.acos(cos_a))
            if 0.25 <= tilt_deg <= 20.0:
                R = _rotation_matrix_from_vectors(avg_normal, np.array([0.0, 0.0, 1.0]))
                T = np.eye(4)
                T[:3, :3] = R
                mesh.apply_transform(T)

    # 将模型落地至 Z=0 并水平居中到原点附近
    bounds = mesh.bounds
    shift = np.array([
        -0.5 * (bounds[0][0] + bounds[1][0]),
        -0.5 * (bounds[0][1] + bounds[1][1]),
        -bounds[0][2],
    ])
    mesh.apply_translation(shift)
    return round(tilt_deg, 2)


def _remove_clutter_and_denoise(
    mesh: trimesh.Trimesh,
    scene_mode: str = "auto",
    denoise_strength: str = "medium",
    crop_box: Optional[Dict[str, float]] = None,
) -> Tuple[trimesh.Trimesh, int, List[str], str]:
    """
    智能去杂物与降噪：
    1. 连通域分离，剔除漂浮碎块与孤立杂物
    2. 物体模式（如椅子）：自动剥离地面以上主物体并裁剪周围杂物，保留完整桌椅腿
    3. 房间/场景模式：剔除透窗飞点（分位数异常边界裁剪）
    4. 可选用户自定义裁剪框 + Taubin 保体积平滑去噪
    """
    notes: List[str] = []
    removed_components = 0

    # 先清理退化面与孤立顶点
    mesh.remove_unreferenced_vertices()

    # 1. 连通域过滤（去掉扫描漂浮噪点）
    try:
        comps = mesh.split(only_watertight=False)
    except Exception:
        comps = [mesh]

    if len(comps) > 1:
        comp_areas = [float(c.area) for c in comps]
        max_area = max(comp_areas) if comp_areas else 1.0
        min_ratio = {"low": 0.005, "medium": 0.02, "high": 0.06}.get(denoise_strength, 0.02)
        kept = [c for c, a in zip(comps, comp_areas) if a >= max_area * min_ratio]
        removed_components = len(comps) - len(kept)
        if kept:
            mesh = trimesh.util.concatenate(kept) if len(kept) > 1 else kept[0]
            if removed_components > 0:
                notes.append(f"连通域降噪：已自动移除 {removed_components} 个漂浮碎块/孤立杂物")

    # 自动判断是“单体小品/椅子(object)”还是“房间/场地(room)”
    extents = mesh.extents
    resolved_mode = scene_mode
    if resolved_mode == "auto":
        horiz_span = max(float(extents[0]), float(extents[1]))
        z_span_auto = float(extents[2])
        resolved_mode = "room" if (horiz_span >= 2.2 and z_span_auto >= 1.7) else "object"
    notes.append(f"场景识别模式：{'房间/场地模式 (room)' if resolved_mode == 'room' else '单体物体/小品模式 (object)'}")

    # 2. 场景差异化去杂物
    if resolved_mode == "object" and denoise_strength != "low":
        # 物体模式：如果周围连着一大片地板和杂物，先找地板之上的中心主物体，再按其外包盒裁剪
        z_min = float(mesh.bounds[0][2])
        z_max = float(mesh.bounds[1][2])
        z_span = max(z_max - z_min, 1e-4)
        floor_cut = z_min + min(0.04, z_span * 0.05)

        face_z = mesh.triangles_center[:, 2]
        above_mask = face_z > floor_cut
        if int(above_mask.sum()) > 50:
            above_mesh = mesh.submesh([above_mask], append=True)
            try:
                above_comps = above_mesh.split(only_watertight=False)
            except Exception:
                above_comps = [above_mesh]
            if len(above_comps) > 1:
                # 评分：面积大且离扫描中心近的连通块为主目标物体（如椅子）
                center_xy = 0.5 * (mesh.bounds[0][:2] + mesh.bounds[1][:2])
                best_comp = None
                best_score = -1.0
                for c in above_comps:
                    c_area = float(c.area)
                    c_xy = 0.5 * (c.bounds[0][:2] + c.bounds[1][:2])
                    dist = float(np.linalg.norm(c_xy - center_xy))
                    score = c_area / (1.0 + dist * 1.5)
                    if score > best_score:
                        best_score = score
                        best_comp = c
                if best_comp is not None and float(best_comp.area) > 0:
                    pad = 0.06  # 留 6cm 安全余量保住椅腿
                    bx0, by0 = best_comp.bounds[0][0] - pad, best_comp.bounds[0][1] - pad
                    bx1, by1 = best_comp.bounds[1][0] + pad, best_comp.bounds[1][1] + pad
                    fc = mesh.triangles_center
                    keep_f = (fc[:, 0] >= bx0) & (fc[:, 0] <= bx1) & (fc[:, 1] >= by0) & (fc[:, 1] <= by1)
                    if int(keep_f.sum()) >= 30 and int(keep_f.sum()) < len(mesh.faces) * 0.95:
                        dropped = len(mesh.faces) - int(keep_f.sum())
                        mesh = mesh.submesh([keep_f], append=True)
                        notes.append(f"主体孤立裁剪：已剔除周围背景杂物 {dropped} 个三角面，保留中心主物体")

    elif resolved_mode == "room":
        # 房间/场地模式：利用 1%~99% 分位数去除 LiDAR 穿窗/穿门产生的远处飞点
        if denoise_strength in ("medium", "high"):
            q = 0.008 if denoise_strength == "medium" else 0.02
            fc = mesh.triangles_center
            x_lo, x_hi = np.quantile(fc[:, 0], [q, 1.0 - q])
            y_lo, y_hi = np.quantile(fc[:, 1], [q, 1.0 - q])
            z_lo, z_hi = np.quantile(fc[:, 2], [0.002, 1.0 - q])
            pad_xy = 0.12
            keep_f = (
                (fc[:, 0] >= x_lo - pad_xy) & (fc[:, 0] <= x_hi + pad_xy) &
                (fc[:, 1] >= y_lo - pad_xy) & (fc[:, 1] <= y_hi + pad_xy) &
                (fc[:, 2] >= z_lo - 0.05) & (fc[:, 2] <= z_hi + 0.08)
            )
            if int(keep_f.sum()) >= 50 and int(keep_f.sum()) < len(mesh.faces):
                dropped = len(mesh.faces) - int(keep_f.sum())
                mesh = mesh.submesh([keep_f], append=True)
                notes.append(f"飞点剔除：已移除 {dropped} 个超出主空间的 LiDAR 边缘飞点")

    # 3. 用户手工裁剪框（百分比 0.0 ~ 1.0）
    if crop_box:
        b0, b1 = mesh.bounds[0], mesh.bounds[1]
        span = np.maximum(b1 - b0, 1e-4)
        xmin = b0[0] + span[0] * float(crop_box.get("x_min", 0.0))
        xmax = b0[0] + span[0] * float(crop_box.get("x_max", 1.0))
        ymin = b0[1] + span[1] * float(crop_box.get("y_min", 0.0))
        ymax = b0[1] + span[1] * float(crop_box.get("y_max", 1.0))
        zmin = b0[2] + span[2] * float(crop_box.get("z_min", 0.0))
        zmax = b0[2] + span[2] * float(crop_box.get("z_max", 1.0))
        fc = mesh.triangles_center
        keep_f = (
            (fc[:, 0] >= xmin) & (fc[:, 0] <= xmax) &
            (fc[:, 1] >= ymin) & (fc[:, 1] <= ymax) &
            (fc[:, 2] >= zmin) & (fc[:, 2] <= zmax)
        )
        if int(keep_f.sum()) >= 20:
            mesh = mesh.submesh([keep_f], append=True)
            notes.append("已应用手动裁剪框范围")

    # 4. Taubin 保体积平滑（仅针对高密度的真实扫描网格 >=3000 面，避免把低面数硬边模型圆角化）
    if 3000 <= len(mesh.faces) <= 150000 and denoise_strength in ("medium", "high"):
        iters = 3 if denoise_strength == "medium" else 6
        try:
            trimesh.smoothing.filter_taubin(mesh, lamb=0.45, nu=-0.48, iterations=iters)
            notes.append(f"Taubin 曲面保体积平滑（{iters} 次迭代）完成")
        except Exception:
            pass

    # 重新落地居中
    bounds = mesh.bounds
    mesh.apply_translation([
        -0.5 * (bounds[0][0] + bounds[1][0]),
        -0.5 * (bounds[0][1] + bounds[1][1]),
        -bounds[0][2],
    ])
    return mesh, removed_components, notes, resolved_mode


def _trimesh_to_pv(mesh: trimesh.Trimesh) -> pv.PolyData:
    """将 Trimesh 转为带法线 RGB 颜色的 PyVista PolyData，用于超高速正交渲染。"""
    verts = np.asarray(mesh.vertices, dtype=np.float32)
    faces = np.asarray(mesh.faces, dtype=np.int64)
    pv_faces = np.hstack([np.full((len(faces), 1), 3, dtype=np.int64), faces]).ravel()
    pd = pv.PolyData(verts, pv_faces)

    # 顶点法向映射为 RGB，便于在正交渲染中无光照直接输出精确法线图
    vnorm = np.asarray(mesh.vertex_normals, dtype=np.float32)
    if len(vnorm) != len(verts):
        pd = pd.compute_normals(point_normals=True, cell_normals=False, inplace=False)
        vnorm = np.asarray(pd.point_normals, dtype=np.float32)
    rgb = np.clip((vnorm + 1.0) * 127.5, 0, 255).astype(np.uint8)
    pd.point_data["normal_rgb"] = rgb
    return pd


def _render_ortho_view(
    mesh: trimesh.Trimesh,
    pv_mesh: pv.PolyData,
    view_id: str,
    title: str,
    look_dir: Tuple[float, float, float],
    view_up: Tuple[float, float, float],
    simplify_level: float = 1.0,
    cut_plane: Optional[Tuple[np.ndarray, np.ndarray]] = None,
    elevation_m: Optional[float] = None,
) -> View2D:
    """
    使用 VTK 正交投影渲染深度图 + 法线图，提取干净的粗/中实线矢量折线；
    若传入 cut_plane=(origin, normal)，则额外叠加 trimesh 精确剖切粗线。
    """
    # 若有剖切面，只渲染切面后方的半边模型（切面法向指向相机一侧被裁掉）
    render_mesh = mesh
    render_pv = pv_mesh
    section_lines_3d: List[np.ndarray] = []

    if cut_plane is not None:
        origin, normal = cut_plane
        normal = normal / (np.linalg.norm(normal) + 1e-12)
        # 1. 提取精确数学剖切线
        try:
            sec = mesh.section(plane_origin=origin, plane_normal=normal)
            if sec is not None:
                for ent in sec.entities:
                    pts = sec.vertices[ent.points]
                    if len(pts) >= 2:
                        section_lines_3d.append(pts)
        except Exception:
            pass

        # 2. 裁掉切面靠近相机一侧的面片，仅保留后方可见实体
        fc = mesh.triangles_center
        signed_d = (fc - origin) @ normal
        keep_mask = signed_d <= 0.01
        if int(keep_mask.sum()) >= 20:
            render_mesh = mesh.submesh([keep_mask], append=True)
            render_pv = _trimesh_to_pv(render_mesh)

    # 构建正交屏幕坐标系 (u=右, v=上, w=指向相机)
    ld = np.array(look_dir, dtype=np.float64)
    ld /= np.linalg.norm(ld) + 1e-12
    w_vec = -ld
    up_vec = np.array(view_up, dtype=np.float64)
    u_vec = np.cross(up_vec, w_vec)
    if np.linalg.norm(u_vec) < 1e-6:
        up_vec = np.array([0.0, 1.0, 0.0])
        u_vec = np.cross(up_vec, w_vec)
    u_vec /= np.linalg.norm(u_vec)
    v_vec = np.cross(w_vec, u_vec)
    v_vec /= np.linalg.norm(v_vec)

    verts = np.asarray(render_mesh.vertices, dtype=np.float64)
    u_coords = verts @ u_vec
    v_coords = verts @ v_vec
    w_coords = verts @ w_vec

    u_min, u_max = float(u_coords.min()), float(u_coords.max())
    v_min, v_max = float(v_coords.min()), float(v_coords.max())
    w_min, w_max = float(w_coords.min()), float(w_coords.max())

    span_u = max(u_max - u_min, 0.05)
    span_v = max(v_max - v_min, 0.05)
    span_w = max(w_max - w_min, 0.05)

    # 给画面四周留 6% 空白防止边缘截断
    pad_ratio = 0.06
    half_h_world = 0.5 * span_v * (1.0 + 2.0 * pad_ratio)
    half_w_world = 0.5 * span_u * (1.0 + 2.0 * pad_ratio)

    aspect = half_w_world / half_h_world
    if aspect >= 1.0:
        res_w = 1000
        res_h = max(360, int(round(res_w / aspect)))
    else:
        res_h = 1000
        res_w = max(360, int(round(res_h * aspect)))

    # 根据实际像素长宽比反推精确视口半高，保证无拉伸
    actual_aspect = res_w / float(res_h)
    if actual_aspect < aspect:
        half_h_world = half_w_world / actual_aspect

    u_mid = 0.5 * (u_min + u_max)
    v_mid = 0.5 * (v_min + v_max)
    w_mid = 0.5 * (w_min + w_max)
    target = u_mid * u_vec + v_mid * v_vec + w_mid * w_vec
    cam_dist = max(span_u, span_v, span_w) * 3.0 + 1.0
    cam_pos = target + w_vec * cam_dist

    # VTK 离线正交渲染
    plotter = pv.Plotter(off_screen=True, window_size=(res_w, res_h))
    plotter.set_background("black")
    plotter.add_mesh(render_pv, scalars="normal_rgb", rgb=True, lighting=False, show_edges=False)
    plotter.enable_parallel_projection()
    plotter.camera.position = tuple(cam_pos)
    plotter.camera.focal_point = tuple(target)
    plotter.camera.up = tuple(v_vec)
    plotter.camera.parallel_scale = float(half_h_world)
    plotter.camera.clipping_range = (0.01, cam_dist * 4.0)

    normal_img = plotter.screenshot(return_img=True)
    depth_raw = plotter.get_image_depth(fill_value=np.nan)
    plotter.close()

    # 提取前景掩码与有效深度
    fg = np.isfinite(depth_raw)
    if fg.sum() < 20:
        return View2D(view_id=view_id, title=title, width_m=span_u, height_m=span_v)

    # 1. 外轮廓与深度跃变边缘 -> 粗实线 (thick, 0.5mm)
    fg_u8 = (fg.astype(np.uint8)) * 255
    k3 = np.ones((3, 3), np.uint8)
    # 轻微闭运算消除扫描小孔洞
    fg_clean = cv2.morphologyEx(fg_u8, cv2.MORPH_CLOSE, k3, iterations=1)
    silhouette = cv2.subtract(cv2.dilate(fg_clean, k3, iterations=1), fg_clean)

    # 内部深度遮挡边缘（先双边滤波消除扫描曲面微起伏，只保留真正的深度阶跃遮挡）
    depth_vals = depth_raw[fg]
    d_span = max(float(np.percentile(depth_vals, 98) - np.percentile(depth_vals, 2)), 0.05)
    depth_filled = np.where(fg, depth_raw, float(np.nanmax(depth_vals)) + d_span).astype(np.float32)
    depth_blur = cv2.bilateralFilter(depth_filled, d=7, sigmaColor=d_span * 0.08, sigmaSpace=7)
    gx = cv2.Sobel(depth_blur, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(depth_blur, cv2.CV_32F, 0, 1, ksize=3)
    d_grad = np.sqrt(gx * gx + gy * gy)
    depth_thresh = max(0.03, d_span * 0.14)
    eroded_fg1 = cv2.erode(fg_clean, k3, iterations=2)
    inner_occl = ((d_grad > depth_thresh) & (eroded_fg1 > 0)).astype(np.uint8) * 255

    thick_mask = cv2.bitwise_or(silhouette, inner_occl)

    # 2. 法线突变折痕边缘 -> 中实线 (medium, 0.3mm)
    n_float = normal_img[:, :, :3].astype(np.float32) / 255.0
    n_blur = cv2.bilateralFilter(n_float, d=5, sigmaColor=0.15, sigmaSpace=5)
    ng_x = cv2.Sobel(n_blur, cv2.CV_32F, 1, 0, ksize=3)
    ng_y = cv2.Sobel(n_blur, cv2.CV_32F, 0, 1, ksize=3)
    n_grad = np.sqrt((ng_x ** 2 + ng_y ** 2).sum(axis=2))
    # 法向变化阈值，过滤扫描表面微起伏
    normal_thresh = 0.55 + 0.15 * simplify_level
    eroded_fg = cv2.erode(fg_clean, k3, iterations=2)
    crease_mask = ((n_grad > normal_thresh) & (eroded_fg > 0)).astype(np.uint8) * 255
    # 去掉与粗实线重合的部分
    thick_dil = cv2.dilate(thick_mask, k3, iterations=2)
    medium_mask = cv2.bitwise_and(crease_mask, cv2.bitwise_not(thick_dil))

    # 像素坐标 -> 真实米制坐标（以视图左下角 u_min, v_min 为原点 (0,0)）
    m_per_px = (2.0 * half_h_world) / float(res_h)

    def px_to_m(px: float, py: float) -> Tuple[float, float]:
        u_val = u_mid + (px - res_w * 0.5) * m_per_px
        v_val = v_mid + (res_h * 0.5 - py) * m_per_px
        return (u_val - u_min, v_val - v_min)

    polylines: List[Polyline2D] = []
    eps_px = max(1.6, 2.6 * simplify_level)
    min_arc_thick = max(10.0, 14.0 * simplify_level)
    min_arc_med = max(16.0, 22.0 * simplify_level)

    def vectorize_mask(mask_img: np.ndarray, layer: str, min_arc: float) -> None:
        contours, _ = cv2.findContours(mask_img, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
        for cnt in contours:
            if cv2.arcLength(cnt, False) < min_arc:
                continue
            approx = cv2.approxPolyDP(cnt, eps_px, False)
            if len(approx) < 2:
                continue
            pts = [px_to_m(float(p[0][0]), float(p[0][1])) for p in approx]
            # 裁剪在有效包围盒附近
            polylines.append(Polyline2D(points=pts, layer=layer, closed=False))

    vectorize_mask(thick_mask, "thick", min_arc_thick)
    vectorize_mask(medium_mask, "medium", min_arc_med)

    # 3. 叠加精确数学剖切线 -> 剖切粗实线 (section_cut, 0.6mm)
    for seg3d in section_lines_3d:
        u_s = seg3d @ u_vec - u_min
        v_s = seg3d @ v_vec - v_min
        pts = [(float(x), float(y)) for x, y in zip(u_s, v_s)]
        if len(pts) >= 2:
            polylines.append(Polyline2D(points=pts, layer="section_cut", closed=False))

    # 4. 自动提取 4~6 个手绘定位关键角点（用于毫米坐标辅助图与教程）
    key_points: List[KeyPoint2D] = [
        KeyPoint2D("P1", 0.0, 0.0, "外轮廓左下定位基准点"),
        KeyPoint2D("P2", span_u, 0.0, "外轮廓右下定位点"),
        KeyPoint2D("P3", span_u, span_v, "外轮廓右上定位点"),
        KeyPoint2D("P4", 0.0, span_v, "外轮廓左上定位点"),
    ]
    # 使用 Shi-Tomasi 角点检测在轮廓掩码上找内部重要转折点
    corners = cv2.goodFeaturesToTrack(
        fg_clean, maxCorners=4, qualityLevel=0.05, minDistance=max(40, min(res_w, res_h) // 6)
    )
    if corners is not None:
        idx = 1
        for c in corners:
            cx, cy = float(c[0][0]), float(c[0][1])
            mx, my = px_to_m(cx, cy)
            # 避免与外框四角完全重合
            if all(math.hypot(mx - kp.x_m, my - kp.y_m) > min(span_u, span_v) * 0.12 for kp in key_points):
                key_points.append(KeyPoint2D(f"A{idx}", mx, my, f"主体结构转折点 {idx}"))
                idx += 1

    notes: List[str] = []
    if elevation_m is not None:
        notes.append(f"剖切位置高度/坐标: {elevation_m:.2f}m")

    return View2D(
        view_id=view_id,
        title=title,
        width_m=span_u,
        height_m=span_v,
        polylines=polylines,
        key_points=key_points,
        notes=notes,
        elevation_m=elevation_m,
    )


def process_3d_model(
    file_path: str,
    scene_mode: str = "auto",
    up_axis: str = "auto",
    yaw_deg: float = 0.0,
    denoise_strength: str = "medium",
    simplify_level: float = 1.0,
    section_ratio: float = 0.5,
    views_to_generate: Optional[List[str]] = None,
    crop_box: Optional[Dict[str, float]] = None,
    preview_glb_path: Optional[str] = None,
) -> Tuple[List[View2D], ProcessReport]:
    """
    端到端 3D 扫描模型处理主入口：
    加载 → 统一 Z-up → 地面调平 → 旋转正方向 → 智能去杂物降噪 → 导出轻量预览 → 提取多视图。
    """
    t0 = time.perf_counter()
    mesh = _load_merged_trimesh(file_path)
    raw_v, raw_f = len(mesh.vertices), len(mesh.faces)

    up_note = _detect_and_convert_up_axis(mesh, file_path, up_axis=up_axis)
    tilt_deg = _level_floor(mesh)

    if abs(yaw_deg) > 0.1:
        rot = trimesh.transformations.rotation_matrix(math.radians(yaw_deg), [0.0, 0.0, 1.0])
        mesh.apply_transform(rot)

    mesh, removed_comps, denoise_notes, resolved_mode = _remove_clutter_and_denoise(
        mesh,
        scene_mode=scene_mode,
        denoise_strength=denoise_strength,
        crop_box=crop_box,
    )
    denoise_notes.insert(0, f"坐标系校准：{up_note}；地面倾角自动校正 {tilt_deg}°")

    # 导出轻量预览模型给手机端 Three.js 使用（避免手机端卡顿）
    if preview_glb_path:
        try:
            prev_mesh = mesh.copy()
            # 转回 Y-up 以符合 Three.js 默认相机习惯
            rot_back = trimesh.transformations.rotation_matrix(-math.pi / 2.0, [1.0, 0.0, 0.0])
            prev_mesh.apply_transform(rot_back)
            os.makedirs(os.path.dirname(preview_glb_path), exist_ok=True)
            prev_mesh.export(preview_glb_path)
        except Exception:
            pass

    pv_mesh = _trimesh_to_pv(mesh)
    b0, b1 = mesh.bounds[0], mesh.bounds[1]
    dx, dy, dz = float(b1[0] - b0[0]), float(b1[1] - b0[1]), float(b1[2] - b0[2])

    if not views_to_generate:
        views_to_generate = ["plan", "front", "side", "section"]

    views: List[View2D] = []
    for vid in views_to_generate:
        if vid == "plan":
            # 房间模式自动在 1.2m（或 55% 高度）水平剖切，防止天花板遮挡内部平面！
            cut = None
            elev = None
            if resolved_mode == "room" and dz > 1.5:
                cut_z = min(1.25, b0[2] + dz * 0.55)
                cut = (np.array([0.0, 0.0, cut_z]), np.array([0.0, 0.0, 1.0]))
                elev = cut_z
                denoise_notes.append(f"房间平面图已按国标在 +{cut_z:.2f}m 处水平剖切（自动去除天花板遮挡）")
            views.append(_render_ortho_view(
                mesh, pv_mesh, "plan", "平面图",
                look_dir=(0.0, 0.0, -1.0), view_up=(0.0, 1.0, 0.0),
                simplify_level=simplify_level, cut_plane=cut, elevation_m=elev,
            ))
        elif vid == "front":
            views.append(_render_ortho_view(
                mesh, pv_mesh, "front", "正立面图",
                look_dir=(0.0, 1.0, 0.0), view_up=(0.0, 0.0, 1.0),
                simplify_level=simplify_level,
            ))
        elif vid == "side":
            views.append(_render_ortho_view(
                mesh, pv_mesh, "side", "左侧立面图",
                look_dir=(1.0, 0.0, 0.0), view_up=(0.0, 0.0, 1.0),
                simplify_level=simplify_level,
            ))
        elif vid == "section":
            cut_y = b0[1] + dy * float(np.clip(section_ratio, 0.15, 0.85))
            cut = (np.array([0.0, cut_y, 0.0]), np.array([0.0, -1.0, 0.0]))
            views.append(_render_ortho_view(
                mesh, pv_mesh, "section", "A-A 剖面图",
                look_dir=(0.0, 1.0, 0.0), view_up=(0.0, 0.0, 1.0),
                simplify_level=simplify_level, cut_plane=cut, elevation_m=cut_y - b0[1],
            ))
        elif vid == "iso":
            views.append(_render_ortho_view(
                mesh, pv_mesh, "iso", "正等轴测参考图",
                look_dir=(-1.0, 1.0, -0.8), view_up=(0.0, 0.0, 1.0),
                simplify_level=simplify_level,
            ))

    report = ProcessReport(
        source_type="3d",
        filename=os.path.basename(file_path),
        raw_vertices=raw_v,
        raw_faces=raw_f,
        cleaned_vertices=len(mesh.vertices),
        cleaned_faces=len(mesh.faces),
        removed_components=removed_comps,
        floor_tilt_deg=tilt_deg,
        bbox_m=(round(dx, 3), round(dy, 3), round(dz, 3)),
        elapsed_sec=round(time.perf_counter() - t0, 2),
        denoise_summary=denoise_notes,
    )
    return views, report
