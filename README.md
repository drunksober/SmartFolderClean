# SmartFolderClean

A lightweight Mac menu bar app that turns messy folders into clean, logical groups — without deleting a single file.

Got chaos in `Downloads` or `Desktop`? Hit **Run Now** (or flip on daily auto-cleanup) and watch it sort itself in seconds. *(Want to tidy any other folder too? You can target any folder path from config or the CLI.)*

## How it works

SmartFolderClean doesn't just look at filenames like `scan_final_2.pdf`. It peeks inside your files (PDFs, Word docs, spreadsheets, text notes, and images) to figure out what they actually are, then groups them into sensible folders.

**Before:**

```text
Downloads/
├── scan_0412.pdf                  (actually a flight ticket)
├── document_88.pdf                (blood test report)
├── Payslip_Oct2026.pdf
├── report.pdf
├── report (1).pdf                 (exact duplicate)
├── WhatsApp Image 2026-10-01.jpeg
├── IMG_4821.jpg
├── Screenshot 2026-10-02.png
└── My_Existing_Folder/            (already organized by you)
```

**After:**

```text
Downloads/
├── Travel_and_Bookings/           <- scan_0412.pdf
├── Health_and_Medical/            <- document_88.pdf
├── Acme_Payslips/                 <- Payslip_Oct2026.pdf
├── Work_and_Projects/             <- report.pdf
├── _Duplicates_To_Review/         <- report (1).pdf
├── WhatsApp_Media/                <- WhatsApp Image 2026-10-01.jpeg
├── Photos/                        <- IMG_4821.jpg
├── Screenshots_and_Recordings/    <- Screenshot 2026-10-02.png
└── My_Existing_Folder/            <- untouched!
```

## Why people trust it

- **No API key needed (prebuilt Mac app):** Download the Mac app release and AI sorting works right away — no account or key setup required. *(Building from source? Add your own Gemini, OpenAI, Claude, or local Ollama key in Settings.)*
- **Zero deletions, ever:** Existing folders stay where you put them. Exact duplicate files go to `_Duplicates_To_Review/` instead of vanishing.
- **1-click Undo:** Changed your mind? Open the menu bar popover and hit **Undo** on any past run to move everything back.
- **Learns your habits:** Fix a file's folder once and SmartFolderClean remembers it for next time.
- **We never see your files:** There is no backend server, no login, and no tracking. File inspection runs locally on your Mac. When AI sorts an unfamiliar file, only a short text snippet goes straight to the AI model to pick a folder — nothing is read or stored by us.

---

## Install the Mac App

1. Download `FolderCleanup-arm64.dmg` from **Releases** *(Apple Silicon Macs, macOS 14+)*.
2. Drag `FolderCleanup.app` into `/Applications`.
3. On first launch, right-click `FolderCleanup.app` → **Open**, then allow `Downloads` / `Desktop` access.
4. Click the menu bar icon and press **Run Now** (auto-cleanup starts **OFF** by default).

## Run from Source / CLI (for Developers)

Requires Python 3.10+ (and `uv` + Xcode Command Line Tools if building the `.app` / `.dmg`).

```bash
git clone https://github.com/drunksober/SmartFolderClean.git
cd SmartFolderClean
python3 -m unittest discover -s tests
```

Organize any folder from the terminal:

```bash
# Preview changes without moving anything
python3 -m src.cli plan --target ~/Downloads

# Apply the plan
python3 -m src.cli apply --target ~/Downloads

# Undo any run
python3 -m src.cli undo --manifest .cleanup_manifests/<manifest_file>.json
```

### Custom Rules (`config.json`)

Copy `config.example.json` to `config.json` to add your own folder rules or switch AI providers (`gemini`, `openai`, `anthropic`, or local `openai_compatible` like Ollama):

```json
{
  "custom_rules": {
    "Acme_Corp": ["acme corp", "acme.example"],
    "Tax_2026": ["tax return", "w-2"]
  },
  "duplicate_action": "review"
}
```

### Build the `.app` and `.dmg` Locally

```bash
./scripts/build_mac_app.sh
```

See [ROADMAP.md](ROADMAP.md) for what's planned next.
