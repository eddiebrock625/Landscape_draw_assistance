"""
核心数据结构：统一 3D 模型投影与纯照片提取的输出格式，
使国标矢量排版引擎与保姆级手绘攻略引擎可以无缝复用。
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class Polyline2D:
    """2D 矢量折线（单位：真实世界米 m，原点位于该视图左下角 (0, 0)）"""
    points: List[Tuple[float, float]]
    layer: str = "thick"   # "section_cut" | "thick" | "medium" | "thin"
    closed: bool = False


@dataclass
class KeyPoint2D:
    """手绘定位关键点（用于毫米坐标定位图和手绘攻略表）"""
    label: str             # 如 "P1", "P2", "A1"
    x_m: float
    y_m: float
    desc: str = ""


@dataclass
class View2D:
    """单个标准工程视图（平面图 / 正立面 / 侧立面 / 剖面 / 轴测 / 照片校正图）"""
    view_id: str           # "plan" | "front" | "side" | "section" | "iso" | "photo"
    title: str             # 如 "平面图" / "正立面图" / "A-A 剖面图"
    width_m: float         # 视图真实宽度（米）
    height_m: float        # 视图真实高度（米）
    polylines: List[Polyline2D] = field(default_factory=list)
    key_points: List[KeyPoint2D] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    elevation_m: Optional[float] = None  # 若为剖面/平面切面，记录切面高度


@dataclass
class ProcessReport:
    """预处理与降噪统计报告（展示给用户，透明化降噪效果）"""
    source_type: str       # "3d" | "photo"
    filename: str
    raw_vertices: int = 0
    raw_faces: int = 0
    cleaned_vertices: int = 0
    cleaned_faces: int = 0
    removed_components: int = 0
    floor_tilt_deg: float = 0.0
    bbox_m: Tuple[float, float, float] = (0.0, 0.0, 0.0)  # (长X, 宽Y, 高Z)
    elapsed_sec: float = 0.0
    denoise_summary: List[str] = field(default_factory=list)


@dataclass
class DrawingMetadata:
    """图框标题栏信息"""
    project_name: str = "风景园林制图期末作业"
    drawing_title: str = "园林测绘多视图"
    student_name: str = "待填写"
    student_id: str = "待填写"
    paper_code: str = "A3_L"
    scale_override: Optional[int] = None   # None 表示自动按国标选最佳比例
    date_str: str = ""
    north_angle_deg: float = 0.0
