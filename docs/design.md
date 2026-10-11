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

Schema table (keys, types, defaults) — *(filled in M2)*

## State

`batches.json` / `index.json` shapes and per-file flags — *(filled in M2)*
