# Landscape Draw Assistance（园林国标制图 & 保姆级手绘助手）

> 一款面向园林工程与风景园林制图的自动化辅助工具（MVP）。  
> 支持将 **3D 扫描模型（OBJ / GLB / USDZ 等）** 或 **实拍照片** 自动转换为符合国家制图规范的 **标准工程三视图 / 图纸包（PDF / PNG）**，并同步生成带网格坐标与分步指导的 **手绘辅助图纸与指引文档**。

---

## ✨ 核心功能

- **3D 模型自动化制图管线（`app/mesh_pipeline.py`）**：基于 `trimesh` 与 `pyvista` 对导入的 3D 网格进行清理、姿态校正与多视图投影提取。
- **照片转工程视图管线（`app/photo_pipeline.py`）**：基于 OpenCV 提取轮廓与关键线条，辅助快速生成参考视图。
- **国标制图规范引擎（`app/gb_standards.py` & `app/drawing_engine.py`）**：基于 `reportlab` 与 `pypdfium2` 按国标图幅、线型、比例与图签要求输出矢量 PDF 与高清 PNG 图纸。
- **保姆级手绘指南生成（`app/guide_generator.py`）**：自动生成手绘参考网格图（`hand_draw_grid`）与分步手绘指导（`hand_draw_guide.pdf` / `.json`）。
- **局域网 Web 交互界面（`app/main.py` & `app/static/index.html`）**：基于 FastAPI + Uvicorn 提供 Web 端上传与预览，启动时自动输出本机局域网 IP，支持手机与电脑跨端访问。

---

## 📂 项目结构

```text
Landscape_draw_assistance/
├── run.py                    # 一键启动脚本（自动打印电脑与手机局域网访问地址）
├── test_mvp.py               # MVP 端到端测试脚本
├── requirements.txt          # Python 第三方依赖清单
├── app/
│   ├── main.py               # FastAPI 后端服务与 API 路由
│   ├── models.py             # 数据模型定义（DrawingMetadata / View2D / ProcessReport 等）
│   ├── mesh_pipeline.py      # 3D 网格清洗与正交投影提取
│   ├── photo_pipeline.py     # 实拍图像轮廓提取管线
│   ├── gb_standards.py       # 园林工程国标图幅、线宽与比例规范定义
│   ├── drawing_engine.py     # PDF / PNG 工程图纸与网格图渲染引擎
│   ├── guide_generator.py    # 分步手绘指南生成器
│   └── static/
│       └── index.html        # 前端 Web 交互页面
├── LICENSE                   # 开源协议
└── README.md                 # 本说明文档
```

> 注：运行生成的临时图纸目录 `outputs/`、本地大体积 3D 测试模型目录 `TEST/` 及 `__pycache__/` 已通过 `.gitignore` 排除。

---

## 🚀 快速开始

### 1. 安装依赖（推荐 Python 3.10+）

```powershell
pip install -r requirements.txt
```

### 2. 启动本地服务

```powershell
python run.py
```

启动后终端将打印本机与局域网访问地址（默认端口 `8000`）：
- 电脑访问：`http://127.0.0.1:8000`
- 手机访问：`http://<你的局域网IP>:8000`

### 3. 运行测试

```powershell
python test_mvp.py
```

---

## License

本项目遵循根目录 [`LICENSE`](LICENSE) 开源协议。
