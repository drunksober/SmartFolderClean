"""Safe execution of cleanup plans with collision handling, Trash support, and undo."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from src.planner import CleanupPlan


def unique_destination(dest: Path) -> Path:
    """Return a non-colliding destination path if dest already exists."""
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    idx = 1
    while True:
        candidate = parent / f"{stem} ({idx}){suffix}"
        if not candidate.exists():
            return candidate
        idx += 1


def apply_plan(
    plan: CleanupPlan,
    manifest_dir: Path,
    trash_dir: Path | None = None,
) -> Path:
    """Execute all move and trash actions in a CleanupPlan and save an undo manifest."""
    effective_trash = trash_dir or (Path.home() / ".Trash")
    effective_trash.mkdir(parents=True, exist_ok=True)
    manifest_dir.mkdir(parents=True, exist_ok=True)

    executed: list[dict] = []
    created_dirs: list[str] = []

    for action in plan.actions:
        if action.action == "keep":
            continue

        src = Path(action.source_path)
        if not src.exists():
            continue

        if action.action == "trash":
            dest = unique_destination(effective_trash / src.name)
            shutil.move(str(src), str(dest))
            executed.append(
                {
                    "action": "trash",
                    "source": str(src),
                    "destination": str(dest),
                    "duplicate_of": action.duplicate_of,
                }
            )
        elif action.action == "move":
            if not action.destination_path:
                continue
            intended_dest = Path(action.destination_path)
            if not intended_dest.parent.exists():
                intended_dest.parent.mkdir(parents=True, exist_ok=True)
                created_dirs.append(str(intended_dest.parent))
            dest = unique_destination(intended_dest)
            shutil.move(str(src), str(dest))
            executed.append(
                {
                    "action": "move",
                    "source": str(src),
                    "destination": str(dest),
                    "target_folder": action.target_folder,
                }
            )

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    manifest_path = unique_destination(manifest_dir / f"manifest_{ts}.json")
    manifest_payload = {
        "root": plan.root,
        "mode": plan.mode,
        "applied_at": datetime.now(timezone.utc).isoformat(),
        "created_dirs": created_dirs,
        "executed": executed,
    }
    manifest_path.write_text(json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8")
    return manifest_path


def undo_manifest(manifest_path: Path) -> int:
    """Reverse all moves and trash operations recorded in a manifest file."""
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    restored = 0

    for entry in reversed(data.get("executed", [])):
        dest = Path(entry["destination"])
        src = Path(entry["source"])
        if not dest.exists():
            continue
        src.parent.mkdir(parents=True, exist_ok=True)
        final_src = unique_destination(src)
        shutil.move(str(dest), str(final_src))
        restored += 1

    for dir_str in reversed(data.get("created_dirs", [])):
        d = Path(dir_str)
        if d.exists() and d.is_dir():
            try:
                if not any(d.iterdir()):
                    d.rmdir()
            except OSError:
                pass

    return restored
