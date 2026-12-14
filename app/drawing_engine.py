"""
国标矢量排版与多套图纸输出引擎
基于 ReportLab（毫米级矢量精度）+ pypdfium2（高速高清 PNG 渲染）：
1. 国标成图参考版 (gb_standard.pdf / .png)
2. 毫米定位网格辅助版 (hand_draw_grid.pdf / .png)
同时输出精确的版面坐标数据供“保姆级手绘攻略”使用。
"""

from __future__ import annotations

import datetime
import math
import os
from typing import Any, Dict, List, Tuple

import pypdfium2 as pdfium
from reportlab.lib.colors import Color, black
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from .gb_standards import (
    LINE_WEIGHTS_MM,
    PAPER_SPECS,
    PaperSpec,
    choose_best_gb_scale,
    find_gb_font,
)
from .models import DrawingMetadata, View2D

_FONT_REGISTERED: str = ""


def _ensure_font() -> str:
    global _FONT_REGISTERED
    if _FONT_REGISTERED:
        return _FONT_REGISTERED
    fname, fpath = find_gb_font()
    if fpath and os.path.exists(fpath):
        try:
            pdfmetrics.registerFont(TTFont(fname, fpath))
            _FONT_REGISTERED = fname
            return fname
        except Exception:
            pass
    _FONT_REGISTERED = "Helvetica"
    return _FONT_REGISTERED


def _compute_view_boxes(spec: PaperSpec, n_views: int) -> List[Tuple[float, float, float, float]]:
    """
    计算每个视图在图框内部可用的矩形区域 (x0, y0, w, h)（单位：mm，以纸张左下角为原点）。
    已自动避开右下角标题栏，并为尺寸标注和图名预留余量。
    """
    fx0, fy0 = spec.frame_x0, spec.frame_y0
    fw, fh = spec.drawable_w, spec.drawable_h

    # 底部为标题栏预留安全高度（防止视图压到标题栏）
    bottom_safe = fy0 + spec.title_h_mm + 6.0
    usable_h = (spec.frame_y1 - 6.0) - bottom_safe
    usable_w = fw - 12.0
    ux0 = fx0 + 6.0
    uy0 = bottom_safe

    if n_views <= 1:
        return [(ux0, uy0, usable_w, usable_h)]
    if n_views == 2:
        if spec.width_mm >= spec.height_mm:
            gap = 10.0
            bw = (usable_w - gap) / 2.0
            return [(ux0, uy0, bw, usable_h), (ux0 + bw + gap, uy0, bw, usable_h)]
        else:
            gap = 10.0
            bh = (usable_h - gap) / 2.0
            return [(ux0, uy0 + bh + gap, usable_w, bh), (ux0, uy0, usable_w, bh)]

    # 3~4 个视图采用经典 2x2 工程排布（上排：平面 + 正立面；下排：侧立面 + 剖面）
    gap_x, gap_y = 10.0, 10.0
    bw = (usable_w - gap_x) / 2.0
    bh = (usable_h - gap_y) / 2.0
    boxes = [
        (ux0, uy0 + bh + gap_y, bw, bh),              # 左上
        (ux0 + bw + gap_x, uy0 + bh + gap_y, bw, bh), # 右上
        (ux0, uy0, bw, bh),                           # 左下
        (ux0 + bw + gap_x, uy0, bw, bh),              # 右下
    ]
    return boxes[:n_views]


def _draw_gb_frame_and_titleblock(
    c: canvas.Canvas,
    spec: PaperSpec,
    meta: DrawingMetadata,
    scale: int,
    font_name: str,
    sheet_tag: str,
    is_grid_mode: bool,
) -> None:
    """绘制 GB/T 50001 标准图幅线、装订边、内图框、对中符号与右下角标题栏。"""
    # 1. 纸张外裁切边（浅灰细线，便于屏幕上看出纸张边界）
    c.saveState()
    c.setStrokeColor(Color(0.72, 0.72, 0.72))
    c.setLineWidth(0.2 * mm)
    c.rect(0, 0, spec.width_mm * mm, spec.height_mm * mm)

    # 2. 毫米定位网格模式：绘制 10mm 浅灰/浅蓝网格 + 50mm 主线 + 边缘毫米刻度
    if is_grid_mode:
        fx0, fy0, fx1, fy1 = spec.frame_x0, spec.frame_y0, spec.frame_x1, spec.frame_y1
        # 10mm 网格
        x = fx0
        step_idx = 0
        while x <= fx1 + 0.01:
            is_major = (step_idx % 5 == 0)
            c.setStrokeColor(Color(0.74, 0.85, 0.96) if is_major else Color(0.89, 0.93, 0.98))
            c.setLineWidth((0.25 if is_major else 0.12) * mm)
            c.line(x * mm, fy0 * mm, x * mm, fy1 * mm)
            if is_major and step_idx > 0:
                c.setFillColor(Color(0.25, 0.45, 0.72))
                c.setFont(font_name, 6.5)
                c.drawCentredString(x * mm, (fy0 - 3.6) * mm, f"{int(x - fx0)}")
            x += 10.0
            step_idx += 1

        y = fy0
        step_idx = 0
        while y <= fy1 + 0.01:
            is_major = (step_idx % 5 == 0)
            c.setStrokeColor(Color(0.74, 0.85, 0.96) if is_major else Color(0.89, 0.93, 0.98))
            c.setLineWidth((0.25 if is_major else 0.12) * mm)
            c.line(fx0 * mm, y * mm, fx1 * mm, y * mm)
            if is_major and step_idx > 0:
                c.setFillColor(Color(0.25, 0.45, 0.72))
                c.setFont(font_name, 6.5)
                c.drawRightString((fx0 - 1.5) * mm, (y - 1.0) * mm, f"{int(y - fy0)}")
            y += 10.0
            step_idx += 1

        # 装订区标注提示
        c.setFillColor(Color(0.45, 0.45, 0.45))
        c.setFont(font_name, 7)
        c.saveState()
        c.translate(10 * mm, (spec.height_mm * 0.5) * mm)
        c.rotate(90)
        c.drawCentredString(0, 0, f"左侧装订边 {int(spec.margin_left_mm)}mm（图框左下角为网格原点 0,0）")
        c.restoreState()

        # 左上角针管笔配色图例条
        lx = (spec.frame_x0 + 4.0) * mm
        ly = (spec.frame_y1 - 6.0) * mm
        c.setFillColor(Color(1, 1, 1, alpha=0.88))
        c.setStrokeColor(Color(0.6, 0.6, 0.6))
        c.setLineWidth(0.2 * mm)
        c.rect(lx - 2 * mm, ly - 3.2 * mm, 138 * mm, 7.5 * mm, fill=1, stroke=1)
        legend_items = [
            (Color(0.85, 0.12, 0.12), "红: 0.6mm剖切"),
            (black, "黑: 0.5mm粗轮廓"),
            (Color(0.08, 0.36, 0.78), "蓝: 0.3mm中结构"),
            (Color(0.2, 0.58, 0.3), "绿: 0.1mm尺寸"),
        ]
        cur_x = lx
        c.setFont(font_name, 7)
        for col, txt in legend_items:
            c.setStrokeColor(col)
            c.setLineWidth(0.6 * mm)
            c.line(cur_x, ly + 0.5 * mm, cur_x + 5 * mm, ly + 0.5 * mm)
            c.setFillColor(col)
            c.drawString(cur_x + 6.2 * mm, ly - 0.8 * mm, txt)
            cur_x += 34 * mm

    # 3. 内图框粗实线 (GB/T 50001: 0.7mm)
    c.setStrokeColor(black)
    c.setLineWidth(LINE_WEIGHTS_MM["border"]["width_mm"] * mm)
    c.rect(spec.frame_x0 * mm, spec.frame_y0 * mm, spec.drawable_w * mm, spec.drawable_h * mm)

    # 4. 四边对中符号（伸入图框内 5mm）
    mid_x = 0.5 * (spec.frame_x0 + spec.frame_x1)
    mid_y = 0.5 * (spec.frame_y0 + spec.frame_y1)
    c.setLineWidth(0.35 * mm)
    c.line(mid_x * mm, spec.frame_y0 * mm, mid_x * mm, (spec.frame_y0 + 5.0) * mm)
    c.line(mid_x * mm, spec.frame_y1 * mm, mid_x * mm, (spec.frame_y1 - 5.0) * mm)
    c.line(spec.frame_x0 * mm, mid_y * mm, (spec.frame_x0 + 5.0) * mm, mid_y * mm)
    c.line(spec.frame_x1 * mm, mid_y * mm, (spec.frame_x1 - 5.0) * mm, mid_y * mm)

    # 5. 右下角国标学生作业标题栏
    tx0 = spec.frame_x1 - spec.title_w_mm
    ty0 = spec.frame_y0
    tw, th = spec.title_w_mm, spec.title_h_mm
    c.setFillColor(Color(1, 1, 1))
    c.setStrokeColor(black)
    c.setLineWidth(0.5 * mm)
    c.rect(tx0 * mm, ty0 * mm, tw * mm, th * mm, fill=1, stroke=1)

    # 内部格线（0.2mm 细实线）
    c.setLineWidth(0.2 * mm)
    row_h = th / 3.0
    c.line(tx0 * mm, (ty0 + row_h) * mm, (tx0 + tw) * mm, (ty0 + row_h) * mm)
    c.line(tx0 * mm, (ty0 + 2 * row_h) * mm, (tx0 + tw) * mm, (ty0 + 2 * row_h) * mm)
    # 竖分隔线
    c1 = tx0 + tw * 0.55
    c2 = tx0 + tw * 0.78
    c.line(c1 * mm, ty0 * mm, c1 * mm, (ty0 + 2 * row_h) * mm)
    c.line(c2 * mm, ty0 * mm, c2 * mm, (ty0 + 2 * row_h) * mm)

    date_str = meta.date_str or datetime.date.today().strftime("%Y-%m-%d")
    c.setFillColor(black)
    # 第 1 行（顶行）：工程/作业名称
    c.setFont(font_name, 10)
    c.drawCentredString((tx0 + tw * 0.5) * mm, (ty0 + 2.35 * row_h) * mm, f"{meta.project_name}（{sheet_tag}）")
    # 第 2 行：图名 | 比例 | 图号
    c.setFont(font_name, 8)
    c.drawString((tx0 + 2.5) * mm, (ty0 + 1.32 * row_h) * mm, f"图名: {meta.drawing_title}")
    c.drawString((c1 + 2.0) * mm, (ty0 + 1.32 * row_h) * mm, f"比例 1:{scale}")
    c.drawString((c2 + 2.0) * mm, (ty0 + 1.32 * row_h) * mm, f"图幅 {spec.code.split('_')[0]}")
    # 第 3 行：姓名/学号 | 日期 | 标准
    c.drawString((tx0 + 2.5) * mm, (ty0 + 0.32 * row_h) * mm, f"制图: {meta.student_name}  学号: {meta.student_id}")
    c.drawString((c1 + 2.0) * mm, (ty0 + 0.32 * row_h) * mm, f"{date_str}")
    c.drawString((c2 + 2.0) * mm, (ty0 + 0.32 * row_h) * mm, "CJJ/T 67")
    c.restoreState()


def _draw_north_arrow(c: canvas.Canvas, cx_mm: float, cy_mm: float, radius_mm: float, font_name: str, angle_deg: float = 0.0) -> None:
    """绘制 GB/T 50001 标准指北针。"""
    c.saveState()
    c.translate(cx_mm * mm, cy_mm * mm)
    c.rotate(-angle_deg)
    r = radius_mm * mm
    c.setStrokeColor(black)
    c.setLineWidth(0.25 * mm)
    c.circle(0, 0, r, stroke=1, fill=0)
    # 实心指针（尾部宽度约为半径 1/4）
    p = c.beginPath()
    p.moveTo(0, r)
    p.lineTo(-r * 0.22, -r * 0.85)
    p.lineTo(0, -r * 0.45)
    p.lineTo(r * 0.22, -r * 0.85)
    p.close()
    c.setFillColor(black)
    c.drawPath(p, stroke=1, fill=1)
    c.setFont(font_name, 8)
    c.drawCentredString(0, r + 1.5 * mm, "北")
    c.restoreState()


def _draw_dimension_line(
    c: canvas.Canvas,
    x0_mm: float,
    y0_mm: float,
    x1_mm: float,
    y1_mm: float,
    label: str,
    font_name: str,
    vertical: bool = False,
    color: Color = black,
) -> None:
    """绘制国标尺寸线（含 45° 短斜线起止符号）。"""
    c.saveState()
    c.setStrokeColor(color)
    c.setFillColor(color)
    c.setLineWidth(0.18 * mm)
    c.line(x0_mm * mm, y0_mm * mm, x1_mm * mm, y1_mm * mm)
    # 45° 粗短起止斜线
    c.setLineWidth(0.35 * mm)
    tick = 1.6
    for px, py in ((x0_mm, y0_mm), (x1_mm, y1_mm)):
        c.line((px - tick) * mm, (py - tick) * mm, (px + tick) * mm, (py + tick) * mm)
    c.setFont(font_name, 7.5)
    mx, my = 0.5 * (x0_mm + x1_mm), 0.5 * (y0_mm + y1_mm)
    if not vertical:
        c.drawCentredString(mx * mm, (my + 1.5) * mm, label)
    else:
        c.saveState()
        c.translate((mx - 1.8) * mm, my * mm)
        c.rotate(90)
        c.drawCentredString(0, 0, label)
        c.restoreState()
    c.restoreState()


def _draw_elevation_symbol(c: canvas.Canvas, x_mm: float, y_mm: float, text: str, font_name: str) -> None:
    """绘制国标 ±0.000 标高倒三角符号。"""
    c.saveState()
    c.setStrokeColor(black)
    c.setFillColor(black)
    c.setLineWidth(0.2 * mm)
    h = 3.0
    # 倒等腰直角三角形
    c.line(x_mm * mm, y_mm * mm, (x_mm - h) * mm, (y_mm + h) * mm)
    c.line(x_mm * mm, y_mm * mm, (x_mm + h) * mm, (y_mm + h) * mm)
    c.line((x_mm - h) * mm, (y_mm + h) * mm, (x_mm + 14.0) * mm, (y_mm + h) * mm)
    c.setFont(font_name, 7)
    c.drawString((x_mm + 3.5) * mm, (y_mm + h + 0.8) * mm, text)
    c.restoreState()


def _render_sheet_pdf(
    pdf_path: str,
    views: List[View2D],
    spec: PaperSpec,
    meta: DrawingMetadata,
    scale: int,
    boxes: List[Tuple[float, float, float, float]],
    is_grid_mode: bool,
) -> Dict[str, Any]:
    """渲染单份 PDF（成图版或毫米定位网格版），返回各视图精确毫米布局信息。"""
    font_name = _ensure_font()
    c = canvas.Canvas(pdf_path, pagesize=(spec.width_mm * mm, spec.height_mm * mm))
    sheet_tag = "毫米定位辅助版" if is_grid_mode else "国标成图参考版"
    _draw_gb_frame_and_titleblock(c, spec, meta, scale, font_name, sheet_tag, is_grid_mode)

    layer_colors = {
        "section_cut": Color(0.85, 0.12, 0.12) if is_grid_mode else black,
        "thick":       black,
        "medium":      Color(0.08, 0.36, 0.78) if is_grid_mode else Color(0.18, 0.18, 0.18),
        "thin":        Color(0.20, 0.58, 0.30) if is_grid_mode else Color(0.45, 0.45, 0.45),
    }

    layout_views: List[Dict[str, Any]] = []
    mm_per_m = 1000.0 / float(scale)

    for view, (bx, by, bw, bh) in zip(views, boxes):
        drawn_w = view.width_m * mm_per_m
        drawn_h = view.height_m * mm_per_m

        # 在视图盒内居中放置（底部留 14mm 给尺寸线和图名，左侧留 12mm 给竖向尺寸线）
        ox = bx + 12.0 + max(0.0, (bw - 16.0 - drawn_w) * 0.5)
        oy = by + 16.0 + max(0.0, (bh - 22.0 - drawn_h) * 0.5)

        # 绘制各层级矢量折线（先细后粗，保证粗线压在最上方）
        for layer_name in ("thin", "medium", "thick", "section_cut"):
            lw_mm = float(LINE_WEIGHTS_MM[layer_name]["width_mm"])
            c.setStrokeColor(layer_colors[layer_name])
            c.setLineWidth(lw_mm * mm)
            c.setLineCap(1)
            c.setLineJoin(1)
            for pl in view.polylines:
                if pl.layer != layer_name or len(pl.points) < 2:
                    continue
                p = c.beginPath()
                x0, y0 = pl.points[0]
                p.moveTo((ox + x0 * mm_per_m) * mm, (oy + y0 * mm_per_m) * mm)
                for px, py in pl.points[1:]:
                    p.lineTo((ox + px * mm_per_m) * mm, (oy + py * mm_per_m) * mm)
                if pl.closed:
                    p.close()
                c.drawPath(p, stroke=1, fill=0)

        # 立面图 / 剖面图加画国标粗地平线与 ±0.000 标高符号
        if view.view_id in ("front", "side", "section"):
            c.setStrokeColor(black)
            c.setLineWidth(0.6 * mm)
            c.line((ox - 6.0) * mm, oy * mm, (ox + drawn_w + 6.0) * mm, oy * mm)
            _draw_elevation_symbol(c, ox + drawn_w + 2.0, oy, "±0.000", font_name)

        # 平面图右上角画国标指北针
        if view.view_id == "plan":
            nr = 8.0 if spec.width_mm >= 350 else 6.0
            _draw_north_arrow(c, bx + bw - nr - 3.0, by + bh - nr - 5.0, nr, font_name, meta.north_angle_deg)

        # 国标总长/总宽尺寸标注（真实世界毫米）
        dim_col = layer_colors["thin"]
        dim_y = oy - 6.5
        dim_x = ox - 6.5
        # 尺寸界线
        c.setStrokeColor(dim_col)
        c.setLineWidth(0.15 * mm)
        c.line(ox * mm, (oy - 1.5) * mm, ox * mm, (dim_y - 2.0) * mm)
        c.line((ox + drawn_w) * mm, (oy - 1.5) * mm, (ox + drawn_w) * mm, (dim_y - 2.0) * mm)
        c.line((ox - 1.5) * mm, oy * mm, (dim_x - 2.0) * mm, oy * mm)
        c.line((ox - 1.5) * mm, (oy + drawn_h) * mm, (dim_x - 2.0) * mm, (oy + drawn_h) * mm)

        _draw_dimension_line(
            c, ox, dim_y, ox + drawn_w, dim_y,
            f"{int(round(view.width_m * 1000))}", font_name, vertical=False, color=dim_col,
        )
        _draw_dimension_line(
            c, dim_x, oy, dim_x, oy + drawn_h,
            f"{int(round(view.height_m * 1000))}", font_name, vertical=True, color=dim_col,
        )

        # 国标图名 + 比例 + 双下划线
        title_cx = ox + drawn_w * 0.5
        title_y = oy - 13.0
        c.setFillColor(black)
        c.setFont(font_name, 9.5)
        title_txt = f"{view.title}  1:{scale}"
        c.drawCentredString(title_cx * mm, title_y * mm, title_txt)
        tw_est = max(24.0, len(title_txt) * 3.0)
        c.setStrokeColor(black)
        c.setLineWidth(0.45 * mm)
        c.line((title_cx - tw_est * 0.5) * mm, (title_y - 1.2) * mm, (title_cx + tw_est * 0.5) * mm, (title_y - 1.2) * mm)
        c.setLineWidth(0.18 * mm)
        c.line((title_cx - tw_est * 0.5) * mm, (title_y - 2.2) * mm, (title_cx + tw_est * 0.5) * mm, (title_y - 2.2) * mm)

        # 毫米定位模式：绘制每个关键点的红点十字 + 相对内图框左下角 (0,0) 的精确毫米坐标！
        kp_records: List[Dict[str, Any]] = []
        for kp in view.key_points:
            px_paper = ox + kp.x_m * mm_per_m
            py_paper = oy + kp.y_m * mm_per_m
            fx_mm = round(px_paper - spec.frame_x0, 1)
            fy_mm = round(py_paper - spec.frame_y0, 1)
            kp_records.append({
                "label": kp.label,
                "desc": kp.desc,
                "frame_x_mm": fx_mm,
                "frame_y_mm": fy_mm,
                "real_x_m": round(kp.x_m, 3),
                "real_y_m": round(kp.y_m, 3),
            })
            if is_grid_mode:
                c.saveState()
                c.setStrokeColor(Color(0.88, 0.10, 0.10))
                c.setFillColor(Color(0.88, 0.10, 0.10))
                c.setLineWidth(0.25 * mm)
                c.circle(px_paper * mm, py_paper * mm, 1.0 * mm, stroke=1, fill=1)
                c.setFont(font_name, 6.2)
                c.drawString((px_paper + 1.5) * mm, (py_paper + 1.2) * mm, f"{kp.label}({fx_mm},{fy_mm})")
                c.restoreState()

        layout_views.append({
            "view_id": view.view_id,
            "title": view.title,
            "real_w_m": round(view.width_m, 3),
            "real_h_m": round(view.height_m, 3),
            "drawn_w_mm": round(drawn_w, 1),
            "drawn_h_mm": round(drawn_h, 1),
            "origin_from_frame_x_mm": round(ox - spec.frame_x0, 1),
            "origin_from_frame_y_mm": round(oy - spec.frame_y0, 1),
            "polyline_counts": {
                layer: sum(1 for pl in view.polylines if pl.layer == layer)
                for layer in ("section_cut", "thick", "medium", "thin")
            },
            "key_points": kp_records,
            "notes": view.notes,
        })

    c.showPage()
    c.save()
    return {
        "paper": spec.code,
        "paper_name": spec.name,
        "paper_w_mm": spec.width_mm,
        "paper_h_mm": spec.height_mm,
        "margin_left_mm": spec.margin_left_mm,
        "margin_other_mm": spec.margin_other_mm,
        "title_w_mm": spec.title_w_mm,
        "title_h_mm": spec.title_h_mm,
        "scale": scale,
        "views": layout_views,
    }


def _pdf_to_png(pdf_path: str, png_path: str, dpi: int = 200) -> None:
    """使用 Google PDFium 引擎将矢量 PDF 高速渲染为高清 PNG。"""
    doc = pdfium.PdfDocument(pdf_path)
    page = doc[0]
    scale = dpi / 72.0
    bitmap = page.render(scale=scale)
    pil_img = bitmap.to_pil()
    pil_img.save(png_path, format="PNG")
    doc.close()


def generate_drawing_package(
    output_dir: str,
    views: List[View2D],
    meta: DrawingMetadata,
) -> Dict[str, Any]:
    """
    一键生成：
    1. gb_standard.pdf & gb_standard.png（国标成图参考版）
    2. hand_draw_grid.pdf & hand_draw_grid.png（毫米坐标网格定位版）
    并返回完整版面坐标数据 layout_info。
    """
    os.makedirs(output_dir, exist_ok=True)
    spec = PAPER_SPECS.get(meta.paper_code, PAPER_SPECS["A3_L"])
    boxes = _compute_view_boxes(spec, len(views))

    # 统一比例：取所有视图中需要的最大分母比例，确保“长对正、高平齐、宽相等”
    if meta.scale_override and meta.scale_override > 0:
        scale = int(meta.scale_override)
    else:
        needed_scales = []
        for v, (_, _, bw, bh) in zip(views, boxes):
            s = choose_best_gb_scale(v.width_m, v.height_m, bw - 20.0, bh - 26.0, fill_ratio=0.82)
            needed_scales.append(s)
        scale = max(needed_scales) if needed_scales else 50

    std_pdf = os.path.join(output_dir, "gb_standard.pdf")
    std_png = os.path.join(output_dir, "gb_standard.png")
    grid_pdf = os.path.join(output_dir, "hand_draw_grid.pdf")
    grid_png = os.path.join(output_dir, "hand_draw_grid.png")

    layout_info = _render_sheet_pdf(std_pdf, views, spec, meta, scale, boxes, is_grid_mode=False)
    _render_sheet_pdf(grid_pdf, views, spec, meta, scale, boxes, is_grid_mode=True)

    _pdf_to_png(std_pdf, std_png, dpi=180)
    _pdf_to_png(grid_pdf, grid_png, dpi=180)

    return {
        "layout": layout_info,
        "files": {
            "gb_standard_pdf": std_pdf,
            "gb_standard_png": std_png,
            "hand_draw_grid_pdf": grid_pdf,
            "hand_draw_grid_png": grid_png,
        },
    }
