# 3D Point Cloud Annotation & Cleaning Platform

[中文文档](README_zh.md)

![Python](https://img.shields.io/badge/Python-3.10%20%7C%203.11%20%7C%203.12-blue)
![GUI](https://img.shields.io/badge/UI-PySide6%20%2B%20VTK-2a9d8f)
![CI](https://github.com/chunshuyun/pointcloud-annotator/actions/workflows/ci.yml/badge.svg)
![License](https://img.shields.io/badge/License-MIT-green)

A lightweight, native desktop application for **per-point 3D point cloud annotation, defect labeling, and dataset cleaning**, built with **PySide6**, **VTK**, **Open3D**, and **NumPy**.

Designed for high-precision industrial inspection and 3D perception workflows where preserving original point indices (`source_index`), tracking data provenance, and avoiding accidental overwrites matter.

![Application Screenshot](docs/screenshot.png)

---

## Key Features

- **Native 3-Layer VTK Rendering**
  - Custom GLSL fragment shader renders crisp circular points.
  - Dedicated ghost layer dims points outside the active depth slice while keeping spatial context visible.
  - 2D screen-space overlay layer draws polygon outlines and target rings without interfering with 3D depth buffers.
- **Fast Polygon Selection & Depth Slicing**
  - Vectorized NumPy even-odd ray-casting selects points across front/back layers within user-defined `far` / `near` depth bounds.
  - Automatic PCA principal-axis alignment and unit-sphere normalization on load for consistent inspection.
- **Pending-Point Locator**
  - One-click **Find Pending** mode highlights unlabeled points (`label = -1`) and steps through them (`Prev` / `Next`) with automatic camera centering and golden ring focus.
- **Production-Grade Data Safety**
  - **Row-identity preservation**: Keeps original `source_index` intact across imports, edits, and exports.
  - **RLE draft storage & Undo/Redo**: Label diffs are stored compactly as half-open intervals (`[start, end, label]`).
  - **Atomic writes & optimistic locking**: Uses temporary files + `os.replace`, `revision` conflict checks, and `QLockFile` workspace locking.
  - **Soft delete (`trash/`) & versioned export**: Exports timestamped `.npz` releases with `manifest.json`, per-scan SHA-256 hashes, and before/after label statistics, or standalone tab-separated `.txt` files.
- **Zero-Setup Demo Included**
  - Ships with a synthetic 3D flange point cloud (`examples/demo_flange_part.txt` & `.ply`) that auto-loads on first launch so you can test every feature immediately.

---

## Quick Start

### Option 1: Standard Python (`pip`, Windows / Linux / macOS)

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

### Option 2: Windows PowerShell One-Click Setup

```powershell
powershell -ExecutionPolicy Bypass -File .\Setup.ps1
.\launch.cmd
```

To package a standalone Windows executable (`dist/PointCloudAnnotator/PointCloudAnnotator.exe`):

```powershell
powershell -ExecutionPolicy Bypass -File .\Build.ps1
```

### CLI Options

```bash
python main.py --workspace ./my_workspace   # Use a custom workspace directory
python main.py --no-demo                    # Start with an empty workspace
python main.py --check                      # Verify VTK / Open3D dependencies
```

---

## Controls & Shortcuts

| Action | Control |
| --- | --- |
| Orbit camera | Left-click drag |
| Pan camera | Right-click drag or `Shift` + Left-click drag |
| Zoom at cursor | Mouse wheel |
| Add polygon vertex | Left-click (in Polygon mode) |
| Close polygon & select points | `Enter` / `Return` |
| Remove last polygon vertex | `Backspace` |
| Clear selection / outline | `Esc` |
| Undo / Redo label edit | `Ctrl+Z` / `Ctrl+Shift+Z` |
| Save draft | `Ctrl+S` |
| Import point cloud | `Ctrl+O` or drag-and-drop a file onto the window |

---

## Architecture

```mermaid
flowchart LR
    A["main.py\nCLI & QLockFile"] --> B["annotation_app/window.py\nPySide6 UI & QThreadPool"]
    B --> C["annotation_app/viewport.py\n3-Layer VTK + GLSL Shader"]
    B --> D["annotation_app/storage.py\nWorkspace, Drafts, Export"]
    C --> E["annotation_app/interaction.py\nCamera, Ray-Casting, Undo/Redo"]
    D --> F["annotation_app/cloud_import.py\nPCD / PLY / XYZ / TXT / CSV"]
```

| Module | Responsibility |
| --- | --- |
| `main.py` | CLI entry point, default workspace resolution, single-instance workspace lock (`QLockFile`) |
| `annotation_app/window.py` | Three-pane Qt UI, drag-and-drop import, background `QThreadPool` jobs, review panel |
| `annotation_app/viewport.py` | 3-layer VTK renderer (ghost, cloud, 2D overlay), GLSL circular points, mouse/keyboard interaction |
| `annotation_app/interaction.py` | Pure NumPy orthographic camera math, vectorized polygon selection, RLE `LabelEdits` history |
| `annotation_app/storage.py` | Content-addressed imports, RLE drafts, optimistic locking, soft-delete trash, versioned NPZ/TXT export |
| `annotation_app/cloud_import.py` | Header validation and point-cloud parsing for `.pcd`, `.ply`, `.xyz`, `.txt`, `.csv` |

---

## Supported Formats & Label Schema

- **Import**: `.pcd`, `.ply` (via Open3D), `.xyz`, `.txt`, `.csv` (optional `x y z label source_index` header).
- **Default Label Codes**:
  - `0`: Normal
  - `1`: Defect
  - `2`: Scan Artifact (automatically mapped to `scan_artifact_mask=True` and training `label=-1` on NPZ export)
  - `-1`: Pending / Unknown
- **Export**:
  - **TXT**: Tab-separated `x  y  z  label  source_index`.
  - **NPZ Release**: Timestamped directory under `workspace/exports/` containing compressed `.npz` arrays (`coord`, `source_index`, `label`, `annotation_label`, `scan_artifact_mask`, `previous_label`, optional `normal`) plus `manifest.json`.

---

## Testing

```bash
# Run headless unit tests (math, selection, storage, optimistic locking, PLY/TXT I/O)
python -m unittest discover -s tests -p "test_*.py" -v

# Run end-to-end Qt/VTK GUI smoke test (includes pixel-level render verification)
python -B tests/gui_smoke.py
```

---

## Roadmap

- [ ] Configurable label taxonomy & color palettes via `labels.json`
- [ ] Additional selection tools (3D spherical brush, box select) & color modes (elevation / normals)
- [ ] Support for `.las` / `.laz` and KITTI `.bin` point clouds
- [ ] Optional semi-automatic pre-labeling hooks (e.g., Open3D RANSAC plane / DBSCAN clustering)

---

## License

Released under the [MIT License](LICENSE).
