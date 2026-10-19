# Pixle Photo Backup — agent guidelines

Windows PC -> Pixel via adb -> Google Photos upload -> wait -> copy and verify
to a PC destination -> delete device and local copies. The phone is transit
only; the PC destination copy (SHA-256 verified) is the backup. There is
deliberately no `pull` in the device contract — bytes are never sourced off
the phone.

Source of truth: `docs/plan.md` (roadmap; M8 on-PC acceptance run is the one
remaining human step). Behavior: `docs/design.md`. Test tiers/env:
`docs/testing.md`. No CI by explicit decision — all tiers run locally.

## Architecture boundaries

- One seam: the `Device` port (`device/base.py`, implemented in
  `device/adb.py` + `device/sim.py`). Pipelines never run adb directly. No
  generic `shell()` escape hatch.
- Time comes from the injected `Clock` port; tests use a fake clock.
- Pure logic (wait math, dedup, state transitions) lives in `core/` — nothing
  there imports device code.
- All user interaction lives in `cli.py`; pipelines take explicit
  flags/callbacks. No `input()` below the CLI layer.
- `ui.py` is a thin shell over the CLI handlers — no adb/subprocess imports.
- `scheduler/windows.py` is Windows-only and lazily imported; its schtasks argv
  builders are pure functions testable on Linux.
- One writer per state transition; state files written atomically (temp +
  replace) plus a single-instance lock.

## Hard safety rules (each has a named test in `tests/integration/`)

- Never delete unless the PC backup copy hash-verified (mixed batch: verified
  files deleted, failed files kept). Duplicates move to `duplicates/`, never
  deleted.
- Device-online check before any deletion; remote delete before local delete,
  per file (failed remote delete preserves the local file).
- Delete only normalized manifest paths inside configured roots — no
  wildcards, `..`, or absolute-path escapes.
- Source and destination roots must be disjoint (enforced at config load).
- Missing/corrupt wait metadata: hard stop (exit 7) before any mutation.
- State `schema` missing / not 2 / corrupt: hard stop, never auto-rewritten.
- On uncertain state fail safe with the exit code from `docs/design.md`
  (`0` ok · `2` usage · `3` preflight · `4` wait not elapsed · `5` device ·
  `6` verification, nothing deleted · `7` state inconsistency).

## Gotchas

- `PIXLE_FAKE_NOW` is honored only when `PIXLE_DEVICE=sim` (enforced in
  `cli.py`); `PIXLE_DEVICE` accepts only `sim` or unset.
- Device paths are POSIX, NFC-normalized with `/` separators; local paths use
  `pathlib`. Pass `encoding="utf-8"` on every adb subprocess read. CLI output
  with filenames falls back through ascii-ignore (`cli.py`), so don't print
  raw Unicode paths elsewhere in shared code.
- Wait boundary is inclusive (`now >= ready_at` finalizes);
  `--skip-wait` skips only the wait gate — device sanity + SHA-256 verification
  still run. Stats count verified files once; re-runs must not double-count.
- Staging folder is deliberately not `.nomedia`-marked (Photos skips those;
  the upload can't be machine-verified).

## Build, test, run

- Setup: `python -m venv .venv && .venv/bin/pip install -e '.[dev]'`
- Tests: `.venv/bin/python -m pytest` (local tiers: `unit integration adapter
  contract` vs sim/fake-adb, no phone needed). Focused: `pytest tests/unit`,
  `pytest tests/integration -q`, single file: `pytest tests/unit/test_wait.py -q`
- Emulator tier (off by default; needs `bash tools/emulator/setup_sdk.sh` once,
  docker + `/dev/kvm`): `PIXLE_EMULATOR=1 .venv/bin/python -m pytest tests/contract -q`
- Lint: `.venv/bin/ruff check` (no formatter/typecheck configured)
- Run: `pixle-backup --version` or `.venv/bin/python -m pixle_backup`
- UI (optional): `pip install -e '.[ui]'`, then `pixle-backup-ui`
