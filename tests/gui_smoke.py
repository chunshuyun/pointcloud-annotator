"""End-to-end Qt/VTK GUI smoke test covering import, selection, overlays, undo/redo, and export."""

import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time

import numpy as np
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QDialogButtonBox, QLineEdit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from annotation_app.storage import Workspace
from annotation_app.window import MainWindow


def wait_until(window, condition):
    for dialog in window.findChildren(QDialog):
        if dialog.isVisible() and dialog.windowTitle() == "操作未完成":
            raise AssertionError(dialog.text())
    deadline = time.monotonic() + 18
    while time.monotonic() < deadline:
        if condition():
            return
        QApplication.processEvents()
        time.sleep(0.02)
    raise AssertionError(f"等待桌面操作超时：{window.statusBar().currentMessage()}")


def smoke(capture_path: Path | None = None):
    app = QApplication([])
    with TemporaryDirectory() as directory:
        base = Path(directory)
        path = base / "sample.txt"
        path.write_text(
            "x y z label source_index\n0 0 0 -1 100\n1 0 0 0 200\n0 1 0 -1 300\n",
            encoding="utf8",
        )
        db = Workspace(base / "workspace")
        demo_txt = ROOT / "examples" / "demo_flange_part.txt"
        seeded = db.seed_demo(demo_txt, "示例法兰件", "示例点云")
        assert seeded is not None
        demo_key = seeded["key"]

        window = MainWindow(db)
        window.show()
        window.start()
        wait_until(window, lambda: window.active is not None and window.job is None)
        viewport = window.viewport
        assert viewport.xyz is not None and viewport.GetRenderWindow().GetNeverRendered() == 0

        if capture_path is not None:
            from PySide6.QtGui import QImage, QPainter
            from vtkmodules.util.numpy_support import vtk_to_numpy
            from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter

            # Orbit the demo part for a clear 3/4 isometric perspective before capturing
            viewport.view.yaw = 0.55
            viewport.view.pitch = 0.35
            viewport.queue_render()
            QTest.qWait(150)
            pixmap = window.grab()
            rw = viewport.GetRenderWindow()
            w2i = vtkWindowToImageFilter()
            w2i.SetInput(rw)
            w2i.ReadFrontBufferOff()
            w2i.Update()
            vtk_img = w2i.GetOutput()
            vw, vh, _ = vtk_img.GetDimensions()
            rgb = vtk_to_numpy(vtk_img.GetPointData().GetScalars()).reshape(vh, vw, -1)[::-1, :, :3].copy()
            qimg = QImage(rgb.data, vw, vh, 3 * vw, QImage.Format.Format_RGB888)
            dpr = pixmap.devicePixelRatio()
            qimg.setDevicePixelRatio(dpr)
            pos = viewport.mapTo(window, QPoint(0, 0))
            painter = QPainter(pixmap)
            painter.drawImage(pos, qimg)
            painter.end()
            capture_path.parent.mkdir(parents=True, exist_ok=True)
            pixmap.save(str(capture_path))

        # Import a second scan via GUI and verify rename/group dialog
        def rename():
            children = [d for d in window.findChildren(QDialog) if d.isVisible() and d.windowTitle() == "编辑扫描"]
            if not children:
                QTimer.singleShot(20, rename)
                return
            dialog = children[0]
            dialog.findChild(QLineEdit).setText("临时样例")
            dialog.findChild(QComboBox).setCurrentText("本地测试")
            buttons = dialog.findChild(QDialogButtonBox)
            QTest.mouseClick(buttons.button(QDialogButtonBox.StandardButton.Save), Qt.MouseButton.LeftButton)

        QTimer.singleShot(20, rename)
        window.import_file(path)
        wait_until(window, lambda: window.active["display_name"] == "临时样例" and window.job is None)

        index = int(viewport.pending[0])
        x, y, _ = viewport.view.project(viewport.xyz[index])
        QTest.mouseClick(window.polygon_button, Qt.MouseButton.LeftButton)
        for a, b in ((-9, -9), (9, -9), (9, 9), (-9, 9)):
            QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=QPoint(round(x + a), round(y + b)))
        assert len(viewport.outline) == 4
        QTest.qWait(80)
        assert viewport.overlay_mapper.GetInput().GetNumberOfCells() > 0
        QTest.keyClick(viewport, Qt.Key.Key_Return)
        assert index in viewport.selection

        QTest.mouseClick(window.find_button, Qt.MouseButton.LeftButton)
        QTest.mouseClick(window.next_button, Qt.MouseButton.LeftButton)
        assert viewport.selection.tolist() == [index]
        cx, cy, _ = viewport.view.project(viewport.xyz[index])
        assert abs(cx - viewport.width() / 2) < 0.1 and abs(cy - viewport.height() / 2) < 0.1
        QTest.qWait(70)
        assert viewport.overlay_mapper.GetInput().GetNumberOfCells() >= 64

        from vtkmodules.util.numpy_support import vtk_to_numpy
        from vtkmodules.vtkRenderingCore import vtkWindowToImageFilter

        rw = viewport.GetRenderWindow()
        capture = vtkWindowToImageFilter()
        capture.SetInput(rw)
        capture.ReadFrontBufferOff()
        capture.Update()
        image = capture.GetOutput()
        width, height, _ = image.GetDimensions()
        pixels = vtk_to_numpy(image.GetPointData().GetScalars()).reshape(height, width, -1)[:, :, :3]
        center = pixels[height // 2 - 25 : height // 2 + 26, width // 2 - 25 : width // 2 + 26]
        assert np.count_nonzero(np.all(center == [255, 225, 117], axis=2)) > 8, "金色定位圆环未显示"

        QTest.mouseClick(window.label_buttons[1], Qt.MouseButton.LeftButton)
        assert window.edits.labels[index] == 1 and len(viewport.pending) == 1
        QTest.keyClick(viewport, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert window.edits.labels[index] == -1
        QTest.keyClick(
            viewport,
            Qt.Key.Key_Z,
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
        )
        assert window.edits.labels[index] == 1
        window.review.setCurrentIndex(window.review.findData("done"))
        QTest.mouseClick(window.save_button, Qt.MouseButton.LeftButton)
        name = window.active["key"]
        export = Path(db.export()["directory"])
        with np.load(export / "imported" / (name + "_labels.npz")) as sample:
            assert sample["source_index"].tolist() == [100, 200, 300]
            assert sample["annotation_label"][index] == 1

        # Switch back to demo scan and then reopen edited scan to verify persistence
        window.open_scan(demo_key)
        wait_until(window, lambda: window.active["key"] == demo_key and window.job is None)
        window.open_scan(name)
        wait_until(window, lambda: window.active["key"] == name and window.job is None)
        assert window.edits.labels[index] == 1
        window.close()
        app.processEvents()
    print("Qt/VTK GUI: import, grouping, overlay, selection, pending navigation, undo/redo, save and reopen OK.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capture", type=Path, default=None, help="Optional PNG path to save a GUI screenshot")
    cli_args = parser.parse_args()
    smoke(cli_args.capture)
