# Pixle Photo Backup Program Context (for assistants)

## What this program does
- Windows↔Android batching tool to push photos to a Pixel 1 (2016) for **free unlimited original-quality Google Photos uploads**, then copy verified files back to a Windows backup folder and clean up.
- Core flow: select batch → adb push to `/sdcard/DCIM/PixleBackup` → wait → copy/verify to destination → cleanup source and device → repeat until source empty.

## Key commands & entrypoints
- CLI: `cmd_run` (push + wait + optional schedule), `cmd_resume` (copy/verify/cleanup). Exposed via `pixle_backup_main.py`.
- UI: PyQt (`src/pixle_backup/ui_app.py`, `pixle_backup_ui.py`) with Start/Stop, auto batch chaining, session-scoped stats, and a help `?` button showing `docs/user_guide.md`.
- Packaging: PyInstaller spec at `build/PixleBackup.spec` builds `PixleBackup.exe` and `PixleBackupUI.exe`; includes `platform-tools/`, `config/`, `docs/`, `pixle_backup/`.

## Paths and defaults
- Source (Windows): user-configured (e.g., `not_backed_up`)
- Destination (Windows): user-configured (e.g., `backed_up`)
- Android staging: `/sdcard/DCIM/PixleBackup` (ensure `.nomedia` inside; do not put in DCIM root)
- Config: `config/pixle.config.json`
- State/manifest/index: `state/`
- Logs: `%LOCALAPPDATA%/PixleBackup/logs/` (UI: `ui_app.log`)

## Policy highlights
- ADB-first for push/list/delete; require authorized device; serial selection supported.
- Batch sizing: dynamic from device free space minus reserve (max of 10–15% or 1–2 GiB; configurable). Allow one-file batch if it fits.
- Dedup: primary SHA-256; secondary EXIF/video metadata; destination index prevents re-copy; duplicates moved to `duplicates/` sibling of source.
- Integrity: SHA-256 manifest; verify on destination before any cleanup. On-device sha256sum when available, else size-only.
- Manifest lifecycle: per-file status `queued → pushed → waited → copied_to_backup → verified_on_backup → cleaned_up`; resume idempotently.
- Cleanup scope: only files listed in manifest; only after destination verification; only under `/sdcard/DCIM/PixleBackup` and source path.
- Wait/resume: waitHours (default 4h); optional scheduled Task (`PixleBackup_AutoResume`) for resume; auto-continue batches in UI loop; session stats are per-run (not lifetime).
- Cancellation: soft-cancel after current file; UI Stop sets cancel event.

## UI specifics
- Start triggers loop: run → wait → resume per batch until source empty; auto_continue disabled in CLI when driven by UI loop.
- Overall stats in UI/CLI are **session-only** (reset each run).
- Help `?` button opens `docs/user_guide.md` rendered in a QTextBrowser.

## Packaging notes
- PyInstaller `--clean` with spec; includes docs so help works when frozen.
- Icons: use `icon.ico` if present; platform-tools bundled.
- Works in dev and frozen; use `app_paths.is_frozen` to branch paths.

## Google Photos angle
- Pixel 1 (2016) uploads to Google Photos count as original quality and **do not consume** the user’s 15 GB quota; this is the reason for the Android hop.

---

# v1 Critical Decisions and Operational Policy

## Transfer Strategy (ADB-First)
- Prefer ADB for all device transfers (push/list/delete). Require USB debugging enabled and the device authorized.
- Support selecting a specific device via ADB serial. If multiple devices are connected and no serial is set, abort with guidance.

## Android Intermediate Path
- Use `/sdcard/DCIM/PixleBackup` as the staging folder on the phone.
- Create a `.nomedia` file inside `PixleBackup` to prevent gallery indexing and cloud sync. Do NOT place `.nomedia` in the DCIM root.

## Dynamic Batch Sizing with Reserve
- Size each batch from current device free space: `effective_capacity = free_bytes - reserve`.
- Reserve is the larger of 10–15% of free space or 1–2 GiB (configurable). Allow a one-file batch if it fits within `free_bytes - reserve`.
- Re-check device free space before starting each batch. Optional mid-batch checks when space is tight.

## Integrity Verification (SHA-256)
- Compute SHA-256 on source files, store in manifest.
- After copying to destination, recompute SHA-256 and require a match before cleanup.
- On-device verification is attempted via `sha256sum` when available; otherwise use size-only checks on the device.

## Deduplication Policy
- Primary duplicate key: file SHA-256 (definitive).
- Secondary metadata keys (images): `DateTimeOriginal`, `SubSecTimeOriginal`, `Make`, `Model`, `Orientation`, `ImageWidth`, `ImageLength`, and file extension.
- Secondary keys (videos): container `creation_time`, duration, resolution (width/height), codec, and file extension.
- Skip files already present and verified in destination; record dedupe decisions in the manifest.

## Manifest & Resume Lifecycle
- Persist a manifest with per-file records: `path`, `size`, `sha256`, metadata, `batch_id`, `status`, timestamps, and errors.
- Status states: `queued → pushed_to_device → waited → copied_to_backup → verified_on_backup → cleaned_up`.
- Resume idempotently after interruptions using the manifest; never duplicate work.

## Timeouts & Retries (Essentials)
- Enforce hard per-command timeouts to avoid hangs:
	- `adb devices`: 5s, `wait-for-device`: 90s, `df`: 10s, `mkdir`: 10s, `rm`: 10s.
	- `adb push` (per-file): dynamic hard timeout = `base 15s + sizeMB / 30 MB/s × 2.0`, clamped to min 90s, max 30m.
	- `sha256sum` (device): dynamic hard timeout = `base 10s + sizeMB / 80 MB/s × 2.0`, clamped to min 60s, max 15m.
- Retry transient failures with limited attempts and backoff (e.g., 1s, 3s, 7s, 15s, 30s).

## Preflight Checklist (Windows + Device)
- ADB installed and on PATH; device connected, unlocked once after boot, and authorized.
- Verify `/sdcard` free space and Windows destination free space; create `/sdcard/DCIM/PixleBackup`.
- Use a stable USB cable/port; keep device charging and awake while transferring.
- Optional but recommended: enable Windows long-path support; reduce AV/indexing interference on source/dest paths.

## Scoped Cleanup Policy
- Delete only files listed in the manifest and only after destination SHA-256 verification succeeds.
- Scope deletions to `/sdcard/DCIM/PixleBackup` and the Windows `not_backed_up` path for the verified batch.
- Avoid broad deletes; cleanup happens immediately after user confirmation.

## Extended Configuration Options
- `adbSerial`: ADB serial of the target device (optional; required if multiple devices).
- `androidPath`: Default `/sdcard/DCIM/PixleBackup`; ensure `.nomedia` exists inside.
- `checksumAlgorithm`: `SHA-256` (default).
- `timeouts`: Per-command limits for ADB operations (see Timeouts & Retries).
- `retryPolicy`: Max attempts and backoff sequence for transient failures.
- `reservePolicy`: Percent and absolute-byte reserve applied to device free space.
- `maxBatchSizeGb`: Upper bound for batch size (still constrained by device free space minus reserve).

**Note:** Timeout calculations use hardcoded throughput assumptions: 30 MB/s for ADB push, 80 MB/s for device sha256sum reads. Manifest and index are stored in `state/` directory. Deduplication always uses SHA-256 + metadata (images only). Cleanup happens immediately after user confirmation with no retention delay.

---

# Automatic Resume & Scheduling

## Wait Period with Automatic Resume
- After `run` pushes files to device, record `push_completed_at` timestamp in manifest.
- Automatically create Windows scheduled task (`PixleBackup_AutoResume`) to run `resume` after `waitHours` elapses.
- Task requires admin rights to create; gracefully falls back to manual resume if unavailable.
- Task auto-deletes when `resume` runs (whether triggered automatically or manually).

---

# Packaging Requirements
- **Future:** will be packaged as a standalone Windows `.exe` using PyInstaller in the future. Code must support both frozen exe and development module modes.
## Key Requirements for Standalone .exe
- **Tool:** PyInstaller with `--onefile` and `--console` flags
- **Bundle:** Include `platform-tools/` (ADB binaries) and `config/` directory
- **Admin Elevation:** Use UAC manifest (`requireAdministrator`) for scheduled task creation
- **Graceful Fallback:** Must work without admin rights (manual resume workflow)
- **Package Structure:** `PixleBackup.exe`, `config/`, `platform-tools/`, `state/` (created at runtime)
- **Testing:** Verify on clean Windows VM without Python, test both with/without admin rights
- **Optional:** Inno Setup installer, code signing to avoid SmartScreen warnings

## Further Considerations
- Frozen vs dev: in frozen builds call the exe directly; in dev builds keep `cd` + `-m src.pixle_backup.cli resume` so imports resolve.
- Stable working dir: wrapper scripts should `cd` into the project/exe directory and optionally log the current directory to diagnose scheduler runs.
- Stable interpreter: point the scheduled wrapper at the intended Python (venv or bundled exe) so PATH changes do not break imports.
- User-level tasks: acceptable but only run when logged in; admin/HIGHEST tasks can run while logged out—choose based on expected usage.
- Regenerate tasks: recreate the scheduled task after packaging to pick up correct paths and interpreter for the new build.

See `docs/automatic_scheduling.md` for detailed implementation and QUICKSTART.md for user guide.

