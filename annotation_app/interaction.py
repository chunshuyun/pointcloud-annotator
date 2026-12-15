"""Orthographic camera projection, polygon selection, depth slicing, and label history."""

from dataclasses import dataclass
import math

import numpy as np


LABEL_NAMES = {0: "正常", 1: "缺陷", 2: "伪影", -1: "待确认"}
PALETTE = np.array([(145, 160, 179), (97, 189, 168), (255, 111, 117), (217, 162, 240)], np.uint8)
PENDING = (64, 226, 255)
SELECTED = (255, 225, 117)
BACKGROUND = (19, 32, 39)


@dataclass
class ViewState:
    width: float = 1
    height: float = 1
    yaw: float = 0
    pitch: float = 0
    pan_x: float = 0
    pan_y: float = 0
    zoom: float = 1
    fit_zoom: float = 1

    def resize(self, width, height, extents):
        new_fit = min(width * 0.84 / max(extents[0], 0.02), height * 0.70 / max(extents[1], 0.02))
        self.zoom *= new_fit / self.fit_zoom
        self.width, self.height, self.fit_zoom = width, height, new_fit

    def fit(self):
        self.yaw = self.pitch = self.pan_x = self.pan_y = 0
        self.zoom = self.fit_zoom

    def basis(self):
        cy, sy = math.cos(self.yaw), math.sin(self.yaw)
        cp, sp = math.cos(self.pitch), math.sin(self.pitch)
        return np.array(((cy, 0, -sy), (sp * sy, cp, sp * cy), (cp * sy, -sp, cp * cy)))

    def project(self, xyz):
        x, y, z = xyz.T
        (ra, rb, rc), (ua, ub, uc), (fa, fb, fc) = self.basis()
        return (
            self.width / 2 + self.pan_x + (ra * x + rb * y + rc * z) * self.zoom,
            self.height / 2 + self.pan_y - (ua * x + ub * y + uc * z) * self.zoom,
            fa * x + fb * y + fc * z,
        )

    def wheel(self, x, y, delta):
        candidate = self.zoom * math.exp(-max(-100, min(100, delta)) * 0.0024)
        new_zoom = max(0.22 * self.fit_zoom, min(60 * self.fit_zoom, candidate))
        scale = new_zoom / self.zoom
        self.pan_x += (x - self.width / 2 - self.pan_x) * (1 - scale)
        self.pan_y += (y - self.height / 2 - self.pan_y) * (1 - scale)
        self.zoom = new_zoom

    def center_on(self, xyz):
        self.zoom = max(self.zoom, 2 * self.fit_zoom)
        x, y, _ = self.project(xyz)
        self.pan_x += self.width / 2 - x
        self.pan_y += self.height / 2 - y


def depth_range(far, near):
    return far / 50 - 1, near / 50 - 1


def select_polygon(xyz, view, vertices, limits):
    """Vectorized even-odd ray casting selection across front/back layers within depth limits."""
    x, y, z = view.project(xyz)
    border = np.asarray(vertices, dtype=float)
    (left, top), (right, bottom) = border.min(0), border.max(0)
    low, high = limits
    ids = np.flatnonzero(
        (low <= z) & (z <= high) & (left <= x) & (x <= right) & (top <= y) & (y <= bottom)
    )
    x, y = x[ids], y[ids]
    inside = np.zeros(len(ids), dtype=bool)
    for i, (a, b) in enumerate(border):
        c, d = border[i - 1]
        if b != d:
            inside ^= ((b > y) != (d > y)) & (x < (c - a) * (y - b) / (d - b) + a)
    return ids[inside]


def step_pending(pending, focus, direction):
    position = int(np.searchsorted(pending, focus))
    found = position < len(pending) and pending[position] == focus
    step = position + int(found) if direction > 0 else position - 1
    return int(pending[step % len(pending)])


class LabelEdits:
    """Tracks per-point label edits with undo/redo stacks and RLE half-open interval serialization."""

    def __init__(self, original, runs):
        self.original = np.asarray(original, dtype=np.int8)
        self.labels = self.original.copy()
        for start, end, label in runs:
            self.labels[start:end] = label
        self.undo = []
        self.redo = []

    def apply(self, selection, code):
        changed = selection[self.labels[selection] != code]
        if not changed.size:
            return False
        self.undo.append((changed, self.labels[changed].copy(), code))
        self.labels[changed] = code
        self.redo.clear()
        return True

    def step(self, undo):
        before, after = (self.undo, self.redo) if undo else (self.redo, self.undo)
        if not before:
            return False
        change = before.pop()
        ids, old, code = change
        self.labels[ids] = old if undo else code
        after.append(change)
        return True

    def runs(self):
        ids = np.flatnonzero(self.labels != self.original)
        codes = self.labels[ids]
        if not ids.size:
            return []
        cuts = np.flatnonzero((np.diff(ids) != 1) | (np.diff(codes) != 0)) + 1
        starts, ends = np.r_[0, cuts], np.r_[cuts - 1, ids.size - 1]
        return [[int(ids[a]), int(ids[b]) + 1, int(codes[a])] for a, b in zip(starts, ends)]
