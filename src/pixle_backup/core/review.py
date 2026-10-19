"""Files that need a human decision: unsupported types, oversize media, etc.

The review file lives next to batches.json and is append-only from the
pipeline's point of view: entries are keyed by rel_path so re-runs never
duplicate them. Nothing here blocks a batch; it just keeps skipped files
visible instead of silently ignored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from pixle_backup.core.errors import StateError
from pixle_backup.core.jsonio import atomic_write_json

REVIEW_FILENAME = "files-to-review.json"


@dataclass(frozen=True)
class ReviewEntry:
    rel_path: str
    reason: str


def load_review(path: Path) -> list[ReviewEntry]:
    path = Path(path)
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StateError(f"cannot read review file {path}: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("reviews"), list):
        raise StateError(f"invalid review file {path}: expected {{'reviews': [...]}}")
    entries = []
    for item in raw["reviews"]:
        if not isinstance(item, dict):
            raise StateError(f"invalid review entry in {path}: {item!r}")
        entries.append(ReviewEntry(str(item["rel_path"]), str(item["reason"])))
    return entries


def append_review_entries(path: Path, new_entries: list[ReviewEntry]) -> int:
    """Merge new entries by rel_path; returns the number actually added."""
    path = Path(path)
    existing = load_review(path)
    seen = {entry.rel_path for entry in existing}
    merged = list(existing)
    for entry in new_entries:
        if entry.rel_path not in seen:
            seen.add(entry.rel_path)
            merged.append(entry)
    if len(merged) != len(existing):
        atomic_write_json(
            path, {"reviews": [{"rel_path": e.rel_path, "reason": e.reason} for e in merged]}
        )
    return len(merged) - len(existing)
