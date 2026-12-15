"""Read local point-cloud files while retaining point row identity, labels, and normals."""

import numpy as np


EXTENSIONS = {".pcd", ".ply", ".xyz", ".txt", ".csv"}
MAX_POINTS = 1_000_000
MAX_UPLOAD_BYTES = 96 * 1024 * 1024


def read_table(path):
    """Accept XYZ columns or a header with x, y, z and optional label/source_index columns."""
    with path.open(encoding="utf-8-sig") as stream:
        first = next(
            (line.strip() for line in stream if line.strip() and not line.lstrip().startswith("#")),
            None,
        )
        if first is None:
            raise ValueError("文本文件里没有坐标。")
        separator = "," if "," in first else None
        fields = [part.strip().lower() for part in first.split(separator)]
        has_header = {"x", "y", "z"}.issubset(fields)
        columns = [fields.index(axis) for axis in ("x", "y", "z")] if has_header else [0, 1, 2]
        optional = [name for name in ("label", "source_index") if has_header and name in fields]
        columns.extend(fields.index(name) for name in optional)

        def data_lines():
            if not has_header:
                yield first
            yield from stream

        data = np.loadtxt(
            data_lines(),
            delimiter=separator,
            usecols=columns,
            ndmin=2,
            max_rows=MAX_POINTS + 1,
        )
    extra = {name: data[:, idx] for idx, name in enumerate(optional, start=3)}
    return data[:, :3], extra


def check_header(path, extension):
    """Check vertex/point count before handing a native point cloud to Open3D."""
    with path.open("rb") as stream:
        count = None
        end = b"DATA" if extension == ".pcd" else b"END_HEADER"
        for _ in range(512):
            line = stream.readline(4097)
            if not line or len(line) > 4096:
                break
            parts = line.strip().upper().split()
            if len(parts) == 2 and parts[0] == b"POINTS" and extension == ".pcd":
                count = int(parts[1])
            if len(parts) == 3 and parts[:2] == [b"ELEMENT", b"VERTEX"] and extension == ".ply":
                count = int(parts[2])
            if parts[:1] == [end]:
                if count is not None and 0 < count <= MAX_POINTS:
                    return count
                raise ValueError(f"点数须在 1 到 {MAX_POINTS:,} 之间。")
    raise ValueError("点云文件的文件头不完整或无法识别。")


def read_cloud(path, extension):
    if extension in {".pcd", ".ply"}:
        count = check_header(path, extension)
        import open3d

        cloud = open3d.io.read_point_cloud(
            str(path), remove_nan_points=False, remove_infinite_points=False
        )
        coord = np.asarray(cloud.points)
        if len(coord) != count:
            raise ValueError("读取的点数与文件头不一致，请检查点云格式。")
        extra = {"normal": np.asarray(cloud.normals)} if cloud.has_normals() else {}
    else:
        coord, extra = read_table(path)
    size = len(coord)
    if not 0 < size <= MAX_POINTS:
        raise ValueError(f"点数须在 1 到 {MAX_POINTS:,} 之间。")

    if "source_index" in extra:
        indices = extra["source_index"]
        valid_indices = (
            np.isfinite(indices)
            & (indices >= 0)
            & (indices <= 2**53 - 1)
            & (indices == np.trunc(indices))
        )
        if not valid_indices.all() or len(np.unique(indices)) != size:
            raise ValueError("source_index 必须是非负整数且每行不同。")
        indices = indices.astype(np.int64)
    else:
        indices = np.arange(size, dtype=np.int64)
    annotation = extra.get("label", np.full(size, -1, dtype=np.int8))
    if not np.isin(annotation, (-1, 0, 1, 2)).all():
        raise ValueError("label 列只允许 -1、0、1、2。")
    finite = np.isfinite(coord).all(axis=1)
    if not finite.any():
        raise ValueError("文件里没有 XYZ 坐标有效的点。")
    annotation = annotation[finite].astype(np.int8)
    fields = {
        "coord": coord[finite],
        "source_index": indices[finite],
        "annotation_label": annotation,
        "label": np.where(annotation == 2, -1, annotation).astype(np.int8),
        "scan_artifact_mask": annotation == 2,
    }
    if "normal" in extra:
        fields["normal"] = extra["normal"][finite]
    return fields, size - len(fields["coord"])
