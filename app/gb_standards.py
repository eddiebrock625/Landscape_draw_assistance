"""
中国国标园林与建筑制图规范参数库
参考标准：
- GB/T 50001-2017 《房屋建筑制图统一标准》
- GB/T 50103-2010 《总图制图标准》
- CJJ/T 67-2015   《风景园林制图标准》
"""

from dataclasses import dataclass
from typing import Dict, List, Tuple
import os


@dataclass(frozen=True)
class PaperSpec:
    code: str
    name: str
    width_mm: float
    height_mm: float
    margin_left_mm: float   # 装订边 a (GB/T 50001: A3/A4 = 25mm)
    margin_other_mm: float  # 非装订边 c (GB/T 50001: A3/A4 = 5mm)
    title_w_mm: float       # 右下角标题栏宽
    title_h_mm: float       # 右下角标题栏高

    @property
    def frame_x0(self) -> float:
        return self.margin_left_mm

    @property
    def frame_y0(self) -> float:
        return self.margin_other_mm

    @property
    def frame_x1(self) -> float:
        return self.width_mm - self.margin_other_mm

    @property
    def frame_y1(self) -> float:
        return self.height_mm - self.margin_other_mm

    @property
    def drawable_w(self) -> float:
        return self.frame_x1 - self.frame_x0

    @property
    def drawable_h(self) -> float:
        return self.frame_y1 - self.frame_y0


PAPER_SPECS: Dict[str, PaperSpec] = {
    "A3_L": PaperSpec("A3_L", "A3 横版 (420×297mm)", 420.0, 297.0, 25.0, 5.0, 140.0, 32.0),
    "A3_P": PaperSpec("A3_P", "A3 竖版 (297×420mm)", 297.0, 420.0, 25.0, 5.0, 130.0, 32.0),
    "A4_L": PaperSpec("A4_L", "A4 横版 (297×210mm)", 297.0, 210.0, 25.0, 5.0, 115.0, 26.0),
    "A4_P": PaperSpec("A4_P", "A4 竖版 (210×297mm)", 210.0, 297.0, 25.0, 5.0, 110.0, 26.0),
}

# 国标常用工程/园林比例（1 : N）
GB_SCALES: List[int] = [1, 2, 3, 4, 5, 10, 15, 20, 25, 30, 40, 50, 75, 100, 150, 200, 250, 300, 500, 1000]

# 国标线宽分级（以手绘针管笔常用 b=0.5mm 组为准）
LINE_WEIGHTS_MM: Dict[str, Dict[str, object]] = {
    "border":      {"width_mm": 0.7,  "pen": "0.7mm 或 0.5mm 针管笔", "usage": "内图框线、剖切符号粗短线"},
    "section_cut": {"width_mm": 0.6,  "pen": "0.5mm~0.7mm 针管笔",   "usage": "剖面图被剖切到的实体轮廓线"},
    "thick":       {"width_mm": 0.5,  "pen": "0.5mm 针管笔",         "usage": "主要可见外轮廓线、标题栏外框"},
    "medium":      {"width_mm": 0.3,  "pen": "0.3mm 针管笔",         "usage": "次要结构转折线、内部构件线、图例主体"},
    "thin":        {"width_mm": 0.15, "pen": "0.1mm 针管笔",         "usage": "尺寸标注线、标高线、剖面45°填充线、辅助线"},
    "grid":        {"width_mm": 0.1,  "pen": "2H 铅笔（极轻，画完擦除）", "usage": "10mm 毫米定位辅助方格网"},
}

# 中文字体路径探测（优先仿宋，贴近国标长仿宋工程字）
FONT_CANDIDATES: List[Tuple[str, str]] = [
    ("GBFangSong", r"C:\Windows\Fonts\simfang.ttf"),
    ("GBSimHei",   r"C:\Windows\Fonts\simhei.ttf"),
    ("GBSimSun",   r"C:\Windows\Fonts\simsun.ttc"),
    ("GBYaHei",    r"C:\Windows\Fonts\msyh.ttc"),
]


def find_gb_font() -> Tuple[str, str]:
    """返回系统中可用的国标中文字体 (字体名, 路径)。"""
    for name, path in FONT_CANDIDATES:
        if os.path.exists(path):
            return name, path
    return "Helvetica", ""


def choose_best_gb_scale(
    real_w_m: float,
    real_h_m: float,
    box_w_mm: float,
    box_h_mm: float,
    fill_ratio: float = 0.78,
) -> int:
    """
    根据物体真实尺寸(米)与图框可用盒尺寸(毫米)，
    从国标常用比例表 GB_SCALES 中选择能装下且最饱满的比例 1:N。
    """
    real_w_mm = max(real_w_m * 1000.0, 1.0)
    real_h_mm = max(real_h_m * 1000.0, 1.0)
    avail_w = max(box_w_mm * fill_ratio, 10.0)
    avail_h = max(box_h_mm * fill_ratio, 10.0)

    min_scale = max(real_w_mm / avail_w, real_h_mm / avail_h)
    for s in GB_SCALES:
        if s >= min_scale:
            return s
    return GB_SCALES[-1]
