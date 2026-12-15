# 3D 点云标注与清洗平台

[English README](README.md)

![Python](https://img.shields.io/badge/Python-3.10%20%7C%203.11%20%7C%203.12-blue)
![GUI](https://img.shields.io/badge/UI-PySide6%20%2B%20VTK-2a9d8f)
![CI](https://github.com/chunshuyun/pointcloud-annotator/actions/workflows/ci.yml/badge.svg)
![License](https://img.shields.io/badge/License-MIT-green)

基于 **PySide6 + VTK + Open3D + NumPy** 构建的轻量级原生桌面 3D 点云逐点标注与数据清洗工具，面向工业质检与 3D 感知数据集构建场景，重点保障**原始点序（`source_index`）严格对齐**、**数据可溯源**与**防误覆盖**。

![软件界面截图](docs/screenshot.png)

---

## 核心特性

- **原生三层 VTK 渲染管线**
  - 注入自定义 GLSL 片段着色器，将方形点云像素裁剪为清晰的圆形点；
  - 独立深度暗显层（Ghost Layer）在切片时弱化范围外的点，保留整体空间参考；
  - 独立 2D 屏幕空间叠加层绘制多边形圈选轮廓与定位圆环，不干扰 3D 深度缓冲。
- **高效多边形穿透圈选 + 深度切片**
  - 基于 NumPy 向量化奇偶射线法，在设定的远端/近端深度区间内快速框选前后层点云；
  - 载入时自动执行 PCA 主轴对齐与单位球归一化，旋转观察手感一致。
- **待确认点快速定位**
  - 一键开启「查找待确认点」，自动高亮未标注点（`label = -1`），支持「上一个 / 下一个」逐点居中聚焦并用金色圆环标记。
- **工程级数据安全机制**
  - **点序严格保留**：导入、编辑、导出全流程保留 `source_index`；
  - **RLE 区间压缩与撤销/重做**：草稿仅存储相对原始标签的半开区间差异（`[start, end, label]`）；
  - **原子写入与并发保护**：采用临时文件 + `os.replace`、`revision` 乐观锁以及 `QLockFile` 单工作区防多开锁；
  - **软删除与版本化导出**：删除扫描自动归档至 `trash/`；支持单文件 `.txt` 导出与带 `manifest.json`（含 SHA-256 校验与改动统计）的版本化 `.npz` 导出。
- **开箱即用的内置示例**
  - 仓库自带合成机械法兰点云（`examples/demo_flange_part.txt` 与 `.ply`），首次启动自动载入，无需准备数据集即可立即体验完整标注流程。

---

## 快速开始

### 方式一：标准 Python 环境（Windows / Linux / macOS）

```bash
git clone https://github.com/chunshuyun/pointcloud-annotator.git
cd pointcloud-annotator

python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux / macOS:
source .venv/bin/activate

pip install -e .
python main.py
```

### 方式二：Windows 一键初始化与打包

```powershell
# 初始化虚拟环境并安装依赖
powershell -ExecutionPolicy Bypass -File .\Setup.ps1

# 启动桌面软件
.\launch.cmd

# 打包独立 Windows EXE（产物位于 dist\PointCloudAnnotator\PointCloudAnnotator.exe）
powershell -ExecutionPolicy Bypass -File .\Build.ps1
```

### 常用启动参数

```bash
python main.py --workspace ./my_workspace   # 指定自定义工作区目录
python main.py --no-demo                    # 启动为空工作区（不自动载入内置示例）
python main.py --check                      # 检查 VTK / Open3D 依赖是否正常
```

---

## 操作说明与快捷键

| 操作 | 键鼠方式 |
| --- | --- |
| 旋转视角 | 鼠标左键拖动 |
| 平移视角 | 鼠标右键拖动，或 `Shift` + 左键拖动 |
| 以鼠标为中心缩放 | 鼠标滚轮 |
| 添加多边形顶点 | 多边形模式下左键点击 |
| 闭合多边形并选点 | `Enter` / `Return` |
| 撤销上一个顶点 | `Backspace` |
| 清除当前选区 / 轮廓 | `Esc` |
| 撤销 / 重做标签改动 | `Ctrl+Z` / `Ctrl+Shift+Z` |
| 保存当前草稿 | `Ctrl+S` |
| 导入点云文件 | `Ctrl+O` 或直接将文件拖入窗口 |

---

## 项目结构

| 文件 | 职责 |
| --- | --- |
| `main.py` | 命令行入口、工作区定位与单实例文件锁（`QLockFile`） |
| `annotation_app/window.py` | 主窗口三栏布局、文件拖拽导入、`QThreadPool` 异步任务、复核与导出面板 |
| `annotation_app/viewport.py` | VTK 三层点云渲染、GLSL 圆形点、深度暗显与 2D 叠加层绘制 |
| `annotation_app/interaction.py` | 纯 NumPy 正交相机投影、向量化多边形选点与 RLE 标签历史栈 |
| `annotation_app/storage.py` | 内容寻址导入、RLE 草稿、乐观锁、回收站与版本化 NPZ/TXT 导出 |
| `annotation_app/cloud_import.py` | `.pcd` / `.ply` / `.xyz` / `.txt` / `.csv` 文件头校验与解析 |

---

## 测试验证

```bash
# 运行核心单元测试（投影、圈选、存储、乐观锁、PLY/TXT 读写）
python -m unittest discover -s tests -p "test_*.py" -v

# 运行真实 Qt/VTK 窗口端到端冒烟测试（含渲染帧像素级断言）
python -B tests/gui_smoke.py
```

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
