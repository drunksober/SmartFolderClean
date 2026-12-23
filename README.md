# SmartFolderClean

Content-aware, plan-first folder organizer for macOS (`~/Downloads` and `~/Desktop`) with a native Menu Bar app, exact SHA-256 duplicate detection, multi-provider AI sorting, custom rules, and one-click undo manifests.

## Why SmartFolderClean?

- **Strict no-delete guarantee:** Files are never permanently deleted. Exact SHA-256 duplicates are moved to `_Duplicates_To_Review/` by default (or optionally to `~/.Trash` if you set `"duplicate_action": "trash"`).
- **Existing folders stay untouched:** Directories you already created in `Downloads` and `Desktop` stay in place unless you explicitly enable organizing existing folders.
- **Reversible undo manifests:** Every run writes an exact source/destination log under `.cleanup_manifests/` so you can undo any run anytime.
- **Local-first & BYO API key:** File inspection runs locally on your Mac. Optional AI SmartSort supports Gemini, OpenAI, Anthropic Claude, or local OpenAI-compatible models (like Ollama), with an offline keyword fallback when no key is set.

## Features

- **Deep Local Inspection (`src/inspector.py`)**: Extracts PDF text (`pypdf` / `pdftotext`), detects encrypted PDFs, inspects DOCX, XLSX, PPTX, RTF, CSV, JSON, and TXT snippets, reads image dimensions (`sips`) and macOS download source domains (`mdls`), and hashes files and directory trees with SHA-256.
- **SmartSort + Custom Rules (`src/classifier.py`, `src/agent.py`)**:
  - Separates WhatsApp media (`WhatsApp_Media/`), screenshots/videos (`Screenshots_and_Recordings/`), and photos (`Photos/`).
  - Groups payslips automatically into `<Company>_Payslips/` or `Payslips/`.
  - Supports user-defined keyword rules (`custom_rules` in `config.json`) and permanent per-file overrides (`learn`).
  - Batches ambiguous items to your chosen LLM (`gemini`, `openai`, `anthropic`, or `openai_compatible`), reusing your existing folder names.
- **macOS Menu Bar App (`FolderCleanup.app`)**: Native SwiftUI popover to run SmartSort, review run history, fix and learn folder placements, undo runs, and toggle daily auto-cleanup.

## Quick Start (CLI)

```bash
git clone https://github.com/drunksober/SmartFolderClean.git
cd SmartFolderClean
python3 -m unittest discover -s tests
```

Preview a dry-run plan (makes no file changes):

```bash
python3 -m src.cli plan --target ~/Downloads --mode downloads
python3 -m src.cli plan --target ~/Desktop --mode desktop
```

Apply a plan:

```bash
python3 -m src.cli apply --target ~/Downloads --mode downloads
```

Teach SmartSort a permanent override for a filename:

```bash
python3 -m src.cli learn --file "CustomDoc.pdf" --folder "My_Custom_Folder"
```

Undo an applied run:

```bash
python3 -m src.cli undo --manifest .cleanup_manifests/<manifest_file>.json
```

## Configuration & Custom Rules

Copy `config.example.json` to `config.json` (git-ignored) to customize categories, LLM settings, or keyword rules:

```json
{
  "profile": "smartsort",
  "llm": {
    "provider": "gemini",
    "model": "gemini-3.8-flash",
    "api_key_env": "GEMINI_API_KEY",
    "enabled": true
  },
  "custom_rules": {
    "Acme_Corp": ["acme corp", "acme.example"],
    "Tax_2026": ["tax return", "w-2"]
  },
  "duplicate_action": "review"
}
```

### Supported AI Providers

| Provider | Config `provider` | API Key Env Var | Notes |
|---|---|---|---|
| Google Gemini | `gemini` | `GEMINI_API_KEY` | Default provider (`x-goog-api-key` header) |
| OpenAI | `openai` | `OPENAI_API_KEY` | Uses HTTPS `/v1/chat/completions` |
| Anthropic Claude | `anthropic` | `ANTHROPIC_API_KEY` | Uses HTTPS `/v1/messages` |
| Local / Compatible | `openai_compatible` | `OPENAI_API_KEY` (optional for localhost) | Set `base_url` (e.g. `http://localhost:11434/v1` for Ollama) |

## Daily Auto-Run Scheduler (Optional CLI LaunchAgent)

Run once per active day, 15 minutes after boot or wake:

```bash
python3 -m src.cli schedule-run --delay-minutes 15
```

See `launchd/com.foldercleanup.example.plist` for a template macOS LaunchAgent. Update `/path/to/folder-cleanup-public` and your Python path before copying it to `~/Library/LaunchAgents/`.

## Build the macOS Menu Bar App (`FolderCleanup.app`)

Build a self-contained Apple Silicon (`arm64`) `.app` bundle and `.dmg` (requires `uv` and Xcode Command Line Tools):

```bash
./scripts/build_mac_app.sh
```

Optionally pre-seed a build-time API key via environment variables (never committed to git):

```bash
GEMINI_API_KEY="your-key" ./scripts/build_mac_app.sh
```

Outputs `dist/FolderCleanup.app`, `dist/FolderCleanup-arm64.zip`, and `dist/FolderCleanup-arm64.dmg`. On first launch of a locally built unsigned app, right-click `FolderCleanup.app` in `/Applications` → **Open**, and grant `Downloads`/`Desktop` access when prompted.

## Privacy & Security

- All file scanning, hashing, and rule matching run locally on your machine.
- Remote LLM calls strictly enforce HTTPS and only send item names, folder taxonomy, download domains, and short leading text snippets when AI classification is enabled.
- Config files containing API keys are saved with `0600` (owner-only) permissions.

See [ROADMAP.md](ROADMAP.md) for planned v2 features.
