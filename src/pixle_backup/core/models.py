"""Shared state models: batches, files, statistics, destination index."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from pixle_backup.core.errors import StateError

SCHEMA_VERSION = 2


class BatchStatus(StrEnum):
    PUSHING = "pushing"
    PUSHED = "pushed"
    FINALIZING = "finalizing"
    COMPLETE = "complete"
    ABANDONED = "abandoned"


_ALLOWED_TRANSITIONS: dict[BatchStatus, frozenset[BatchStatus]] = {
    BatchStatus.PUSHING: frozenset({BatchStatus.PUSHED, BatchStatus.ABANDONED}),
    BatchStatus.PUSHED: frozenset({BatchStatus.FINALIZING, BatchStatus.ABANDONED}),
    BatchStatus.FINALIZING: frozenset({BatchStatus.COMPLETE, BatchStatus.ABANDONED}),
    BatchStatus.COMPLETE: frozenset(),
    BatchStatus.ABANDONED: frozenset(),
}


def parse_iso_datetime(value: Any, field_name: str) -> datetime:
    if not isinstance(value, str):
        raise StateError(f"{field_name} must be an ISO-8601 string, got {type(value).__name__}")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise StateError(f"{field_name} is not a valid timestamp: {value!r}") from exc
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise StateError(f"{field_name} must include a timezone offset: {value!r}")
    return moment


@dataclass
class BatchFile:
    rel_path: str
    size_bytes: int
    sha256: str
    pushed: bool = False
    destination_verified: bool = False
    duplicate: bool = False
    remote_deleted: bool = False
    local_deleted: bool = False
    error: str | None = None


@dataclass
class Batch:
    batch_id: str
    status: BatchStatus
    created_at: datetime
    device_dir: str
    archive_name: str
    files: list[BatchFile] = field(default_factory=list)
    push_completed_at: datetime | None = None
    ready_at: datetime | None = None
    cloud_confirmed: bool = False

    @property
    def size_bytes(self) -> int:
        return sum(f.size_bytes for f in self.files)

    def advance(self, new_status: BatchStatus) -> None:
        if new_status not in _ALLOWED_TRANSITIONS[self.status]:
            raise StateError(f"illegal batch transition: {self.status} -> {new_status}")
        self.status = new_status

    def file(self, rel_path: str) -> BatchFile:
        for entry in self.files:
            if entry.rel_path == rel_path:
                return entry
        raise StateError(f"file not in batch {self.batch_id}: {rel_path!r}")

    def mark_pushed(self, rel_path: str) -> None:
        self.file(rel_path).pushed = True

    def mark_verified(self, rel_path: str) -> None:
        entry = self.file(rel_path)
        if not entry.pushed:
            raise StateError(f"cannot verify unpushed file: {rel_path!r}")
        entry.destination_verified = True
        entry.error = None

    def mark_remote_deleted(self, rel_path: str) -> None:
        entry = self.file(rel_path)
        if not entry.destination_verified:
            raise StateError(f"refusing remote delete of unverified file: {rel_path!r}")
        entry.remote_deleted = True
        entry.error = None

    def mark_local_deleted(self, rel_path: str) -> None:
        entry = self.file(rel_path)
        if not entry.remote_deleted:
            raise StateError(f"refusing local delete before remote delete: {rel_path!r}")
        entry.local_deleted = True
        entry.error = None

    def mark_error(self, rel_path: str, message: str) -> None:
        self.file(rel_path).error = message


@dataclass
class Statistics:
    total_files_backed_up: int = 0
    total_bytes_backed_up: int = 0
    total_batches_completed: int = 0
    total_files_deduplicated: int = 0
    total_bytes_saved_by_dedup: int = 0


@dataclass
class BatchesState:
    schema: int = SCHEMA_VERSION
    current_batch: str | None = None
    batches: list[Batch] = field(default_factory=list)
    statistics: Statistics = field(default_factory=Statistics)

    def batch(self, batch_id: str) -> Batch:
        for entry in self.batches:
            if entry.batch_id == batch_id:
                return entry
        raise StateError(f"batch not found in state: {batch_id!r}")


@dataclass
class DestinationIndex:
    schema: int = SCHEMA_VERSION
    by_secondary: dict[str, str] = field(default_factory=dict)


def batch_file_to_dict(entry: BatchFile) -> dict[str, Any]:
    return {
        "rel_path": entry.rel_path,
        "size_bytes": entry.size_bytes,
        "sha256": entry.sha256,
        "pushed": entry.pushed,
        "destination_verified": entry.destination_verified,
        "duplicate": entry.duplicate,
        "remote_deleted": entry.remote_deleted,
        "local_deleted": entry.local_deleted,
        "error": entry.error,
    }


def batch_file_from_dict(raw: dict[str, Any]) -> BatchFile:
    return BatchFile(
        rel_path=str(raw["rel_path"]),
        size_bytes=int(raw["size_bytes"]),
        sha256=str(raw["sha256"]),
        pushed=bool(raw.get("pushed", False)),
        destination_verified=bool(raw.get("destination_verified", False)),
        duplicate=bool(raw.get("duplicate", False)),
        remote_deleted=bool(raw.get("remote_deleted", False)),
        local_deleted=bool(raw.get("local_deleted", False)),
        error=raw.get("error"),
    )


def batch_to_dict(batch: Batch) -> dict[str, Any]:
    return {
        "batch_id": batch.batch_id,
        "status": str(batch.status),
        "created_at": batch.created_at.isoformat(),
        "device_dir": batch.device_dir,
        "archive_name": batch.archive_name,
        "push_completed_at": (
            batch.push_completed_at.isoformat() if batch.push_completed_at else None
        ),
        "ready_at": batch.ready_at.isoformat() if batch.ready_at else None,
        "cloud_confirmed": batch.cloud_confirmed,
        "files": [batch_file_to_dict(entry) for entry in batch.files],
    }


def batch_from_dict(raw: dict[str, Any]) -> Batch:
    try:
        status = BatchStatus(raw["status"])
    except ValueError as exc:
        raise StateError(f"unknown batch status: {raw.get('status')!r}") from exc
    return Batch(
        batch_id=str(raw["batch_id"]),
        status=status,
        created_at=parse_iso_datetime(raw["created_at"], "created_at"),
        device_dir=str(raw["device_dir"]),
        archive_name=str(raw["archive_name"]),
        files=[batch_file_from_dict(item) for item in raw["files"]],
        push_completed_at=(
            parse_iso_datetime(raw["push_completed_at"], "push_completed_at")
            if raw.get("push_completed_at")
            else None
        ),
        ready_at=(
            parse_iso_datetime(raw["ready_at"], "ready_at") if raw.get("ready_at") else None
        ),
        cloud_confirmed=bool(raw.get("cloud_confirmed", False)),
    )


def statistics_to_dict(stats: Statistics) -> dict[str, Any]:
    return {
        "total_files_backed_up": stats.total_files_backed_up,
        "total_bytes_backed_up": stats.total_bytes_backed_up,
        "total_batches_completed": stats.total_batches_completed,
        "total_files_deduplicated": stats.total_files_deduplicated,
        "total_bytes_saved_by_dedup": stats.total_bytes_saved_by_dedup,
    }


def statistics_from_dict(raw: dict[str, Any]) -> Statistics:
    return Statistics(
        total_files_backed_up=int(raw.get("total_files_backed_up", 0)),
        total_bytes_backed_up=int(raw.get("total_bytes_backed_up", 0)),
        total_batches_completed=int(raw.get("total_batches_completed", 0)),
        total_files_deduplicated=int(raw.get("total_files_deduplicated", 0)),
        total_bytes_saved_by_dedup=int(raw.get("total_bytes_saved_by_dedup", 0)),
    )


def batches_state_to_dict(state: BatchesState) -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "current_batch": state.current_batch,
        "batches": [batch_to_dict(batch) for batch in state.batches],
        "statistics": statistics_to_dict(state.statistics),
    }


def batches_state_from_dict(raw: dict[str, Any]) -> BatchesState:
    return BatchesState(
        schema=SCHEMA_VERSION,
        current_batch=raw.get("current_batch"),
        batches=[batch_from_dict(item) for item in raw["batches"]],
        statistics=statistics_from_dict(raw.get("statistics", {})),
    )


def index_to_dict(index: DestinationIndex) -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "by_secondary": dict(index.by_secondary),
    }


def index_from_dict(raw: dict[str, Any]) -> DestinationIndex:
    # by_sha256 was written by older versions and is ignored on read.
    return DestinationIndex(
        schema=SCHEMA_VERSION,
        by_secondary={str(key): str(value) for key, value in raw.get("by_secondary", {}).items()},
    )
