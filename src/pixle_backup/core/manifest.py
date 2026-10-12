"""Batch state and destination index: load, save (atomic), transitions.

Single writer per transition: only the functions here change batch state,
and every write goes through atomic_write_json. Loads never write.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from pixle_backup.core.errors import StateError
from pixle_backup.core.jsonio import atomic_write_json
from pixle_backup.core.models import (
    SCHEMA_VERSION,
    Batch,
    BatchesState,
    BatchStatus,
    DestinationIndex,
    batches_state_from_dict,
    batches_state_to_dict,
    index_from_dict,
    index_to_dict,
)
from pixle_backup.core.wait import WaitPolicy, ready_at

BATCHES_FILENAME = "batches.json"
INDEX_FILENAME = "index.json"


def load_batches(path: Path) -> BatchesState:
    path = Path(path)
    if not path.exists():
        return BatchesState()
    raw = _read_raw(path)
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA_VERSION:
        raise StateError(
            f"{path} is not a v2 state file (missing schema={SCHEMA_VERSION}); refusing to load"
        )
    try:
        return batches_state_from_dict(raw)
    except (KeyError, TypeError, ValueError) as exc:
        raise StateError(f"invalid state in {path}: {exc}") from exc


def save_batches(state: BatchesState, path: Path) -> None:
    atomic_write_json(Path(path), batches_state_to_dict(state))


def load_index(path: Path) -> DestinationIndex:
    path = Path(path)
    if not path.exists():
        return DestinationIndex()
    raw = _read_raw(path)
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA_VERSION:
        raise StateError(
            f"{path} is not a v2 index file (missing schema={SCHEMA_VERSION}); refusing to load"
        )
    try:
        return index_from_dict(raw)
    except (KeyError, TypeError, ValueError) as exc:
        raise StateError(f"invalid index in {path}: {exc}") from exc


def save_index(index: DestinationIndex, path: Path) -> None:
    atomic_write_json(Path(path), index_to_dict(index))


def start_batch(state: BatchesState, batch: Batch) -> None:
    """Register a new pushing batch as the current batch."""
    if state.current_batch is not None:
        raise StateError(f"a batch is already in progress: {state.current_batch!r}")
    if batch.status is not BatchStatus.PUSHING:
        raise StateError(f"new batch must start as pushing, got {batch.status}")
    state.batches.append(batch)
    state.current_batch = batch.batch_id


def record_push_completed(batch: Batch, push_completed_at: datetime, policy: WaitPolicy) -> None:
    """Store wait metadata; from here on the batch waits for ready_at."""
    batch.push_completed_at = push_completed_at
    batch.ready_at = ready_at(push_completed_at, batch.size_bytes, policy)
    batch.advance(BatchStatus.PUSHED)


def begin_finalize(batch: Batch) -> None:
    batch.advance(BatchStatus.FINALIZING)


def complete_batch(state: BatchesState, batch: Batch) -> None:
    """Finish a batch and fold its verified files into lifetime statistics."""
    batch.advance(BatchStatus.COMPLETE)
    if state.current_batch == batch.batch_id:
        state.current_batch = None
    verified = [entry for entry in batch.files if entry.destination_verified]
    state.statistics.total_files_backed_up += len(verified)
    state.statistics.total_bytes_backed_up += sum(entry.size_bytes for entry in verified)
    state.statistics.total_batches_completed += 1


def abandon_batch(state: BatchesState, batch_id: str) -> None:
    """Drop a stuck batch from state without touching any file.

    Verified files still fold into lifetime statistics (their destination
    copies exist); the batch does not count as completed. Device staging files
    and the archive stay on the phone: the next push overwrites shared paths
    and removes stale archives.
    """
    batch = state.batch(batch_id)
    batch.advance(BatchStatus.ABANDONED)
    if state.current_batch == batch.batch_id:
        state.current_batch = None
    verified = [entry for entry in batch.files if entry.destination_verified]
    state.statistics.total_files_backed_up += len(verified)
    state.statistics.total_bytes_backed_up += sum(entry.size_bytes for entry in verified)


def record_dedup(state: BatchesState, files: int, bytes_saved: int) -> None:
    state.statistics.total_files_deduplicated += files
    state.statistics.total_bytes_saved_by_dedup += bytes_saved


def record_index_entries(
    index: DestinationIndex, entries: Iterable[tuple[str, str | None, str]]
) -> None:
    """Record (sha256, secondary_key, destination_rel_path) triples."""
    for sha256, secondary_key, destination_rel in entries:
        index.by_sha256[sha256] = destination_rel
        if secondary_key:
            index.by_secondary[secondary_key] = destination_rel


def _read_raw(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StateError(f"cannot read state file {path}: {exc}") from exc
