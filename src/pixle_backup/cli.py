"""Command-line interface. All user interaction lives here."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from pixle_backup import __version__
from pixle_backup.clock import Clock, FrozenClock, SystemClock
from pixle_backup.config import Config, load_config
from pixle_backup.core.errors import (
    ConfigError,
    ExitCode,
    PixleError,
    StateError,
    WaitNotElapsedError,
)
from pixle_backup.core.lock import RunLock
from pixle_backup.core.manifest import BATCHES_FILENAME, abandon_batch, load_batches, save_batches
from pixle_backup.device.adb import AdbDevice, resolve_adb_path
from pixle_backup.device.base import Device, DeviceError, DeviceState
from pixle_backup.device.sim import DEFAULT_SERIAL, SimDevice
from pixle_backup.paths import log_dir, state_dir
from pixle_backup.pipeline.finalize import finalize_batch
from pixle_backup.pipeline.preflight import run_preflight
from pixle_backup.pipeline.push import push_batch
from pixle_backup.scheduler.base import Scheduler
from pixle_backup.scheduler.power import keep_awake


def build_device(config: Config) -> Device:
    mode = os.environ.get("PIXLE_DEVICE", "")
    if mode == "sim":
        root = Path(os.environ.get("PIXLE_SIM_ROOT") or (state_dir() / "sim"))
        device = SimDevice(root, serial=config.adb_serial or DEFAULT_SERIAL)
        _apply_sim_overrides(device)
        return device
    if mode:
        raise ConfigError(f"unknown PIXLE_DEVICE mode: {mode!r}")
    adb_path = resolve_adb_path(config.adb_path)
    return AdbDevice(adb_path, retry=config.retry, timeouts=config.timeouts)


_SIM_FAULT_KEYS = (
    "fail_next_push",
    "fail_next_extract",
    "fail_next_list",
    "fail_next_remove",
    "corrupt_write",
    "disconnect_mid_transfer",
)


def _apply_sim_overrides(device: SimDevice) -> None:
    """Apply per-invocation sim overrides for tests (PIXLE_SIM_FAULTS).

    Points at a JSON file, e.g. {"faults": {"fail_next_remove": true},
    "device_state": "offline", "attached": true, "free_space_bytes": 10,
    "battery_temp_c": 44.0}. Every key is optional; unknown keys are a
    ConfigError (exit 3). No-op when PIXLE_SIM_FAULTS is unset.
    """
    path = os.environ.get("PIXLE_SIM_FAULTS")
    if not path:
        return
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"cannot read PIXLE_SIM_FAULTS file {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("PIXLE_SIM_FAULTS file must hold a JSON object")
    allowed = {"faults", "device_state", "attached", "free_space_bytes", "battery_temp_c"}
    unknown = set(raw) - allowed
    if unknown:
        raise ConfigError(f"unknown PIXLE_SIM_FAULTS keys: {sorted(unknown)}")
    faults = raw.get("faults", {})
    if not isinstance(faults, dict):
        raise ConfigError("PIXLE_SIM_FAULTS 'faults' must be an object")
    unknown_faults = set(faults) - set(_SIM_FAULT_KEYS)
    if unknown_faults:
        raise ConfigError(f"unknown PIXLE_SIM_FAULTS fault keys: {sorted(unknown_faults)}")
    for key in _SIM_FAULT_KEYS:
        if key in faults:
            setattr(device.faults, key, bool(faults[key]))
    if "device_state" in raw:
        try:
            device.device_state = DeviceState(str(raw["device_state"]))
        except ValueError as exc:
            raise ConfigError(
                f"PIXLE_SIM_FAULTS device_state invalid: {raw['device_state']!r}"
            ) from exc
    if "attached" in raw:
        device.attached = bool(raw["attached"])
    if "free_space_bytes" in raw:
        free = raw["free_space_bytes"]
        if isinstance(free, bool) or not isinstance(free, int) or free < 0:
            raise ConfigError("PIXLE_SIM_FAULTS free_space_bytes must be an integer >= 0")
        device.free_space_bytes = free
    if "battery_temp_c" in raw:
        temp = raw["battery_temp_c"]
        if isinstance(temp, bool) or not isinstance(temp, (int, float)):
            raise ConfigError("PIXLE_SIM_FAULTS battery_temp_c must be a number")
        device.battery_temp_celsius = float(temp)


def build_scheduler() -> Scheduler:
    if os.name == "nt":
        from pixle_backup.scheduler.windows import WindowsScheduler

        return WindowsScheduler()
    from pixle_backup.scheduler.manual import ManualScheduler

    return ManualScheduler()


def build_clock() -> Clock:
    fake = os.environ.get("PIXLE_FAKE_NOW")
    if not fake:
        return SystemClock()
    if os.environ.get("PIXLE_DEVICE") != "sim":
        raise ConfigError("PIXLE_FAKE_NOW is only honored when PIXLE_DEVICE=sim")
    try:
        moment = datetime.fromisoformat(fake)
    except ValueError as exc:
        raise ConfigError(f"PIXLE_FAKE_NOW is not an ISO-8601 timestamp: {fake!r}") from exc
    if moment.tzinfo is None or moment.tzinfo.utcoffset(moment) is None:
        raise ConfigError("PIXLE_FAKE_NOW must include a timezone offset")
    return FrozenClock(moment)


def cmd_preflight(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    report = run_preflight(config, build_device(config))
    for message in report.failures:
        print_safe(f"FAIL: {message}")
    if report.failures:
        return int(ExitCode.PREFLIGHT_FAILED)
    print_safe("preflight: all checks passed")
    return int(ExitCode.SUCCESS)


def _report_push_outcome(outcome, dry_run: bool) -> bool:
    """Print a push outcome. Returns True when a real push completed."""
    if dry_run:
        if outcome.retried:
            print_safe(
                f"dry-run: would retry push of batch {outcome.batch_id} "
                f"({outcome.selected_count} file(s), {outcome.selected_bytes} bytes)"
            )
            return False
        print_safe(
            f"dry-run: would push {outcome.selected_count} file(s), "
            f"{outcome.selected_bytes} bytes"
        )
        print_safe(
            f"dry-run: {outcome.dedup_skipped} duplicate(s) skipped, "
            f"{outcome.no_space_skipped} file(s) do not fit"
        )
        return False
    if not outcome.performed:
        print_safe("nothing to push (no new files)")
        return False
    if outcome.retried:
        print_safe(
            f"retried push of batch {outcome.batch_id}: {outcome.selected_count} file(s), "
            f"{outcome.selected_bytes} bytes"
        )
    else:
        print_safe(
            f"pushed batch {outcome.batch_id}: {outcome.selected_count} file(s), "
            f"{outcome.selected_bytes} bytes"
        )
    if outcome.dedup_skipped:
        print_safe(f"dedup: {outcome.dedup_skipped} file(s) already backed up")
    if outcome.review_skipped:
        print_safe(
            f"review: {outcome.review_skipped} file(s) need a human decision "
            "(see files-to-review.json)"
        )
    if outcome.no_space_skipped:
        print_safe(f"not fitting this batch: {outcome.no_space_skipped} file(s)")
    return True


def cmd_push(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    device = build_device(config)
    workspace = Path(tempfile.mkdtemp(prefix="pixle_push_"))
    try:
        with keep_awake():
            outcome = push_batch(
                config,
                device,
                clock=build_clock(),
                state_dir=state_dir(),
                workspace=workspace,
                dry_run=args.dry_run,
            )
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
    if not _report_push_outcome(outcome, dry_run=args.dry_run):
        return int(ExitCode.SUCCESS)
    if outcome.ready_at is None:
        raise StateError("push completed without wait metadata (ready_at is missing)")
    print_safe(f"ready for resume at: {outcome.ready_at.isoformat()}")
    try:
        build_scheduler().schedule_resume(outcome.ready_at)
        if os.name == "nt":
            print_safe(
                "automatic resume scheduled (wake-capable; keep the PC logged in; "
                "it runs on wake if sleep lasted past ready_at)"
            )
    except PixleError as exc:
        print_safe(f"WARN: could not arm automatic resume: {exc}")
    print_safe("run: pixle-backup resume")
    return int(ExitCode.SUCCESS)


def cmd_status(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    clock = build_clock()
    state = load_batches(state_dir() / BATCHES_FILENAME)
    if state.current_batch is None:
        print_safe("no batch in progress")
        return int(ExitCode.SUCCESS)
    batch = state.batch(state.current_batch)
    print_safe(
        f"batch {batch.batch_id}: {batch.status}, "
        f"{len(batch.files)} file(s), {batch.size_bytes} bytes"
    )
    print_safe(f"cloud confirmed: {'yes' if batch.cloud_confirmed else 'no'}")
    now = clock.now()
    if batch.ready_at is not None:
        if now >= batch.ready_at:
            print_safe(f"wait period complete (ready at {batch.ready_at.isoformat()})")
        else:
            print_safe(
                f"ready at {batch.ready_at.isoformat()} "
                f"({batch.ready_at - now} remaining)"
            )
    device = build_device(config)
    try:
        devices = device.list_devices()
        description = ", ".join(f"{info.serial} ({info.state})" for info in devices) or "none"
    except DeviceError as exc:
        description = f"unavailable ({exc})"
    print_safe(f"device: {description}")
    try:
        armed = "yes" if build_scheduler().is_armed() else "no"
    except PixleError as exc:
        armed = f"unknown ({exc})"
    print_safe(f"resume armed: {armed}")
    return int(ExitCode.SUCCESS)


def _report_resume_outcome(outcome, dry_run: bool) -> bool:
    """Print a resume outcome. Returns True when follow-up applies."""
    if dry_run:
        print_safe(
            f"dry-run: {outcome.pending_files} file(s) pending ({outcome.pending_bytes} bytes)"
        )
        return False
    if not outcome.performed:
        print_safe("nothing to resume")
        return False
    print_safe(
        f"resumed batch {outcome.batch_id}: verified {outcome.verified_count}, "
        f"cleaned {outcome.deleted_count}"
    )
    if outcome.duplicates_moved:
        print_safe(f"duplicates moved: {outcome.duplicates_moved}")
    for message in outcome.warnings:
        print_safe(f"WARN: {message}")
    for message in outcome.failures:
        print_safe(f"FAIL: {message}")
    return True


def cmd_resume(args: argparse.Namespace) -> int:
    if args.abandon:
        return _cmd_abandon()
    config = load_config(args.config)
    try:
        with keep_awake():
            outcome = finalize_batch(
                config,
                build_device(config),
                clock=build_clock(),
                state_dir=state_dir(),
                log_dir=log_dir(),
                dry_run=args.dry_run,
                skip_wait=args.skip_wait,
                confirm_cloud=args.confirm_cloud,
            )
    except WaitNotElapsedError:
        _rearm_after_refusal()
        raise
    if not _report_resume_outcome(outcome, dry_run=args.dry_run):
        return int(ExitCode.SUCCESS)
    if outcome.failures:
        return int(ExitCode.VERIFICATION_FAILED)
    try:
        build_scheduler().cancel()
    except PixleError:
        pass
    return int(ExitCode.SUCCESS)


def _cmd_abandon() -> int:
    state_path = state_dir() / BATCHES_FILENAME
    state = load_batches(state_path)
    if state.current_batch is None:
        print_safe("nothing to abandon")
        return int(ExitCode.SUCCESS)
    batch_id = state.current_batch
    abandon_batch(state, batch_id)
    save_batches(state, state_path)
    print_safe(f"abandoned batch {batch_id}; nothing was deleted")
    print_safe("device staging files stay on the phone; the next push cleans up archives")
    try:
        build_scheduler().cancel()
    except PixleError:
        pass
    return int(ExitCode.SUCCESS)


def _rearm_after_refusal() -> None:
    """A scheduled resume that fired early re-arms itself for ready_at."""
    try:
        state = load_batches(state_dir() / BATCHES_FILENAME)
        if state.current_batch is None:
            return
        ready_at = state.batch(state.current_batch).ready_at
        if ready_at is None:
            return
        build_scheduler().schedule_resume(ready_at)
    except PixleError:
        pass


def cmd_stats(args: argparse.Namespace) -> int:
    state = load_batches(state_dir() / BATCHES_FILENAME)
    stats = state.statistics
    print_safe(f"files backed up: {stats.total_files_backed_up}")
    print_safe(f"bytes backed up: {stats.total_bytes_backed_up}")
    print_safe(f"batches completed: {stats.total_batches_completed}")
    print_safe(f"files deduplicated: {stats.total_files_deduplicated}")
    print_safe(f"bytes saved by dedup: {stats.total_bytes_saved_by_dedup}")
    return int(ExitCode.SUCCESS)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pixle-backup",
        description="Back up photos via a Pixel phone's Google Photos upload.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", type=Path, default=None, help="path to pixle.config.json")
    subcommands = parser.add_subparsers(dest="command", required=True)

    sub = subcommands.add_parser("preflight", help="check config, paths, and device readiness")
    sub.set_defaults(handler=cmd_preflight)

    sub = subcommands.add_parser("push", help="select and push the next batch")
    sub.add_argument("--dry-run", action="store_true", help="plan only; touch nothing")
    sub.set_defaults(handler=cmd_push)

    sub = subcommands.add_parser("status", help="show the current batch")
    sub.set_defaults(handler=cmd_status)

    sub = subcommands.add_parser("resume", help="copy, verify, and clean up after the wait")
    mode = sub.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="report pending work only")
    mode.add_argument(
        "--abandon",
        action="store_true",
        help="drop the current batch without deleting anything",
    )
    sub.add_argument(
        "--skip-wait",
        action="store_true",
        help="skip the wait gate (verification still runs before any delete)",
    )
    sub.add_argument(
        "--confirm-cloud",
        action="store_true",
        help="confirm the cloud copy in Google Photos; required before any delete",
    )
    sub.set_defaults(handler=cmd_resume)

    sub = subcommands.add_parser("stats", help="lifetime totals")
    sub.set_defaults(handler=cmd_stats)

    return parser


def default_args(handler) -> argparse.Namespace:
    """Namespace with parser defaults for a handler (keeps the UI in sync).

    Resolves the command by handler identity so new flags are picked up
    automatically instead of drifting in a hand-built Namespace.
    """
    parser = build_parser()
    for command in ("preflight", "push", "status", "resume", "stats"):
        args = parser.parse_args([command])
        if args.handler is handler:
            return args
    raise ValueError(f"unknown handler: {handler!r}")


def print_safe(message: str) -> None:
    """Print even when the console encoding cannot emit Unicode filenames."""
    try:
        print(message)
    except UnicodeEncodeError:
        print(message.encode("ascii", "ignore").decode("ascii"))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command in {"push", "resume"}:
            with RunLock(state_dir()):
                return args.handler(args)
        return args.handler(args)
    except PixleError as exc:
        print_safe(f"error: {exc}")
        return int(exc.exit_code)


if __name__ == "__main__":
    sys.exit(main())
