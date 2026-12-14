"""
“把我们当新手手把手教”保姆级手绘攻略生成器
根据当前图纸的实际毫米坐标、比例尺、视图构成，动态生成：
1. 结构化 JSON 分步清单（供手机端互动打勾）
2. 可打印的 A4 中文手绘指导手册 PDF (hand_draw_guide.pdf)
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List

from reportlab.lib.colors import Color, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .drawing_engine import _ensure_font
from .models import DrawingMetadata, ProcessReport


def build_hand_draw_guide(
    output_dir: str,
    layout: Dict[str, Any],
    report: ProcessReport,
    meta: DrawingMetadata,
) -> Dict[str, Any]:
    """生成保姆级手绘攻略 JSON 与可打印 PDF。"""
    paper_name = layout["paper_name"]
    pw = layout["paper_w_mm"]
    ph = layout["paper_h_mm"]
    ml = layout["margin_left_mm"]
    mo = layout["margin_other_mm"]
    tw = layout["title_w_mm"]
    th = layout["title_h_mm"]
    scale = layout["scale"]
    inner_w = round(pw - ml - mo, 1)
    inner_h = round(ph - 2 * mo, 1)

    steps: List[Dict[str, Any]] = []

    # 第 0 步：工具准备
    steps.append({
        "step_no": 0,
        "title": "第 0 步：桌面与画具准备（2 分钟）",
        "pen": "无需下笔，先备齐工具",
        "items": [
            f"准备 1 张空白 {paper_name} 绘图纸（建议 160g~200g 素描纸或硫酸纸，不易渗墨）。",
            "把纸横/竖摆正，用美纹纸胶带贴住纸张四个角，牢牢固定在画板或平整桌面上（千万不要边画边转纸）。",
            "按粗细排好 4 支笔：2H 铅笔（打底稿用，千万别用力压出印子）、0.1mm 针管笔（尺寸/标高/细线）、0.3mm 针管笔（内部结构线）、0.5mm 或 0.7mm 针管笔（图框/主轮廓/剖切线）。",
            "备好丁字尺（或 40cm 以上长直尺）、一副三角板、橡皮、纸巾（随时擦尺子边缘防蹭黑画面）。",
            f"打开配套的《毫米定位辅助版》高清图放到手机/平板旁，记住一条铁律：本套图纸比例统一为 1:{scale}，也就是说真实世界 1 米 = 图纸上 {round(1000.0/scale, 2)} 毫米。",
        ],
    })

    # 第 1 步：画国标图框与标题栏
    row_h = round(th / 3.0, 1)
    steps.append({
        "step_no": 1,
        "title": "第 1 步：用 2H 铅笔定出国标图框与标题栏（5 分钟）",
        "pen": "先用 2H 铅笔轻画定位 → 最后上墨阶段再用 0.7mm/0.5mm 针管笔描粗",
        "items": [
            f"装订边在左侧：从纸张【左边缘】向右量 {ml:.0f}mm，画一条通天竖线（这就是后续所有 X 坐标的 0 刻度线）。",
            f"其余三边留白：分别从纸张【上、右、下边缘】向内量 {mo:.0f}mm，各画一条直线，四条线围出一个 {inner_w}mm × {inner_h}mm 的大矩形，即国标内图框。",
            "四边对中符号：分别找到内图框上、下、左、右四条边的正中点，向框内画一条 5mm 长的小短线（国标 GB/T 50001 规范细节，加分项）。",
            f"右下角标题栏：从内图框右下角向左量 {tw:.0f}mm、向上量 {th:.0f}mm，画一个 {tw:.0f}mm × {th:.0f}mm 的矩形；横向三等分（每行高约 {row_h}mm），下面两行分别在距左 {round(tw*0.55,1)}mm 和 {round(tw*0.78,1)}mm 处画竖线隔开。",
        ],
    })

    # 第 2 步：各视图定位方框与关键点毫米坐标
    view_items: List[str] = [
        "以【内图框左下角】为唯一原点 (X=0, Y=0)：X 表示从内图框左边向右量多少毫米，Y 表示从内图框底边向上量多少毫米。",
        "下面按顺序用 2H 铅笔画出每个视图的“外包围参考框”和关键定位点，画完这些点，你的图绝对不会画偏、也不会出界：",
    ]
    for v in layout["views"]:
        ox = v["origin_from_frame_x_mm"]
        oy = v["origin_from_frame_y_mm"]
        dw = v["drawn_w_mm"]
        dh = v["drawn_h_mm"]
        view_items.append(
            f"【{v['title']}】位置：从左框向右 {ox}mm、从底框向上 {oy}mm 处起笔，画一个 宽 {dw}mm × 高 {dh}mm 的铅笔轻框"
            f"（对应实物 {v['real_w_m']}m × {v['real_h_m']}m）。"
        )
        kp_strs = [f"{kp['label']}({kp['frame_x_mm']}mm, {kp['frame_y_mm']}mm)" for kp in v["key_points"][:6]]
        if kp_strs:
            view_items.append(f"  ↳ {v['title']} 必点关键坐标：" + "；".join(kp_strs) + "。")

    steps.append({
        "step_no": 2,
        "title": "第 2 步：2H 铅笔“点点连线”打底稿（10~15 分钟）",
        "pen": "2H 铅笔（极轻，能看清就行）",
        "items": view_items,
    })

    # 第 3 步：照着毫米网格把轮廓与内部结构画出来
    detail_items: List[str] = [
        "对着《毫米定位辅助版》上的 10mm 浅蓝方格网（每 50mm 有一条深蓝主线），逐格对照把主体外轮廓用 2H 铅笔轻轻勾出来。",
        "画直线务必用丁字尺配合三角板推着画，千万不要徒手拉长直线。",
    ]
    for v in layout["views"]:
        counts = v["polyline_counts"]
        tip = f"【{v['title']}】重点："
        if v["view_id"] == "plan":
            tip += "先画最大外轮廓和墙体/边界，再补内部家具/铺装/植物图例；右上角留空画国标指北针（圆直径约 16mm，实心尖头朝北）。"
        elif v["view_id"] in ("front", "side"):
            tip += "先在底边画一条超出物体左右各 6mm 的水平地平线（后续用最粗笔描），再由下往上画立面轮廓和内部转折线。"
        elif v["view_id"] == "section":
            tip += "红线是被刀切开的实体断面（后续用最粗笔描实，内部可用 0.1mm 笔打 45° 细斜线填充），蓝/黑线是切面背后看到的立面投影。"
        else:
            tip += "先画外轮廓大形，再补内部结构转折线。"
        if counts.get("section_cut", 0) > 0:
            tip += f"（本图含剖切粗线 {counts['section_cut']} 段、主轮廓 {counts['thick']} 段、内部线 {counts['medium']} 段）"
        detail_items.append(tip)

    steps.append({
        "step_no": 3,
        "title": "第 3 步：铅笔细化轮廓与园林要素（15~25 分钟）",
        "pen": "2H 铅笔",
        "items": detail_items,
    })

    # 第 4 步：针管笔分级上墨（绝对防蹭脏顺序）
    steps.append({
        "step_no": 4,
        "title": "第 4 步：针管笔分级上墨——按颜色换笔，严禁蹭脏（15~20 分钟）",
        "pen": "0.1mm → 0.3mm → 0.5mm → 0.7mm 针管笔",
        "items": [
            "看《毫米定位辅助版》的颜色换笔：【绿色线 → 0.1mm】【蓝色线 → 0.3mm】【黑色线 → 0.5mm】【红色剖切线与最外框 → 0.6/0.7mm】。",
            "黄金防蹭脏顺序：永远【从上往下】画完所有水平线，再【从左往右】画完所有竖直线，最后画斜线和曲线！每次移动尺子前等 3~5 秒让墨水干透。",
            "线宽层次是拿高分的关键：粗实线（主轮廓、地平线、剖切面）一定要明显比内部中线粗一倍，远远看去画面立刻有立体感和专业感。",
            "等全部墨水彻底干透（约 2 分钟）后，用干净橡皮顺着一个方向轻轻擦掉所有 2H 铅笔底稿。",
        ],
    })

    # 第 5 步：标注、标高与国标长仿宋工程字
    steps.append({
        "step_no": 5,
        "title": "第 5 步：画尺寸标注、图名与工程字（10 分钟）",
        "pen": "0.1mm 针管笔（尺寸线/标高）+ 0.3mm 针管笔（数字与文字）",
        "items": [
            "尺寸线（0.1mm）：在每个视图下方 6.5mm 和左侧 6.5mm 处画尺寸线，两端用 0.3mm 笔画 45° 粗短起止斜线（不要画箭头！建筑/园林国标用 45° 短斜线）。",
            "尺寸数字单位一律为【毫米 (mm)】（例如 4.2m 写 4200，0.65m 写 650），水平尺寸数字写在尺寸线【上方】，竖向尺寸数字字头朝左写在尺寸线【左侧】。",
            "写字不丑的秘诀：写图名、标题栏文字前，先用 2H 铅笔画两条间距 3.5mm~5mm 的极轻平行线当作“四线三格”，把汉字顶着上下线写瘦高一点（高宽比约 3:2），立刻像国标长仿宋！",
            "每个视图正下方写图名和比例（如“平面图 1:50”），下面画一粗（0.5mm）一细（0.15mm）两条平行下划线。",
            f"填满右下角标题栏：作业名《{meta.project_name}》、图名《{meta.drawing_title}》、比例 1:{scale}、你的姓名、学号和日期。",
        ],
    })

    # 第 6 步：防扣分自查清单
    steps.append({
        "step_no": 6,
        "title": "第 6 步：交作业前 1 分钟“防扣分自查表”",
        "pen": "肉眼检查 + 局部补漏",
        "items": [
            "检查装订边是否在左侧（25mm）？其余三边是否为 5mm？",
            "检查平面图有没有画【指北针】？立面/剖面图有没有画【粗地平线】和【±0.000 标高三角】？",
            "检查尺寸标注数字是不是全用毫米（mm），有没有把竖向数字写倒？",
            "检查粗/中/细三种线宽拉没拉开差距？（如果全图一样粗，立刻拿 0.5mm 把外轮廓和地平线再加粗一遍！）",
            "检查标题栏姓名、学号、比例、日期有没有漏填，画面有没有铅笔灰或黑指印。",
        ],
    })

    guide_data = {
        "title": f"{meta.project_name} - 保姆级手绘操作攻略",
        "paper_name": paper_name,
        "scale": f"1:{scale}",
        "model_bbox_m": list(report.bbox_m),
        "denoise_summary": report.denoise_summary,
        "steps": steps,
    }

    json_path = os.path.join(output_dir, "hand_draw_guide.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(guide_data, f, ensure_ascii=False, indent=2)

    pdf_path = os.path.join(output_dir, "hand_draw_guide.pdf")
    _render_guide_pdf(pdf_path, guide_data)

    return {
        "guide": guide_data,
        "files": {
            "guide_json": json_path,
            "guide_pdf": pdf_path,
        },
    }


def _wrap_cn_text(text: str, max_chars: int = 44) -> List[str]:
    """简单可靠的中英文按字符宽度折行器。"""
    lines: List[str] = []
    cur = ""
    cur_w = 0.0
    for ch in text:
        w = 1.0 if ord(ch) > 127 else 0.55
        if cur_w + w > max_chars:
            lines.append(cur)
            cur = ch
            cur_w = w
        else:
            cur += ch
            cur_w += w
    if cur:
        lines.append(cur)
    return lines


def _render_guide_pdf(pdf_path: str, guide_data: Dict[str, Any]) -> None:
    """将保姆级攻略渲染为清晰易读的 A4 竖版 PDF 手册。"""
    font_name = _ensure_font()
    c = canvas.Canvas(pdf_path, pagesize=A4)
    pw, ph = A4
    margin_x = 18 * mm
    y = ph - 18 * mm

    def new_page() -> float:
        c.showPage()
        return ph - 18 * mm

    # 封面页眉
    c.setFillColor(Color(0.10, 0.25, 0.45))
    c.setFont(font_name, 16)
    c.drawString(margin_x, y, guide_data["title"])
    y -= 7 * mm
    c.setFillColor(Color(0.35, 0.35, 0.35))
    c.setFont(font_name, 9.5)
    bbox = guide_data["model_bbox_m"]
    c.drawString(
        margin_x, y,
        f"图幅: {guide_data['paper_name']}  |  统一比例: {guide_data['scale']}  |  实物外包尺寸: {bbox[0]}m × {bbox[1]}m × {bbox[2]}m",
    )
    y -= 4 * mm
    c.setStrokeColor(Color(0.10, 0.25, 0.45))
    c.setLineWidth(0.5 * mm)
    c.line(margin_x, y, pw - margin_x, y)
    y -= 7 * mm

    # 降噪处理摘要
    if guide_data.get("denoise_summary"):
        c.setFillColor(Color(0.15, 0.45, 0.22))
        c.setFont(font_name, 10)
        c.drawString(margin_x, y, "【本次扫描降噪与预处理结果】")
        y -= 5 * mm
        c.setFillColor(black)
        c.setFont(font_name, 8.8)
        for note in guide_data["denoise_summary"]:
            for line in _wrap_cn_text(f"• {note}", 50):
                if y < 20 * mm:
                    y = new_page()
                c.drawString(margin_x + 2 * mm, y, line)
                y -= 4.5 * mm
        y -= 3 * mm

    # 逐步手绘攻略
    for step in guide_data["steps"]:
        if y < 32 * mm:
            y = new_page()
        # 步骤标题条
        c.setFillColor(Color(0.93, 0.96, 1.0))
        c.rect(margin_x, y - 2 * mm, pw - 2 * margin_x, 7.5 * mm, fill=1, stroke=0)
        c.setFillColor(Color(0.08, 0.24, 0.48))
        c.setFont(font_name, 11)
        c.drawString(margin_x + 2.5 * mm, y + 0.3 * mm, step["title"])
        y -= 6.5 * mm

        c.setFillColor(Color(0.70, 0.22, 0.10))
        c.setFont(font_name, 9)
        c.drawString(margin_x + 2 * mm, y, f"使用工具：{step['pen']}")
        y -= 5.2 * mm

        c.setFillColor(black)
        c.setFont(font_name, 9.2)
        for item in step["items"]:
            wrapped = _wrap_cn_text(f"□ {item}", 46)
            for idx, line in enumerate(wrapped):
                if y < 18 * mm:
                    y = new_page()
                    c.setFont(font_name, 9.2)
                    c.setFillColor(black)
                prefix_x = margin_x + (2 * mm if idx == 0 else 6 * mm)
                c.drawString(prefix_x, y, line)
                y -= 4.8 * mm
            y -= 1.0 * mm
        y -= 3 * mm

    c.showPage()
    c.save()
