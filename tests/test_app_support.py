"""Tests for Application Support seeding, config patches, JSON status, run-now, and undo."""

import json
import stat
import tempfile
import unittest
from pathlib import Path

from src.app_support import (
    ensure_user_config,
    get_status_payload,
    learn_and_move,
    run_now_for_app,
    save_config_patch,
    undo_for_app,
)
from src.cli import main as cli_main


class AppSupportTests(unittest.TestCase):
    def test_seed_config_permissions_and_masking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "AppSupport"
            seed = root / "seed_config.json"
            seed.write_text(
                json.dumps(
                    {
                        "profile": "smartsort",
                        "llm": {"provider": "gemini", "model": "gemini-3.8-flash", "api_key": "secret-key-1234"},
                    }
                ),
                encoding="utf-8",
            )

            cfg_path = ensure_user_config(data_dir, seed_config_path=seed)
            mode = stat.S_IMODE(cfg_path.stat().st_mode)
            self.assertEqual(mode, 0o600)

            status = get_status_payload(data_dir, launch_agent_plist=root / "nonexistent.plist")
            self.assertFalse(status["launch_agent_installed"])
            self.assertTrue(status["config"]["llm"]["has_api_key"])
            self.assertEqual(status["config"]["llm"]["api_key_masked"], "••••••••1234")
            self.assertNotIn("secret-key-1234", json.dumps(status))

            # Patching without api_key keeps existing key intact
            save_config_patch(cfg_path, {"auto_cleanup_enabled": True, "llm": {"provider": "openai", "model": "gpt-4o-mini"}})
            raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(raw_cfg["llm"]["api_key"], "secret-key-1234")
            self.assertEqual(raw_cfg["llm"]["provider"], "openai")
            self.assertTrue(raw_cfg["auto_cleanup_enabled"])

            # Clearing explicitly removes key
            save_config_patch(cfg_path, {"llm": {"clear_api_key": True}})
            raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(raw_cfg["llm"]["api_key"], "")

            # Re-seeding with a seed_config that has a key populates an empty existing config
            ensure_user_config(data_dir, seed_config_path=seed)
            reseeded = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertEqual(reseeded["llm"]["api_key"], "secret-key-1234")

    def test_run_now_undo_and_learn_and_move(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            downloads = home / "Downloads"
            desktop = home / "Desktop"
            downloads.mkdir(parents=True)
            desktop.mkdir(parents=True)
            data_dir = root / "AppSupport"

            # User's existing folder in Downloads must stay untouched
            existing_user_dir = downloads / "My_Old_Docs"
            existing_user_dir.mkdir()
            (existing_user_dir / "keep_inside.txt").write_text("do not move", encoding="utf-8")

            (downloads / "Flight_Booking.txt").write_text("IndiGo flight itinerary BLR to DEL", encoding="utf-8")
            (downloads / "Photo_001.jpg").write_bytes(b"img")

            summary = run_now_for_app(data_dir, use_agent=False, home_dir=home)
            self.assertEqual(summary["status"], "completed")
            self.assertTrue(existing_user_dir.exists())
            self.assertTrue((downloads / "Photos" / "Photo_001.jpg").exists())

            status = get_status_payload(data_dir)
            self.assertEqual(len(status["manifests"]), 1)
            manifest_path = Path(status["manifests"][0]["manifest_path"])

            # Fix folder & learn
            learned = learn_and_move(
                Path(status["config_path"]),
                "Photo_001.jpg",
                "Vacation_Snaps",
                current_path=downloads / "Photos" / "Photo_001.jpg",
                root_dir=downloads,
            )
            self.assertEqual(learned["folder"], "Vacation_Snaps")
            self.assertTrue((downloads / "Vacation_Snaps" / "Photo_001.jpg").exists())

            # Undo still works cleanly on manifest items
            undone = undo_for_app(manifest_path)
            self.assertEqual(undone["status"], "restored")

    def test_cli_status_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "AppSupport"
            rc = cli_main(["status-json", "--data-dir", str(data_dir)])
            self.assertEqual(rc, 0)
            self.assertTrue((data_dir / "config.json").exists())


if __name__ == "__main__":
    unittest.main()
