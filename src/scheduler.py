"""Daily on-boot / on-wake scheduler for automatic folder cleanup."""

from __future__ import annotations

import fcntl
import json
import math
import re
import subprocess
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable

from src.classifier import load_config
from src.executor import apply_plan
from src.planner import build_plan

DEFAULT_DELAY_SECONDS = 15 * 60


def get_boot_time_epoch() -> float | None:
    """Return system boot timestamp in epoch seconds on macOS, or None if unavailable."""
    try:
        out = subprocess.check_output(
            ["sysctl", "-n", "kern.boottime"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
        match = re.search(r"sec\s*=\s*(\d+)", out)
        if match:
            return float(match.group(1))
    except Exception:
        pass
    return None


def compute_delay_seconds(
    now_epoch: float,
    boot_epoch: float | None,
    first_seen_today_epoch: float | None,
    delay_seconds: int = DEFAULT_DELAY_SECONDS,
) -> int:
    """Compute seconds to wait so cleanup runs 15 minutes after switch-on or wake on a new day."""
    if boot_epoch is not None:
        uptime = now_epoch - boot_epoch
        if 0 <= uptime < delay_seconds:
            return max(0, math.ceil(delay_seconds - uptime))
        if first_seen_today_epoch is None:
            return delay_seconds
        elapsed_since_seen = now_epoch - first_seen_today_epoch
        return max(0, math.ceil(delay_seconds - elapsed_since_seen))

    if first_seen_today_epoch is None:
        return delay_seconds
    return max(0, math.ceil(delay_seconds - (now_epoch - first_seen_today_epoch)))


def _read_state(state_path: Path) -> dict:
    if state_path.exists():
        try:
            return json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _write_state(state_path: Path, state: dict) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def run_scheduled_cleanup(
    targets: list[tuple[Path, str]],
    pkg_root: Path,
    delay_seconds: int = DEFAULT_DELAY_SECONDS,
    config_path: Path | None = None,
    use_agent: bool = True,
    manifests_dir: Path | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], float] = time.time,
    today_fn: Callable[[], date] = date.today,
    boot_epoch_fn: Callable[[], float | None] = get_boot_time_epoch,
) -> dict:
    """Run folder cleanup at most once per active day, 15 minutes after boot/wake."""
    manifests_dir = manifests_dir or (pkg_root / ".cleanup_manifests")
    manifests_dir.mkdir(parents=True, exist_ok=True)
    lock_path = manifests_dir / "scheduler.lock"
    state_path = manifests_dir / "scheduler_state.json"

    with lock_path.open("w", encoding="utf-8") as lock_file:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"status": "locked_another_instance"}

        today_str = today_fn().isoformat()
        state = _read_state(state_path)
        if state.get("last_run_date") == today_str:
            return {"status": "already_ran_today", "date": today_str}

        now_epoch = now_fn()
        boot_epoch = boot_epoch_fn()
        first_seen = (
            state.get("first_seen_epoch")
            if state.get("first_seen_date") == today_str
            else None
        )
        if first_seen is None:
            state["first_seen_date"] = today_str
            state["first_seen_epoch"] = now_epoch
            _write_state(state_path, state)

        wait_secs = compute_delay_seconds(
            now_epoch=now_epoch,
            boot_epoch=boot_epoch,
            first_seen_today_epoch=first_seen,
            delay_seconds=delay_seconds,
        )
        if wait_secs > 0:
            sleep_fn(wait_secs)

        # Re-check date after sleeping in case midnight crossed while waiting
        run_date_str = today_fn().isoformat()
        state = _read_state(state_path)
        if state.get("last_run_date") == run_date_str:
            return {"status": "already_ran_today", "date": run_date_str}

        config = load_config(config_path)
        results: list[dict] = []
        created_folders: list[str] = []
        for target_path, mode in targets:
            if not target_path.exists():
                continue
            plan = build_plan(
                root=target_path,
                mode=mode,
                config=config,
                use_agent=use_agent,
            )
            moves = sum(1 for a in plan.actions if a.action == "move")
            trashes = sum(1 for a in plan.actions if a.action == "trash")
            manifest_path = None
            if moves > 0 or trashes > 0:
                manifest_path = str(apply_plan(plan, manifest_dir=manifests_dir))
                created_folders.extend(
                    a.target_folder for a in plan.actions if a.action == "move" and a.target_folder
                )
            results.append(
                {
                    "target": str(target_path),
                    "mode": mode,
                    "moves": moves,
                    "trashes": trashes,
                    "manifest": manifest_path,
                    "warnings": plan.warnings,
                }
            )

        if config_path and config.get("profile") == "smartsort" and created_folders:
            from src.app_support import record_created_smartsort_folders

            record_created_smartsort_folders(config_path, created_folders)

        state["last_run_date"] = run_date_str
        state["last_run_at"] = datetime.now(timezone.utc).isoformat()
        state["last_results"] = results
        state["last_ui_run"] = {
            "ran_at": state["last_run_at"],
            "moves": sum(r["moves"] for r in results),
            "trashes": sum(r["trashes"] for r in results),
            "warnings": [w for r in results for w in r.get("warnings", [])],
            "results": results,
        }
        _write_state(state_path, state)
        return {"status": "completed", "date": run_date_str, "results": results}
