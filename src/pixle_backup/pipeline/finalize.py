"""Finalize pipeline: wait gate, heat gate, copy+verify, cloud gate, cleanup, complete.

Resume is idempotent and reconciles from real state:

- A file already ``destination_verified`` skips the copy, but its destination
  copy is re-hashed before any delete: deletion is authorized only by a hash
  check that ran in this process, never by a stale flag alone.
- The source is compared to the hash recorded at push time; a source that
  changed since the push is never deleted (the batch artifact is not the file
  on disk anymore).
- A file already ``remote_deleted`` skips the device delete.
- A device file absent at resume is reconciled as remotely deleted (a crash
  after ``rm``, a timed-out ``rm`` that executed, or a manual delete), not
  treated as an error.
- Per-file flags are saved after every file, so a crash between the remote and
  local delete is reconciled by a re-run.
- Per-file failures (copy/verify/delete) leave the batch ``finalizing`` and are
  retried by the next resume; ``resume --abandon`` drops a batch that cannot be
  completed without deleting anything.
- Nothing is deleted until the human confirms the cloud copy
  (``resume --confirm-cloud`` after checking Google Photos). The timer alone
  never authorizes a delete.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from pixle_backup.clock import Clock
from pixle_backup.config import Config
from pixle_backup.core.audit import append_audit
from pixle_backup.core.dedup import extract_secondary_key
from pixle_backup.core.errors import PreflightError, StateError, WaitNotElapsedError
from pixle_backup.core.hashing import sha256_file
from pixle_backup.core.manifest import (
    BATCHES_FILENAME,
    INDEX_FILENAME,
    begin_finalize,
    complete_batch,
    load_batches,
    load_index,
    record_index_entries,
    save_batches,
    save_index,
)
from pixle_backup.core.models import Batch, BatchStatus
from pixle_backup.core.pathguard import resolve_under_fuzzy
from pixle_backup.core.verify import copy_verify, verify_destination_copy
from pixle_backup.core.wait import can_finalize
from pixle_backup.device.base import Device, DeviceError, best_effort_remove, remote_join
from pixle_backup.pipeline.preflight import destination_free_bytes, run_preflight, select_device


@dataclass
class FinalizeOutcome:
    performed: bool
    batch_id: str | None
    verified_count: int = 0
    deleted_count: int = 0
    duplicates_moved: int = 0
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    pending_files: int = 0
    pending_bytes: int = 0


def _check_wait(batch: Batch, now, skip_wait: bool) -> None:
    """Enforce the wait gate and metadata presence before any mutation."""
    if batch.ready_at is None or batch.push_completed_at is None:
        raise StateError(
            "batch is missing wait metadata (push_completed_at/ready_at); refusing to finalize"
        )
    if not skip_wait and not can_finalize(now, batch.ready_at):
        remaining = batch.ready_at - now
        raise WaitNotElapsedError(
            f"wait period not elapsed: ready at {batch.ready_at.isoformat()}"
            f" ({remaining} remaining)"
        )


def _check_device_cool(config: Config, device: Device, serial: str) -> None:
    """Pause the resume when the battery is in the hot zone (exit 4, no mutations)."""
    try:
        temp = device.battery_temp_c(serial)
    except DeviceError:
        return
    if temp is not None and temp >= config.thermal.pause_c:
        raise WaitNotElapsedError(
            f"device battery is hot ({temp:.1f}C >= {config.thermal.pause_c:.0f}C); "
            f"pausing for cooling, resumes below {config.thermal.resume_c:.0f}C"
        )


def _ensure_destination_space(config: Config, batch: Batch) -> None:
    """Refuse before copying when the destination cannot hold pending files."""
    pending_bytes = sum(entry.size_bytes for entry in _pending_entries(batch))
    free = destination_free_bytes(config.destination_path)
    if free is not None:
        reserve = config.reserve_windows.reserve_for(free)
        if free < pending_bytes + reserve:
            raise PreflightError(
                f"destination drive is low on space: {pending_bytes} bytes to copy "
                f"plus a {reserve}-byte reserve, {free} bytes free"
            )


def _copy_and_verify(config: Config, batch: Batch) -> set[str]:
    """Copy+verify every unverified file; returns rel_paths verified this run."""
    verified_now: set[str] = set()
    for entry in batch.files:
        if entry.destination_verified:
            continue
        result = copy_verify(
            config.source_path,
            config.destination_path,
            entry.rel_path,
            expected_sha256=entry.sha256 or None,
        )
        if result.verified:
            entry.duplicate = result.duplicate
            batch.mark_verified(entry.rel_path)
            verified_now.add(entry.rel_path)
        else:
            batch.mark_error(entry.rel_path, result.error or "verification failed")
    return verified_now


def _update_secondary_index(config: Config, state_dir: Path, batch: Batch) -> None:
    """Record EXIF secondary keys for verified files (best-effort index)."""
    index = load_index(state_dir / INDEX_FILENAME)
    entries = []
    for entry in batch.files:
        if not entry.destination_verified:
            continue
        source = resolve_under_fuzzy(config.source_path, entry.rel_path)
        secondary = extract_secondary_key(source) if source.is_file() else None
        if secondary:
            entries.append((secondary, entry.rel_path))
    if entries:
        record_index_entries(index, entries)
    save_index(index, state_dir / INDEX_FILENAME)


def finalize_batch(
    config: Config,
    device: Device,
    *,
    clock: Clock,
    state_dir: Path,
    log_dir: Path,
    dry_run: bool = False,
    skip_wait: bool = False,
    confirm_cloud: bool = False,
) -> FinalizeOutcome:
    state_dir = Path(state_dir)
    state_path = state_dir / BATCHES_FILENAME
    state = load_batches(state_path)
    if state.current_batch is None:
        return FinalizeOutcome(performed=False, batch_id=None)
    batch = state.batch(state.current_batch)
    if batch.status is BatchStatus.COMPLETE:
        raise StateError(f"state inconsistency: current batch {batch.batch_id} is already complete")

    now = clock.now()
    _check_wait(batch, now, skip_wait)

    report = run_preflight(config, device)
    report.ensure_ok()
    serial = select_device(device, config).serial

    if dry_run:
        pending = _pending_entries(batch)
        return FinalizeOutcome(
            performed=False,
            batch_id=batch.batch_id,
            pending_files=len(pending),
            pending_bytes=sum(entry.size_bytes for entry in pending),
        )

    _ensure_destination_space(config, batch)
    _check_device_cool(config, device, serial)

    listing = set(device.list_files(serial, config.android_path))
    if batch.archive_name in listing:
        best_effort_remove(device, serial, _remote_path(config, batch.archive_name))
        listing.discard(batch.archive_name)

    if batch.status is BatchStatus.PUSHED:
        begin_finalize(batch)
        save_batches(state, state_path)

    verified_now = _copy_and_verify(config, batch)
    save_batches(state, state_path)

    _update_secondary_index(config, state_dir, batch)

    if confirm_cloud and not batch.cloud_confirmed:
        batch.cloud_confirmed = True
    if not batch.cloud_confirmed:
        # The timer elapsed and the PC copy verified, but nobody has seen the
        # cloud copy yet. Deleting now would trust the timer; hold the batch
        # in finalizing until the human confirms Google Photos has the files.
        save_batches(state, state_path)
        return FinalizeOutcome(
            performed=True,
            batch_id=batch.batch_id,
            verified_count=len(verified_now),
            failures=[
                "cloud backup not confirmed: open Google Photos, check this "
                "batch is backed up, then run 'pixle-backup resume --confirm-cloud'"
            ],
        )
    save_batches(state, state_path)

    warnings: list[str] = []
    duplicates_moved = 0
    absent = {
        entry.rel_path
        for entry in batch.files
        if not entry.remote_deleted and entry.rel_path not in listing
    }
    for entry in batch.files:
        if entry.local_deleted or not entry.destination_verified:
            continue
        local = resolve_under_fuzzy(config.source_path, entry.rel_path)
        local_changed = False
        if entry.rel_path not in verified_now:
            problem = verify_destination_copy(
                config.destination_path, entry.rel_path, entry.sha256
            )
            if problem:
                batch.mark_error(entry.rel_path, problem)
                save_batches(state, state_path)
                continue
            if local.is_file():
                try:
                    local_changed = sha256_file(local) != entry.sha256
                except OSError as exc:
                    batch.mark_error(entry.rel_path, f"cannot hash source: {exc}")
                    save_batches(state, state_path)
                    continue
        remote_gone = _delete_remote(
            device, serial, config, batch, entry, absent, log_dir, now, state, state_path
        )
        if remote_gone:
            continue
        if local_changed:
            warnings.append(f"{entry.rel_path}: source changed since push; local copy kept")
            save_batches(state, state_path)
            continue
        stop, moved = _delete_local(config, batch, entry, local, log_dir, now)
        if moved:
            duplicates_moved += 1
        if stop:
            save_batches(state, state_path)
            continue
        save_batches(state, state_path)

    try:
        device.prune_empty_dirs(serial, config.android_path)
    except DeviceError as exc:
        warnings.append(f"device prune failed: {exc}")

    failures = [
        f"{entry.rel_path}: {entry.error}" for entry in batch.files if entry.error is not None
    ]
    if not failures:
        complete_batch(state, batch)
    save_batches(state, state_path)

    deleted = sum(1 for entry in batch.files if entry.local_deleted and entry.remote_deleted)
    return FinalizeOutcome(
        performed=True,
        batch_id=batch.batch_id,
        verified_count=len(verified_now),
        deleted_count=deleted,
        duplicates_moved=duplicates_moved,
        failures=failures,
        warnings=warnings,
    )


def _remote_path(config: Config, rel_path: str) -> str:
    return remote_join(config.android_path, rel_path)


def _delete_remote(
    device: Device,
    serial: str,
    config: Config,
    batch: Batch,
    entry,
    absent: set[str],
    log_dir: Path,
    now,
    state,
    state_path: Path,
) -> bool:
    """Ensure the device copy is gone. Returns True when the caller should continue."""
    if entry.rel_path in absent:
        # The device copy is gone (crash after rm, a timed-out rm that
        # actually executed, or a manual delete): reconcile as deleted.
        batch.mark_remote_deleted(entry.rel_path)
        save_batches(state, state_path)
        return False
    if entry.remote_deleted:
        return False
    try:
        device.remove(serial, _remote_path(config, entry.rel_path))
        batch.mark_remote_deleted(entry.rel_path)
        append_audit(
            log_dir,
            when=now,
            batch=batch.batch_id,
            path=entry.rel_path,
            scope="remote",
            result="deleted",
        )
    except DeviceError as exc:
        batch.mark_error(entry.rel_path, f"remote delete failed: {exc}")
        append_audit(
            log_dir,
            when=now,
            batch=batch.batch_id,
            path=entry.rel_path,
            scope="remote",
            result="failed",
        )
        save_batches(state, state_path)
        return True
    return False


def _delete_local(
    config: Config,
    batch: Batch,
    entry,
    local: Path,
    log_dir: Path,
    now,
) -> tuple[bool, bool]:
    """Delete or move the local source. Returns (continue_loop, moved)."""
    try:
        if local.exists():
            if entry.duplicate:
                duplicates_dir = config.source_path.parent / "duplicates"
                target = duplicates_dir / Path(entry.rel_path)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(local), str(target))
                append_audit(
                    log_dir,
                    when=now,
                    batch=batch.batch_id,
                    path=entry.rel_path,
                    scope="local",
                    result="moved",
                )
                batch.mark_local_deleted(entry.rel_path)
                return False, True
            local.unlink()
            append_audit(
                log_dir,
                when=now,
                batch=batch.batch_id,
                path=entry.rel_path,
                scope="local",
                result="deleted",
            )
        batch.mark_local_deleted(entry.rel_path)
    except OSError as exc:
        batch.mark_error(entry.rel_path, f"local delete failed: {exc}")
        append_audit(
            log_dir,
            when=now,
            batch=batch.batch_id,
            path=entry.rel_path,
            scope="local",
            result="failed",
        )
        return True, False
    return False, False


def _pending_entries(batch: Batch) -> list:
    """Files still needing copy/verify: neither verified nor locally deleted."""
    return [
        entry
        for entry in batch.files
        if not entry.destination_verified and not entry.local_deleted
    ]
