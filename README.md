# Pixle Photo Backup

Windows→Android→Windows pipeline that batches photos through a Pixel 1 (2016) to Google Photos for **free unlimited original-quality uploads**, then verifies and stores them locally. Designed for large backfills: select batch → adb push → wait → copy+verify → cleanup → repeat.

## Why Pixel 1?
Uploads from a Google Pixel 1 (2016) enter Google Photos at original quality without counting against the 15 GB quota. This tool automates the “via-phone” hop so you get cloud + local backups with minimal effort.

## Components
- **CLI**: `python -m src.pixle_backup.cli run|resume|preflight`
- **UI**: PyQt app (`pixle_backup_ui.py`) with Start/Stop, per-run stats, auto batch chaining, and a help `?` that shows the user guide.
- **Packaging**: PyInstaller spec (`build/PixleBackup.spec`) builds `PixleBackup.exe` and `PixleBackupUI.exe` with `platform-tools/`, `config/`, `docs/`, `pixle_backup/` bundled.

## Core Flow
1. Select batch (respecting device free space minus reserve; default batch cap 10 GB)
2. Push to Android staging `/sdcard/DCIM/PixleBackup` (creates `.nomedia` inside)
3. Wait `waitHours` (default 4h) so Google Photos can ingest
4. Copy to destination, verify SHA-256 vs source
5. Cleanup verified files from phone and source
6. Repeat until source empty (UI loops automatically; CLI can auto-continue)

## Features & Policies
- **ADB-first** transfers; require authorized device; optional `adbSerial` selection
- **Dedup**: primary SHA-256, secondary EXIF/video metadata; destination index skips already-backed-up files; duplicates moved to `duplicates/` next to source
- **Manifested state**: per-file status `queued → pushed → waited → copied_to_backup → verified_on_backup → cleaned_up`; resume idempotently from `state/manifest.json`
- **Integrity**: SHA-256 required on destination before any deletion; device-side sha256sum when available, else size-only
- **Cleanup scope**: only manifest-listed files, only after verification, only under `/sdcard/DCIM/PixleBackup` and the source path
- **Batch sizing**: device free space minus reserve (max of 10–15% or 1–2 GiB, configurable); allow single-file batch if it fits
- **Wait/resume**: optional scheduled Task (`PixleBackup_AutoResume`) for automatic resume; falls back to manual if admin rights unavailable
- **Cancellation**: soft-cancel after current file; UI Stop sets a cancel event
- **Session stats**: overall stats shown are per-run, not lifetime

## Paths & Config
- Source (Windows): user-chosen (e.g., `not_backed_up`)
- Destination (Windows): user-chosen (e.g., `backed_up`)
- Android staging: `/sdcard/DCIM/PixleBackup`
- Config: `config/pixle.config.json`
- State/index: `state/`
- Logs: `%LOCALAPPDATA%/PixleBackup/logs/` (UI: `ui_app.log`)

## Quick Start (CLI)
```powershell
# Preflight (recommended)
python -m src.pixle_backup.cli preflight

# Run: select/push + wait (schedules resume if enabled)
python -m src.pixle_backup.cli run

# Resume after wait: copy, verify, cleanup
python -m src.pixle_backup.cli resume
```

## Quick Start (UI)
```powershell
python pixle_backup_ui.py
```
Set Source/Destination, adjust Batch Size and Wait, click **Start**. The UI chains batches until the source is empty. Click **?** for the in-app guide.

## Testing & Notes
- Use small `waitHours` (e.g., 0.01) for test runs.
- Keep phone unlocked once after connect; use a stable USB cable; keep device charging.
- Admin rights recommended for auto-resume scheduling; without it, run `resume` manually.

See `docs/user_guide.md` for end-user steps and `.github/copilot-instructions.md` for assistant-facing policies.
