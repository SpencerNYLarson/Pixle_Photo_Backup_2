# Design — behavioral reference

Authoritative reference for how pixle-backup v2 behaves. The roadmap, rationale,
and milestones live in [plan.md](plan.md); this document is updated as each
milestone lands.

## Lifecycle

**Push:** validate config -> preflight -> scan source -> select batch -> tar ->
push -> extract -> verify extraction -> record batch + `ready_at` -> arm resume.

**Resume:** wait gate -> device sanity -> presence check -> copy + verify local
source to PC destination -> delete verified files (remote, then local) -> record
per-file results -> complete.

*(filled in M5/M6)*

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
      "device_dir": "/sdcard/DCIM/PixleBackup",
      "archive_name": "pixle_batch_<batch_id>.tar.gz",
      "files": [
        {
          "rel_path": "2024/IMG_1.jpg",
          "size_bytes": 123,
          "sha256": "<hex>",
          "pushed": true,
          "destination_verified": true,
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

`index.json` (schema 2): `{"schema": 2, "by_sha256": {"<sha256>": "<dest-rel-path>"}, "by_secondary": {"<exif-key>": "<dest-rel-path>"}}`.

Rules:

- Every timestamp is timezone-aware ISO-8601.
- A file whose `schema` is missing, is not 2, or is corrupt is a hard stop
  (exit 7) and is never rewritten by a load.
- Batch status is linear: `pushing → pushed → finalizing → complete`; any other
  transition raises.
- Per-file flag order is enforced: `pushed` before `destination_verified` before
  `remote_deleted` before `local_deleted`.
- Statistics count only `destination_verified` files; re-runs must not
  double-count (a batch folds into statistics exactly once, at completion).

## Dedup

- SHA-256 is the primary identity, both within a scan and against the
  destination index (`by_sha256`).
- The EXIF secondary key
  (`DateTimeOriginal|SubsecTimeOriginal|Make|Model|Orientation|W|H|ext`) is only
  used to skip re-pushing a file the destination already holds. v2 requires
  `DateTimeOriginal` to be present, so the key can never degrade into a
  size+extension match — a false positive would silently skip a real photo.
- Files with no readable EXIF fall back to hash-only dedup.
