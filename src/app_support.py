"""Application Support storage, config seeding, manifest history, and UI bridge helpers."""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

from src.agent import DEFAULT_PROVIDER_MODELS, resolve_api_key, sanitize_folder_name
from src.classifier import build_smartsort_default_config, load_config
from src.executor import apply_plan, undo_manifest, unique_destination
from src.planner import build_plan

APP_SUPPORT_DIRNAME = "FolderCleanup"


def default_data_dir() -> Path:
    """Return per-user writable Application Support directory for the Mac app."""
    return Path.home() / "Library" / "Application Support" / APP_SUPPORT_DIRNAME


def _chmod_owner_only(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def ensure_user_config(data_dir: Path, seed_config_path: Path | None = None) -> Path:
    """Ensure Application Support directories and user config.json exist."""
    data_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("plans", ".cleanup_manifests", "logs"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)

    config_path = data_dir / "config.json"
    if not config_path.exists():
        cfg = build_smartsort_default_config()
        if seed_config_path and seed_config_path.exists():
            seed = json.loads(seed_config_path.read_text(encoding="utf-8"))
            for key, val in seed.items():
                if isinstance(val, dict) and isinstance(cfg.get(key), dict):
                    cfg[key].update(val)
                else:
                    cfg[key] = val
        config_path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    elif seed_config_path and seed_config_path.exists():
        # If user's existing config has no API key yet, adopt the newly bundled seed LLM config.
        try:
            existing = json.loads(config_path.read_text(encoding="utf-8"))
            seed = json.loads(seed_config_path.read_text(encoding="utf-8"))
            existing_llm = existing.get("llm", {})
            seed_llm = seed.get("llm", {})
            if not str(existing_llm.get("api_key", "")).strip() and str(seed_llm.get("api_key", "")).strip():
                existing["llm"] = {**existing_llm, **seed_llm}
                config_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass
    _chmod_owner_only(config_path)
    return config_path


def _mask_key(api_key: str) -> str:
    if not api_key:
        return ""
    if len(api_key) <= 4:
        return "••••"
    return "••••••••" + api_key[-4:]


def safe_config_for_ui(config: dict) -> dict:
    """Return a UI-safe copy of config with the raw API key masked."""
    llm = dict(config.get("llm", {}))
    raw_key = resolve_api_key(llm)
    llm.pop("api_key", None)
    llm["has_api_key"] = bool(raw_key)
    llm["api_key_masked"] = _mask_key(raw_key)
    return {
        "profile": config.get("profile", "smartsort"),
        "smartsort_categories": list(config.get("smartsort_categories", [])),
        "watched_folders": list(config.get("watched_folders", ["Downloads", "Desktop"])),
        "read_file_contents": bool(config.get("read_file_contents", True)),
        "organize_existing_folders": bool(config.get("organize_existing_folders", False)),
        "duplicate_action": config.get("duplicate_action", "trash"),
        "auto_cleanup_enabled": bool(config.get("auto_cleanup_enabled", False)),
        "launch_at_login": bool(config.get("launch_at_login", True)),
        "llm": llm,
    }


def save_config_patch(config_path: Path, patch: dict) -> dict:
    """Apply a validated UI settings patch to config.json."""
    current = load_config(config_path)

    for list_key in ("smartsort_categories", "watched_folders"):
        if list_key in patch and isinstance(patch[list_key], list):
            cleaned = []
            for entry in patch[list_key]:
                val = sanitize_folder_name(str(entry)) if list_key == "smartsort_categories" else str(entry).strip()
                if val and val != "Needs_Review" and val not in cleaned:
                    cleaned.append(val)
            current[list_key] = cleaned

    for bool_key in (
        "read_file_contents",
        "organize_existing_folders",
        "auto_cleanup_enabled",
        "launch_at_login",
    ):
        if bool_key in patch:
            current[bool_key] = bool(patch[bool_key])

    if "duplicate_action" in patch and patch["duplicate_action"] in {"trash", "review"}:
        current["duplicate_action"] = patch["duplicate_action"]

    if "llm" in patch and isinstance(patch["llm"], dict):
        llm_patch = patch["llm"]
        llm_cur = current.setdefault("llm", {})
        if "provider" in llm_patch:
            prov = str(llm_patch["provider"]).lower().strip()
            if prov in DEFAULT_PROVIDER_MODELS:
                llm_cur["provider"] = prov
        if "model" in llm_patch and str(llm_patch["model"]).strip():
            llm_cur["model"] = str(llm_patch["model"]).strip()
        if "base_url" in llm_patch:
            llm_cur["base_url"] = str(llm_patch["base_url"] or "").strip()
        if "enabled" in llm_patch:
            llm_cur["enabled"] = bool(llm_patch["enabled"])
        if llm_patch.get("clear_api_key"):
            llm_cur["api_key"] = ""
        elif "api_key" in llm_patch and str(llm_patch["api_key"]).strip():
            llm_cur["api_key"] = str(llm_patch["api_key"]).strip()

    config_path.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    _chmod_owner_only(config_path)
    return current


def record_created_smartsort_folders(config_path: Path, folders: list[str]) -> None:
    """Persist newly created SmartSort folders so future runs keep them at root."""
    if not folders or not config_path.exists():
        return
    data = json.loads(config_path.read_text(encoding="utf-8"))
    known = list(data.get("known_smartsort_folders", []))
    changed = False
    for folder in folders:
        if folder and folder != "Needs_Review" and folder not in known:
            known.append(folder)
            changed = True
    if changed:
        data["known_smartsort_folders"] = known
        config_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        _chmod_owner_only(config_path)


def list_recent_manifests(manifests_dir: Path, limit: int = 10) -> list[dict]:
    """Return recent applied manifests newest-first for History & Undo UI."""
    if not manifests_dir.exists():
        return []
    files = sorted(manifests_dir.glob("manifest_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    items_out: list[dict] = []
    for path in files[:limit]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        executed = data.get("executed", [])
        moves_count = sum(1 for e in executed if e.get("action") == "move")
        trashes_count = sum(1 for e in executed if e.get("action") == "trash")
        can_undo = any(Path(e.get("destination", "")).exists() for e in executed)
        preview_items = []
        for entry in executed[:60]:
            dest = Path(entry.get("destination", ""))
            src = Path(entry.get("source", ""))
            preview_items.append(
                {
                    "action": entry.get("action", "move"),
                    "name": src.name,
                    "source": str(src),
                    "destination": str(dest),
                    "target_folder": entry.get("target_folder") or ("Trash" if entry.get("action") == "trash" else ""),
                    "exists_at_dest": dest.exists(),
                }
            )
        items_out.append(
            {
                "manifest_path": str(path),
                "filename": path.name,
                "root": data.get("root", ""),
                "mode": data.get("mode", "downloads"),
                "applied_at": data.get("applied_at", ""),
                "moves_count": moves_count,
                "trashes_count": trashes_count,
                "can_undo": can_undo,
                "items": preview_items,
            }
        )
    return items_out


def resolve_watched_targets(config: dict, home_dir: Path | None = None) -> list[tuple[Path, str]]:
    """Convert config['watched_folders'] into (Path, mode) pairs."""
    base = home_dir or Path.home()
    watched = config.get("watched_folders", ["Downloads", "Desktop"])
    targets: list[tuple[Path, str]] = []
    for name in watched:
        lower = str(name).strip().lower()
        if lower == "downloads":
            targets.append((base / "Downloads", "downloads"))
        elif lower == "desktop":
            targets.append((base / "Desktop", "desktop"))
        else:
            p = Path(name).expanduser()
            if p.exists() and p.is_dir():
                targets.append((p, "desktop" if p.name.lower() == "desktop" else "downloads"))
    return targets


def get_status_payload(
    data_dir: Path,
    seed_config_path: Path | None = None,
    launch_agent_plist: Path | None = None,
) -> dict:
    """Build complete status JSON payload for the Swift menu bar UI."""
    cfg_path = ensure_user_config(data_dir, seed_config_path=seed_config_path)
    config = load_config(cfg_path)
    manifests_dir = data_dir / ".cleanup_manifests"
    state_path = manifests_dir / "scheduler_state.json"
    state = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    plist = launch_agent_plist or (Path.home() / "Library" / "LaunchAgents" / "com.foldercleanup.app.plist")
    manifests = list_recent_manifests(manifests_dir, limit=10)
    last_summary = None
    if state.get("last_ui_run"):
        last_summary = state["last_ui_run"]
    elif state.get("last_run_at"):
        results = state.get("last_results", [])
        last_summary = {
            "ran_at": state["last_run_at"],
            "moves": sum(r.get("moves", 0) for r in results),
            "trashes": sum(r.get("trashes", 0) for r in results),
            "warnings": [w for r in results for w in r.get("warnings", [])],
        }

    return {
        "data_dir": str(data_dir),
        "config_path": str(cfg_path),
        "config": safe_config_for_ui(config),
        "launch_agent_installed": plist.exists(),
        "last_run": last_summary,
        "manifests": manifests,
        "run_history": list(state.get("run_history", [])),
    }


def run_now_for_app(
    data_dir: Path,
    seed_config_path: Path | None = None,
    use_agent: bool = True,
    home_dir: Path | None = None,
) -> dict:
    """Run SmartSort immediately across enabled watched folders."""
    cfg_path = ensure_user_config(data_dir, seed_config_path=seed_config_path)
    config = load_config(cfg_path)
    manifests_dir = data_dir / ".cleanup_manifests"
    plans_dir = data_dir / "plans"
    targets = resolve_watched_targets(config, home_dir=home_dir)

    results: list[dict] = []
    created_folders: list[str] = []
    total_moves = 0
    total_trashes = 0
    all_warnings: list[str] = []

    for target_path, mode in targets:
        if not target_path.exists():
            continue
        plan = build_plan(
            root=target_path,
            mode=mode,
            config=config,
            use_agent=use_agent,
        )
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        (plans_dir / f"{mode}_plan_{ts}.json").write_text(
            json.dumps(plan.to_dict(), indent=2) + "\n", encoding="utf-8"
        )
        moves = sum(1 for a in plan.actions if a.action == "move")
        trashes = sum(1 for a in plan.actions if a.action == "trash")
        manifest_path = None
        if moves > 0 or trashes > 0:
            manifest_path = str(apply_plan(plan, manifest_dir=manifests_dir))
            created_folders.extend(
                a.target_folder for a in plan.actions if a.action == "move" and a.target_folder
            )
        total_moves += moves
        total_trashes += trashes
        all_warnings.extend(plan.warnings)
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

    record_created_smartsort_folders(cfg_path, created_folders)

    state_path = manifests_dir / "scheduler_state.json"
    state = {}
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    ran_at = datetime.now(timezone.utc).isoformat()
    run_entry = {
        "ran_at": ran_at,
        "moves": total_moves,
        "trashes": total_trashes,
        "warnings": all_warnings,
        "results": results,
    }
    state["last_ui_run"] = run_entry
    history = list(state.get("run_history", []))
    history.insert(0, run_entry)
    state["run_history"] = history[:20]
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    return {
        "status": "completed",
        "ran_at": ran_at,
        "moves": total_moves,
        "trashes": total_trashes,
        "warnings": all_warnings,
        "results": results,
    }


def undo_for_app(manifest_path: Path) -> dict:
    """Restore files from a manifest and return a JSON-serializable summary."""
    restored = undo_manifest(manifest_path)
    return {
        "status": "restored",
        "manifest": str(manifest_path),
        "restored": restored,
    }


def learn_and_move(
    config_path: Path,
    filename: str,
    target_folder: str,
    current_path: Path | None = None,
    root_dir: Path | None = None,
) -> dict:
    """Save a learned override and optionally move the file into the corrected folder."""
    from src.agent import record_learned_override

    cleaned = sanitize_folder_name(target_folder)
    record_learned_override(config_path, filename, cleaned)
    _chmod_owner_only(config_path)
    record_created_smartsort_folders(config_path, [cleaned])

    moved_to = None
    if current_path and root_dir and current_path.exists():
        dest_dir = root_dir / cleaned
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = unique_destination(dest_dir / current_path.name)
        shutil.move(str(current_path), str(dest))
        moved_to = str(dest)

    return {
        "status": "learned",
        "file": filename,
        "folder": cleaned,
        "moved_to": moved_to,
    }
