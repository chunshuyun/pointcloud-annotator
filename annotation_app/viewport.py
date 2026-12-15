"""Native VTK 3D point-cloud viewport with depth-slice dimming and 2D screen-space overlays."""

import math

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
import vtkmodules.vtkRenderingOpenGL2  # noqa: F401 - register OpenGL rendering backend
from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkRenderingCore import (
    vtkActor,
    vtkActor2D,
    vtkCamera,
    vtkPolyDataMapper,
    vtkPolyDataMapper2D,
    vtkRenderer,
)

from .interaction import (
    BACKGROUND,
    PALETTE,
    PENDING,
    SELECTED,
    ViewState,
    depth_range,
    select_polygon,
    step_pending,
)


def vertices(ids):
    cells = vtkCellArray()
    cells.SetData(
        numpy_to_vtkIdTypeArray(np.arange(len(ids) + 1, dtype=np.int64), deep=True),
        numpy_to_vtkIdTypeArray(np.ascontiguousarray(ids, dtype=np.int64), deep=True),
    )
    return cells


def scalars(data):
    return numpy_to_vtk(np.ascontiguousarray(data, dtype=np.uint8), deep=True)


class OverlayMesh:
    """Build 2D lines, disks, and rings in logical pixels and convert to VTK viewport coordinates."""

    angles = np.linspace(0, 2 * np.pi, 32, endpoint=False)
    circle = np.column_stack((np.cos(angles), np.sin(angles)))

    def __init__(self):
        self.points = []
        self.colors = []
        self.cells = vtkCellArray()

    def polygon(self, points, color):
        self.cells.InsertNextCell(len(points))
        for point in points:
            self.cells.InsertCellPoint(len(self.points))
            self.points.append(point)
        self.colors.append(color)

    def disk(self, x, y, radius, color):
        self.polygon(self.circle * radius + (x, y), color)

    def ring(self, x, y, radius, width, color):
        outer = self.circle * (radius + width / 2) + (x, y)
        inner = self.circle * (radius - width / 2) + (x, y)
        for i in range(len(outer)):
            j = (i + 1) % len(outer)
            self.polygon((outer[i], outer[j], inner[j], inner[i]), color)

    def line(self, first, second, width, color):
        a, b = np.array(first), np.array(second)
        dx, dy = b - a
        length = math.hypot(dx, dy)
        if length:
            normal = np.array((-dy, dx)) * width / (2 * length)
            self.polygon((a + normal, b + normal, b - normal, a - normal), color)

    def polydata(self, height, sx, sy):
        data = vtkPolyData()
        if self.points:
            xy = np.asarray(self.points)
            xyz = np.column_stack((xy[:, 0] * sx, (height - xy[:, 1]) * sy, np.zeros(len(xy))))
            points = vtkPoints()
            points.SetData(numpy_to_vtk(xyz, deep=True))
            data.SetPoints(points)
            data.SetPolys(self.cells)
            data.GetCellData().SetScalars(scalars(self.colors))
        return data


class PointViewport(QVTKRenderWindowInteractor):
    changed = Signal()
    depth_changed = Signal(int, int)
    message = Signal(str)
    history_requested = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.xyz = None
        self.labels = None
        self.extents = (1, 1)
        self.view = ViewState()
        self.selection = np.empty(0, dtype=np.int64)
        self.pending = np.empty(0, dtype=np.int64)
        self.tool = "orbit"
        self.outline = []
        self.drag = None
        self.far, self.near = 0, 100
        self.finding = False
        self.focus = -1
        self._queued = False
        self._rendering = False
        self._ready = False
        self._slice_key = None
        self._full_vertices = None

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        camera = vtkCamera()
        camera.ParallelProjectionOn()
        self.camera = camera
        self.window = self.GetRenderWindow()
        self.window.SetNumberOfLayers(3)
        self.window.SetMultiSamples(0)
        self.ghost_renderer, self.cloud_renderer, self.overlay_renderer = (vtkRenderer() for _ in range(3))
        for layer, renderer in enumerate((self.ghost_renderer, self.cloud_renderer, self.overlay_renderer)):
            renderer.SetLayer(layer)
            renderer.PreserveDepthBufferOff()
            renderer.InteractiveOff()
            self.window.AddRenderer(renderer)
        self.ghost_renderer.SetBackground(*(c / 255 for c in BACKGROUND))
        self.ghost_renderer.SetActiveCamera(camera)
        self.cloud_renderer.SetActiveCamera(camera)
        self.ghost, self.ghost_actor = self._point_layer(self.ghost_renderer)
        self.cloud, self.cloud_actor = self._point_layer(self.cloud_renderer)
        self.overlay_mapper = vtkPolyDataMapper2D()
        self.overlay_mapper.SetInputData(vtkPolyData())
        self.overlay_mapper.SetScalarModeToUseCellData()
        self.overlay_mapper.SetColorModeToDirectScalars()
        overlay_actor = vtkActor2D()
        overlay_actor.SetMapper(self.overlay_mapper)
        self.overlay_renderer.AddActor2D(overlay_actor)
        self.GetRenderWindow().GetInteractor().SetInteractorStyle(None)

    def _point_layer(self, renderer):
        data = vtkPolyData()
        mapper = vtkPolyDataMapper()
        mapper.SetInputData(data)
        mapper.SetColorModeToDirectScalars()
        mapper.SetScalarModeToUsePointData()
        actor = vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().LightingOff()
        actor.GetShaderProperty().AddFragmentShaderReplacement(
            "//VTK::Color::Impl",
            True,
            "//VTK::Color::Impl\n if (distance(gl_PointCoord, vec2(0.5)) > 0.54) discard;\n",
            False,
        )
        actor.SetVisibility(False)
        renderer.AddActor(actor)
        return data, actor

    def showEvent(self, event):
        super().showEvent(event)
        if not self._ready:
            self._ready = True
            self.Initialize()
        self.queue_render()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "view") and self.width() and self.height():
            self.view.resize(self.width(), self.height(), self.extents)
            if self.outline:
                self.outline.clear()
                self.changed.emit()
            self.queue_render()

    def set_scan(self, xyz, extents, labels):
        self.xyz = np.ascontiguousarray(xyz, dtype=np.float64)
        self.extents = extents
        self.view.resize(max(1, self.width()), max(1, self.height()), extents)
        self.view.fit()
        self.selection = np.empty(0, dtype=np.int64)
        self.outline.clear()
        self.finding, self.focus = False, -1
        self.far, self.near = 0, 100
        self.drag = None
        self._slice_key = None
        self.set_tool("orbit")
        points = vtkPoints()
        points.SetData(numpy_to_vtk(np.ascontiguousarray(xyz, dtype=np.float32), deep=True))
        self.cloud.SetPoints(points)
        self.ghost.SetPoints(points)
        self._full_vertices = vertices(np.arange(len(xyz), dtype=np.int64))
        self.cloud_actor.SetVisibility(True)
        self.set_labels(labels)
        self.depth_changed.emit(0, 100)

    def clear_scan(self):
        self.xyz = self.labels = self._full_vertices = None
        self.finding, self.focus = False, -1
        self.pending = np.empty(0, dtype=np.int64)
        self.cloud_actor.SetVisibility(False)
        self.ghost_actor.SetVisibility(False)
        self.clear_selection()

    def set_labels(self, labels):
        self.labels = labels
        self.pending = np.flatnonzero(labels == -1)
        self.recolor()
        self.changed.emit()

    def recolor(self):
        if self.labels is not None:
            palette = PALETTE.copy()
            if self.finding:
                palette[0] = PENDING
            rgb = palette[self.labels + 1]
            rgb[self.selection] = SELECTED
            self.cloud.GetPointData().SetScalars(scalars(rgb))
            ghost = np.rint(np.array(BACKGROUND) * 0.78 + rgb * 0.22).astype(np.uint8)
            self.ghost.GetPointData().SetScalars(scalars(ghost))
        self.queue_render()

    def queue_render(self):
        if self._ready and not self._queued:
            self._queued = True
            QTimer.singleShot(0, self.render)

    def render(self):
        self._queued = False
        if not self._ready or not self.isVisible() or self._rendering:
            return
        self._rendering = True
        try:
            self._render_scene()
        finally:
            self._rendering = False

    def _render_scene(self):
        view = self.view
        if self.xyz is not None:
            right, up, forward = view.basis()
            focus = -view.pan_x / view.zoom * right + view.pan_y / view.zoom * up
            self.camera.SetFocalPoint(*focus)
            self.camera.SetPosition(*(focus + 3 * forward))
            self.camera.SetViewUp(*up)
            self.camera.SetParallelScale(view.height / (2 * view.zoom))
            self.camera.SetClippingRange(0.05, 10)
            full = (self.far, self.near) == (0, 100)
            key = ("full",) if full else (self.far, self.near, view.yaw, view.pitch)
            if key != self._slice_key:
                self._slice_key = key
                if full:
                    self.cloud.SetVerts(self._full_vertices)
                    self.ghost_actor.SetVisibility(False)
                else:
                    near, far = depth_range(self.far, self.near)
                    depth = self.xyz @ forward
                    inside = (near <= depth) & (depth <= far)
                    self.cloud.SetVerts(vertices(np.flatnonzero(inside)))
                    self.ghost.SetVerts(vertices(np.flatnonzero(~inside)))
                    self.ghost_actor.SetVisibility(bool((~inside).any()))
            pixel_width, pixel_height = self.window.GetSize()
            scale = pixel_height / view.height
            size = min(3, max(1.2, 1.45 + 0.55 * view.zoom / view.fit_zoom))
            for actor in (self.cloud_actor, self.ghost_actor):
                actor.GetProperty().SetPointSize(max(1, size * scale))
            self._draw_overlay(pixel_width / view.width, scale)
        else:
            self.overlay_mapper.SetInputData(vtkPolyData())
        self.window.Render()

    def _draw_overlay(self, sx, sy):
        mesh = OverlayMesh()
        if self.finding:
            ids = self.pending if len(self.pending) <= 120 else np.array([self.focus], dtype=int)
            ids = ids[(ids >= 0) & (self.labels[ids] == -1)]
            x, y, z = self.view.project(self.xyz[ids])
            low, high = depth_range(self.far, self.near)
            for i, px, py, pz in zip(ids, x, y, z):
                if low <= pz <= high and 0 <= px <= self.view.width and 0 <= py <= self.view.height:
                    radius, color = (10, SELECTED) if i == self.focus else (5, PENDING)
                    mesh.ring(px, py, radius, 4, (16, 32, 41))
                    mesh.ring(px, py, radius, 2, color)
        for first, second in zip(self.outline, self.outline[1:]):
            mesh.line(first, second, 1.6, SELECTED)
        for x, y in self.outline:
            mesh.disk(x, y, 3, SELECTED)
        self.overlay_mapper.SetInputData(mesh.polydata(self.view.height, sx, sy))

    def set_tool(self, tool):
        self.tool = tool
        self.outline.clear()
        self.setCursor(Qt.CursorShape.CrossCursor if tool == "polygon" else Qt.CursorShape.OpenHandCursor)
        self.changed.emit()
        self.queue_render()

    def fit(self):
        self.view.fit()
        self.outline.clear()
        self.changed.emit()
        self.queue_render()

    def clear_selection(self):
        self.outline.clear()
        self.set_selection(np.empty(0, dtype=np.int64))

    def set_selection(self, ids):
        self.selection = ids
        self.recolor()
        self.changed.emit()

    def close_polygon(self):
        if self.xyz is None or len(self.outline) < 3:
            return
        ids = select_polygon(self.xyz, self.view, self.outline, depth_range(self.far, self.near))
        self.outline.clear()
        self.set_selection(ids)
        if not ids.size:
            self.message.emit("该多边形和深度范围内没有点。")

    def slice_to(self, far, near):
        self.far, self.near = far, near
        if self.selection.size:
            self.clear_selection()
        self.queue_render()

    def toggle_pending(self):
        if self.xyz is None:
            return
        self.finding = not self.finding
        self.focus = -1
        self.recolor()
        self.changed.emit()

    def next_pending(self, direction):
        if not self.finding or not self.pending.size:
            return
        self.focus = step_pending(self.pending, self.focus, direction)
        point = self.xyz[self.focus]
        self.set_tool("orbit")
        self.view.center_on(point)
        _, _, z = self.view.project(point)
        low, high = depth_range(self.far, self.near)
        if z < low or z > high:
            self.far, self.near = 0, 100
            self.depth_changed.emit(0, 100)
        self.set_selection(np.array([self.focus], dtype=np.int64))

    def mousePressEvent(self, event):
        if self.xyz is None:
            return
        self.setFocus()
        position = (event.position().x(), event.position().y())
        pan = event.button() != Qt.MouseButton.LeftButton or bool(
            event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        )
        if self.tool == "polygon" and not pan:
            self.outline.append(position)
            self.changed.emit()
            self.queue_render()
        elif not self.outline:
            self.drag = (*position, pan)
            self.grabMouse()
        event.accept()

    def mouseMoveEvent(self, event):
        if self.drag is None:
            return
        x, y = event.position().x(), event.position().y()
        a, b, pan = self.drag
        if pan:
            self.view.pan_x += x - a
            self.view.pan_y += y - b
        else:
            self.view.yaw += (x - a) * 0.006
            self.view.pitch += (y - b) * 0.006
        self.drag = (x, y, pan)
        self.queue_render()

    def mouseReleaseEvent(self, event):
        if self.drag is not None:
            self.drag = None
            self.releaseMouse()
        event.accept()

    def wheelEvent(self, event):
        if self.xyz is not None and not self.outline:
            pixels = event.pixelDelta().y()
            delta = -(pixels or event.angleDelta().y() * 100 / 120)
            self.view.wheel(event.position().x(), event.position().y(), delta)
            self.queue_render()
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.clear_selection()
        elif key in (Qt.Key.Key_Enter, Qt.Key.Key_Return) and self.tool == "polygon":
            self.close_polygon()
        elif key == Qt.Key.Key_Backspace and self.tool == "polygon" and self.outline:
            self.outline.pop()
            self.changed.emit()
            self.queue_render()
        elif key == Qt.Key.Key_Z and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.history_requested.emit(not bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        else:
            event.ignore()
            return
        event.accept()
