"""
MVP 端到端自测脚本：
构造带“地面倾斜 + 周围杂物 + 漂浮噪点”的模拟 iPhone 扫描椅子与房间模型，
验证：3D 降噪去杂 → 多视图提取 → 国标 A3 矢量 PDF/PNG → 保姆级手绘攻略全流程。
"""

import math
import os
import numpy as np
import trimesh

from app.drawing_engine import generate_drawing_package
from app.guide_generator import build_hand_draw_guide
from app.mesh_pipeline import process_3d_model
from app.models import DrawingMetadata


def make_noisy_chair_glb(out_path: str) -> None:
    """构造带地板、周围杂物盒、漂浮噪点且倾斜 4° 的椅子模型（Y-up 模拟 iPhone GLB）。"""
    parts = []
    # 1. 椅子主体（4条腿 + 座面 + 靠背，尺寸约 0.50m x 0.52m x 0.90m）
    leg_pos = [(-0.20, -0.20), (0.20, -0.20), (-0.20, 0.20), (0.20, 0.20)]
    for lx, ly in leg_pos:
        leg = trimesh.creation.box(extents=[0.045, 0.045, 0.45])
        leg.apply_translation([lx, ly, 0.225])
        parts.append(leg)
    seat = trimesh.creation.box(extents=[0.48, 0.48, 0.04])
    seat.apply_translation([0.0, 0.0, 0.46])
    parts.append(seat)
    back = trimesh.creation.box(extents=[0.48, 0.04, 0.44])
    back.apply_translation([0.0, 0.22, 0.70])
    parts.append(back)

    # 2. 一大片扫描地板（把椅子和周围杂物连在一起）
    floor = trimesh.creation.box(extents=[2.6, 2.6, 0.02])
    floor.apply_translation([0.1, 0.0, -0.01])
    parts.append(floor)

    # 3. 周围杂物（旁边的纸箱和书包）
    clutter1 = trimesh.creation.box(extents=[0.40, 0.35, 0.30])
    clutter1.apply_translation([0.95, 0.45, 0.15])
    parts.append(clutter1)
    clutter2 = trimesh.creation.box(extents=[0.30, 0.50, 0.65])
    clutter2.apply_translation([-0.95, -0.55, 0.325])
    parts.append(clutter2)

    # 4. 漂浮扫描噪点碎块
    for fx, fy, fz in [(0.6, -0.8, 1.1), (-0.7, 0.8, 1.3), (1.1, 1.0, 0.9)]:
        blob = trimesh.creation.icosphere(subdivisions=1, radius=0.04)
        blob.apply_translation([fx, fy, fz])
        parts.append(blob)

    mesh = trimesh.util.concatenate(parts)
    # 模拟 4° 地面倾斜
    tilt = trimesh.transformations.rotation_matrix(math.radians(4.0), [1.0, 0.3, 0.0])
    mesh.apply_transform(tilt)
    # 转成 Y-up 模拟 iPhone GLB 导出
    to_yup = trimesh.transformations.rotation_matrix(-math.pi / 2.0, [1.0, 0.0, 0.0])
    mesh.apply_transform(to_yup)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    mesh.export(out_path)


def make_noisy_room_glb(out_path: str) -> None:
    """构造带天花板、四面墙、门洞、桌椅与窗外飞点的模拟房间模型（Y-up）。"""
    parts = []
    # 房间净尺寸 4.2m x 3.4m x 2.7m
    floor = trimesh.creation.box(extents=[4.4, 3.6, 0.06])
    floor.apply_translation([0, 0, -0.03])
    parts.append(floor)
    ceiling = trimesh.creation.box(extents=[4.4, 3.6, 0.06])
    ceiling.apply_translation([0, 0, 2.73])
    parts.append(ceiling)

    # 四面墙
    w_back = trimesh.creation.box(extents=[4.4, 0.15, 2.7])
    w_back.apply_translation([0, 1.725, 1.35])
    parts.append(w_back)
    w_left = trimesh.creation.box(extents=[0.15, 3.6, 2.7])
    w_left.apply_translation([-2.125, 0, 1.35])
    parts.append(w_left)
    w_right = trimesh.creation.box(extents=[0.15, 3.6, 2.7])
    w_right.apply_translation([2.125, 0, 1.35])
    parts.append(w_right)
    # 前墙留门洞
    w_front_l = trimesh.creation.box(extents=[1.6, 0.15, 2.7])
    w_front_l.apply_translation([-1.4, -1.725, 1.35])
    parts.append(w_front_l)
    w_front_r = trimesh.creation.box(extents=[1.6, 0.15, 2.7])
    w_front_r.apply_translation([1.4, -1.725, 1.35])
    parts.append(w_front_r)

    # 室内桌子和柜子
    desk = trimesh.creation.box(extents=[1.4, 0.7, 0.75])
    desk.apply_translation([-0.8, 0.9, 0.375])
    parts.append(desk)
    cabinet = trimesh.creation.box(extents=[0.6, 1.2, 1.8])
    cabinet.apply_translation([1.6, 0.2, 0.9])
    parts.append(cabinet)

    # 窗外飞点噪点
    for fx, fy, fz in [(4.5, 3.2, 1.5), (-4.0, -3.5, 2.2)]:
        blob = trimesh.creation.icosphere(subdivisions=1, radius=0.06)
        blob.apply_translation([fx, fy, fz])
        parts.append(blob)

    mesh = trimesh.util.concatenate(parts)
    to_yup = trimesh.transformations.rotation_matrix(-math.pi / 2.0, [1.0, 0.0, 0.0])
    mesh.apply_transform(to_yup)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    mesh.export(out_path)


def run_test(name: str, glb_path: str, out_dir: str, scene_mode: str) -> None:
    print(f"\n--- 测试场景: {name} ---")
    views, report = process_3d_model(
        glb_path,
        scene_mode=scene_mode,
        denoise_strength="medium",
        views_to_generate=["plan", "front", "side", "section"],
    )
    meta = DrawingMetadata(
        project_name="风景园林制图期末作业",
        drawing_title=f"{name}测绘四视图",
        student_name="测试同学",
        student_id="2026001",
        paper_code="A3_L",
    )
    draw_res = generate_drawing_package(out_dir, views, meta)
    guide_res = build_hand_draw_guide(out_dir, draw_res["layout"], report, meta)

    print(f"耗时: {report.elapsed_sec}s | 倾角校正: {report.floor_tilt_deg}° | 包围盒: {report.bbox_m}m")
    print(f"比例: 1:{draw_res['layout']['scale']} | 视图数: {len(views)}")
    for v in views:
        print(f"  - {v.title}: {v.width_m:.2f}m × {v.height_m:.2f}m, 折线数={len(v.polylines)}, 关键点数={len(v.key_points)}")
    for note in report.denoise_summary:
        print(f"  * {note}")
    for k, p in {**draw_res["files"], **guide_res["files"]}.items():
        assert os.path.exists(p) and os.path.getsize(p) > 500, f"输出文件缺失或异常: {p}"
    print(f"✅ {name} 全部产物校验通过！输出目录: {out_dir}")


if __name__ == "__main__":
    base = os.path.join("outputs", "_selftest")
    chair_glb = os.path.join(base, "noisy_chair.glb")
    room_glb = os.path.join(base, "noisy_room.glb")
    make_noisy_chair_glb(chair_glb)
    make_noisy_room_glb(room_glb)

    run_test("带杂物椅子", chair_glb, os.path.join(base, "chair_out"), "auto")
    run_test("带杂物房间", room_glb, os.path.join(base, "room_out"), "auto")
