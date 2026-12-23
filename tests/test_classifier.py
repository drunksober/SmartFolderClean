"""Tests for deterministic SmartSort classification rules."""

import unittest
from pathlib import Path

from src.classifier import (
    DEFAULT_CONFIG,
    build_smartsort_default_config,
    classify_entry,
)
from src.inspector import FileInspection


def _item(
    name: str,
    snippet: str = "",
    is_dir: bool = False,
    size_bytes: int = 1024,
    is_encrypted: bool = False,
    source_domains: list[str] | None = None,
) -> FileInspection:
    ext = "" if is_dir else Path(name).suffix.lower()
    return FileInspection(
        path=Path("/tmp") / name,
        name=name,
        is_dir=is_dir,
        size_bytes=size_bytes,
        ext=ext,
        sha256="abc123",
        snippet=snippet,
        is_encrypted=is_encrypted,
        source_domains=source_domains or [],
    )


class ClassifierTests(unittest.TestCase):
    def test_generic_company_payslips_and_fallback(self) -> None:
        acme = classify_entry(
            _item("march_salary.pdf", snippet="Payslip for Acme Labs Private Limited"),
            "downloads",
            DEFAULT_CONFIG,
        )
        self.assertEqual(acme.target_folder, "Acme_Labs_Payslips")

        northstar = classify_entry(
            _item("Payslip_Feb2026.pdf", snippet="Northstar Software Inc. Salary Slip"),
            "downloads",
            DEFAULT_CONFIG,
        )
        self.assertEqual(northstar.target_folder, "Northstar_Software_Payslips")

        generic = classify_entry(
            _item("payslip_unknown.pdf", snippet="Monthly Payslip"),
            "downloads",
            DEFAULT_CONFIG,
        )
        self.assertEqual(generic.target_folder, "Payslips")

        cfg = build_smartsort_default_config()
        cfg["encrypted_payslip_default_company"] = "ExampleCorp"
        encrypted = classify_entry(
            _item("payslip_Aug_2026.pdf", is_encrypted=True),
            "downloads",
            cfg,
        )
        self.assertEqual(encrypted.target_folder, "ExampleCorp_Payslips")

    def test_whatsapp_media_separate_from_photos_and_screenshots(self) -> None:
        wa_img = classify_entry(
            _item("WhatsApp Image 2026-09-25 at 10.25.12 AM.jpeg"),
            "downloads",
            DEFAULT_CONFIG,
        )
        wa_vid = classify_entry(
            _item("WhatsApp Video 2026-09-24 at 4.33.05 PM.mp4"),
            "downloads",
            DEFAULT_CONFIG,
        )
        photo = classify_entry(
            _item("IMG_20230208_222839.jpg"),
            "downloads",
            DEFAULT_CONFIG,
        )
        screenshot = classify_entry(
            _item("Screenshot 2026-10-01 at 9.15.00 AM.png"),
            "downloads",
            DEFAULT_CONFIG,
        )
        kyc_img = classify_entry(
            _item("Passport_Scan.jpg"),
            "downloads",
            DEFAULT_CONFIG,
        )
        self.assertEqual(wa_img.target_folder, "WhatsApp_Media")
        self.assertEqual(wa_vid.target_folder, "WhatsApp_Media")
        self.assertEqual(photo.target_folder, "Photos")
        self.assertEqual(screenshot.target_folder, "Screenshots_and_Recordings")
        self.assertEqual(kyc_img.target_folder, "Needs_Review")

    def test_custom_rules_match_snippet_and_source_domain(self) -> None:
        cfg = build_smartsort_default_config()
        cfg["custom_rules"] = {
            "Acme_Corp": ["acme corp", "billing.acme.example"],
        }
        res = classify_entry(
            _item("invoice_42.pdf", snippet="garbled", source_domains=["billing.acme.example"]),
            "downloads",
            cfg,
        )
        self.assertEqual(res.target_folder, "Acme_Corp")

    def test_desktop_keeps_dirs_and_workspaces_in_place(self) -> None:
        dir_res = classify_entry(_item("Work Projects", is_dir=True), "desktop", DEFAULT_CONFIG)
        self.assertIsNone(dir_res.target_folder)

        ws_res = classify_entry(_item("app.code-workspace", is_dir=False), "desktop", DEFAULT_CONFIG)
        self.assertIsNone(ws_res.target_folder)

    def test_smartsort_leaves_user_folders_untouched_unless_permitted(self) -> None:
        cfg = build_smartsort_default_config()
        user_dir = _item("My_Holiday_Pics", is_dir=True)
        self.assertIsNone(classify_entry(user_dir, "downloads", cfg).target_folder)
        self.assertIsNone(classify_entry(user_dir, "desktop", cfg).target_folder)

        # When explicitly permitted, Downloads user directories can be evaluated
        cfg["organize_existing_folders"] = True
        self.assertEqual(classify_entry(user_dir, "downloads", cfg).target_folder, "Needs_Review")
        self.assertIsNone(classify_entry(user_dir, "desktop", cfg).target_folder)


if __name__ == "__main__":
    unittest.main()
