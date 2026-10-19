# Pixle Photo Backup v2 — Plan

Status: revised after independent review (skeptic + verifier).

## Goal

Same product as v1: PC → Pixel via adb → wait while the Pixel uploads to Google
Photos → verify a backup copy → delete device + local copies. Rebuilt so the whole
pipeline is **testable on any machine, with no phone and no waiting**, and structured
so it's easy to change.

Windows is the runtime target (Pixel plugs into the Windows PC). This Linux box is the
dev/test machine.

### What "backup" means (explicit)

There are two safety nets before anything is deleted:

1. **Google Photos (cloud, via the Pixel).** Cannot be machine-verified; gated by the
   wait policy plus a device-presence check.
2. **PC destination copy.** The resume flow copies **local source → PC destination**
   and verifies each file by SHA-256. This is the mechanically verified step.

The phone is a transit/uploader. Bytes are never used as a backup source off the
phone; there is deliberately no `pull` operation in the device interface.

## Design principles

1. **One seam: `Device`.** The pipeline talks to a `Device` interface, never to adb
   directly. Real adapter = adb subprocess. Test adapters = SimDevice (default in
   tests), fake adb executable, Android emulator. No generic `shell()` escape hatch.
2. **Time is injected.** `Clock` port; tests use a fake clock, so a 4-hour upload
   wait is instant and deterministic.
3. **Pure logic first.** Batching/dedup decisions, wait math, and state transitions
   are side-effect-free functions — no adb, no clock, no file moves hidden inside.
4. **Interactivity only in the CLI.** Pipelines take explicit flags/callbacks; no
   `input()` buried in the engine (v1 had that).
5. **One writer per state transition.** v1 wrote `pushed` from two layers; v2
   records each transition in exactly one place.
6. **Fail safe on uncertain state.** Missing wait metadata, phone offline, hash
   mismatch, ambiguous paths ⇒ refuse and explain; never delete on a guess.

### Safety invariants (non-negotiable, each has a named test)

- Only files whose PC backup copy hash-verified succeed may be deleted. In a mixed
  batch, verified files are deleted and failed files are kept.
- Device-online check before any deletion.
- Remote delete before local delete, per file. A failed remote delete preserves the
  local file.
- Every delete target must resolve inside a configured root: device staging root
  (remote) or source root (local). Wildcards, `..`, and absolute-path escapes are
  rejected with a typed error.
- Source root and destination root must be disjoint; enforced at config load.
- Missing/corrupt wait metadata (no `push_completed_at` / wait duration) ⇒ hard stop
  before any mutation. v1 silently proceeded; v2 refuses.
- Cleanup is per-file and recorded (`remote_deleted`, `local_deleted` flags), so a
  crash between deletes is reconcilable on the next resume instead of being a dead
  end.
- State files are written atomically (temp file + replace). A single-instance lock
  prevents `push` and a scheduled `resume` from interleaving.

### Cross-platform rules (Windows is the runtime)

- `pathlib` for all local path logic; explicit `encoding="utf-8"` on every adb
  subprocess read.
- No POSIX-only APIs (`fcntl`, `os.getuid`, etc.). Windows-only code (Task
  Scheduler) lives in one module, imported lazily.
- Device paths are always POSIX, stored NFC-normalized with `/` separators.

## System shape

- **push:** validate config → preflight → scan source (dedup, Photos
  classification, smallest-first) → pick a small batch that fits → push files
  directly (source-relative layout preserved, NFC-normalized staging) →
  verify presence → media scan → record batch + `ready_at` → schedule/print
  resume time.
- **resume:** refuse if wait hasn't elapsed (no mutations); pause if the
  battery is hot → device sanity → check every recorded file is still on the
  device (name-presence; deep verification is the PC copy) → copy local
  source → PC destination with per-file SHA-256 → hold for human cloud
  confirmation (`--confirm-cloud`) → delete verified files remote-then-local
  → record per-file results → complete → optional next batch (deferred).
- **Crash recovery:** resume reconciles real state (device listing + local presence +
  per-file flags) rather than trusting the status chain. Re-runs are idempotent. If
  state is unrecoverable, the tool refuses and names exactly which files/fields need
  manual reconciliation.

## Layout

```
pyproject.toml                  # pip install -e .  →  `pixle-backup` command
src/pixle_backup/
  __main__.py                   # python -m pixle_backup
  cli.py                        # argparse + all user interaction (prompts, output)
  config.py                     # Config dataclass, load/save/validate, defaults
  paths.py                      # config/state/log directories (dev vs packaged)
  clock.py                      # Clock protocol + SystemClock (+ sleep)
  core/                         # pure or local-FS only; nothing here imports device code
    models.py                   # FileEntry, Batch, Status, DeviceInfo, BatchPlan, results
    wait.py                     # wait policy: wait_for(size), ready_at, can_finalize(now, batch)
    dedup.py                    # SHA-256 + EXIF secondary key logic
    manifest.py                 # batches.json / index.json, atomic writes, transitions
    verify.py                   # PC-side copy + SHA-256 verification
  device/
    base.py                     # Device protocol, DeviceError taxonomy, timeouts
    adb.py                      # AdbDevice (real)
    sim.py                      # SimDevice (dir-backed, fault injection)
  pipeline/
    preflight.py                # all pre-checks, device + PC, returns findings
    push.py                     # plan batch → direct push → verify → scan → record
    finalize.py                 # wait/heat gates → sanity → copy/verify → cloud gate → cleanup → complete
    report.py                   # status / stats rendering
  scheduler/
    base.py                     # Scheduler protocol: schedule_resume(at), cancel(), is_armed()
    windows.py                  # Task Scheduler (lazy-imported, Windows only)
    manual.py                   # dev/test: prints "run resume after X"
tests/
  unit/                         # core + config: waits, dedup, transitions, NFC, paths
  integration/                  # pipeline + SimDevice + fake clock, full lifecycles
  adapter/                      # AdbDevice vs fake adb: argv, parsing, retries, quoting
  contract/                     # Device-conformance suite; sim + fake adb always, emulator opt-in
  emulator/                     # AVD boot fixtures, @pytest.mark.emulator, off by default
tools/fake_adb/                 # scripted fake adb (Linux shim + Windows .cmd shim)
tools/fetch_platform_tools/     # fetches adb binaries (not committed; bundled at packaging)
docs/
  plan.md                       # this file
  design.md                     # lifecycle, invariants, wait formula, config schema, exit codes
  testing.md                    # test tiers, env contract, acceptance script
```

## Device interface (the contract real and fake adapters satisfy)

```
list_devices() -> [DeviceInfo]        state(serial) -> device|offline|unauthorized|unknown
wait_ready(serial, timeout)           capabilities(serial) -> {find, rm, df, mkdir, am}
                                          trigger_media_scan(serial, dir) battery_temp_c(serial)
push(serial, local_file, remote_dir)  extract_archive(serial, dir, archive) [legacy]
list_files(serial, dir) -> [str]      remove(serial, path)
prune_empty_dirs(serial, dir)
```

- Every operation takes a timeout (per-op overrides on top of configured defaults).
  A hung adb is bounded and testable.
- `list_files` returns names (presence check only). Deep verification is the PC-side
  copy hash; the plan does not pretend the phone verifies content.
- `device/base.py` defines a `DeviceError` taxonomy (offline, unauthorized, not
  found vs empty, permission denied, timeout, write failed) so refuse-vs-proceed
  decisions have explicit vocabulary.

**SimDevice** = a temp directory standing in for `/sdcard`, with knobs: device state,
free space, per-op latency, and fault injection (`fail_next_push`, `fail_next_remove`,
`fail_next_extract`, `fail_next_list`, `corrupt_write`, `disconnect_mid_transfer`).
Real bytes flow through it, so tar extraction and hashing are genuinely exercised.
Fidelity limits are stated per tier (below) — sim is for pipeline logic, not Android
storage semantics.

## Wait policy (exact)

```
ready_at = push_completed_at + max(min_wait, batch_size_GB * minutes_per_GB)
```

- Configurable (`waitTimePolicy.minWaitMinutes`, `minutesPerGB`); defaults 10 / 20.
- Boundary is inclusive: `now >= ready_at` allows finalize.
- Timestamps are timezone-aware ISO-8601; a backwards clock is refused, not obeyed.
- `ready_at` is stored on the batch at push time. Missing it ⇒ hard stop.
- `--skip-wait` exists as an explicit override (off by default); it still requires
  full device sanity + PC-side hash verification before any delete, and it is tested.

## Device space & archive model

- Device needs roughly `2 × batch_size + reserve` free: the archive and the extracted
  files coexist until extraction finishes.
- Archive name is unique per batch (`pixle_batch_<batch_id>.tar.gz`); a stale archive
  from a crashed run is removed on resume, never overwritten in place while in use.
- Selection respects the reserve policy and the 2× requirement; a batch that doesn't
  fit is skipped and reported, not forced.
- On-device layout mirrors the source tree (source-relative paths preserved in the
  tar), so identically named files in different folders cannot collide.

## User-facing behavior (CLI)

- `preflight` — config validity (incl. source/destination disjointness), PC paths
  readable/writable, adb present, phone authorized, device capability check
  (`capabilities`), space.
- `push` — dedup + select, push, record batch, print `ready_at`, arm resume
  (Windows) or print a reminder.
- `status` — current batch, time remaining, device presence, whether a resume is
  armed.
- `resume` — refuse if too early (exit code, zero mutations); device sanity;
  presence check; copy+verify to destination; delete verified files remote-then-local;
  per-file results recorded; complete. `--dry-run` prints the plan and touches
  nothing.
- `stats` — lifetime totals (retries must not double-count).

Exit codes (fixed in `docs/design.md`): `0` success/no-op · `2` usage · `3` preflight
failed · `4` refused: wait not elapsed · `5` refused: device missing/offline ·
`6` verification failure (nothing deleted) · `7` state inconsistency (hard stop).

Every delete writes an audit line (batch, path, remote/local, result). Tests assert
zero delete lines whenever a refusal or mismatch occurs.

State/config/env contract:

- Config: v1 keys carry over (`sourcePath`, `destinationPath`, `androidPath`,
  `adbSerial`, `reservePolicy`, `timeouts`, `retryPolicy`, `waitTimePolicy`,
  `preflightStrict`); new `adbPath` optional (resolution order: config →
  `PIXLE_ADB` env → bundled platform-tools → PATH). Schema table in `docs/design.md`.
  v1's dead keys (`maxBatchSizeGb`, `waitHours`, `manifestPath`, `indexPath`,
  `checksumAlgorithm`, `cleanupRetentionHours`) are dropped.
- v1 **state** files are not imported; v2 starts with fresh state (documented, so
  pending v1 batches are finished with v1 first).
- Test/dev overrides: `PIXLE_DEVICE=sim`, `PIXLE_SIM_ROOT` (persistent sim storage),
  `PIXLE_CONFIG_DIR`, `PIXLE_STATE_DIR`, `PIXLE_FAKE_NOW` (test clock; honored only
  when device mode is sim).

## Test tiers (the answer to "no phone to test with")

| Tier | Proves | Needs |
|---|---|---|
| `unit/` | wait math + boundary, dedup keys (hash + EXIF), transitions, NFC, path guards, config validation | nothing |
| `integration/` | full push → wait → finalize → cleanup, crash recovery, dry-run, mixed-batch, unicode filenames | nothing (SimDevice + fake clock) |
| `adapter/` | real adb adapter: argv construction, `df`/`find` parsing, retries, quote-path string tests | fake adb script |
| `contract/` | one interface suite: sim + fake adb always; emulator opt-in | sim: nothing; emulator: docker + KVM |
| `emulator/` | real adb + real Android shell (`tar`, `find`, `rm`, `df`) and real storage semantics | Android SDK + docker `--device /dev/kvm` |

Named safety tests (live in `integration/`): too-early refusal (zero mutations, state
file byte-identical); mixed batch deletes only verified files; remote-delete failure
keeps local file; missing wait metadata = hard stop; offline device = no deletion;
delete paths are exactly normalized manifest paths (no wildcards); crash between
deletes reconciles on re-run; duplicate re-run is a no-op.

Fidelity limits, stated honestly:

- SimDevice exercises pipeline logic, not Android storage quirks (case folding,
  MediaStore, name normalization).
- The fake adb validates argv/parsing, not the device shell's re-splitting of command
  strings. Quote-path behavior is unit-tested as strings and validated for real only
  by the emulator and the real-Pixel smoke.
- The emulator cannot validate the Google Photos upload. That is the one manual step
  in the acceptance script.

Fake adb protocol (documented in `docs/testing.md`): a state file (JSON) controls
device presence/state, free bytes, and file listing; supported invocations
(`devices`, `get-state`, `shell df`, `shell find`, `shell mkdir`, `shell rm`,
`shell tar`, `push`) have documented exit-code and timing scripting for retry tests;
each test gets an isolated state file.

## Acceptance (definition of done)

`docs/testing.md` contains a numbered acceptance script for the real environment
(Windows PC + Pixel), e.g.: configure a 2-minute wait; place 3 files incl. one
unicode/NFD name; `preflight` → expected output; `push` → device listing matches
manifest, `status` shows `ready_at`; `resume` immediately → refusal exit code, dirs
and state unchanged; wait; `resume` → backup dir contains files with matching
SHA-256s, phone copy gone, local source gone, batch complete; **human confirms Google
Photos upload** (the one non-machine-checkable step); `resume` again → no-op exit 0;
`schtasks /query /tn PixleBackup_AutoResume` before/after. Evidence recorded: date,
Windows version, `adb version`, device model, command transcripts.

## Emulator prerequisites (no sudo needed)

Docker route (verified on this box: containers can open `/dev/kvm`):

- Run the emulator in a container with `--device /dev/kvm`.
- Install the Android SDK + system image under `/ssd/spencer/android-sdk`, and pin
  `ANDROID_SDK_ROOT` / `ANDROID_HOME` / `ANDROID_AVD_HOME` / `ANDROID_USER_HOME` /
  `ANDROID_EMULATOR_HOME` there (defaults land on the 98 GB root SSD).
- AVD fixture spec: one x86_64 image (API pinned in `docs/testing.md`), headless
  flags, boot wait on `sys.boot_completed` with timeout, serial passed via env.
- (Host-native `sudo usermod -aG kvm spencer` remains an alternative but is not
  available on this box; not required.)

## Milestones (each ends with a verifiable check)

- [x] **1. Reset & scaffold** — commit current deletions (v1 stays at `5f85b14`, tag
      optional); new tree; pyproject (`requires-python >=3.11`, ruff); pytest; drop
      the broken `.pixel_venv`; rewrite the agent instructions for v2
      (now `AGENTS.md`);
      create `docs/design.md` + `docs/testing.md` skeletons (owned here and updated
      per milestone).
      → fresh `.venv`, `pip install -e .`, `pixle-backup --version`, `ruff check`
      exit 0, `pytest` shows ≥1 real collected test.
- [x] **2. Core logic** — models, wait (formula + boundary), dedup, manifest (atomic
      writes), config schema + validation, path guards, exit-code table.
      → unit tests incl. boundary at `ready_at -1s`/`ready_at`, corrupt state leaves
      file byte-identical, disjointness rejection, NFC≡NFD.
- [x] **3. Device port + SimDevice + contract suite.**
      → contract suite green vs sim; one test per interface method + each
      `DeviceError` + fault knobs.
- [x] **4. AdbDevice + fake adb.**
      → adapter tests green (argv table incl. spaces/quotes/unicode, `df`/`find`
      fixtures, retry/backoff via injected sleep); contract suite green vs fake adb.
- [x] **5. Push pipeline vs sim.**
      → files land (content hashes match), 2×+reserve enforced (`free = need-1` ⇒
      refuse), unique archive, source-tree layout preserved, dry-run inert,
      `ready_at` exact.
- [x] **6. Finalize pipeline vs sim + fake clock.**
      → all named safety tests pass; crash-between-deletes reconciles; re-run is a
      no-op.
- [x] **7. CLI + sim dev mode** (`PIXLE_*` env contract).
      → subprocess e2e: preflight → push → status → early-refusal → clock advance →
      resume → stats, asserting exit codes and zero/unexpected-mutation checks.
- [ ] **8. Windows wiring + acceptance.** — code + docs done (scheduler port,
      Windows schtasks adapter, acceptance script); the on-PC acceptance run
      itself is the remaining human step.
      → pure-function tests for schtasks argv + adb resolution (Linux-runnable);
      run the acceptance script on the Windows PC (human), evidence recorded.
- [x] **9. Emulator tier** (docker + KVM; SDK on /ssd).
      → contract suite green vs headless AVD.
- [x] **10. PyQt6 UI** — later, thin over the same pipeline.
      → architecture test (no adb/subprocess imports in UI; calls CLI handlers) +
      offscreen import smoke.

## Assumptions

- Package name stays `pixle_backup` (matches repo); venv `.venv` on Linux; Windows
  uses its own venv for the from-source run mode. Packaged (PyInstaller) build is
  deferred, but the from-source Windows run is supported from M8 onward.
- No CI for now (explicit decision). Windows evidence = the acceptance script run
  manually; Linux tiers run locally. Revisit later if desired.
- `platform-tools/` binaries are not committed; `tools/fetch_platform_tools` fetches
  them; bundling happens at packaging time.
- v1's dedup semantics (SHA-256 primary, EXIF secondary; destination duplicates moved
  to `duplicates/`) are preserved. Using the persisted index as a speed optimization
  (v1 re-hashed the whole destination every run) is a deliberate follow-up, not MVP.
- `run --loop` (push → wait → finalize → next batch unattended) is a follow-up
  enabled by this structure; not in this plan.
- v1 HEAD contains no test files; v1's agent instructions referenced a `tests/`
  suite that was never committed (aspirational). v2 tests are built from
  scratch.
