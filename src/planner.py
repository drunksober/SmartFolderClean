"""Plan generation, exact duplicate detection, and Markdown reporting."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from src.agent import LLMCaller, refine_with_agent
from src.classifier import ClassificationResult, SMARTSORT_DEFAULT_CATEGORIES, classify_entry
from src.inspector import FileInspection, scan_directory

KNOWN_MANAGED_FOLDERS = set(SMARTSORT_DEFAULT_CATEGORIES) | {
    "WhatsApp_Media",
    "Photos",
    "Screenshots_and_Recordings",
    "Screenshots",
    "Payslips",
    "Resumes",
    "Installers_and_Apps",
    "Incomplete_or_Empty",
    "Needs_Review",
    "_Duplicates_To_Review",
}

COPY_SUFFIX_RE = re.compile(r"(?:\s+\(\d+\)|\s+\d+|\s+copy)(?=\.[^.]+$|$)", re.IGNORECASE)


@dataclass
class CleanupAction:
    """Single planned filesystem operation."""

    source_path: str
    name: str
    is_dir: bool
    action: str  # move | trash | keep
    target_folder: str | None
    destination_path: str | None
    reason: str
    confidence: float
    source: str
    duplicate_of: str | None = None


@dataclass
class CleanupPlan:
    """Complete cleanup plan ready for user review or execution."""

    root: str
    mode: str
    created_at: str
    actions: list[CleanupAction] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "root": self.root,
            "mode": self.mode,
            "created_at": self.created_at,
            "warnings": self.warnings,
            "actions": [asdict(a) for a in self.actions],
        }

    def to_markdown(self) -> str:
        moves = [a for a in self.actions if a.action == "move"]
        trashes = [a for a in self.actions if a.action == "trash"]
        keeps = [a for a in self.actions if a.action == "keep"]

        lines = [
            f"# Folder Cleanup Plan — `{self.root}`",
            "",
            f"- **Mode**: `{self.mode}`",
            f"- **Generated**: `{self.created_at}`",
            f"- **Moves**: {len(moves)} | **Exact Duplicates → Trash**: {len(trashes)} | **Kept in Place**: {len(keeps)}",
            "",
        ]
        if self.warnings:
            lines.append("## Warnings")
            for w in self.warnings:
                lines.append(f"- {w}")
            lines.append("")

        if trashes:
            lines.append("## Exact Duplicates → Trash")
            for a in trashes:
                lines.append(f"- `{a.name}` *(exact SHA-256 match of `{a.duplicate_of}`)*")
            lines.append("")

        by_folder: dict[str, list[CleanupAction]] = {}
        for a in moves:
            by_folder.setdefault(a.target_folder or "Needs_Review", []).append(a)

        lines.append("## Planned Moves by Folder")
        for folder in sorted(by_folder):
            items = by_folder[folder]
            lines.append(f"### `{folder}/` ({len(items)})")
            for a in items:
                lines.append(f"- `{a.name}` — {a.reason} *({a.source}, {a.confidence:.2f})*")
            lines.append("")

        return "\n".join(lines)


def _canonical_rank(item: FileInspection) -> tuple[int, int, str]:
    has_copy_suffix = 1 if COPY_SUFFIX_RE.search(item.name) else 0
    return (has_copy_suffix, len(item.name), item.name.lower())


def find_exact_duplicates(items: list[FileInspection]) -> dict[str, FileInspection]:
    """Map duplicate item names to their canonical original based on exact content hash."""
    by_hash: dict[tuple[bool, str], list[FileInspection]] = {}
    for item in items:
        if item.size_bytes == 0:
            continue
        by_hash.setdefault((item.is_dir, item.sha256), []).append(item)

    duplicates: dict[str, FileInspection] = {}
    for group in by_hash.values():
        if len(group) <= 1:
            continue
        ordered = sorted(group, key=_canonical_rank)
        canonical = ordered[0]
        for dup in ordered[1:]:
            duplicates[dup.name] = canonical
    return duplicates


def _is_already_managed_folder(item: FileInspection, config: dict) -> bool:
    if not item.is_dir:
        return False
    configured_folders = {
        config.get("whatsapp_media_folder", "WhatsApp_Media"),
        config.get("photos_folder", "Photos"),
        config.get("screenshots_folder", "Screenshots_and_Recordings"),
    }
    smartsort_folders = (
        set(config.get("smartsort_categories", []))
        | set(config.get("known_smartsort_folders", []))
        | set((config.get("custom_rules") or {}).keys())
    )
    if item.name in KNOWN_MANAGED_FOLDERS or item.name in configured_folders or item.name in smartsort_folders:
        return True
    if item.name.endswith("_Payslips"):
        return True
    return False


def build_plan(
    root: Path,
    mode: str,
    config: dict,
    use_agent: bool = True,
    llm_caller: LLMCaller | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> CleanupPlan:
    """Inspect a directory, detect exact duplicates, classify items, and build a CleanupPlan."""
    read_contents = bool(config.get("read_file_contents", True))
    items = scan_directory(root, read_contents=read_contents)
    if progress_cb:
        progress_cb(f"Scanned {len(items)} entries in {root}")

    dedupe_candidates = (
        [i for i in items if not i.is_dir]
        if not config.get("organize_existing_folders", False)
        else items
    )
    duplicates = find_exact_duplicates(dedupe_candidates)
    existing_folders = [item.name for item in items if item.is_dir]

    initial_results: dict[str, ClassificationResult] = {}
    for item in items:
        if item.name in duplicates:
            initial_results[item.name] = ClassificationResult(
                target_folder=None,
                confidence=1.0,
                reason=f"Exact duplicate of {duplicates[item.name].name}",
                source="dedupe",
            )
        elif _is_already_managed_folder(item, config):
            initial_results[item.name] = ClassificationResult(
                target_folder=None,
                confidence=1.0,
                reason="Managed destination folder kept at root",
                source="rule",
            )
        else:
            initial_results[item.name] = classify_entry(item, mode, config)

    warnings: list[str] = []
    if use_agent:
        initial_results, warnings = refine_with_agent(
            items=items,
            initial_results=initial_results,
            existing_folders=existing_folders,
            mode=mode,
            config=config,
            llm_caller=llm_caller,
        )

    dup_action = config.get("duplicate_action", "review")
    actions: list[CleanupAction] = []
    for item in items:
        if item.name in duplicates:
            canonical = duplicates[item.name]
            if dup_action == "trash":
                actions.append(
                    CleanupAction(
                        source_path=str(item.path),
                        name=item.name,
                        is_dir=item.is_dir,
                        action="trash",
                        target_folder=None,
                        destination_path=None,
                        reason=f"Exact SHA-256 duplicate of {canonical.name}",
                        confidence=1.0,
                        source="dedupe",
                        duplicate_of=canonical.name,
                    )
                )
            else:
                dest_dir = root / "_Duplicates_To_Review"
                actions.append(
                    CleanupAction(
                        source_path=str(item.path),
                        name=item.name,
                        is_dir=item.is_dir,
                        action="move",
                        target_folder="_Duplicates_To_Review",
                        destination_path=str(dest_dir / item.name),
                        reason=f"Exact SHA-256 duplicate of {canonical.name}",
                        confidence=1.0,
                        source="dedupe",
                        duplicate_of=canonical.name,
                    )
                )
            continue

        res = initial_results[item.name]
        if res.target_folder is None or res.target_folder == item.name:
            actions.append(
                CleanupAction(
                    source_path=str(item.path),
                    name=item.name,
                    is_dir=item.is_dir,
                    action="keep",
                    target_folder=None,
                    destination_path=str(item.path),
                    reason=res.reason,
                    confidence=res.confidence,
                    source=res.source,
                )
            )
        else:
            dest_dir = root / res.target_folder
            actions.append(
                CleanupAction(
                    source_path=str(item.path),
                    name=item.name,
                    is_dir=item.is_dir,
                    action="move",
                    target_folder=res.target_folder,
                    destination_path=str(dest_dir / item.name),
                    reason=res.reason,
                    confidence=res.confidence,
                    source=res.source,
                )
            )

    return CleanupPlan(
        root=str(root),
        mode=mode,
        created_at=datetime.now(timezone.utc).isoformat(),
        actions=actions,
        warnings=warnings,
    )
