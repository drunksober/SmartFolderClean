"""Deep file and directory inspection for agentic folder cleanup."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

IGNORED_NAMES = {".DS_Store", ".localized"}
SKIP_DIR_NAMES = {".git", "node_modules", ".venv", "venv", "__pycache__"}
MAX_DIR_HASH_FILES = 500
TEXT_SUFFIXES = {".txt", ".csv", ".json", ".md", ".html", ".htm", ".log", ".xml", ".yaml", ".yml", ".xls"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".heic", ".webp"}


@dataclass
class FileInspection:
    """Structured metadata and content snippet extracted from a filesystem entry."""

    path: Path
    name: str
    is_dir: bool
    size_bytes: int
    ext: str
    sha256: str
    snippet: str = ""
    is_encrypted: bool = False
    dimensions: tuple[int, int] | None = None
    children: list[str] = field(default_factory=list)
    source_domains: list[str] = field(default_factory=list)

    def to_prompt_dict(self) -> dict:
        """Return a compact JSON-serializable summary for agentic classification."""
        data = {
            "name": self.name,
            "is_dir": self.is_dir,
            "size_bytes": self.size_bytes,
            "ext": self.ext,
            "is_encrypted": self.is_encrypted,
        }
        if self.dimensions:
            data["dimensions"] = f"{self.dimensions[0]}x{self.dimensions[1]}"
        if self.children:
            data["children"] = self.children[:15]
        if self.source_domains:
            data["source_domains"] = self.source_domains
        if self.snippet:
            data["snippet"] = self.snippet[:800]
        return data


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest for a single file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_dir(path: Path) -> str:
    """Compute a deterministic content digest for a directory tree (pruning large dev caches)."""
    h = hashlib.sha256()
    entries: list[Path] = []
    for root_str, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIR_NAMES and d not in IGNORED_NAMES)
        for fname in sorted(files):
            if fname in IGNORED_NAMES:
                continue
            entries.append(Path(root_str) / fname)
            if len(entries) > MAX_DIR_HASH_FILES:
                h.update(f"LARGE_DIR:{path.name}:{len(entries)}".encode("utf-8"))
                return h.hexdigest()

    for entry in sorted(entries, key=lambda p: p.relative_to(path).as_posix()):
        rel = entry.relative_to(path).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(sha256_file(entry).encode("ascii"))
        h.update(b"\n")
    return h.hexdigest()


def _clean_text(raw: str, limit: int = 1500) -> str:
    collapsed = " ".join(
        "".join(ch if ch == " " or ch == "\n" or ord(ch) >= 32 else " " for ch in raw).split()
    )
    return collapsed[:limit]


def _extract_pdf_snippet(path: Path) -> tuple[str, bool]:
    """Extract first two pages of text from PDF and detect encryption."""
    is_encrypted = False
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(path))
        if reader.is_encrypted:
            return "", True
        if reader.pages:
            page_texts = [p.extract_text() or "" for p in reader.pages[:2]]
            cleaned = _clean_text(" ".join(page_texts))
            if cleaned:
                return cleaned, False
    except Exception:
        pass

    try:
        out = subprocess.check_output(
            ["pdftotext", "-f", "1", "-l", "2", str(path), "-"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        return _clean_text(out), is_encrypted
    except subprocess.CalledProcessError:
        # pdftotext exits 1 on encrypted/protected PDFs when pypdf isn't conclusive
        return "", True
    except Exception:
        return "", is_encrypted


def _extract_docx_snippet(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        parts = ["".join(el.itertext()) for el in root.iter() if el.tag.endswith("}p")]
        return _clean_text(" ".join(parts))
    except Exception:
        return ""


def _extract_xlsx_snippet(path: Path) -> str:
    """Extract sheet names and leading cell text from an XLSX workbook."""
    try:
        import openpyxl  # type: ignore

        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.active
        rows: list[str] = [f"sheets={wb.sheetnames}"]
        for idx, row in enumerate(ws.iter_rows(values_only=True)):
            if idx >= 4:
                break
            vals = [str(c).strip() for c in row[:6] if c is not None and str(c).strip()]
            if vals:
                rows.append(" | ".join(vals))
        return _clean_text(" ; ".join(rows))
    except Exception:
        pass

    # Pure-stdlib XML fallback so XLSX works without openpyxl
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            shared: list[str] = []
            if "xl/sharedStrings.xml" in names:
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root:
                    if si.tag.rsplit("}", 1)[-1] == "si":
                        shared.append("".join(si.itertext()))

            sheet_files = sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
            if not sheet_files:
                return _clean_text(" ".join(shared[:40]))

            ws_root = ET.fromstring(zf.read(sheet_files[0]))
            cells: list[str] = []
            for cell in ws_root.iter():
                if cell.tag.rsplit("}", 1)[-1] != "c":
                    continue
                ctype = cell.attrib.get("t")
                val_el = next((ch for ch in cell if ch.tag.rsplit("}", 1)[-1] == "v"), None)
                if val_el is None or val_el.text is None:
                    is_el = next((ch for ch in cell if ch.tag.rsplit("}", 1)[-1] == "is"), None)
                    if is_el is not None:
                        txt = "".join(is_el.itertext()).strip()
                        if txt:
                            cells.append(txt)
                    continue
                raw_val = val_el.text.strip()
                if ctype == "s" and raw_val.isdigit():
                    idx = int(raw_val)
                    if 0 <= idx < len(shared):
                        cells.append(shared[idx].strip())
                elif raw_val:
                    cells.append(raw_val)
                if len(cells) >= 30:
                    break
            return _clean_text(" | ".join(c for c in cells if c))
    except Exception:
        return ""


def _extract_pptx_snippet(path: Path) -> str:
    """Extract text from the first few slides of a PowerPoint deck."""
    try:
        with zipfile.ZipFile(path) as zf:
            slide_names = sorted(
                n for n in zf.namelist() if re.match(r"^ppt/slides/slide\d+\.xml$", n)
            )[:3]
            texts: list[str] = []
            for sname in slide_names:
                root = ET.fromstring(zf.read(sname))
                parts = [el.text.strip() for el in root.iter() if el.tag.endswith("}t") and el.text]
                if parts:
                    texts.append(" ".join(parts))
            return _clean_text(" | ".join(texts))
    except Exception:
        return ""


def _extract_rtf_snippet(path: Path) -> str:
    """Extract plain text from an RTF document."""
    try:
        raw = path.read_bytes()[:4096].decode("latin-1", errors="replace")
        if not raw.lstrip().startswith("{\\rtf"):
            return ""
        stripped = re.sub(r"\{\\\*[^{}]*\}", " ", raw)
        stripped = re.sub(r"\\'[0-9a-fA-F]{2}", " ", stripped)
        stripped = re.sub(r"\\[a-zA-Z]+-?\d*\s?", " ", stripped)
        stripped = stripped.replace("{", " ").replace("}", " ")
        return _clean_text(stripped)
    except Exception:
        return ""


def _extract_zip_listing(path: Path, limit: int = 15) -> list[str]:
    """Return top-level/sample entry names inside a ZIP archive."""
    try:
        with zipfile.ZipFile(path) as zf:
            names = [
                n for n in zf.namelist()
                if not n.startswith("__MACOSX/") and Path(n).name not in IGNORED_NAMES
            ]
            return names[:limit]
    except Exception:
        return []


def _extract_image_dimensions(path: Path) -> tuple[int, int] | None:
    try:
        out = subprocess.check_output(
            ["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(path)],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
        width = height = None
        for line in out.splitlines():
            if "pixelWidth:" in line:
                width = int(line.split(":", 1)[1].strip())
            elif "pixelHeight:" in line:
                height = int(line.split(":", 1)[1].strip())
        if width and height:
            return width, height
    except Exception:
        pass
    return None


def _extract_source_domains(path: Path) -> list[str]:
    """Extract unique download source hostnames from macOS Spotlight metadata."""
    try:
        out = subprocess.check_output(
            ["mdls", "-name", "kMDItemWhereFroms", str(path)],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        )
        urls = re.findall(r"https?://[^\s\"',)]+", out)
        domains: list[str] = []
        for url in urls:
            host = urlparse(url).netloc.lower()
            if host and host not in domains:
                domains.append(host)
        return domains
    except Exception:
        return []


def inspect_entry(
    path: Path,
    include_source_domains: bool = False,
    read_contents: bool = True,
) -> FileInspection:
    """Inspect a top-level file or directory and extract content/metadata signals."""
    if path.is_dir():
        children = sorted(
            c.name for c in path.iterdir() if c.name not in IGNORED_NAMES
        )
        total_size = 0
        # Fast non-zero marker for directories without walking huge node_modules/.venv trees
        for c in path.iterdir():
            if c.name in IGNORED_NAMES:
                continue
            if c.is_file():
                total_size += c.stat().st_size
            elif c.is_dir() and total_size == 0:
                total_size = 1
        return FileInspection(
            path=path,
            name=path.name,
            is_dir=True,
            size_bytes=total_size,
            ext="",
            sha256=sha256_dir(path),
            children=children,
        )

    ext = path.suffix.lower()
    size = path.stat().st_size
    digest = sha256_file(path)
    snippet = ""
    is_encrypted = False
    dims = None
    children: list[str] = []

    if size > 0 and read_contents:
        if ext == ".pdf":
            snippet, is_encrypted = _extract_pdf_snippet(path)
        elif ext == ".docx":
            snippet = _extract_docx_snippet(path)
        elif ext == ".xlsx":
            snippet = _extract_xlsx_snippet(path)
        elif ext == ".pptx":
            snippet = _extract_pptx_snippet(path)
        elif ext == ".rtf":
            snippet = _extract_rtf_snippet(path)
        elif ext == ".zip":
            children = _extract_zip_listing(path)
        elif ext in TEXT_SUFFIXES:
            try:
                raw = path.read_bytes()[:4096].decode("utf-8", errors="replace")
                if "\x00" not in raw[:200]:
                    snippet = _clean_text(raw)
                else:
                    # UTF-16 CSV/TSV export (e.g. Google Keyword Stats)
                    raw16 = path.read_bytes()[:4096].decode("utf-16", errors="replace")
                    snippet = _clean_text(raw16)
            except Exception:
                snippet = ""
        elif ext in IMAGE_SUFFIXES:
            dims = _extract_image_dimensions(path)
    elif size > 0 and ext in IMAGE_SUFFIXES:
        dims = _extract_image_dimensions(path)

    source_domains: list[str] = []
    if include_source_domains or ext == ".pdf":
        source_domains = _extract_source_domains(path)

    return FileInspection(
        path=path,
        name=path.name,
        is_dir=False,
        size_bytes=size,
        ext=ext,
        sha256=digest,
        snippet=snippet,
        is_encrypted=is_encrypted,
        dimensions=dims,
        children=children,
        source_domains=source_domains,
    )


def scan_directory(root: Path, read_contents: bool = True) -> list[FileInspection]:
    """Scan all immediate non-system entries in a target directory."""
    entries = sorted(
        (p for p in root.iterdir() if p.name not in IGNORED_NAMES),
        key=lambda p: p.name.lower(),
    )
    return [inspect_entry(p, read_contents=read_contents) for p in entries]
