# Testing — tiers, environment, acceptance

How v2 is tested without a phone. Roadmap and rationale: [plan.md](plan.md).

## Tiers

| Tier | Proves | Needs |
|---|---|---|
| `tests/unit/` | wait math, dedup keys, state transitions, NFC, path guards, config validation | nothing |
| `tests/integration/` | full push -> wait -> finalize -> cleanup, crash recovery, dry-run, mixed batches, unicode names | nothing (SimDevice + fake clock) |
| `tests/adapter/` | adb argv construction, `df`/`find` parsing, retries | fake adb script |
| `tests/contract/` | one Device-conformance suite vs sim + fake adb always; emulator opt-in | sim: nothing; emulator: docker + KVM |
| `tests/emulator/` | real adb + real Android shell (`tar`, `find`, `rm`, `df`) | Android SDK + docker `--device /dev/kvm` |

## Running

    .venv/bin/python -m pytest              # local tiers
    .venv/bin/python -m pytest tests/unit

Emulator and Windows-only tests are off by default.

## Environment contract (test/dev overrides)

| Variable | Meaning |
|---|---|
| `PIXLE_DEVICE=sim` | use SimDevice instead of adb |
| `PIXLE_SIM_ROOT` | persistent sim storage dir (default: `<state_dir>/sim`) |
| `PIXLE_CONFIG_DIR` | override config directory |
| `PIXLE_STATE_DIR` | override state directory |
| `PIXLE_FAKE_NOW` | fixed clock, ISO-8601 with offset (honored only when `PIXLE_DEVICE=sim`) |
| `PIXLE_ADB` | explicit adb executable path |

## Fake adb protocol

`tools/fake_adb/fake_adb` (POSIX shim) / `fake_adb.cmd` (Windows shim) wrap
`fake_adb.py`; a real directory backs the fake device, so pushed bytes and tar
extraction are genuine. Point `FAKE_ADB_STATE` at a per-test JSON state file.

State file schema:

| Field | Meaning |
|---|---|
| `serial` | the one device the fake plays |
| `state` | `device` / `offline` / `unauthorized` / other (reported by `get-state`, gates every op) |
| `attached` | `false` makes every op fail with "device not found"; `devices` lists nothing |
| `free_bytes` | reported by `df -k` (rounded down to KiB) |
| `device_root` | directory that stands in for `/` |
| `capabilities` | `{command: bool}` for `command -v` probes |
| `capabilities` | `{command: bool}` for `command -v` probes |
| `fail_next` | `{key: count}` one-shot failures for retry tests |
| `delay_ms` | `{key: milliseconds}` per-call latency (for timeout tests) |
| `calls` | every invocation appended as `{key, argv}` (for argv assertions) |
| `battery_temp_c` | battery temp reported by `dumpsys battery` (default `30.0`) |

Supported invocations: `devices`, `-s S get-state`, `-s S wait-for-device`,
`-s S push LOCAL REMOTE`, `-s S shell` with `mkdir -p`, `df -k`,
`find -type f` (file listing), `find -mindepth 1 -type d` (dir listing for
prune), `rm -f`, `rmdir`, `test -d`, `command -v X`,
`am broadcast ...MEDIA_SCANNER_SCAN_FILE...` (media scan, always succeeds),
`dumpsys battery` (reports `temperature:` from `battery_temp_c` state),
and `true`. `pull` is deliberately rejected: the v2 device contract has no
pull.

Operation keys used by `fail_next`/`delay_ms`/`calls`: `devices`, `state`,
`wait`, `push`, `mkdir`, `df`, `find`, `prune`, `rm`, `rmdir`, `test`,
`capability`, `scan`, `battery`, `noop`.

## Emulator setup

One-time host setup (~1.5 GB download; the SDK lives on the SSD; containers
run as your user):

    bash tools/emulator/setup_sdk.sh

Run the contract suite against a real Android shell — starts a headless AVD in
a container (`--device /dev/kvm`), waits for boot (~1 min), then stops it:

    PIXLE_EMULATOR=1 .venv/bin/python -m pytest tests/contract -q

Details: image from `tools/emulator/Dockerfile`; the emulator's adb port is
published through socat (host 5555) and the host adb connects to
`localhost:5555`; the AVD is pinned to `system-images;android-30;default;x86_64`
(override the AVD name with `PIXLE_EMULATOR_AVD`). The harness wipes
`/sdcard/DCIM/PixleBackup` before each test because the emulator persists
across tests. Device-state control tests (offline / unauthorized / detach /
free-space injection) skip on the emulator — those are covered by sim and
fake adb.

## Acceptance script (real Windows PC + Pixel)

The one step that cannot be machine-checked is the Google Photos upload, so
the script makes it a human gate: `resume` copies and verifies but deletes
nothing until you pass `--confirm-cloud` after seeing the batch in the cloud.
Everything else is scripted below. Record evidence: date, Windows version,
`adb version`, device model, and command transcripts for steps 3-9.

1. Setup: clone the repo, create a venv (`py -3.11 -m venv .venv`,
   `.venv\Scripts\pip install -e .[dev]`), then fetch adb:
   `.venv\Scripts\python tools\fetch_platform_tools\fetch.py` (or point
   `adbPath`/`PIXLE_ADB` at an existing adb).
2. Config: write `config\pixle.config.json` with disjoint `sourcePath` /
   `destinationPath`, `androidPath`, a short wait for testing:
   `"waitTimePolicy": {"minWaitMinutes": 2, "minutesPerGB": 0}`, and a
   5 GiB phone reserve:
   `"reservePolicy": {"android": {"percentFree": 0.0, "absoluteBytes": 5368709120}}`.
3. `pixle-backup preflight` → exit 0, "all checks passed" (phone connected,
   USB debugging authorized).
4. Put 3 files in the source folder, including one with a unicode/NFD name.
   `pixle-backup push` → batch id and `ready_at` printed.
   `pixle-backup status` → shows the batch, `cloud confirmed: no`.
5. `pixle-backup resume` immediately → exit code 4; source files and phone
   staging unchanged; `state\batches.json` byte-identical.
6. After `ready_at`: `pixle-backup resume` → exit code 6 ("cloud backup not
   confirmed"); the PC destination holds the files (spot-check one with
   `certutil -hashfile <file> SHA256` against the source), phone staging and
   source files are untouched.
7. Human check: open Google Photos and confirm the photos are in the cloud.
   Then `pixle-backup resume --confirm-cloud` → destination verified, phone
   staging empty, source files gone. `pixle-backup stats` → the batch is
   counted. Check `state\files-to-review.json` for anything Photos skipped.
8. `schtasks /Query /TN PixleBackup_AutoResume` after a push → task exists;
   after a completed resume → task is gone.
9. `pixle-backup resume` again → "nothing to resume", exit 0.

Windows notes: the scheduled task runs in the current user's context (the PC
must be logged in, or run `resume` manually); the task time is rounded up to
the next whole minute so it can never fire before `ready_at`; if it ever fires
early and resume refuses with exit 4, the refusal re-arms the task for
`ready_at`.

Sleep and long transfers: the program does not stay running during the wait —
`push` exits after arming the resume task. The task XML sets `WakeToRun` (wakes
a sleeping PC at `ready_at`) plus `StartWhenAvailable` (runs on wake if sleep
lasted past the trigger), with battery-saver blocks disabled. During an active
`push`/`resume` transfer the CLI holds `SetThreadExecutionState` so system
sleep does not interrupt mid-transfer. Still recommended for large batches:
keep the PC plugged in and logged in, disable USB selective suspend, keep the
Pixel connected via USB with Stay-awake/charging on, and in Google Photos turn
on backup over the connection in use with battery optimization off for Photos
so Doze does not stall the upload the wait is for. If a transfer is
interrupted anyway, the batch stays `pushing`/`finalizing` and the next run
retries — nothing is deleted until the PC-side SHA-256 copy verifies.
