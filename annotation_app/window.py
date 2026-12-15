"""Main desktop window: scan inventory, 3D viewport toolbar, label inspector, and export actions."""

from pathlib import Path
import os
import tempfile
import traceback

import numpy as np
from PySide6.QtCore import QObject, QRunnable, QSettings, QSignalBlocker, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSlider,
    QSplitter,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .interaction import LABEL_NAMES, PALETTE, PENDING, SELECTED, LabelEdits
from .viewport import PointViewport


STATUS = {"pending": "待复核", "reviewing": "复核中", "done": "已复核", "excluded": "排除整份扫描"}
ROLES = {"imported": "本地点云"}
INPUT_FILTER = "点云 (*.pcd *.ply *.xyz *.txt *.csv)"
STYLES = """
QMainWindow, QWidget#root { background: #eef2ef; color: #182a2b; }
QFrame#pane, QFrame#header { background: #ffffff; border: 1px solid #dfe6e1; border-radius: 9px; }
QLabel#bold { font-weight: bold; font-size: 15px; }
QLabel#scanTitle { font-weight: bold; font-size: 22px; }
QLabel#small { color: #536761; }
QPushButton { background: white; border: 1px solid #dfe6e1; border-radius: 5px; padding: 5px 9px; }
QPushButton:hover { border-color: #7bb3a0; background: #f0f8f4; }
QPushButton:disabled { color: #8a9891; }
QPushButton:checked { color: #145c49; background: #daeee3; border-color: #8ab9a5; }
QPushButton#save { color: white; background: #176953; font-weight: bold; }
QPushButton#save:disabled { background: #a0c0b4; }
QPushButton#delete { color: #923747; }
QTreeWidget { border: none; outline: none; }
QTreeWidget::item { padding: 4px 0; }
QTreeWidget::item:selected { background: #dcefe6; color: #145c49; }
QSplitter::handle { background: transparent; }
"""


def panel(name="pane"):
    frame = QFrame()
    frame.setObjectName(name)
    stack = QVBoxLayout(frame)
    stack.setContentsMargins(12, 11, 12, 11)
    stack.setSpacing(8)
    return frame, stack


def label(text="", name=""):
    widget = QLabel(text)
    widget.setObjectName(name)
    return widget


def button(text, callback, name=""):
    widget = QPushButton(text)
    widget.setObjectName(name)
    widget.clicked.connect(callback)
    return widget


def scan_title(scan):
    name, group = scan["display_name"], scan["display_group"]
    return name if group in ("新导入", "导入点云") else f"{group} · {name}"


class JobSignals(QObject):
    finished = Signal(object)
    failed = Signal(object)


class Job(QRunnable):
    def __init__(self, function):
        super().__init__()
        self.function = function
        self.signals = JobSignals()

    @Slot()
    def run(self):
        try:
            answer = self.function()
        except Exception as error:
            traceback.print_exc()
            self.signals.failed.emit(error)
        else:
            self.signals.finished.emit(answer)


class MainWindow(QMainWindow):
    def __init__(self, workspace):
        super().__init__()
        self.db = workspace
        self.settings = QSettings(str(workspace.state / "desktop.ini"), QSettings.Format.IniFormat)
        self.scans = []
        self.active = None
        self.edits = None
        self.meta = None
        self.revision = 0
        self.dirty = False
        self.job = None
        self.after_job = None
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)

        self.setWindowTitle("3D 点云标注与清洗平台")
        self.setMinimumSize(960, 640)
        self.resize(1450, 870)
        self.setStyleSheet(STYLES)
        self.setAcceptDrops(True)
        central = QWidget()
        central.setObjectName("root")
        self.setCentralWidget(central)
        body = QVBoxLayout(central)
        body.setContentsMargins(10, 10, 10, 5)
        body.setSpacing(10)
        body.addWidget(self.make_header())
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self.make_inventory())
        split.addWidget(self.make_editor())
        split.addWidget(self.make_inspector())
        split.setStretchFactor(1, 1)
        split.setSizes([225, 1000, 245])
        body.addWidget(split, 1)
        self.statusBar().showMessage("准备就绪 — 可点击「导入点云」或直接拖入 .pcd / .ply / .xyz / .txt / .csv 文件")
        self.shortcuts = [
            QShortcut(QKeySequence("Ctrl+S"), self, self.save),
            QShortcut(QKeySequence("Ctrl+O"), self, self.choose_file),
        ]
        geometry = self.settings.value("window/geometry")
        if geometry:
            self.restoreGeometry(geometry)
        self.reload_inventory()
        self.refresh()

    def make_header(self):
        header = QFrame()
        header.setObjectName("header")
        row = QHBoxLayout(header)
        row.setContentsMargins(12, 9, 12, 9)
        row.addWidget(label("3D 点云标注与清洗平台", "bold"))
        row.addStretch()
        self.save_state = label("尚无改动", "small")
        self.import_button = button("导入点云", self.choose_file)
        self.txt_button = button("导出标注 TXT", self.export_txt)
        self.npz_button = button("导出 NPZ", self.export_npz)
        self.save_button = button("保存草稿", self.save, "save")
        for widget in (self.save_state, self.import_button, self.txt_button, self.npz_button, self.save_button):
            row.addWidget(widget)
        return header

    def make_inventory(self):
        frame, stack = panel()
        frame.setMinimumWidth(185)
        stack.addWidget(label("扫描列表", "bold"))
        self.progress = label(name="small")
        stack.addWidget(self.progress)
        actions = QHBoxLayout()
        self.rename_button = button("编辑当前", self.rename_scan)
        self.delete_button = button("删除扫描", self.delete_scan, "delete")
        actions.addWidget(self.rename_button)
        actions.addWidget(self.delete_button)
        stack.addLayout(actions)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(2)
        self.tree.setHeaderHidden(True)
        self.tree.setColumnWidth(0, 130)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.currentItemChanged.connect(self.scan_changed)
        stack.addWidget(self.tree, 1)
        return frame

    def make_editor(self):
        frame, stack = panel()
        self.scan_role = label(name="small")
        self.scan_title = label("导入或选择一份点云", "scanTitle")
        self.scan_title.setWordWrap(True)
        self.scan_title.setTextFormat(Qt.TextFormat.PlainText)
        stack.addWidget(self.scan_role)
        stack.addWidget(self.scan_title)
        toolbar = QHBoxLayout()
        self.viewport = PointViewport()
        self.orbit_button = button("旋转", lambda: self.set_tool("orbit"))
        self.polygon_button = button("多边形", lambda: self.set_tool("polygon"))
        self.orbit_button.setCheckable(True)
        self.polygon_button.setCheckable(True)
        self.close_button = button("闭合", self.viewport.close_polygon)
        self.clear_button = button("清除", self.viewport.clear_selection)
        self.fit_button = button("适配视图", self.viewport.fit)
        self.find_button = button("查找待确认点", self.viewport.toggle_pending)
        self.find_button.setCheckable(True)
        self.prev_button = button("上一个", lambda: self.viewport.next_pending(-1))
        self.next_button = button("下一个", lambda: self.viewport.next_pending(1))
        self.pending_pos = label(name="small")
        for widget in (
            self.orbit_button,
            self.polygon_button,
            self.close_button,
            self.clear_button,
            self.fit_button,
            self.find_button,
            self.prev_button,
            self.next_button,
            self.pending_pos,
        ):
            toolbar.addWidget(widget)
        toolbar.addStretch(1)
        stack.addLayout(toolbar)
        stack.addWidget(self.viewport, 1)
        footer = QHBoxLayout()
        self.legend = label()
        self.view_status = label(name="small")
        footer.addWidget(self.legend)
        footer.addStretch()
        footer.addWidget(self.view_status)
        stack.addLayout(footer)
        self.viewport.changed.connect(self.refresh)
        self.viewport.depth_changed.connect(self.reflect_slice)
        self.viewport.history_requested.connect(self.history)
        self.viewport.message.connect(lambda message: self.statusBar().showMessage(message, 5000))
        return frame

    def make_inspector(self):
        frame, stack = panel()
        frame.setMinimumWidth(205)
        row = QHBoxLayout()
        row.addWidget(label("赋予标签", "bold"))
        row.addStretch()
        self.selection_count = label(name="small")
        row.addWidget(self.selection_count)
        stack.addLayout(row)
        grid = QGridLayout()
        self.label_buttons = {}
        for index, code in enumerate(LABEL_NAMES):
            widget = button(LABEL_NAMES[code], lambda _=False, c=code: self.apply_label(c))
            self.label_buttons[code] = widget
            grid.addWidget(widget, index // 2, index % 2)
        stack.addLayout(grid)
        history_row = QHBoxLayout()
        self.undo_button = button("撤销", lambda: self.history(True))
        self.redo_button = button("重做", lambda: self.history(False))
        self.change_count = label(name="small")
        for widget in (self.undo_button, self.redo_button, self.change_count):
            history_row.addWidget(widget)
        stack.addLayout(history_row)
        stack.addSpacing(12)
        stack.addWidget(label("选择深度", "bold"))
        help_text = label("圈选会覆盖前后层。深度范围内的点可选。", "small")
        help_text.setWordWrap(True)
        stack.addWidget(help_text)
        self.far_slider = QSlider(Qt.Orientation.Horizontal)
        self.near_slider = QSlider(Qt.Orientation.Horizontal)
        self.far_label, self.near_label = label(), label()
        for slider in (self.far_slider, self.near_slider):
            slider.setRange(0, 100)
        self.reflect_slice(0, 100)
        self.far_slider.valueChanged.connect(lambda _: self.change_slice(True))
        self.near_slider.valueChanged.connect(lambda _: self.change_slice(False))
        for widget in (self.far_label, self.far_slider, self.near_label, self.near_slider):
            stack.addWidget(widget)
        stack.addSpacing(12)
        stack.addWidget(label("扫描复核", "bold"))
        self.review = QComboBox()
        for key, text in STATUS.items():
            self.review.addItem(text, key)
        self.note = QTextEdit()
        self.note.setPlaceholderText("记录改动依据或排除原因")
        self.note.setMaximumHeight(95)
        self.review.currentIndexChanged.connect(self.mark_dirty)
        self.note.textChanged.connect(self.mark_dirty)
        stack.addWidget(label("状态"))
        stack.addWidget(self.review)
        stack.addWidget(label("备注"))
        stack.addWidget(self.note)
        stack.addStretch()
        return frame

    def start(self):
        previous = self.settings.value("workspace/last_scan", "")
        key = next((row["key"] for row in self.scans if row["key"] == previous), None)
        if key or self.scans:
            self.open_scan(key or self.scans[0]["key"])

    def reload_inventory(self):
        self.scans = self.db.parts()
        self.sync_tree()

    def sync_tree(self):
        blocker = QSignalBlocker(self.tree)
        open_groups = {
            self.tree.topLevelItem(i).text(0): self.tree.topLevelItem(i).isExpanded()
            for i in range(self.tree.topLevelItemCount())
        }
        self.tree.clear()
        groups = {}
        self.tree_rows = {}
        for row in self.scans:
            name = row["display_group"]
            if name not in groups:
                parent = QTreeWidgetItem(self.tree, [name])
                parent.setFlags(parent.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                groups[name] = parent
            status = "已排除" if row["status"] == "excluded" else STATUS[row["status"]]
            item = QTreeWidgetItem(groups[name], [row["display_name"], status])
            item.setData(0, Qt.ItemDataRole.UserRole, row["key"])
            item.setToolTip(0, scan_title(row))
            if row["status"] == "done":
                item.setForeground(1, QColor("#126750"))
            self.tree_rows[row["key"]] = item
        for group, item in groups.items():
            item.setExpanded(open_groups.get(group, True))
        if self.active:
            item = self.tree_rows.get(self.active["key"])
            self.tree.setCurrentItem(item)
            if item:
                self.tree.scrollToItem(item)
        count = sum(row["status"] == "done" for row in self.scans)
        excluded = sum(row["status"] == "excluded" for row in self.scans)
        self.progress.setText(f"已复核 {count} / {len(self.scans)}" + (f" · 已排除 {excluded}" if excluded else ""))
        del blocker

    def scan_changed(self, current, _previous):
        key = current.data(0, Qt.ItemDataRole.UserRole) if current else None
        if key and (self.active is None or key != self.active["key"]):
            if self.allow_discard("切换扫描"):
                self.open_scan(key)
            else:
                self.sync_tree()

    def allow_discard(self, action):
        if not self.dirty:
            return True
        return (
            QMessageBox.question(
                self,
                action,
                f"当前扫描有未保存的改动。放弃这些改动并{action}？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            == QMessageBox.StandardButton.Yes
        )

    def open_scan(self, key, edit_after=False):
        scan = next((row for row in self.scans if row["key"] == key), None)
        if scan is None:
            return
        if self.active and self.active["key"] == key:
            self.sync_tree()
            if edit_after:
                self.rename_scan()
            return

        def done(data):
            meta, xyz, edits, draft = data
            self.active, self.meta, self.edits = scan, meta, edits
            self.revision = draft["revision"]
            self.dirty = False
            self.count_labels()
            with QSignalBlocker(self.review), QSignalBlocker(self.note):
                self.review.setCurrentIndex(self.review.findData(draft["status"]))
                self.note.setPlainText(draft["note"])
            self.scan_title.setText(scan_title(scan))
            skipped = f" · 跳过 {scan['skipped_xyz']:,} 个无效点" if scan["skipped_xyz"] else ""
            self.scan_role.setText(ROLES.get(scan["role"], "本地点云") + skipped)
            self.viewport.set_scan(xyz, meta["extents"], edits.labels)
            self.sync_tree()
            self.settings.setValue("workspace/last_scan", key)
            if edit_after:
                self.rename_scan()
            else:
                self.viewport.setFocus()

        self.run_job(f"正在读取 {scan_title(scan)}…", lambda: self.load_scan(key), done)

    def load_scan(self, key):
        meta, binary = self.db.preview(key)
        draft = self.db.read_draft(key)
        if draft["source"] not in (None, meta["source"]):
            raise ValueError("草稿对应其他源标签版本。")
        n = meta["count"]
        xyz = np.frombuffer(binary, "<f4", count=3 * n).reshape(n, 3)
        original = np.frombuffer(binary, np.int8, count=n, offset=12 * n)
        return meta, xyz, LabelEdits(original, draft["runs"]), draft

    def run_job(self, text, function, on_done):
        if self.job:
            return
        self.after_job = on_done
        self.job = Job(function)
        self.job.signals.finished.connect(self.job_done)
        self.job.signals.failed.connect(self.job_failed)
        self.statusBar().showMessage(text)
        self.refresh()
        self.pool.start(self.job)

    @Slot(object)
    def job_done(self, answer):
        callback = self.after_job
        self.job = self.after_job = None
        self.statusBar().clearMessage()
        try:
            callback(answer)
        except Exception as error:
            traceback.print_exc()
            self.error(error)
        self.refresh()

    @Slot(object)
    def job_failed(self, error):
        self.job = self.after_job = None
        self.sync_tree()
        self.refresh()
        self.error(error)

    def error(self, error):
        QMessageBox.warning(self, "操作未完成", str(error))

    def choose_file(self):
        if self.job or self.dirty:
            if self.dirty:
                self.statusBar().showMessage("请先保存草稿，再导入新点云。", 6000)
            return
        path, _ = QFileDialog.getOpenFileName(self, "导入点云", "", INPUT_FILTER)
        if path:
            self.import_file(Path(path))

    def import_file(self, path):
        if self.job or self.dirty:
            self.statusBar().showMessage("请先保存草稿，并等待当前操作完成。", 6000)
            return

        def work():
            with path.open("rb") as stream:
                return self.db.import_cloud(path.name, stream, os.fstat(stream.fileno()).st_size)

        def done(result):
            self.reload_inventory()
            self.open_scan(result["key"], edit_after=not result["reused"])
            if result["reused"]:
                self.statusBar().showMessage("已打开此前导入的文件。", 5000)

        self.run_job(f"正在导入 {path.name}…", work, done)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            self.import_file(Path(urls[0].toLocalFile()))
            event.acceptProposedAction()
        else:
            self.statusBar().showMessage("请一次拖入一份本地点云文件。", 5000)

    def rename_scan(self):
        if not self.active or self.job:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("编辑扫描")
        form = QFormLayout(dialog)
        name = QLineEdit(self.active["display_name"])
        name.setMaxLength(80)
        group = QComboBox()
        group.setEditable(True)
        group.addItems(list(dict.fromkeys(row["display_group"] for row in self.scans)))
        group.setCurrentText(self.active["display_group"])
        group.lineEdit().setMaxLength(40)
        error = label()
        error.setStyleSheet("color: #923747")
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        actions.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        actions.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        form.addRow("扫描名称", name)
        form.addRow("扫描分组", group)
        form.addRow(error)
        form.addRow(actions)

        def accept():
            try:
                values = self.db.save_display(
                    self.active["key"],
                    {"display_name": name.text(), "display_group": group.currentText()},
                )
            except (OSError, ValueError) as problem:
                error.setText(str(problem))
                return
            self.active.update(values)
            self.reload_inventory()
            self.scan_title.setText(scan_title(self.active))
            dialog.accept()

        actions.accepted.connect(accept)
        actions.rejected.connect(dialog.reject)
        name.selectAll()
        name.setFocus()
        dialog.exec()

    def delete_scan(self):
        if not self.active or self.job:
            return
        name = scan_title(self.active)
        warning = "\n这份扫描还有未保存的改动，删除后会丢失。" if self.dirty else ""
        choice = QMessageBox.question(
            self,
            "删除扫描",
            f"删除「{name}」？点云副本和已保存草稿将移入回收目录。{warning}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if choice != QMessageBox.StandardButton.Yes:
            return
        key = self.active["key"]
        position = next(i for i, row in enumerate(self.scans) if row["key"] == key)
        request = {"source": self.meta["source"], "revision": self.revision}

        def done(_):
            self.active = self.edits = self.meta = None
            self.dirty = False
            self.scan_title.setText("导入或选择一份点云")
            self.scan_role.clear()
            with QSignalBlocker(self.note), QSignalBlocker(self.review):
                self.note.clear()
                self.review.setCurrentIndex(0)
            self.viewport.clear_scan()
            self.reload_inventory()
            if self.scans:
                self.open_scan(self.scans[min(position, len(self.scans) - 1)]["key"])
            self.statusBar().showMessage(f"「{name}」已移入回收目录。", 5000)

        self.run_job("正在移除扫描副本…", lambda: self.db.delete_import(key, request), done)

    def refresh(self):
        view = self.viewport
        ready = self.edits is not None and self.job is None
        pending_count = len(view.pending)
        self.viewport.setEnabled(ready)
        self.tree.setEnabled(self.job is None)
        self.import_button.setEnabled(self.job is None)
        self.save_button.setEnabled(ready and self.dirty)
        self.txt_button.setEnabled(ready)
        self.npz_button.setEnabled(self.job is None and any(row["status"] == "done" for row in self.scans))
        self.rename_button.setEnabled(ready)
        self.delete_button.setVisible(self.active is not None)
        self.delete_button.setEnabled(ready)
        self.save_state.setText(
            "正在处理"
            if self.job
            else "有未保存改动"
            if self.dirty
            else "草稿已保存"
            if self.active and self.revision
            else "尚无改动"
        )
        for widget in (
            self.review,
            self.note,
            self.far_slider,
            self.near_slider,
            self.fit_button,
            self.orbit_button,
            self.polygon_button,
        ):
            widget.setEnabled(ready)
        self.orbit_button.setChecked(view.tool == "orbit")
        self.polygon_button.setChecked(view.tool == "polygon")
        self.close_button.setEnabled(ready and len(view.outline) >= 3)
        self.clear_button.setEnabled(ready and bool(view.outline or view.selection.size))
        self.find_button.setEnabled(ready and bool(pending_count or view.finding))
        self.find_button.setChecked(view.finding)
        for widget in (self.prev_button, self.next_button, self.pending_pos):
            widget.setVisible(view.finding)
            widget.setEnabled(ready and pending_count > 0)
        if view.finding:
            index = int(np.searchsorted(view.pending, view.focus))
            if not pending_count:
                position = "已无待确认点"
            elif index < pending_count and view.pending[index] == view.focus:
                position = f"{index + 1:,} / {pending_count:,} 点"
            else:
                position = f"剩余 {pending_count:,} 点"
            self.pending_pos.setText(position)
        self.undo_button.setEnabled(ready and bool(self.edits.undo))
        self.redo_button.setEnabled(ready and bool(self.edits.redo))
        self.selection_count.setText(f"已选 {view.selection.size:,} 点")
        counts, changed = self.label_statistics if self.active else (np.zeros(4, dtype=int), 0)
        self.change_count.setText(f"改动 {changed:,} 点")
        for code, widget in self.label_buttons.items():
            widget.setText(f"{LABEL_NAMES[code]}  {counts[code + 1]:,}")
            widget.setEnabled(ready and bool(view.selection.size))
        legend = [
            (PENDING if view.finding and code == -1 else PALETTE[code + 1], caption)
            for code, caption in LABEL_NAMES.items()
        ]
        if view.selection.size:
            legend.append((SELECTED, "已选中"))
        self.legend.setText(
            "　".join(
                f'<span style="color:rgb({int(c[0])},{int(c[1])},{int(c[2])})">●</span> {text}'
                for c, text in legend
            )
        )
        self.view_status.setText(f"{self.meta['count']:,} 点" if self.meta else "")

    def set_tool(self, tool):
        self.viewport.set_tool(tool)
        self.viewport.setFocus()

    def reflect_slice(self, far, near):
        with QSignalBlocker(self.far_slider), QSignalBlocker(self.near_slider):
            self.far_slider.setValue(far)
            self.near_slider.setValue(near)
        self.far_label.setText(f"远端下限  {far}%")
        self.near_label.setText(f"近端上限  {near}%")

    def change_slice(self, changed_far):
        far, near = self.far_slider.value(), self.near_slider.value()
        if far > near:
            far, near = (far, far) if changed_far else (near, near)
        self.reflect_slice(far, near)
        self.viewport.slice_to(far, near)

    def mark_dirty(self):
        if self.active and not self.job:
            self.dirty = True
            self.refresh()

    def count_labels(self):
        labels = self.edits.labels
        self.label_statistics = (
            np.bincount(labels + 1, minlength=4),
            int(np.count_nonzero(labels != self.edits.original)),
        )

    def labels_changed(self):
        self.dirty = True
        if self.review.currentData() in ("pending", "done"):
            with QSignalBlocker(self.review):
                self.review.setCurrentIndex(self.review.findData("reviewing"))
        self.count_labels()
        self.viewport.set_labels(self.edits.labels)
        self.refresh()

    def apply_label(self, code):
        if self.edits is None or self.job or not len(self.viewport.selection):
            return
        if not self.edits.apply(self.viewport.selection, code):
            self.statusBar().showMessage("选中点已是这个标签。", 5000)
            return
        self.viewport.clear_selection()
        self.labels_changed()
        self.viewport.setFocus()

    def history(self, undo):
        if self.edits is not None and not self.job and self.edits.step(undo):
            self.labels_changed()

    def save(self):
        if not self.active or self.job:
            return False
        if not self.dirty:
            return True
        status, note = self.review.currentData(), self.note.toPlainText().strip()
        if len(note) > 2000:
            self.error("备注最多 2000 个字符。")
            self.note.setFocus()
            return False
        if status == "excluded" and not note:
            self.error("排除整份扫描需要填写原因。")
            self.note.setFocus()
            return False
        try:
            saved = self.db.save_draft(
                self.active["key"],
                {
                    "source": self.meta["source"],
                    "revision": self.revision,
                    "status": status,
                    "note": note,
                    "runs": self.edits.runs(),
                },
            )
        except Exception as error:
            self.error(error)
            return False
        self.revision = saved["revision"]
        self.active.update(status=status, revision=self.revision)
        self.dirty = False
        self.reload_inventory()
        self.refresh()
        self.statusBar().showMessage("草稿已保存。", 5000)
        return True

    def export_txt(self):
        if not self.active or self.job:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出标注 TXT", self.active["scan"] + "_labels.txt", "文本标注 (*.txt)"
        )
        if not path or not self.save():
            return
        target, key = Path(path), self.active["key"]
        if not target.suffix:
            target = target.with_suffix(".txt")

        def work():
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    self.db.write_text(key, stream)
                    stream.close()
                    os.replace(temporary, target)
                finally:
                    stream.close()
                    temporary.unlink(missing_ok=True)
            return target

        self.run_job(
            "正在生成 TXT…",
            work,
            lambda output: self.statusBar().showMessage(f"已导出 {output}", 8000),
        )

    def export_npz(self):
        if self.job:
            return
        if self.dirty:
            self.statusBar().showMessage("请先保存当前草稿。", 6000)
            return
        if (
            QMessageBox.question(
                self,
                "导出 NPZ",
                "导出所有已保存且标为「已复核」的扫描？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            != QMessageBox.StandardButton.Yes
        ):
            return

        def done(result):
            box = QMessageBox(self)
            box.setWindowTitle("标签版本已导出")
            box.setText(
                f"已导出 {result['scans']} 份扫描。待复核 {result['pending']} 份，排除 {result['excluded']} 份。"
            )
            box.setDetailedText(result["directory"])
            copy_path = box.addButton("复制路径", QMessageBox.ButtonRole.ActionRole)
            box.addButton("关闭", QMessageBox.ButtonRole.AcceptRole)
            box.exec()
            if box.clickedButton() == copy_path:
                QApplication.clipboard().setText(result["directory"])

        self.run_job("正在导出标签版本…", self.db.export, done)

    def closeEvent(self, event):
        if self.job:
            self.statusBar().showMessage("请等待正在进行的操作结束。", 5000)
            event.ignore()
        elif not self.allow_discard("退出"):
            event.ignore()
        else:
            self.settings.setValue("window/geometry", self.saveGeometry())
            self.viewport.Finalize()
            event.accept()
