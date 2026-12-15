"""Workspace storage: point-cloud imports, drafts, optimistic locking, recycling, and versioned exports."""

from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
from threading import RLock
from uuid import uuid4

import numpy as np

from .cloud_import import EXTENSIONS, MAX_UPLOAD_BYTES, read_cloud


LABEL_CODES = (-1, 0, 1, 2)
STATUSES = ("pending", "reviewing", "done", "excluded")


def digest(path):
    with path.open("rb") as stream:
        content = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            content.update(block)
        return content.hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def counts(labels):
    return {str(code): int(np.count_nonzero(labels == code)) for code in LABEL_CODES}


def require(valid, message):
    if not valid:
        raise ValueError(message)


def validate_runs(runs, length):
    require(isinstance(runs, list) and len(runs) <= length, "改动列表无效")
    previous_end = 0
    for run in runs:
        require(
            isinstance(run, list) and len(run) == 3 and all(type(x) is int for x in run),
            "改动必须包含起始行、结束行和标签",
        )
        start, end, code = run
        require(previous_end <= start < end <= length and code in LABEL_CODES, "改动范围重叠、越界或标签无效")
        previous_end = end


class Workspace:
    def __init__(self, state):
        self.state = Path(state)
        self.drafts = self.state / "drafts"
        self.exports = self.state / "exports"
        self.imports = self.state / "imports"
        self.trash = self.state / "trash"
        self.display_path = self.state / "scan-display.json"
        self.drafts.mkdir(parents=True, exist_ok=True)
        self.exports.mkdir(parents=True, exist_ok=True)
        self.imports.mkdir(parents=True, exist_ok=True)
        self.lock = RLock()
        self.scan_specs = {}
        for path in sorted(self.imports.glob("import-*.npz"), key=lambda item: item.stat().st_mtime):
            self.register_import(path)

    def register_import(self, path):
        with np.load(path, allow_pickle=False) as stored:
            filename = str(stored["original_filename"].item())
            raw_hash = str(stored["original_sha256"].item())
            skipped = int(stored["skipped_xyz"].item())
        self.scan_specs[path.stem] = {
            "family": "imported",
            "family_name": "导入点云",
            "scan": Path(filename).stem,
            "role": "imported",
            "labels": path,
            "original_sha256": raw_hash,
            "skipped_xyz": skipped,
        }

    def seed_demo(self, demo_path, display_name="示例机械件", display_group="示例点云"):
        """Import a bundled demo scan once when initializing a brand-new workspace."""
        demo_path = Path(demo_path)
        with self.lock:
            if self.scan_specs or self.trash.exists() or not demo_path.is_file():
                return None
        with demo_path.open("rb") as stream:
            result = self.import_cloud(demo_path.name, stream, os.fstat(stream.fileno()).st_size)
        self.save_display(result["key"], {"display_name": display_name, "display_group": display_group})
        return result

    def import_cloud(self, filename, stream, length):
        filename = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
        require(0 < len(filename) <= 180 and not any(ord(ch) < 32 for ch in filename), "文件名无效")
        extension = Path(filename).suffix.lower()
        require(extension in EXTENSIONS, "支持 PCD、PLY、XYZ、TXT、CSV 点云")
        require(0 < length <= MAX_UPLOAD_BYTES, "文件为空或超过 96 MiB")
        with tempfile.TemporaryDirectory(dir=self.imports, prefix=".importing-") as temp:
            raw = Path(temp) / ("source" + extension)
            content = hashlib.sha256()
            with raw.open("wb") as output:
                remaining = length
                while remaining:
                    chunk = stream.read(min(1024 * 1024, remaining))
                    require(bool(chunk), "文件上传中断")
                    output.write(chunk)
                    content.update(chunk)
                    remaining -= len(chunk)
            raw_hash = content.hexdigest()
            target = self.imports / f"import-{raw_hash[:24]}.npz"
            with self.lock:
                if target.is_file():
                    return self.reopened_import(target)
            fields, skipped = read_cloud(raw, extension)
            staged = Path(temp) / "cloud.npz"
            np.savez_compressed(
                staged,
                **fields,
                original_filename=filename,
                original_sha256=raw_hash,
                skipped_xyz=np.int64(skipped),
                import_id=uuid4().hex,
            )
            with self.lock:
                if target.is_file():
                    return self.reopened_import(target)
                self.clear_import_metadata(target.stem)
                os.replace(staged, target)
                self.register_import(target)
                return {"key": target.stem, "skipped": skipped, "reused": False}

    def reopened_import(self, target):
        if target.stem not in self.scan_specs:
            self.register_import(target)
        spec = self.scan_specs[target.stem]
        return {"key": target.stem, "skipped": spec["skipped_xyz"], "reused": True}

    def scan_spec(self, key):
        spec = self.scan_specs.get(key)
        if spec is None:
            raise ScanMissing("扫描已移除或不存在，请刷新列表。")
        return spec

    def clear_import_metadata(self, key):
        (self.drafts / f"{key}.json").unlink(missing_ok=True)
        display = self.read_display()
        if key in display:
            del display[key]
            write_json(self.display_path, display)

    def delete_import(self, key, data):
        """Move an imported scan out of the active workspace while archiving draft and display settings."""
        with self.lock:
            spec = self.scan_spec(key)
            draft = self.read_draft(key)
            _, _, source, _ = self.load(key)
            if not isinstance(data, dict) or data.get("source") != source or data.get("revision") != draft["revision"]:
                raise Conflict("这份扫描已在其他页面更新，请刷新后再删除。")
            self.trash.mkdir(exist_ok=True)
            archive = self.trash / f"{datetime.now():%Y%m%d-%H%M%S}-{key}-{uuid4().hex[:8]}"
            archive.mkdir()
            draft_path = self.drafts / f"{key}.json"
            display = self.read_display()
            if draft_path.is_file():
                shutil.copy2(draft_path, archive / draft_path.name)
            if key in display:
                write_json(archive / "display.json", display[key])
            path = spec["labels"]
            os.replace(path, archive / path.name)
            del self.scan_specs[key]
            self.load.cache_clear()
            self.preview.cache_clear()
            try:
                self.clear_import_metadata(key)
            except OSError:
                logging.getLogger(__name__).exception("点云已移出，清理遗留的导入元数据失败：%s", key)

    def parts(self):
        with self.lock:
            display = self.read_display()
            scans = []
            for key, spec in self.scan_specs.items():
                draft = self.read_draft(key)
                scans.append({
                    "key": key,
                    **{k: spec[k] for k in ("family", "family_name", "scan", "role")},
                    "status": draft["status"],
                    "revision": draft["revision"],
                    "skipped_xyz": spec.get("skipped_xyz", 0),
                    **self.scan_display(spec, display.get(key, {})),
                })
            return scans

    def read_display(self):
        return read_json(self.display_path) if self.display_path.is_file() else {}

    def scan_display(self, spec, values):
        return {
            "display_name": values.get("display_name") or spec["scan"],
            "display_group": values.get("display_group") or spec["family_name"],
        }

    def save_display(self, key, data):
        require(isinstance(data, dict), "扫描设置格式错误")
        values = {}
        for field, limit, label in (("display_name", 80, "名称"), ("display_group", 40, "分组")):
            value = data.get(field)
            require(isinstance(value, str), f"请填写{label}")
            value = value.strip()
            require(0 < len(value) <= limit and value.isprintable(), f"{label}须为 1 至 {limit} 个可见字符")
            values[field] = value
        with self.lock:
            self.scan_spec(key)
            display = self.read_display()
            display[key] = values
            write_json(self.display_path, display)
        return values

    @lru_cache(maxsize=3)
    def load(self, key):
        spec = self.scan_spec(key)
        path = spec["labels"]
        with np.load(path, allow_pickle=False) as data:
            arr = dict(data)
        provenance = {"labels": digest(path), "original_upload": spec["original_sha256"]}
        coord, indices, labels = (arr[k] for k in ("coord", "source_index", "label"))
        require(coord.shape == (len(labels), 3) and np.isfinite(coord).all(), "点云坐标无效")
        require(indices.shape == labels.shape and len(np.unique(indices)) == len(indices), "原始行号无效或重复")
        annotation = arr["annotation_label"].astype(np.int8)
        require(
            np.isin(annotation, LABEL_CODES).all()
            and np.array_equal(np.where(annotation == 2, -1, annotation), labels),
            "审核标签与训练标签不一致",
        )
        if "normal" in arr:
            require(arr["normal"].shape == coord.shape, "法向量行数错误")
        source_id = hashlib.sha256(json.dumps(provenance, sort_keys=True).encode()).hexdigest()
        return arr, annotation, source_id, provenance

    @lru_cache(maxsize=2)
    def preview(self, key):
        arr, annotation, source, _ = self.load(key)
        xyz = arr["coord"].astype(np.float64)
        count = len(xyz)
        centered = xyz - xyz.mean(axis=0)
        _, axes = np.linalg.eigh(centered.T @ centered)
        basis = axes[:, ::-1]
        if np.linalg.det(basis) < 0:
            basis[:, 2] *= -1
        display = centered @ basis
        display -= (display.min(axis=0) + display.max(axis=0)) / 2
        radius = max(float(np.linalg.norm(display, axis=1).max()), 1e-8)
        display /= radius
        meta = {"count": count, "source": source, "extents": np.ptp(display, axis=0).tolist()}
        binary = display.astype("<f4").tobytes() + annotation.tobytes()
        return meta, binary

    def read_draft(self, key):
        path = self.drafts / f"{key}.json"
        if path.is_file():
            return read_json(path)
        return {"revision": 0, "source": None, "status": "pending", "note": "", "runs": []}

    def save_draft(self, key, data):
        with self.lock:
            self.scan_spec(key)
            arr, annotation, source, _ = self.load(key)
            require(isinstance(data, dict) and data.get("source") == source, "标签来源不一致，请重新载入扫描")
            status, note, runs = data.get("status"), data.get("note"), data.get("runs")
            require(status in STATUSES and isinstance(note, str) and len(note) <= 2000, "审核状态或备注无效")
            require(status != "excluded" or bool(note.strip()), "排除扫描需要填写原因")
            validate_runs(runs, len(arr["coord"]))
            for start, end, label in runs:
                require(np.all(annotation[start:end] != label), "改动列表包含未变更的标签")
            old = self.read_draft(key)
            if type(data.get("revision")) is not int or data["revision"] != old["revision"]:
                raise Conflict("这个扫描已在另一页面保存。请刷新后重新核对。")
            draft = {
                "revision": old["revision"] + 1,
                "source": source,
                "status": status,
                "note": note,
                "runs": runs,
                "saved_at": now(),
            }
            write_json(self.drafts / f"{key}.json", draft)
            return draft

    def reviewed_labels(self, key, draft):
        arr, before, source, provenance = self.load(key)
        require(draft["source"] in (None, source), f"{key} 的源版本已变动，请重新核对")
        after = before.copy()
        for start, end, label in draft["runs"]:
            after[start:end] = label
        return arr, before, after, source, provenance

    def write_text(self, key, destination):
        arr, _, labels, _, _ = self.reviewed_labels(key, self.read_draft(key))
        rows = np.empty(
            len(labels),
            dtype=[("x", "f8"), ("y", "f8"), ("z", "f8"), ("label", "i1"), ("source_index", "i8")],
        )
        rows["x"], rows["y"], rows["z"] = arr["coord"].T
        rows["label"] = labels
        rows["source_index"] = arr["source_index"]
        np.savetxt(
            destination,
            rows,
            fmt=("%.17g", "%.17g", "%.17g", "%d", "%d"),
            delimiter="\t",
            header="x\ty\tz\tlabel\tsource_index",
            comments="",
            encoding="utf-8",
        )
        filename = self.scan_specs[key]["scan"] + "_labels.txt"
        return filename

    def export(self):
        with self.lock:
            snapshot = {key: self.read_draft(key) for key in self.scan_specs}
            ready = {key: draft for key, draft in snapshot.items() if draft["status"] == "done"}
            require(bool(ready), "至少完成并保存一份扫描复核后才能导出")
            staging = Path(tempfile.mkdtemp(dir=self.exports, prefix=".building-"))
            version = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            target = self.exports / version
            try:
                manifest = {
                    "schema": "pointcloud-clean-labels-v1",
                    "created_at": now(),
                    "label_map": {"unknown": -1, "normal": 0, "defect": 1, "scan_artifact": 2},
                    "excluded": [
                        {"key": key, "note": draft["note"]}
                        for key, draft in snapshot.items()
                        if draft["status"] == "excluded"
                    ],
                    "pending": [
                        key for key, draft in snapshot.items() if draft["status"] in ("pending", "reviewing")
                    ],
                    "scans": [],
                }
                for key, draft in ready.items():
                    spec = self.scan_specs[key]
                    arr, before, after, source, provenance = self.reviewed_labels(key, draft)
                    fields = {
                        "coord": arr["coord"],
                        "source_index": arr["source_index"],
                        "label": np.where(after == 2, -1, after).astype(np.int8),
                        "annotation_label": after,
                        "scan_artifact_mask": after == 2,
                        "previous_label": before,
                    }
                    for optional in ("normal", "initial_label", "aligned_coord", "block_index"):
                        if optional in arr:
                            fields[optional] = arr[optional]
                    relative = Path(spec["family"]) / f"{key}_labels.npz"
                    (staging / relative.parent).mkdir(exist_ok=True)
                    np.savez_compressed(staging / relative, **fields)
                    manifest["scans"].append({
                        "key": key,
                        "scan": spec["scan"],
                        "path": relative.as_posix(),
                        "role": spec["role"],
                        "skipped_xyz": spec.get("skipped_xyz", 0),
                        "source_id": source,
                        "source_hashes": provenance,
                        "revision": draft["revision"],
                        "note": draft["note"],
                        "counts_before": counts(before),
                        "counts_after": counts(after),
                        "changed_points": int(np.count_nonzero(before != after)),
                        "export_sha256": digest(staging / relative),
                    })
                write_json(staging / "manifest.json", manifest)
                os.replace(staging, target)
            finally:
                if staging.exists():
                    shutil.rmtree(staging)
            return {
                "version": version,
                "directory": str(target),
                "scans": len(ready),
                "pending": len(manifest["pending"]),
                "excluded": len(manifest["excluded"]),
            }


class Conflict(Exception):
    pass


class ScanMissing(Exception):
    pass
