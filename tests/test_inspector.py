"""Tests for file and directory inspection."""

import tempfile
import unittest
import zipfile
from pathlib import Path

from src.inspector import inspect_entry, scan_directory


class InspectorTests(unittest.TestCase):
    def test_scan_ignores_system_files_and_hashes_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".DS_Store").write_bytes(b"junk")
            (root / "notes.txt").write_text("hello world", encoding="utf-8")
            (root / "empty.zip").write_bytes(b"")

            sub = root / "folder_a"
            sub.mkdir()
            (sub / "a.txt").write_text("same", encoding="utf-8")

            entries = scan_directory(root)
            names = [e.name for e in entries]
            self.assertEqual(names, ["empty.zip", "folder_a", "notes.txt"])
            notes = next(e for e in entries if e.name == "notes.txt")
            self.assertEqual(notes.snippet, "hello world")

    def test_docx_snippet_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            doc = Path(tmp) / "sample.docx"
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                "<w:body><w:p><w:r><w:t>Acme Corp Board Resolution</w:t></w:r></w:p></w:body>"
                "</w:document>"
            )
            with zipfile.ZipFile(doc, "w") as zf:
                zf.writestr("word/document.xml", xml)

            info = inspect_entry(doc)
            self.assertIn("Acme Corp Board Resolution", info.snippet)

    def test_xlsx_pptx_rtf_zip_and_no_content_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            xlsx = root / "budget.xlsx"
            with zipfile.ZipFile(xlsx, "w") as zf:
                zf.writestr(
                    "xl/sharedStrings.xml",
                    '<?xml version="1.0"?><sst><si><t>Monthly Groceries</t></si><si><t>4500</t></si></sst>',
                )
                zf.writestr(
                    "xl/worksheets/sheet1.xml",
                    '<?xml version="1.0"?><worksheet><sheetData><row><c t="s"><v>0</v></c><c><v>4500</v></c></row></sheetData></worksheet>',
                )
            self.assertIn("Monthly Groceries", inspect_entry(xlsx).snippet)

            pptx = root / "pitch.pptx"
            with zipfile.ZipFile(pptx, "w") as zf:
                zf.writestr(
                    "ppt/slides/slide1.xml",
                    '<?xml version="1.0"?><p:sld xmlns:p="urn:p" xmlns:a="urn:a"><a:t>Interior Moodboard</a:t></p:sld>',
                )
            self.assertIn("Interior Moodboard", inspect_entry(pptx).snippet)

            rtf = root / "notes.rtf"
            rtf.write_text(r"{\rtf1\ansi {\b Recipe:} Mango Smoothie}", encoding="utf-8")
            self.assertIn("Mango Smoothie", inspect_entry(rtf).snippet)

            archive = root / "trip.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("Flight_Ticket.pdf", "pdf")
                zf.writestr("Hotel_Voucher.pdf", "pdf")
            zip_info = inspect_entry(archive)
            self.assertEqual(zip_info.children, ["Flight_Ticket.pdf", "Hotel_Voucher.pdf"])

            title_only = inspect_entry(rtf, read_contents=False)
            self.assertEqual(title_only.snippet, "")


if __name__ == "__main__":
    unittest.main()
