"""Unit tests for projection, polygon selection, label history, and workspace storage."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from annotation_app.interaction import LabelEdits, ViewState, depth_range, select_polygon, step_pending
from annotation_app.storage import Conflict, Workspace


ROOT = Path(__file__).resolve().parents[1]


class SelectionTests(unittest.TestCase):
    def test_depth_and_original_order(self):
        view = ViewState(width=400, height=300, zoom=120)
        xyz = np.array([[0, 0, -0.4], [0, 0, 0.4], [0.6, 0.1, 0], [-0.6, 0, 0]])
        polygon = [(195, 145), (205, 145), (205, 155), (195, 155)]
        self.assertEqual(select_polygon(xyz, view, polygon, depth_range(0, 100)).tolist(), [0, 1])
        self.assertEqual(select_polygon(xyz, view, polygon, depth_range(50, 100)).tolist(), [1])
        self.assertEqual(select_polygon(xyz, view, polygon, depth_range(0, 50)).tolist(), [0])

    def test_pending_ring_navigation_and_draft_runs(self):
        session = LabelEdits([-1, -1, 0, -1, -1, 2], [[3, 4, 1]])
        self.assertEqual(step_pending(np.flatnonzero(session.labels == -1), -1, 1), 0)
        session.apply(np.array([0, 1]), 0)
        self.assertEqual(session.runs(), [[0, 2, 0], [3, 4, 1]])
        self.assertEqual(step_pending(np.flatnonzero(session.labels == -1), 1, 1), 4)
        session.step(True)
        self.assertEqual(session.runs(), [[3, 4, 1]])
        session.step(False)
        self.assertEqual(session.labels.tolist(), [0, 0, 0, 1, -1, 2])


class StorageTests(unittest.TestCase):
    def test_reopen_export_and_recycle(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "external.txt"
            source.write_text(
                "x y z label source_index\n0 0 0 -1 10\n1 0 0 0 20\n0 1 0 2 50\n",
                encoding="utf8",
            )
            state = root / "workspace"
            db = Workspace(state)
            with source.open("rb") as stream:
                key = db.import_cloud(source.name, stream, source.stat().st_size)["key"]
            meta, binary = db.preview(key)
            self.assertEqual(len(binary), 39)
            draft = db.save_draft(
                key,
                {
                    "source": meta["source"],
                    "revision": 0,
                    "status": "done",
                    "note": "测试",
                    "runs": [[0, 1, 1]],
                },
            )
            # Optimistic locking should reject stale revision
            with self.assertRaises(Conflict):
                db.save_draft(
                    key,
                    {
                        "source": meta["source"],
                        "revision": 0,
                        "status": "done",
                        "note": "stale",
                        "runs": [[0, 1, 1]],
                    },
                )
            db.save_display(key, {"display_name": "测试件", "display_group": "临时"})
            db = Workspace(state)
            output = root / "labels.txt"
            with output.open("wb") as stream:
                db.write_text(key, stream)
            self.assertEqual(
                [line.split("\t")[-2:] for line in output.read_text().splitlines()[1:]],
                [["1", "10"], ["0", "20"], ["2", "50"]],
            )
            release = Path(db.export()["directory"])
            with np.load(release / "imported" / (key + "_labels.npz")) as arrays:
                np.testing.assert_array_equal(arrays["label"], [1, 0, -1])
                np.testing.assert_array_equal(arrays["annotation_label"], [1, 0, 2])
            db.delete_import(key, draft)
            self.assertTrue(source.is_file())
            self.assertTrue((release / "manifest.json").is_file())
            self.assertEqual(len(list((state / "trash").glob("*/*.npz"))), 1)
            self.assertFalse(any(row["key"] == key for row in db.parts()))

    def test_demo_ply_import_and_seed_once(self):
        demo_ply = ROOT / "examples" / "demo_flange_part.ply"
        demo_txt = ROOT / "examples" / "demo_flange_part.txt"
        self.assertTrue(demo_ply.is_file())
        self.assertTrue(demo_txt.is_file())
        with TemporaryDirectory() as temp:
            state = Path(temp) / "workspace"
            db = Workspace(state)
            seeded = db.seed_demo(demo_txt)
            self.assertIsNotNone(seeded)
            self.assertEqual(len(db.parts()), 1)
            # Re-seeding a non-empty workspace is a no-op
            self.assertIsNone(db.seed_demo(demo_txt))
            # Verify PLY import via Open3D
            with demo_ply.open("rb") as stream:
                ply_res = db.import_cloud(demo_ply.name, stream, demo_ply.stat().st_size)
            meta, binary = db.preview(ply_res["key"])
            self.assertGreater(meta["count"], 5000)
            self.assertEqual(len(binary), meta["count"] * 13)


if __name__ == "__main__":
    unittest.main()
