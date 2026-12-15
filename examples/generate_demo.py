"""Generate deterministic synthetic 3D industrial point clouds for demo and testing."""

from pathlib import Path
import numpy as np


def generate_flange_part(seed: int = 42):
    rng = np.random.default_rng(seed)

    # 1. Cylindrical shaft (radius=1.0, z in [-2.4, 2.4])
    n_shaft = 4200
    theta = rng.uniform(0, 2 * np.pi, n_shaft)
    z_shaft = rng.uniform(-2.4, 2.4, n_shaft)
    r_shaft = 1.0 + rng.normal(0, 0.008, n_shaft)
    # Add a realistic localized surface dent/defect on the shaft
    dent_mask = (np.abs(z_shaft - 0.85) < 0.38) & (np.abs(theta - 1.1) < 0.35)
    r_shaft = np.where(dent_mask, r_shaft - 0.14 * np.cos((z_shaft - 0.85) * 3.2), r_shaft)
    shaft_xyz = np.column_stack((r_shaft * np.cos(theta), r_shaft * np.sin(theta), z_shaft))
    shaft_labels = np.where(dent_mask, 1, 0).astype(np.int8)

    # 2. Flange collar disk (z in [-0.35, 0.35], outer radius=2.1)
    n_rim = 1600
    theta_r = rng.uniform(0, 2 * np.pi, n_rim)
    z_rim = rng.uniform(-0.35, 0.35, n_rim)
    r_rim = 2.1 + rng.normal(0, 0.008, n_rim)
    rim_xyz = np.column_stack((r_rim * np.cos(theta_r), r_rim * np.sin(theta_r), z_rim))
    rim_labels = np.zeros(n_rim, dtype=np.int8)

    # 3. Front and back flange faces with 6 bolt holes
    n_face = 2600
    r_face = np.sqrt(rng.uniform(1.0**2, 2.1**2, n_face))
    theta_f = rng.uniform(0, 2 * np.pi, n_face)
    x_f = r_face * np.cos(theta_f)
    y_f = r_face * np.sin(theta_f)
    z_f = rng.choice([-0.35, 0.35], size=n_face) + rng.normal(0, 0.006, n_face)
    keep = np.ones(n_face, dtype=bool)
    for k in range(6):
        ang = k * np.pi / 3
        hx, hy = 1.58 * np.cos(ang), 1.58 * np.sin(ang)
        keep &= ((x_f - hx) ** 2 + (y_f - hy) ** 2) > 0.19**2
    face_xyz = np.column_stack((x_f[keep], y_f[keep], z_f[keep]))
    face_labels = np.zeros(len(face_xyz), dtype=np.int8)

    # 4. Simulated floating scan artifacts near the flange edge
    n_art = 120
    art_xyz = np.column_stack((
        rng.uniform(1.9, 2.65, n_art),
        rng.uniform(-0.5, 0.6, n_art),
        rng.uniform(-0.6, 0.6, n_art),
    ))
    art_labels = np.full(n_art, 2, dtype=np.int8)

    xyz = np.vstack((shaft_xyz, rim_xyz, face_xyz, art_xyz))
    labels = np.concatenate((shaft_labels, rim_labels, face_labels, art_labels))

    # 5. Mark 18 boundary points as pending (-1) for interactive review demo
    pending_idx = rng.choice(len(xyz), size=18, replace=False)
    labels[pending_idx] = -1

    source_index = np.arange(len(xyz), dtype=np.int64)
    return xyz, labels, source_index


def write_txt(path: Path, xyz: np.ndarray, labels: np.ndarray, source_index: np.ndarray):
    rows = np.empty(
        len(labels),
        dtype=[("x", "f8"), ("y", "f8"), ("z", "f8"), ("label", "i1"), ("source_index", "i8")],
    )
    rows["x"], rows["y"], rows["z"] = xyz.T
    rows["label"] = labels
    rows["source_index"] = source_index
    np.savetxt(
        path,
        rows,
        fmt=("%.6f", "%.6f", "%.6f", "%d", "%d"),
        delimiter="\t",
        header="x\ty\tz\tlabel\tsource_index",
        comments="",
        encoding="utf-8",
    )


def write_ply(path: Path, xyz: np.ndarray):
    header = (
        "ply\n"
        "format ascii 1.0\n"
        f"element vertex {len(xyz)}\n"
        "property float x\n"
        "property float y\n"
        "property float z\n"
        "end_header\n"
    )
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(header)
        np.savetxt(stream, xyz, fmt="%.6f %.6f %.6f")


def main():
    out_dir = Path(__file__).resolve().parent
    xyz, labels, source_index = generate_flange_part()
    write_txt(out_dir / "demo_flange_part.txt", xyz, labels, source_index)
    write_ply(out_dir / "demo_flange_part.ply", xyz)
    print(f"Generated {len(xyz)} points in {out_dir}")


if __name__ == "__main__":
    main()
