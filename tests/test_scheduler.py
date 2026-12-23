"""Tests for the daily on-boot / on-wake scheduler."""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from src.scheduler import compute_delay_seconds, run_scheduled_cleanup


class SchedulerTests(unittest.TestCase):
    def test_compute_delay_from_recent_boot(self) -> None:
        # Booted 120 seconds ago -> waits remaining 780 seconds to reach 15 mins
        delay = compute_delay_seconds(
            now_epoch=1120.0,
            boot_epoch=1000.0,
            first_seen_today_epoch=None,
            delay_seconds=900,
        )
        self.assertEqual(delay, 780)

    def test_compute_delay_from_wake_on_new_day(self) -> None:
        # Booted days ago, first wake today -> wait full 900s
        delay_first = compute_delay_seconds(
            now_epoch=50000.0,
            boot_epoch=1000.0,
            first_seen_today_epoch=None,
            delay_seconds=900,
        )
        self.assertEqual(delay_first, 900)

        # Next check 300s later -> wait remaining 600s
        delay_second = compute_delay_seconds(
            now_epoch=50300.0,
            boot_epoch=1000.0,
            first_seen_today_epoch=50000.0,
            delay_seconds=900,
        )
        self.assertEqual(delay_second, 600)

    def test_scheduled_cleanup_runs_once_per_day_and_skips_repeat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "pkg"
            dl = root / "Downloads"
            dt = root / "Desktop"
            pkg.mkdir()
            dl.mkdir()
            dt.mkdir()
            (dl / "WhatsApp Image 2026-12-13 at 10.00.00 AM.jpeg").write_bytes(b"img")

            sleeps: list[float] = []
            first = run_scheduled_cleanup(
                targets=[(dl, "downloads"), (dt, "desktop")],
                pkg_root=pkg,
                delay_seconds=900,
                use_agent=False,
                sleep_fn=lambda s: sleeps.append(s),
                now_fn=lambda: 1100.0,
                today_fn=lambda: date(2026, 12, 13),
                boot_epoch_fn=lambda: 1000.0,
            )
            self.assertEqual(first["status"], "completed")
            self.assertEqual(sleeps, [800])
            self.assertTrue((dl / "WhatsApp_Media" / "WhatsApp Image 2026-12-13 at 10.00.00 AM.jpeg").exists())

            # Second trigger same day skips immediately without sleeping or creating manifests
            sleeps.clear()
            second = run_scheduled_cleanup(
                targets=[(dl, "downloads"), (dt, "desktop")],
                pkg_root=pkg,
                delay_seconds=900,
                use_agent=False,
                sleep_fn=lambda s: sleeps.append(s),
                now_fn=lambda: 2500.0,
                today_fn=lambda: date(2026, 12, 13),
                boot_epoch_fn=lambda: 1000.0,
            )
            self.assertEqual(second["status"], "already_ran_today")
            self.assertEqual(sleeps, [])

            # Next day with no new files updates state cleanly without creating empty manifest
            manifests_before = list((pkg / ".cleanup_manifests").glob("manifest_*.json"))
            third = run_scheduled_cleanup(
                targets=[(dl, "downloads"), (dt, "desktop")],
                pkg_root=pkg,
                delay_seconds=900,
                use_agent=False,
                sleep_fn=lambda s: sleeps.append(s),
                now_fn=lambda: 90000.0,
                today_fn=lambda: date(2026, 12, 14),
                boot_epoch_fn=lambda: 1000.0,
            )
            self.assertEqual(third["status"], "completed")
            self.assertEqual(sleeps, [900])
            manifests_after = list((pkg / ".cleanup_manifests").glob("manifest_*.json"))
            self.assertEqual(len(manifests_before), len(manifests_after))

            state = json.loads((pkg / ".cleanup_manifests" / "scheduler_state.json").read_text())
            self.assertEqual(state["last_run_date"], "2026-12-14")


if __name__ == "__main__":
    unittest.main()
