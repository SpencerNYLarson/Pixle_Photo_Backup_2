# Pixle Photo Backup — agent guidelines

v2 rewrite of Pixle Photo Backup. Source of truth for the plan and milestones:
`docs/plan.md`. Behavioral reference: `docs/design.md`. Test strategy:
`docs/testing.md`. v1 is preserved at commit `5f85b14` — reference only; do not
port its structure or its bugs.

## What this program does

Windows PC -> Pixel via adb -> Google Photos upload -> wait -> copy and verify
to a PC destination -> delete device and local copies. The phone is transit
only; the PC destination copy (SHA-256 verified) is the verified backup.

## Architecture rules

- One seam: the `Device` port (`src/pixle_backup/device/`). Pipelines never run
  adb directly. No generic `shell()` escape hatch.
- Time comes from the injected `Clock` port; tests use a fake clock.
- Pure logic (wait math, dedup, state transitions) lives in `core/` with no
  device, clock, or hidden file side effects.
- All user interaction (prompts, output) lives in `cli.py`; pipelines take
  explicit flags/callbacks. No `input()` below the CLI layer.
- One writer per state transition; state files are written atomically.

The v2 tree is complete per `docs/plan.md` (milestones 1-10); keep new code
inside the existing boundaries (`core/` pure, `device/` the only adb access,
`pipeline/` orchestration, `cli.py` all user interaction).

## Hard safety rules (each has a named test in tests/integration/)

- Never delete a file unless its PC backup copy hash-verified.
- Device-online check before any deletion.
- Remote delete before local delete, per file.
- Delete only normalized manifest paths inside configured roots; never
  wildcards or `..` escapes.
- Source and destination roots must be disjoint.
- Missing/corrupt wait metadata: refuse before any mutation.
- On uncertain state: fail safe with the documented exit code from
  `docs/design.md`.

## Code style

- Python >= 3.11; `pathlib` for local paths; device/manifest paths are POSIX,
  NFC-normalized.
- Pass `encoding="utf-8"` on every adb subprocess read.
- No POSIX-only APIs in shared code; Windows-only code lives in
  `scheduler/windows.py` (lazy import).
- CLI output that may contain Unicode filenames goes through the safe-print
  helper.

## Build, test, run

- Setup: `python -m venv .venv && .venv/bin/pip install -e '.[dev]'`
- Tests: `.venv/bin/python -m pytest` (tiers and env vars in
  `docs/testing.md`)
- Emulator tier (real Android; needs `tools/emulator/setup_sdk.sh` once):
  `PIXLE_EMULATOR=1 .venv/bin/python -m pytest tests/contract -q`
- Lint: `.venv/bin/ruff check`
- Run: `pixle-backup --version` or `.venv/bin/python -m pixle_backup`
- UI (optional): `pip install -e '.[ui]'`, then `pixle-backup-ui`
- Windows dev: `.venv\Scripts\pip install -e .[dev]`, then the same commands.
