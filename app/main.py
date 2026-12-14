"""
FastAPI 后端服务：
- 支持手机浏览器远程访问电脑进行 3D 降噪与国标制图计算
- 自动扫描 D:\draw\园林制图\TEST 目录一键加载测试模型或照片
- 也支持手机端直接上传 .glb / .obj / .ply / .stl 或照片
"""

from __future__ import annotations

import datetime
import os
import shutil
import uuid
import zipfile
from dataclasses import asdict
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from .drawing_engine import generate_drawing_package
from .guide_generator import build_hand_draw_guide
from .mesh_pipeline import process_3d_model
from .models import DrawingMetadata
from .photo_pipeline import process_photo_to_view

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEST_DIR = os.path.join(BASE_DIR, "TEST")
OUTPUTS_DIR = os.path.join(BASE_DIR, "outputs")
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

os.makedirs(TEST_DIR, exist_ok=True)
os.makedirs(OUTPUTS_DIR, exist_ok=True)

EXT_3D = {".glb", ".gltf", ".obj", ".ply", ".stl"}
EXT_PHOTO = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
EXT_ZIP = {".zip"}


def _extract_model_from_zip(zip_path: str, extract_dir: str) -> str:
    """自动解压 zip 并在其中查找第一个支持的 3D 模型或照片文件。"""
    os.makedirs(extract_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)
    # 优先找 3D 模型（OBJ/GLB/PLY/STL），其次找照片
    for exts in (EXT_3D, EXT_PHOTO):
        for root, _, files in os.walk(extract_dir):
            for fname in sorted(files):
                if os.path.splitext(fname)[1].lower() in exts:
                    return os.path.join(root, fname)
    raise HTTPException(status_code=400, detail="压缩包中未找到支持的 3D 模型(.obj/.glb/.ply/.stl)或照片文件")

app = FastAPI(title="园林国标制图与保姆级手绘助手 MVP")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/outputs", StaticFiles(directory=OUTPUTS_DIR), name="outputs")


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    html_path = os.path.join(STATIC_DIR, "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        return HTMLResponse(f.read())


@app.get("/api/test-files")
def list_test_files() -> Dict[str, Any]:
    """递归扫描 TEST 文件夹（含子文件夹和 zip 包）中可用的 3D 模型和照片。"""
    items: List[Dict[str, Any]] = []
    if os.path.isdir(TEST_DIR):
        for root, _, files in os.walk(TEST_DIR):
            for fname in sorted(files):
                fpath = os.path.join(root, fname)
                rel = os.path.relpath(fpath, TEST_DIR).replace("\\", "/")
                ext = os.path.splitext(fname)[1].lower()
                if ext in EXT_3D:
                    ftype = "3d"
                elif ext in EXT_ZIP:
                    ftype = "zip"
                elif ext in EXT_PHOTO:
                    # 忽略 OBJ 附带的贴图/法线/AO纹理图，避免干扰列表
                    low = fname.lower()
                    if any(k in low for k in ("_tex", "_norm", "_ao", "baked_mesh")):
                        continue
                    ftype = "photo"
                else:
                    continue
                size_mb = round(os.path.getsize(fpath) / (1024 * 1024), 2)
                items.append({"name": rel, "type": ftype, "size_mb": size_mb})
    return {"test_dir": TEST_DIR, "files": items}


@app.post("/api/process")
async def process_model_or_photo(
    file: Optional[UploadFile] = File(default=None),
    test_filename: Optional[str] = Form(default=None),
    paper_code: str = Form(default="A3_L"),
    scene_mode: str = Form(default="auto"),
    denoise_strength: str = Form(default="medium"),
    up_axis: str = Form(default="auto"),
    yaw_deg: float = Form(default=0.0),
    simplify_level: float = Form(default=1.0),
    section_ratio: float = Form(default=0.5),
    views: str = Form(default="plan,front,side,section"),
    scale_override: int = Form(default=0),
    ref_width_m: float = Form(default=4.0),
    project_name: str = Form(default="风景园林制图期末作业"),
    drawing_title: str = Form(default="园林测绘多视图"),
    student_name: str = Form(default="待填写"),
    student_id: str = Form(default="待填写"),
) -> Dict[str, Any]:
    job_id = datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
    job_dir = os.path.join(OUTPUTS_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)

    # 1. 确定输入文件
    if file is not None and file.filename:
        safe_name = os.path.basename(file.filename)
        input_path = os.path.join(job_dir, f"input_{safe_name}")
        with open(input_path, "wb") as out:
            shutil.copyfileobj(file.file, out)
    elif test_filename:
        norm_rel = os.path.normpath(test_filename).lstrip("\\/")
        input_path = os.path.abspath(os.path.join(TEST_DIR, norm_rel))
        if not input_path.startswith(os.path.abspath(TEST_DIR)) or not os.path.isfile(input_path):
            raise HTTPException(status_code=404, detail=f"TEST 文件夹中找不到文件: {test_filename}")
    else:
        raise HTTPException(status_code=400, detail="请上传文件或从 TEST 文件夹选择一个测试文件")

    ext = os.path.splitext(input_path)[1].lower()
    if ext in EXT_ZIP:
        input_path = _extract_model_from_zip(input_path, os.path.join(job_dir, "unzipped"))
        ext = os.path.splitext(input_path)[1].lower()
    preview_glb_rel: Optional[str] = None

    try:
        if ext in EXT_3D:
            view_list = [v.strip() for v in views.split(",") if v.strip()]
            preview_glb_abs = os.path.join(job_dir, "preview_cleaned.glb")
            views_2d, report = process_3d_model(
                file_path=input_path,
                scene_mode=scene_mode,
                up_axis=up_axis,
                yaw_deg=yaw_deg,
                denoise_strength=denoise_strength,
                simplify_level=simplify_level,
                section_ratio=section_ratio,
                views_to_generate=view_list,
                preview_glb_path=preview_glb_abs,
            )
            if os.path.exists(preview_glb_abs):
                preview_glb_rel = f"/outputs/{job_id}/preview_cleaned.glb"
        elif ext in EXT_PHOTO:
            views_2d, report = process_photo_to_view(
                image_path=input_path,
                ref_width_m=ref_width_m,
                simplify_level=simplify_level,
            )
        else:
            raise HTTPException(status_code=400, detail=f"暂不支持的文件格式: {ext}")

        meta = DrawingMetadata(
            project_name=project_name.strip() or "风景园林制图期末作业",
            drawing_title=drawing_title.strip() or "园林测绘多视图",
            student_name=student_name.strip() or "待填写",
            student_id=student_id.strip() or "待填写",
            paper_code=paper_code,
            scale_override=scale_override if scale_override > 0 else None,
        )

        draw_res = generate_drawing_package(job_dir, views_2d, meta)
        guide_res = build_hand_draw_guide(job_dir, draw_res["layout"], report, meta)

        return {
            "job_id": job_id,
            "report": asdict(report),
            "layout": draw_res["layout"],
            "guide": guide_res["guide"],
            "urls": {
                "gb_standard_png": f"/outputs/{job_id}/gb_standard.png",
                "gb_standard_pdf": f"/outputs/{job_id}/gb_standard.pdf",
                "hand_draw_grid_png": f"/outputs/{job_id}/hand_draw_grid.png",
                "hand_draw_grid_pdf": f"/outputs/{job_id}/hand_draw_grid.pdf",
                "guide_pdf": f"/outputs/{job_id}/hand_draw_guide.pdf",
                "preview_glb": preview_glb_rel,
            },
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"处理失败: {exc}") from exc
