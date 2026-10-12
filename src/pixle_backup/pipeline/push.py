"""Push pipeline: scan source, select a batch, archive, transfer, record.

The device must hold the archive and the extracted files at the same time, so
selection capacity is ``(free - reserve) // 2`` where
``reserve = max(free x percentFree, absoluteBytes)``.
"""

from __future__ import annotations

import posixpath
import secrets
import tarfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pixle_backup.clock import Clock
from pixle_backup.config import Config, ReservePolicy
from pixle_backup.core.dedup import directory_hash_set, extract_secondary_key, sha256_file
from pixle_backup.core.errors import PathGuardError, PreflightError, StateError
from pixle_backup.core.manifest import (
    BATCHES_FILENAME,
    INDEX_FILENAME,
    load_batches,
    load_index,
    record_dedup,
    record_push_completed,
    save_batches,
    start_batch,
)
from pixle_backup.core.models import Batch, BatchFile, BatchStatus, DestinationIndex
from pixle_backup.core.pathguard import is_safe_rel_path, normalize_rel_path, resolve_under
from pixle_backup.device.base import Device, DeviceError
from pixle_backup.pipeline.preflight import run_preflight, select_device

EXCLUDE_NAMES = {"Thumbs.db", "desktop.ini"}
EXCLUDE_SUFFIXES = {".tmp", ".temp"}


@dataclass(frozen=True)
class PlanFile:
    rel_path: str
    source_path: Path
    size_bytes: int
    sha256: str | None = None


@dataclass
class Plan:
    selected: list[PlanFile] = field(default_factory=list)
    dedup_skipped: list[PlanFile] = field(default_factory=list)
    no_space: list[PlanFile] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(entry.size_bytes for entry in self.selected)


@dataclass
class PushOutcome:
    performed: bool
    batch_id: str | None
    selected_count: int
    selected_bytes: int
    dedup_skipped: int
    no_space_skipped: int
    ready_at: datetime | None
    archive_name: str | None


def compute_reserve(free_bytes: int, policy: ReservePolicy) -> int:
    return max(int(free_bytes * policy.percent_free), policy.absolute_bytes)


def max_batch_bytes(free_bytes: int, policy: ReservePolicy) -> int:
    return max(0, (free_bytes - compute_reserve(free_bytes, policy)) // 2)


def list_source_files(root: Path) -> list[Path]:
    root = Path(root)
    files: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if path.name in EXCLUDE_NAMES:
            continue
        if path.suffix.lower() in EXCLUDE_SUFFIXES:
            continue
        files.append(path)
    files.sort(key=lambda p: (p.stat().st_size, p.relative_to(root).as_posix().lower()))
    return files


def build_plan(
    source_root: Path,
    *,
    destination_root: Path,
    destination_hashes: set[str],
    index: DestinationIndex,
    free_bytes: int,
    reserve: ReservePolicy,
) -> Plan:
    capacity = max_batch_bytes(free_bytes, reserve)
    plan = Plan()
    used = 0
    seen: dict[str, Path] = {}
    for path in list_source_files(source_root):
        rel_path = normalize_rel_path(Path(path).relative_to(source_root).as_posix())
        previous = seen.get(rel_path)
        if previous is not None:
            raise PathGuardError(
                f"two source files normalize to the same path {rel_path!r}: "
                f"{previous} and {path}"
            )
        seen[rel_path] = path
        size = path.stat().st_size
        secondary = extract_secondary_key(path)
        if secondary and secondary in index.by_secondary:
            if _destination_holds(destination_root, index.by_secondary[secondary]):
                plan.dedup_skipped.append(PlanFile(rel_path, path, size))
                continue
        digest = sha256_file(path)
        if digest in destination_hashes:
            plan.dedup_skipped.append(PlanFile(rel_path, path, size, digest))
            continue
        entry = PlanFile(rel_path, path, size, digest)
        if used + size > capacity:
            plan.no_space.append(entry)
            continue
        plan.selected.append(entry)
        used += size
    return plan


def _destination_holds(destination_root: Path, rel_path: str) -> bool:
    """True when the destination still holds the indexed file (existence only).

    A stale secondary-index entry must not skip a real photo: when the
    destination copy is gone, the file falls through to hash-based selection.
    """
    if not is_safe_rel_path(rel_path):
        return False
    try:
        return resolve_under(destination_root, rel_path).is_file()
    except PathGuardError:
        return False


def create_archive(plan: Plan, archive_path: Path) -> None:
    with tarfile.open(archive_path, "w:gz") as bundle:
        for entry in sorted(plan.selected, key=lambda item: item.rel_path):
            bundle.add(entry.source_path, arcname=entry.rel_path)


def make_batch_id(now: datetime) -> str:
    return f"b{now:%Y%m%d_%H%M%S}_{secrets.token_hex(4)}"


def push_batch(
    config: Config,
    device: Device,
    *,
    clock: Clock,
    state_dir: Path,
    workspace: Path,
    dry_run: bool = False,
) -> PushOutcome:
    state_dir = Path(state_dir)
    workspace = Path(workspace)
    state_path = state_dir / BATCHES_FILENAME
    state = load_batches(state_path)
    if state.current_batch is not None:
        raise StateError(f"a batch is already in progress: {state.current_batch}; run resume first")

    report = run_preflight(config, device)
    if report.failures:
        raise PreflightError("; ".join(report.failures))
    serial = select_device(device, config).serial

    destination_hashes = directory_hash_set(config.destination_path)
    index = load_index(state_dir / INDEX_FILENAME)
    if dry_run:
        try:
            free_bytes = device.free_bytes(serial, config.android_path)
        except DeviceError:
            free_bytes = device.free_bytes(serial, posixpath.dirname(config.android_path))
    else:
        device.mkdir(serial, config.android_path)
        free_bytes = device.free_bytes(serial, config.android_path)
    plan = build_plan(
        config.source_path,
        destination_root=config.destination_path,
        destination_hashes=destination_hashes,
        index=index,
        free_bytes=free_bytes,
        reserve=config.reserve_android,
    )
    counts = {
        "selected_count": len(plan.selected),
        "selected_bytes": plan.total_bytes,
        "dedup_skipped": len(plan.dedup_skipped),
        "no_space_skipped": len(plan.no_space),
    }
    if dry_run:
        return PushOutcome(
            performed=False,
            batch_id=None,
            ready_at=None,
            archive_name=None,
            **counts,
        )
    if not plan.selected:
        if plan.no_space:
            smallest = min(plan.no_space, key=lambda entry: entry.size_bytes)
            raise PreflightError(
                "not enough device space: smallest pending file needs "
                f"{smallest.size_bytes} bytes, batch capacity is "
                f"{max_batch_bytes(free_bytes, config.reserve_android)} bytes"
            )
        return PushOutcome(
            performed=False,
            batch_id=None,
            ready_at=None,
            archive_name=None,
            **counts,
        )

    now = clock.now()
    batch_id = make_batch_id(now)
    archive_name = f"pixle_batch_{batch_id}.tar.gz"
    workspace.mkdir(parents=True, exist_ok=True)
    archive_path = workspace / archive_name
    batch = Batch(
        batch_id=batch_id,
        status=BatchStatus.PUSHING,
        created_at=now,
        device_dir=config.android_path,
        archive_name=archive_name,
        files=[
            BatchFile(
                rel_path=entry.rel_path,
                size_bytes=entry.size_bytes,
                sha256=entry.sha256 or "",
            )
            for entry in plan.selected
        ],
    )
    create_archive(plan, archive_path)
    try:
        start_batch(state, batch)
        save_batches(state, state_path)
        device.push(serial, archive_path, config.android_path)
        device.extract_archive(serial, config.android_path, archive_name)
        present = set(device.list_files(serial, config.android_path))
        missing = [entry.rel_path for entry in plan.selected if entry.rel_path not in present]
        if missing:
            raise StateError(
                f"extraction verification failed; {len(missing)} file(s) missing on device, "
                f"first: {missing[0]!r}"
            )
        try:
            device.remove(serial, f"{config.android_path.rstrip('/')}/{archive_name}")
        except DeviceError:
            pass
        for entry in plan.selected:
            batch.mark_pushed(entry.rel_path)
        record_push_completed(batch, clock.now(), config.wait)
        record_dedup(state, len(plan.dedup_skipped), sum(e.size_bytes for e in plan.dedup_skipped))
        save_batches(state, state_path)
    finally:
        archive_path.unlink(missing_ok=True)
    return PushOutcome(
        performed=True,
        batch_id=batch_id,
        ready_at=batch.ready_at,
        archive_name=archive_name,
        **counts,
    )
