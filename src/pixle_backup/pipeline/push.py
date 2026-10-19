"""Push pipeline: scan source, select a small batch, transfer, record.

Files go straight onto the device with their source-relative layout preserved
(no archive): photos and videos are already compressed, so gzipping them only
burns CPU and forces the batch to fit twice. After the transfer a media-scan
broadcast tells the device to index the new files, otherwise backup apps may
never notice them.

Selection is capped by device space *and* by the batch policy (default 200
files / 500 MB): small resumable bites survive interruptions and keep the
Pixel's small storage usable. One oversized file that fits on the device
anyway runs alone so large videos are never stuck. Files Google Photos can
never back up (over the size caps, unknown type) are recorded in the review
file instead of silently skipped: oversize files stay in the source,
everything else still flows to the PC destination copy.
"""

from __future__ import annotations

import posixpath
import secrets
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pixle_backup.clock import Clock
from pixle_backup.config import BatchPolicy, Config, ReservePolicy
from pixle_backup.core.dedup import directory_hash_set, extract_secondary_key
from pixle_backup.core.errors import PathGuardError, PreflightError, StateError
from pixle_backup.core.hashing import sha256_file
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
from pixle_backup.core.models import Batch, BatchesState, BatchFile, BatchStatus, DestinationIndex
from pixle_backup.core.pathguard import (
    is_safe_rel_path,
    normalize_rel_path,
    resolve_under,
    resolve_under_fuzzy,
)
from pixle_backup.core.review import REVIEW_FILENAME, ReviewEntry, append_review_entries
from pixle_backup.device.base import Device, DeviceError, best_effort_remove, remote_join
from pixle_backup.pipeline.preflight import run_preflight, select_device

EXCLUDE_NAMES = {"Thumbs.db", "desktop.ini"}
EXCLUDE_SUFFIXES = {".tmp", ".temp", ".json"}
# Takeout hook (disabled): ".json" is excluded above so Takeout metadata
# sidecars never reach the device. Unpacking Takeout ZIPs and restoring dates
# from that JSON lands here when the Takeout workflow is enabled.

PHOTO_EXTENSIONS = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".heic",
        ".heif",
        ".png",
        ".webp",
        ".gif",
        ".avif",
        ".dng",
        ".nef",
        ".nrw",
        ".cr2",
        ".cr3",
        ".arw",
        ".srf",
        ".sr2",
        ".rw2",
        ".orf",
        ".raf",
        ".rwl",
    }
)
VIDEO_EXTENSIONS = frozenset(
    {
        ".mpg",
        ".mod",
        ".mmv",
        ".tod",
        ".wmv",
        ".asf",
        ".avi",
        ".divx",
        ".mov",
        ".m4v",
        ".3gp",
        ".3g2",
        ".mp4",
        ".m2t",
        ".m2ts",
        ".mts",
        ".mkv",
    }
)
PHOTO_MAX_BYTES = 200 * 1024**2
VIDEO_MAX_BYTES = 10 * 1024**3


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
    review_skipped: list[ReviewEntry] = field(default_factory=list)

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
    review_skipped: int
    ready_at: datetime | None
    archive_name: str | None
    retried: bool = False


def max_batch_bytes(free_bytes: int, policy: ReservePolicy) -> int:
    return max(0, free_bytes - policy.reserve_for(free_bytes))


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


def classify_for_photos(rel_path: str, size_bytes: int) -> str | None:
    """Return a review reason when Photos can never back this file up, else None."""
    suffix = Path(rel_path).suffix.lower()
    if suffix in VIDEO_EXTENSIONS:
        if size_bytes > VIDEO_MAX_BYTES:
            return f"video over Photos 10 GB cap ({size_bytes} bytes)"
        return None
    if suffix in PHOTO_EXTENSIONS:
        if size_bytes > PHOTO_MAX_BYTES:
            return f"photo over Photos 200 MB cap ({size_bytes} bytes)"
        return None
    return f"unsupported type for Google Photos ({suffix or 'no extension'})"


def build_plan(
    source_root: Path,
    *,
    destination_root: Path,
    destination_hashes: set[str],
    index: DestinationIndex,
    free_bytes: int,
    reserve: ReservePolicy,
    batch: BatchPolicy,
) -> Plan:
    device_capacity = max_batch_bytes(free_bytes, reserve)
    capacity = min(device_capacity, batch.max_bytes)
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
        reason = classify_for_photos(rel_path, size)
        if reason is not None and (
            size > device_capacity
            or size > batch.max_bytes
            or not reason.startswith("unsupported type")
        ):
            # Oversize files can never upload: leave them in the source and
            # record them for review instead of retrying forever.
            plan.review_skipped.append(ReviewEntry(rel_path, reason))
            continue
        if reason is not None:
            plan.review_skipped.append(ReviewEntry(rel_path, reason))
        skip, digest = _dedup_skip(
            rel_path,
            path,
            size,
            destination_root=destination_root,
            destination_hashes=destination_hashes,
            index=index,
        )
        if skip is not None:
            plan.dedup_skipped.append(skip)
            continue
        entry = PlanFile(rel_path, path, size, digest)
        if len(plan.selected) >= batch.max_files or used + size > capacity:
            plan.no_space.append(entry)
            continue
        plan.selected.append(entry)
        used += size
    if not plan.selected and plan.no_space:
        # A single file that fits on the device runs alone even when it
        # exceeds the per-batch byte cap, so large videos are never stuck.
        smallest = min(plan.no_space, key=lambda entry: entry.size_bytes)
        if smallest.size_bytes <= device_capacity:
            plan.no_space.remove(smallest)
            plan.selected.append(smallest)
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


def _plan_counts(plan: Plan) -> dict[str, int]:
    """Shared selected/dedup/no-space/review counters for PushOutcome."""
    return {
        "selected_count": len(plan.selected),
        "selected_bytes": plan.total_bytes,
        "dedup_skipped": len(plan.dedup_skipped),
        "no_space_skipped": len(plan.no_space),
        "review_skipped": len(plan.review_skipped),
    }


def _dedup_skip(
    rel_path: str,
    path: Path,
    size: int,
    *,
    destination_root: Path,
    destination_hashes: set[str],
    index: DestinationIndex,
) -> tuple[PlanFile | None, str | None]:
    """Return (skip_entry, digest): skip_entry set when already backed up.

    Secondary EXIF key first (existence check), then SHA-256 hash. Digest is
    returned so the caller can reuse it without re-hashing.
    """
    secondary = extract_secondary_key(path)
    if secondary and secondary in index.by_secondary:
        if _destination_holds(destination_root, index.by_secondary[secondary]):
            return PlanFile(rel_path, path, size), None
    digest = sha256_file(path)
    if digest in destination_hashes:
        return PlanFile(rel_path, path, size, digest), digest
    return None, digest


def _push_direct_verify(
    device: Device,
    serial: str,
    android_path: str,
    selected: list[PlanFile],
) -> None:
    """Push each file into its staging subdir and verify all landed.

    ``selected`` source paths must already carry normalized basenames (see
    :func:`_stage_for_push`): the device names the remote file after the local
    basename, so pushing the raw source would mangle NFD names on device.
    """
    for entry in selected:
        parent = posixpath.dirname(entry.rel_path)
        remote_dir = android_path if not parent else remote_join(android_path, parent)
        if parent:
            device.mkdir(serial, remote_dir)
        device.push(serial, entry.source_path, remote_dir)
    present = set(device.list_files(serial, android_path))
    missing = [entry.rel_path for entry in selected if entry.rel_path not in present]
    if missing:
        raise StateError(
            f"transfer verification failed; {len(missing)} file(s) missing on device, "
            f"first: {missing[0]!r}"
        )
    device.trigger_media_scan(serial, android_path)


def _stage_for_push(workspace: Path, selected: list[PlanFile]) -> list[PlanFile]:
    """Copy sources into the workspace under their normalized rel_paths."""
    staged: list[PlanFile] = []
    for entry in selected:
        target = Path(workspace) / "staged" / entry.rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(entry.source_path, target)
        staged.append(PlanFile(entry.rel_path, target, entry.size_bytes, entry.sha256))
    return staged


def make_batch_id(now: datetime) -> str:
    return f"b{now:%Y%m%d_%H%M%S}_{secrets.token_hex(4)}"


def _check_device_heat(config: Config, device: Device, serial: str) -> None:
    """Refuse a new push when the battery is already in the hot zone."""
    try:
        temp = device.battery_temp_c(serial)
    except DeviceError:
        return
    if temp is not None and temp >= config.thermal.block_start_c:
        raise PreflightError(
            f"device battery is hot ({temp:.1f}C >= {config.thermal.block_start_c:.0f}C); "
            "let it cool before pushing"
        )


def _record_review(state_dir: Path, plan: Plan) -> None:
    if plan.review_skipped:
        append_review_entries(state_dir / REVIEW_FILENAME, plan.review_skipped)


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
    stale: Batch | None = None
    if state.current_batch is not None:
        current = state.batch(state.current_batch)
        if current.status is not BatchStatus.PUSHING:
            raise StateError(
                f"a batch is already in progress: {state.current_batch}; run resume first"
            )
        stale = current

    report = run_preflight(config, device)
    report.ensure_ok()
    serial = select_device(device, config).serial

    if stale is not None:
        return _retry_push(
            config,
            device,
            clock=clock,
            state=state,
            state_path=state_path,
            batch=stale,
            serial=serial,
            workspace=workspace,
            dry_run=dry_run,
        )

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
        batch=config.batch,
    )
    counts = _plan_counts(plan)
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
        _record_review(state_dir, plan)
        return PushOutcome(
            performed=False,
            batch_id=None,
            ready_at=None,
            archive_name=None,
            **counts,
        )
    _check_device_heat(config, device, serial)

    now = clock.now()
    batch_id = make_batch_id(now)
    batch = Batch(
        batch_id=batch_id,
        status=BatchStatus.PUSHING,
        created_at=now,
        device_dir=config.android_path,
        archive_name="",
        files=[
            BatchFile(
                rel_path=entry.rel_path,
                size_bytes=entry.size_bytes,
                sha256=entry.sha256 or "",
            )
            for entry in plan.selected
        ],
    )
    start_batch(state, batch)
    save_batches(state, state_path)
    _push_direct_verify(
        device,
        serial,
        config.android_path,
        _stage_for_push(workspace, plan.selected),
    )
    for entry in plan.selected:
        batch.mark_pushed(entry.rel_path)
    record_push_completed(batch, clock.now(), config.wait)
    record_dedup(state, len(plan.dedup_skipped), sum(e.size_bytes for e in plan.dedup_skipped))
    save_batches(state, state_path)
    _record_review(state_dir, plan)
    return PushOutcome(
        performed=True,
        batch_id=batch_id,
        ready_at=batch.ready_at,
        archive_name="",
        **counts,
    )


def _retry_push(
    config: Config,
    device: Device,
    *,
    clock: Clock,
    state: BatchesState,
    state_path: Path,
    batch: Batch,
    serial: str,
    workspace: Path,
    dry_run: bool,
) -> PushOutcome:
    """Re-run the transfer for a batch that failed while pushing.

    Files are pushed directly again from the batch's recorded list; a source
    file that is gone refuses the retry (``resume --abandon`` drops the batch
    instead). Entry hashes are refreshed so the batch always describes exactly
    what was pushed.
    """
    selected: list[PlanFile] = []
    for entry in batch.files:
        source = resolve_under_fuzzy(config.source_path, entry.rel_path)
        if not source.is_file():
            raise StateError(
                f"cannot retry push: source file missing: {entry.rel_path!r}; "
                "run 'pixle-backup resume --abandon' to drop the batch"
            )
        size = source.stat().st_size
        selected.append(PlanFile(entry.rel_path, source, size, sha256_file(source)))
    counts = {
        **_plan_counts(Plan(selected=selected)),
        "dedup_skipped": 0,
        "no_space_skipped": 0,
        "review_skipped": 0,
    }
    if dry_run:
        return PushOutcome(
            performed=False,
            batch_id=batch.batch_id,
            ready_at=batch.ready_at,
            archive_name=batch.archive_name,
            retried=True,
            **counts,
        )
    _check_device_heat(config, device, serial)
    for item in selected:
        entry = batch.file(item.rel_path)
        entry.size_bytes = item.size_bytes
        entry.sha256 = item.sha256 or ""
    device.mkdir(serial, config.android_path)
    if batch.archive_name:
        best_effort_remove(device, serial, remote_join(config.android_path, batch.archive_name))
    _push_direct_verify(
        device, serial, config.android_path, _stage_for_push(workspace, selected)
    )
    for entry in batch.files:
        batch.mark_pushed(entry.rel_path)
    record_push_completed(batch, clock.now(), config.wait)
    save_batches(state, state_path)
    return PushOutcome(
        performed=True,
        batch_id=batch.batch_id,
        ready_at=batch.ready_at,
        archive_name=batch.archive_name,
        retried=True,
        **counts,
    )
