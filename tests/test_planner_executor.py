"""Tests for duplicate detection, plan generation, execution, and undo."""

import tempfile
import unittest
from pathlib import Path

from src.classifier import build_smartsort_default_config
from src.executor import apply_plan, undo_manifest
from src.planner import build_plan


class PlannerExecutorTests(unittest.TestCase):
    def test_dedupe_review_default_idempotency_and_undo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Downloads"
            trash = Path(tmp) / "Trash"
            manifests = Path(tmp) / "manifests"
            root.mkdir()

            # Original + exact duplicate
            (root / "report.jpg").write_bytes(b"identical-photo-bytes")
            (root / "report (1).jpg").write_bytes(b"identical-photo-bytes")
            # WhatsApp photo
            (root / "WhatsApp Image 2026-05-14 at 1.24.00 PM.jpeg").write_bytes(b"wa-bytes")
            # Two distinct 0-byte files must NOT be treated as duplicates
            (root / "empty1.html").write_bytes(b"")
            (root / "empty2.zip").write_bytes(b"")

            cfg = build_smartsort_default_config()
            plan = build_plan(root, mode="downloads", config=cfg, use_agent=False)
            by_name = {a.name: a for a in plan.actions}

            self.assertEqual(by_name["report.jpg"].action, "move")
            self.assertEqual(by_name["report.jpg"].target_folder, "Photos")
            self.assertEqual(by_name["report (1).jpg"].action, "move")
            self.assertEqual(by_name["report (1).jpg"].target_folder, "_Duplicates_To_Review")
            self.assertEqual(by_name["report (1).jpg"].duplicate_of, "report.jpg")
            self.assertEqual(by_name["WhatsApp Image 2026-05-14 at 1.24.00 PM.jpeg"].target_folder, "WhatsApp_Media")
            self.assertEqual(by_name["empty1.html"].target_folder, "Incomplete_or_Empty")
            self.assertEqual(by_name["empty2.zip"].target_folder, "Incomplete_or_Empty")

            manifest = apply_plan(plan, manifest_dir=manifests, trash_dir=trash)

            self.assertTrue((root / "Photos" / "report.jpg").exists())
            self.assertTrue((root / "_Duplicates_To_Review" / "report (1).jpg").exists())
            self.assertTrue((root / "WhatsApp_Media" / "WhatsApp Image 2026-05-14 at 1.24.00 PM.jpeg").exists())
            self.assertFalse((trash / "report (1).jpg").exists())

            # Re-running on already organized directory keeps managed folders in place
            second_plan = build_plan(root, mode="downloads", config=cfg, use_agent=False)
            self.assertTrue(all(a.action == "keep" for a in second_plan.actions))

            # Undo restores everything back cleanly
            restored = undo_manifest(manifest)
            self.assertEqual(restored, 5)
            self.assertTrue((root / "report.jpg").exists())
            self.assertTrue((root / "report (1).jpg").exists())
            self.assertFalse((root / "Photos").exists())
            self.assertFalse((root / "_Duplicates_To_Review").exists())

    def test_optional_trash_duplicate_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Downloads"
            trash = Path(tmp) / "Trash"
            manifests = Path(tmp) / "manifests"
            root.mkdir()

            (root / "doc.pdf").write_bytes(b"same-pdf")
            (root / "doc copy.pdf").write_bytes(b"same-pdf")

            cfg = build_smartsort_default_config()
            cfg["duplicate_action"] = "trash"
            plan = build_plan(root, mode="downloads", config=cfg, use_agent=False)
            by_name = {a.name: a for a in plan.actions}
            self.assertEqual(by_name["doc copy.pdf"].action, "trash")

            manifest = apply_plan(plan, manifest_dir=manifests, trash_dir=trash)
            self.assertTrue((trash / "doc copy.pdf").exists())
            undo_manifest(manifest)
            self.assertTrue((root / "doc copy.pdf").exists())


if __name__ == "__main__":
    unittest.main()
