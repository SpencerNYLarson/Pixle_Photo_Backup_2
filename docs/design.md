# Design — behavioral reference

Authoritative reference for how pixle-backup v2 behaves. The roadmap, rationale,
and milestones live in [plan.md](plan.md); this document is updated as each
milestone lands.

## Lifecycle

**Push** (implemented):

1. Refuse if a batch is already open (`current_batch` set) — run `resume` first.
2. Preflight: source exists, destination writable, device selected and ready,
   required commands present.
3. Scan source (smallest-first; excludes `Thumbs.db`, `desktop.ini`, `*.tmp`,
   `*.temp`, `*.json` Takeout sidecars).
4. Dedup: skip files whose SHA-256 is already in the destination tree, or whose
   EXIF secondary key is in the index.
5. Classify for Google Photos: over-cap files (>200 MB photos, >10 GB videos)
   and unknown types are recorded in `files-to-review.json` instead of being
   silently skipped; oversize files stay in the source. Supported small files
   of unknown type are still backed up to the PC destination (the review entry
   notes the cloud will not have them).
6. Select what fits: smallest-first up to device space *and* the batch policy
   (default 200 files / 500 MB). A single file that fits on the device runs
   alone even over the per-batch byte cap, so large videos are never stuck.
7. Transfer: copy each file into its staging subdir (workspace staging keeps
   NFC-normalized names), verify every file landed via `list_files`, then
   trigger a media scan so backup apps index the new files. Refuse the push
   when the battery is already hot (`thermalPolicy.blockStartC`).
8. Record the batch: per-file `pushed` flags, `push_completed_at = now`,
   `ready_at = push_completed_at + wait`. Nothing is deleted here; a failed
   push leaves the batch `pushing` and blocks further pushes until resolved.

The staging folder is **not** `.nomedia`-marked (deliberate v1 change): Google
Photos normally skips `.nomedia` folders, and since the upload cannot be
machine-verified, hiding the folder risks deleting originals with no cloud copy.

**Resume** (implemented):

1. No open batch: no-op. Wait not elapsed: `WaitNotElapsedError` (exit 4) with
   zero mutations and a byte-identical state file. Missing `ready_at`: hard
   stop (exit 7) before any device use. Battery at/above `thermalPolicy.pauseC`:
   pause with exit 4 (resumes below `resumeC`).
2. Preflight + device sanity: an offline device means exit 5 and nothing
   deleted.
3. Presence check: files no longer on the device (and not already
   remote-deleted) keep their local copies and are reported as warnings; the
   rest continue.
4. Copy + verify: source -> destination with SHA-256. A destination file with
   identical content is a duplicate (no copy, `duplicate` flag set); a file
   already `destination_verified` skips the copy. Copy/verify failures leave
   the batch `finalizing` for a retry.
5. Cloud gate: nothing is deleted until the human has confirmed the cloud copy
   (`resume --confirm-cloud` after checking Google Photos). An unconfirmed
   batch reports the reminder as a failure (exit 6) with all copies intact.
6. Cleanup per verified file: remote delete first, then local delete —
   duplicates are moved to `duplicates/` instead of deleted.
   Flags are saved after every file, so a crash between the two deletes
   reconciles on re-run.
7. Device prune, then complete: statistics fold in verified files; the batch
   only completes when no per-file failure is pending (otherwise the next
   resume retries).

## Device space model

    reserve = max(free x android.percentFree, android.absoluteBytes)
    batch capacity = min(free - reserve, batchPolicy.maxBytes)
    batch files <= batchPolicy.maxFiles

The batch policy (defaults: 200 files / 500 MB) keeps transfers small and
resumable on the Pixel's limited storage. A single file that fits in
`free - reserve` runs alone even over `maxBytes`, so large videos are never
stuck. For overnight runs set `reservePolicy.android.absoluteBytes` to 5 GiB.

## Safety invariants

Each invariant has a named test in `tests/integration/`.

- Only files whose PC backup copy hash-verified may be deleted. In a mixed
  batch, verified files are deleted and failed files are kept.
- Device-online check before any deletion.
- Remote delete before local delete, per file. A failed remote delete preserves
  the local file.
- Delete targets must resolve inside a configured root: device staging root
  (remote) or source root (local). Wildcards, `..`, and absolute-path escapes
  are rejected with a typed error.
- Source root and destination root must be disjoint; enforced at config load.
- Missing/corrupt wait metadata (no `push_completed_at` / wait duration): hard
  stop before any mutation.
- Cleanup is per-file and recorded (`remote_deleted`, `local_deleted`), so a
  crash between deletes reconciles on the next resume.
- State files are written atomically (temp file + replace). A single-instance
  lock prevents `push` and a scheduled `resume` from interleaving.

## Wait policy

    ready_at = push_completed_at + max(min_wait, batch_size_GB * minutes_per_GB)

- Config defaults: `min_wait` 10 minutes, `minutes_per_GB` 20.
- Boundary is inclusive: `now >= ready_at` allows finalize.
- Timestamps are timezone-aware ISO-8601; a backwards clock is refused.
- Missing `ready_at` on the batch: hard stop before any mutation.
- `--skip-wait` is an explicit override, off by default; it still requires full
  device sanity + PC-side hash verification before any deletion.

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | success / no-op |
| 2 | usage error |
| 3 | preflight failed |
| 4 | refused: wait not elapsed |
| 5 | refused: device missing/offline |
| 6 | verification failure (nothing deleted) |
| 7 | state inconsistency (hard stop) |

## Config

JSON keys keep the v1 camelCase names; v1 files load, dead v1 keys
(`maxBatchSizeGb`, `waitHours`, `manifestPath`, `indexPath`,
`checksumAlgorithm`, `cleanupRetentionHours`) are ignored and dropped on save.
Relative `sourcePath`/`destinationPath` resolve against the config file's
directory. Unknown keys are ignored.

| Key | Type | Default | Notes |
|-----|------|---------|-------|
| `sourcePath` | string | required | directory scanned for files to back up |
| `destinationPath` | string | required | must be disjoint from `sourcePath` (enforced at load) |
| `androidPath` | string | `/sdcard/DCIM/PixleBackup` | absolute POSIX device path; no `..`/wildcards |
| `adbPath` | string or null | null | resolution order: config → `PIXLE_ADB` → bundled platform-tools → PATH (M4) |
| `adbSerial` | string | `""` | empty = expect exactly one connected device |
| `reservePolicy.android` | `{percentFree, absoluteBytes}` | `0.60` / 2 GiB | reserve = `max(free × percentFree, absoluteBytes)` |
| `reservePolicy.windows` | `{percentFree, absoluteBytes}` | `0.15` / 2 GiB | same formula on the destination drive |
| `waitTimePolicy.minWaitMinutes` | number ≥ 0 | `10` | wait floor |
| `waitTimePolicy.minutesPerGB` | number ≥ 0 | `20` | per GiB of batch size |
| `retryPolicy.maxAttempts` | int ≥ 1 | `3` | per device operation |
| `retryPolicy.backoffSeconds` | list of positive numbers | `[1, 3, 7, 15, 30]` | |
| `batchPolicy.maxFiles` | int ≥ 1 | `200` | files per batch |
| `batchPolicy.maxBytes` | int ≥ 1 | `524288000` (500 MB) | bytes per batch (single fitting file may exceed) |
| `thermalPolicy.blockStartC` | number | `41` | refuse new pushes at/above this battery temp |
| `thermalPolicy.pauseC` | number | `43` | pause resume at/above this battery temp |
| `thermalPolicy.resumeC` | number | `40` | resume message threshold (must be ≤ `pauseC`) |
| `timeouts` | object of objects | `{}` | per-op positive numbers; concrete op defaults land with the adb adapter (M4) |
| `preflightStrict` | bool | `true` | when true, preflight warnings are failures |

## State

`batches.json` (schema 2):

```json
{
  "schema": 2,
  "current_batch": "b-...",
  "batches": [
    {
      "batch_id": "b-...",
      "status": "pushing | pushed | finalizing | complete",
      "created_at": "<ISO-8601 with offset>",
      "push_completed_at": "<ISO-8601|null>",
      "ready_at": "<ISO-8601|null>",
      "cloud_confirmed": false,
      "device_dir": "/sdcard/DCIM/PixleBackup",
      "archive_name": "",
      "files": [
        {
          "rel_path": "2024/IMG_1.jpg",
          "size_bytes": 123,
          "sha256": "<hex>",
          "pushed": true,
          "destination_verified": true,
          "duplicate": false,
          "remote_deleted": false,
          "local_deleted": false,
          "error": null
        }
      ]
    }
  ],
  "statistics": {
    "total_files_backed_up": 0,
    "total_bytes_backed_up": 0,
    "total_batches_completed": 0,
    "total_files_deduplicated": 0,
    "total_bytes_saved_by_dedup": 0
  }
}
```

`index.json` (schema 2): `{"schema": 2, "by_secondary": {"<exif-key>": "<dest-rel-path>"}}` (older files may contain a `by_sha256` key; it is ignored on read and no longer written).

`files-to-review.json` (no schema; `{"reviews": [{"rel_path": ..., "reason": ...}]}`):
files Google Photos can never back up (oversize, unsupported type), recorded by
push and never duplicated. Oversize files stay in the source; supported small
files of unknown type still flow to the PC destination with a review note.

Rules:

- Every timestamp is timezone-aware ISO-8601.
- A file whose `schema` is missing, is not 2, or is corrupt is a hard stop
  (exit 7) and is never rewritten by a load.
- Batch status is linear: `pushing → pushed → finalizing → complete`; any other
  transition raises.
- Per-file flag order is enforced: `pushed` before `destination_verified` before
  `remote_deleted` before `local_deleted`. `duplicate` is set at verification
  time and routes the local copy to `duplicates/` instead of deletion.
- Statistics count only `destination_verified` files; re-runs must not
  double-count (a batch folds into statistics exactly once, at completion).

## CLI

    pixle-backup [--config PATH] <command>

| Command | Behavior |
|---|---|
| `preflight` | findings report; warnings become failures when `preflightStrict`; exit 3 on failure |
| `push [--dry-run]` | select + push the next small batch; prints the batch id and `ready_at` |
| `status` | current batch, cloud-confirm state, time remaining, device presence |
| `resume [--dry-run] [--skip-wait] [--confirm-cloud]` | finalize; exit 4 when too early or too hot, exit 6 when the cloud copy is unconfirmed or any file failed |
| `stats` | lifetime totals |

`--skip-wait` skips only the wait gate; device sanity and SHA-256 verification
still run before any delete. Typed errors print as `error: <message>` and
return the exit code of the underlying error (table above). Dev/test mode is
driven entirely by the `PIXLE_*` environment contract (docs/testing.md).
The PyQt6 UI (`pixle-backup-ui`, optional `ui` extra) is a thin shell over
these same handlers — no pipeline, device, or subprocess access of its own.

## Device contract

`src/pixle_backup/device/base.py` defines the port; `tests/contract/` is the
conformance suite every adapter (sim, fake adb, emulator, real adb) must pass
unchanged.

| Operation | Semantics |
|---|---|
| `list_devices` | attached devices with state (`device`/`offline`/`unauthorized`/`unknown`); empty when none |
| `state(serial)` | state of a specific serial; missing serial raises `DeviceNotFoundError` |
| `wait_ready(serial, timeout)` | returns when usable; raises `DeviceOfflineError`/`DeviceUnauthorizedError` |
| `capabilities(serial)` | `{command: bool}` for `find`, `rm`, `df`, `mkdir`, `am` |
| `free_bytes(serial, path)` | free space in bytes |
| `mkdir` | create directory tree; idempotent |
| `push` | copy a local file into an existing remote dir; returns the remote path |
| `extract_archive(dir, archive)` | extract archive (a file in `dir`) into `dir`, nested layout preserved (kept for old batches; new pushes do not use archives) |
| `list_files(dir)` | recursive file paths relative to `dir`, POSIX, sorted; missing dir raises, empty dir returns `[]` |
| `remove(path)` | delete a file; idempotent for missing files; refuses directories |
| `prune_empty_dirs(dir)` | remove empty subdirectories bottom-up; `dir` itself stays |
| `trigger_media_scan(dir)` | ask the device to index `dir` so backup apps see new files |
| `battery_temp_c` | battery temperature in Celsius, or `None` when unreadable |

Rules: every operation takes an optional timeout (per-call override on top of
configured defaults). Errors are typed: `DeviceOfflineError`,
`DeviceUnauthorizedError`, `DeviceNotFoundError`, `DevicePermissionError`,
`DeviceTimeoutError`, `DeviceWriteError` (all exit code 5). SimDevice maps
device paths onto a directory (`/sdcard/x` -> `root/sdcard/x`) and injects
one-shot faults (`fail_next_push/extract/list/remove`, `corrupt_write`,
`disconnect_mid_transfer`).

## Dedup

- SHA-256 is the primary identity. Each push hashes the destination tree
  (v1 fidelity — catches files added outside the tool); the persisted index is
  used for secondary keys now and for hash lookups as a later optimization.
- The EXIF secondary key
  (`DateTimeOriginal|SubsecTimeOriginal|Make|Model|Orientation|W|H|ext`) is only
  used to skip re-pushing a file the destination already holds. v2 requires
  `DateTimeOriginal` to be present, so the key can never degrade into a
  size+extension match — a false positive would silently skip a real photo.
- Files with no readable EXIF fall back to hash-only dedup.
