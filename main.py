"""Entry point for the native 3D point cloud annotation and cleaning desktop application."""

import argparse
from pathlib import Path
import sys

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from annotation_app.storage import Workspace


def default_paths():
    if not getattr(sys, "frozen", False):
        root = Path(__file__).resolve().parent
        return root / "examples", root / "workspace"
    folder = Path(sys.executable).resolve().parent
    project = folder.parent.parent
    if folder.parent.name == "dist" and (project / "main.py").is_file():
        return project / "examples", project / "workspace"
    return Path(sys._MEIPASS) / "examples", folder / "workspace"


def main():
    examples_dir, workspace_dir = default_paths()
    parser = argparse.ArgumentParser(description="3D Point Cloud Annotation & Cleaning Platform")
    parser.add_argument("--workspace", type=Path, default=workspace_dir, help="草稿、导入副本及导出目录")
    parser.add_argument("--no-demo", action="store_true", help="首次启动时不自动载入内置示例点云")
    parser.add_argument("--check", action="store_true", help="检查依赖及已有工作区")
    parser.add_argument("--check-window", action="store_true", help="载入一个样本后自动关闭测试窗口")
    args = parser.parse_args()
    args.workspace = args.workspace.resolve()

    if args.check:
        import open3d  # noqa: F401
        from annotation_app.viewport import PointViewport  # noqa: F401

        database = Workspace(args.workspace)
        print(f"点云视口依赖正常，当前工作区共有 {len(database.parts())} 份扫描。")
        return 0

    app = QApplication([sys.argv[0]])
    app.setApplicationName("3D 点云标注与清洗平台")
    app.setStyle("Fusion")
    try:
        args.workspace.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(args.workspace / ".annotation-desktop.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            QMessageBox.warning(None, "工作区正在使用", "请关闭使用这个工作区的另一个桌面窗口。")
            return 1
        try:
            from annotation_app.window import MainWindow

            database = Workspace(args.workspace)
            if not args.no_demo:
                database.seed_demo(examples_dir / "demo_flange_part.txt", "示例法兰件", "示例点云")
            window = MainWindow(database)
            window.show()
            QTimer.singleShot(0, window.start)
            if args.check_window:
                poll = QTimer(window)
                poll.setInterval(100)

                def check_rendered():
                    viewport = window.viewport
                    ready = window.active and not window.job and viewport.xyz is not None
                    if ready and viewport.GetRenderWindow().GetNeverRendered() == 0:
                        poll.stop()
                        window.close()

                poll.timeout.connect(check_rendered)
                poll.start()
                QTimer.singleShot(15000, lambda: app.exit(2))
            return app.exec()
        finally:
            lock.unlock()
    except Exception as error:
        QMessageBox.critical(None, "启动失败", str(error))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
