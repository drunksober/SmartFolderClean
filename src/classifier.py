"""Rule-based and content-aware classification for SmartSort folder cleanup."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from src.inspector import FileInspection

DESKTOP_PRESERVED_EXTENSIONS = {".code-workspace"}
INCOMPLETE_SUFFIXES = {".part", ".crdownload", ".download"}
INSTALLER_SUFFIXES = {".dmg", ".pkg", ".vsixpackage", ".app"}
PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png", ".heic", ".webp"}
VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".avi", ".gif"}
DOCUMENT_IMAGE_HINTS = (
    "receipt",
    "invoice",
    "bill",
    "ticket",
    "boarding",
    "aadhar",
    "aadhaar",
    "pan",
    "passport",
    "id",
    "scan",
)

SMARTSORT_DEFAULT_CATEGORIES = [
    "Finance_and_Bills",
    "Travel_and_Bookings",
    "Work_and_Projects",
    "Health_and_Medical",
    "Tax_and_Legal",
    "Identity_and_KYC",
    "Study_and_Reading",
    "Shopping_and_Receipts",
]


def build_smartsort_default_config() -> dict:
    """Return clean, generic defaults for the SmartSort app and CLI."""
    return {
        "profile": "smartsort",
        "llm": {
            "provider": "gemini",
            "model": "gemini-3.8-flash",
            "api_key_env": "GEMINI_API_KEY",
            "api_key": "",
            "base_url": "",
            "enabled": True,
        },
        "smartsort_categories": list(SMARTSORT_DEFAULT_CATEGORIES),
        "known_smartsort_folders": [],
        "custom_rules": {},
        "watched_folders": ["Downloads", "Desktop"],
        "read_file_contents": True,
        "organize_existing_folders": False,
        "auto_cleanup_enabled": False,
        "launch_at_login": True,
        "encrypted_payslip_default_company": None,
        "whatsapp_media_folder": "WhatsApp_Media",
        "photos_folder": "Photos",
        "screenshots_folder": "Screenshots_and_Recordings",
        "duplicate_action": "review",
        "learned_overrides": {},
    }


DEFAULT_CONFIG = build_smartsort_default_config()


@dataclass
class ClassificationResult:
    """Target folder decision for a single inspected item."""

    target_folder: str | None  # None means keep in place
    confidence: float
    reason: str
    source: str = "rule"  # override | rule | agent | fallback


def load_config(config_path: Path | None = None) -> dict:
    """Load configuration JSON, falling back to config.example.json or defaults."""
    candidates = []
    if config_path:
        candidates.append(config_path)
    pkg_root = Path(__file__).resolve().parent.parent
    candidates.extend([pkg_root / "config.json", pkg_root / "config.example.json"])

    loaded_data: dict | None = None
    for cand in candidates:
        if cand.exists():
            loaded_data = json.loads(cand.read_text(encoding="utf-8"))
            break

    base = build_smartsort_default_config()
    if loaded_data:
        for key, val in loaded_data.items():
            if isinstance(val, dict) and isinstance(base.get(key), dict):
                base[key].update(val)
            else:
                base[key] = val
    return base


def _combined_text(item: FileInspection) -> str:
    parts = [
        item.name,
        item.snippet,
        " ".join(item.children),
        " ".join(item.source_domains),
    ]
    return " ".join(p for p in parts if p).lower()


def _detect_payslip_company(item: FileInspection, config: dict) -> str | None:
    """Infer company name from payslip PDF/filename text using generic corporate suffixes."""
    match = re.search(
        r"\b([A-Za-z][A-Za-z0-9&.\- ]{1,40}?)\s+(?:india\s+)?(?:private\s+limited|pvt\.?\s*ltd\.?|inc\.?|llc|llp)\b",
        item.snippet,
        re.IGNORECASE,
    )
    if match:
        raw_company = re.sub(
            r"^(?:.*?\b(?:payslip|salary\s+slip|for|from|of|by)\b\s*[:\-]?\s*)+",
            "",
            match.group(1).strip(),
            flags=re.IGNORECASE,
        ).strip()
        if raw_company:
            return re.sub(r"\s+", "_", raw_company)

    if item.is_encrypted:
        return config.get("encrypted_payslip_default_company")
    return None


def classify_payslip(item: FileInspection, config: dict) -> ClassificationResult | None:
    """Classify payslips into <Company>_Payslips or Payslips."""
    haystack = f"{item.name} {item.snippet}".lower()
    if "payslip" not in haystack and "salary slip" not in haystack:
        return None
    company = _detect_payslip_company(item, config)
    if company:
        return ClassificationResult(
            target_folder=f"{company}_Payslips",
            confidence=0.95 if not item.is_encrypted else 0.85,
            reason=f"Payslip detected for {company}",
        )
    return ClassificationResult(
        target_folder="Payslips",
        confidence=0.85,
        reason="Payslip detected",
    )


def _match_custom_rules(item: FileInspection, config: dict) -> ClassificationResult | None:
    """Match user-defined folder keyword rules from config['custom_rules']."""
    custom_rules = config.get("custom_rules") or {}
    if not isinstance(custom_rules, dict) or not custom_rules:
        return None
    haystack = _combined_text(item)
    for folder, keywords in custom_rules.items():
        if not isinstance(keywords, list):
            continue
        clean_folder = str(folder).strip().replace("/", "_").replace("\\", "_")
        if not clean_folder:
            continue
        if any(str(kw).strip().lower() in haystack for kw in keywords if str(kw).strip()):
            return ClassificationResult(
                target_folder=clean_folder,
                confidence=0.95,
                reason=f"Matched custom rule for {clean_folder}",
            )
    return None


def classify_whatsapp_and_photos(item: FileInspection, config: dict) -> ClassificationResult | None:
    """Separate WhatsApp media, screenshots/recordings, and general photos."""
    name_l = item.name.lower()
    wa_folder = config.get("whatsapp_media_folder", "WhatsApp_Media")
    photos_folder = config.get("photos_folder", "Photos")
    ss_folder = config.get("screenshots_folder", "Screenshots_and_Recordings")

    if "whatsapp" in name_l and (item.ext in PHOTO_SUFFIXES or item.ext in VIDEO_SUFFIXES):
        return ClassificationResult(
            target_folder=wa_folder,
            confidence=0.99,
            reason="WhatsApp media filename pattern",
        )

    if item.ext in VIDEO_SUFFIXES or name_l.startswith(("screenshot", "screen shot", "screen recording", "payment_ss_")):
        return ClassificationResult(
            target_folder=ss_folder,
            confidence=0.9,
            reason="Screenshot or video",
        )

    if item.ext in PHOTO_SUFFIXES and not any(h in name_l for h in DOCUMENT_IMAGE_HINTS):
        return ClassificationResult(
            target_folder=photos_folder,
            confidence=0.88,
            reason="Photo or image file",
        )
    return None


def classify_smartsort_entry(item: FileInspection, mode: str, config: dict) -> ClassificationResult:
    """Classify an item under the SmartSort profile (universal rules + AI content sort)."""
    overrides = config.get("learned_overrides", {})
    if item.name in overrides:
        return ClassificationResult(overrides[item.name], 1.0, "Learned user override", "override")

    if mode == "desktop" and (item.is_dir or item.ext in DESKTOP_PRESERVED_EXTENSIONS):
        return ClassificationResult(None, 1.0, "Keep existing Desktop folder/workspace in place")

    if item.is_dir and not config.get("organize_existing_folders", False):
        return ClassificationResult(None, 1.0, "Existing user folder kept in place")

    name_l = item.name.lower()
    if (not item.is_dir and item.size_bytes == 0) or item.ext in INCOMPLETE_SUFFIXES:
        return ClassificationResult("Incomplete_or_Empty", 0.99, "Empty or incomplete download")
    if item.is_dir and item.children and all(Path(c).suffix.lower() in INCOMPLETE_SUFFIXES for c in item.children):
        return ClassificationResult("Incomplete_or_Empty", 0.99, "Directory only contains incomplete files")

    custom_res = _match_custom_rules(item, config)
    if custom_res is not None:
        return custom_res

    if item.ext in INSTALLER_SUFFIXES or name_l.endswith(".app"):
        return ClassificationResult("Installers_and_Apps", 0.98, "Installer or desktop application")

    payslip_res = classify_payslip(item, config)
    if payslip_res is not None:
        return payslip_res

    media_res = classify_whatsapp_and_photos(item, config)
    if media_res is not None:
        return media_res

    return ClassificationResult("Needs_Review", 0.35, "Pending content-aware SmartSort", "fallback")


def classify_entry(item: FileInspection, mode: str, config: dict) -> ClassificationResult:
    """Dispatch classification for a directory entry ('downloads' or 'desktop')."""
    return classify_smartsort_entry(item, mode, config)
