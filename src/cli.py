"""Command-line interface for the agentic folder cleanup tool."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from src.agent import record_learned_override
from src.app_support import (
    default_data_dir,
    ensure_user_config,
    get_status_payload,
    learn_and_move,
    resolve_watched_targets,
    run_now_for_app,
    save_config_patch,
    undo_for_app,
)
from src.classifier import load_config
from src.executor import apply_plan, undo_manifest
from src.planner import CleanupAction, CleanupPlan, build_plan
from src.scheduler import DEFAULT_DELAY_SECONDS, run_scheduled_cleanup

PKG_ROOT = Path(__file__).resolve().parent.parent


def _infer_mode(target: Path, mode_arg: str) -> str:
    if mode_arg != "auto":
        return mode_arg
    return "desktop" if target.name.lower() == "desktop" else "downloads"


def _load_plan_file(plan_file: Path) -> CleanupPlan:
    raw = json.loads(plan_file.read_text(encoding="utf-8"))
    actions = [CleanupAction(**a) for a in raw["actions"]]
    return CleanupPlan(
        root=raw["root"],
        mode=raw["mode"],
        created_at=raw["created_at"],
        actions=actions,
        warnings=raw.get("warnings", []),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agentic folder cleanup CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    for cmd in ("plan", "apply"):
        p = sub.add_parser(cmd, help=f"{'Generate' if cmd == 'plan' else 'Apply'} a cleanup plan")
        p.add_argument("--target", required=True, help="Target directory to organize")
        p.add_argument(
            "--mode",
            choices=["auto", "downloads", "desktop"],
            default="auto",
            help="Classification mode (default: auto-detected from folder name)",
        )
        p.add_argument("--config", help="Optional path to config.json")
        p.add_argument("--no-agent", action="store_true", help="Disable LLM fallback")
        p.add_argument("--out-dir", help="Directory to write JSON/Markdown plans")
        if cmd == "apply":
            p.add_argument("--plan-file", help="Apply a previously saved plan JSON file")

    p_undo = sub.add_parser("undo", help="Revert a previously applied manifest")
    p_undo.add_argument("--manifest", required=True, help="Path to manifest JSON file")

    p_learn = sub.add_parser("learn", help="Save a permanent folder override for a filename")
    p_learn.add_argument("--file", required=True, help="Exact filename to remember")
    p_learn.add_argument("--folder", required=True, help="Target folder name")
    p_learn.add_argument("--config", help="Optional path to config.json")
    p_learn.add_argument("--data-dir", help="Application Support directory")
    p_learn.add_argument("--current-path", help="Optional current path of the moved file to relocate")
    p_learn.add_argument("--root-dir", help="Optional root folder (e.g. ~/Downloads) for relocating")
    p_learn.add_argument("--json", action="store_true", help="Output JSON result")

    p_sched = sub.add_parser(
        "schedule-run",
        help="Run cleanup once per active day, 15 minutes after switch-on or wake",
    )
    p_sched.add_argument(
        "--delay-minutes",
        type=int,
        default=15,
        help="Minutes to wait after switch-on/wake before running (default: 15)",
    )
    p_sched.add_argument("--config", help="Optional path to config.json")
    p_sched.add_argument("--data-dir", help="Application Support directory for config/manifests")
    p_sched.add_argument("--seed-config", help="Optional seed config JSON path")
    p_sched.add_argument("--no-agent", action="store_true", help="Disable LLM fallback")

    p_status = sub.add_parser("status-json", help="Emit JSON status for the menu bar UI")
    p_status.add_argument("--data-dir", help="Application Support directory")
    p_status.add_argument("--seed-config", help="Optional seed config JSON path")

    p_run_now = sub.add_parser("run-now-json", help="Run SmartSort immediately and emit JSON")
    p_run_now.add_argument("--data-dir", help="Application Support directory")
    p_run_now.add_argument("--seed-config", help="Optional seed config JSON path")
    p_run_now.add_argument("--no-agent", action="store_true", help="Disable LLM fallback")

    p_undo_json = sub.add_parser("undo-json", help="Undo a manifest and emit JSON")
    p_undo_json.add_argument("--manifest", required=True, help="Path to manifest JSON file")

    p_save_cfg = sub.add_parser("save-config-json", help="Save JSON config patch from stdin")
    p_save_cfg.add_argument("--data-dir", help="Application Support directory")
    p_save_cfg.add_argument("--seed-config", help="Optional seed config JSON path")

    args = parser.parse_args(argv)

    if args.command == "status-json":
        d_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else default_data_dir()
        seed = Path(args.seed_config).expanduser().resolve() if args.seed_config else None
        print(json.dumps(get_status_payload(d_dir, seed_config_path=seed)))
        return 0

    if args.command == "run-now-json":
        d_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else default_data_dir()
        seed = Path(args.seed_config).expanduser().resolve() if args.seed_config else None
        print(json.dumps(run_now_for_app(d_dir, seed_config_path=seed, use_agent=not args.no_agent)))
        return 0

    if args.command == "undo-json":
        print(json.dumps(undo_for_app(Path(args.manifest).expanduser().resolve())))
        return 0

    if args.command == "save-config-json":
        d_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else default_data_dir()
        seed = Path(args.seed_config).expanduser().resolve() if args.seed_config else None
        cfg_path = ensure_user_config(d_dir, seed_config_path=seed)
        patch = json.loads(sys.stdin.read() or "{}")
        save_config_patch(cfg_path, patch)
        print(json.dumps(get_status_payload(d_dir, seed_config_path=seed)))
        return 0

    if args.command == "schedule-run":
        d_dir = Path(args.data_dir).expanduser().resolve() if getattr(args, "data_dir", None) else None
        seed = Path(args.seed_config).expanduser().resolve() if getattr(args, "seed_config", None) else None
        if d_dir is not None:
            cfg_path = ensure_user_config(d_dir, seed_config_path=seed)
            cfg = load_config(cfg_path)
            targets = resolve_watched_targets(cfg)
            manifests_dir = d_dir / ".cleanup_manifests"
        else:
            cfg_path = Path(args.config).expanduser().resolve() if args.config else None
            targets = [
                (Path.home() / "Downloads", "downloads"),
                (Path.home() / "Desktop", "desktop"),
            ]
            manifests_dir = None

        delay_secs = max(0, args.delay_minutes * 60) if args.delay_minutes is not None else DEFAULT_DELAY_SECONDS
        outcome = run_scheduled_cleanup(
            targets=targets,
            pkg_root=PKG_ROOT,
            delay_seconds=delay_secs,
            config_path=cfg_path,
            use_agent=not args.no_agent,
            manifests_dir=manifests_dir,
        )
        print(json.dumps(outcome, indent=2))
        return 0

    if args.command == "undo":
        restored = undo_manifest(Path(args.manifest).expanduser().resolve())
        print(f"Restored {restored} item(s) from manifest.")
        return 0

    if args.command == "learn":
        if getattr(args, "data_dir", None):
            cfg_path = ensure_user_config(Path(args.data_dir).expanduser().resolve())
        elif args.config:
            cfg_path = Path(args.config).expanduser().resolve()
        else:
            cfg_path = PKG_ROOT / "config.json"

        cur_path = Path(args.current_path).expanduser().resolve() if getattr(args, "current_path", None) else None
        root_dir = Path(args.root_dir).expanduser().resolve() if getattr(args, "root_dir", None) else None
        if cur_path or getattr(args, "json", False):
            res = learn_and_move(cfg_path, args.file, args.folder, current_path=cur_path, root_dir=root_dir)
            print(json.dumps(res))
        else:
            record_learned_override(cfg_path, args.file, args.folder)
            print(f"Saved override: {args.file!r} -> {args.folder}/ in {cfg_path}")
        return 0

    target = Path(args.target).expanduser().resolve()
    config = load_config(Path(args.config).expanduser().resolve() if args.config else None)
    mode = _infer_mode(target, args.mode)

    if args.command == "apply" and getattr(args, "plan_file", None):
        plan = _load_plan_file(Path(args.plan_file).expanduser().resolve())
    else:
        plan = build_plan(
            root=target,
            mode=mode,
            config=config,
            use_agent=not args.no_agent,
            progress_cb=print,
        )

    out_dir = Path(args.out_dir).expanduser().resolve() if args.out_dir else (PKG_ROOT / "plans")
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    json_path = out_dir / f"{mode}_plan_{ts}.json"
    md_path = out_dir / f"{mode}_plan_{ts}.md"
    json_path.write_text(json.dumps(plan.to_dict(), indent=2) + "\n", encoding="utf-8")
    md_path.write_text(plan.to_markdown() + "\n", encoding="utf-8")

    moves = sum(1 for a in plan.actions if a.action == "move")
    trashes = sum(1 for a in plan.actions if a.action == "trash")
    keeps = sum(1 for a in plan.actions if a.action == "keep")
    print(f"Plan saved: {md_path}")
    print(f"Summary -> moves: {moves}, exact duplicates -> trash: {trashes}, kept: {keeps}")
    for warning in plan.warnings:
        print(f"Warning: {warning}")

    if args.command == "apply":
        manifest_path = apply_plan(plan, manifest_dir=PKG_ROOT / ".cleanup_manifests")
        print(f"Applied plan. Undo manifest saved: {manifest_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
