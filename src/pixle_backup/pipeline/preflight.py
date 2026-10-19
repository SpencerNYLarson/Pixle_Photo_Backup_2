"""Preflight checks: local paths and device readiness, as findings not exceptions."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from pixle_backup.config import Config
from pixle_backup.core.errors import PreflightError
from pixle_backup.device.base import (
    Device,
    DeviceError,
    DeviceInfo,
    DeviceNotFoundError,
    DeviceOfflineError,
    DeviceState,
)


@dataclass
class PreflightReport:
    failures: list[str] = field(default_factory=list)
    device_error: DeviceError | None = None

    def raise_for_failures(self) -> None:
        """Raise the right error type for the collected failures (exit 3 or 5)."""
        message = "; ".join(self.failures)
        if self.device_error is not None:
            raise type(self.device_error)(message)
        raise PreflightError(message)

    def ensure_ok(self) -> None:
        """Raise for collected failures; no-op when the report is clean."""
        if self.failures:
            self.raise_for_failures()


def select_device(device: Device, config: Config) -> DeviceInfo:
    """Pick the target device: configured serial, or exactly one attached.

    Device-selection failures are typed DeviceErrors (exit 5): the phone is
    missing, offline, or ambiguous.
    """
    try:
        devices = device.list_devices()
    except DeviceError as exc:
        raise DeviceNotFoundError(f"cannot list devices: {exc}") from exc
    if config.adb_serial:
        matches = [info for info in devices if info.serial == config.adb_serial]
        if not matches:
            raise DeviceNotFoundError(f"configured device not connected: {config.adb_serial}")
        target = matches[0]
    else:
        if not devices:
            raise DeviceNotFoundError("no device connected")
        if len(devices) > 1:
            serials = ", ".join(info.serial for info in devices)
            raise DeviceError(f"multiple devices connected ({serials}); set adbSerial")
        target = devices[0]
    if target.state is not DeviceState.DEVICE:
        raise DeviceOfflineError(f"device not ready: {target.serial} is {target.state}")
    return target


def _nearest_existing_ancestor(path: Path) -> Path:
    """Walk up until an existing path is found (or the root)."""
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    return probe


def run_preflight(config: Config, device: Device) -> PreflightReport:
    report = PreflightReport()
    if not config.source_path.is_dir():
        report.failures.append(f"source folder not found: {config.source_path}")
    probe = _nearest_existing_ancestor(config.destination_path)
    if not probe.is_dir():
        report.failures.append(f"destination path is not a directory: {probe}")
    elif not os.access(probe, os.W_OK):
        report.failures.append(f"destination path is not writable: {probe}")
    else:
        report.failures.extend(_destination_space_failures(config, probe))
    try:
        info = select_device(device, config)
    except DeviceError as exc:
        report.failures.append(str(exc))
        report.device_error = exc
        return report
    try:
        capabilities = device.capabilities(info.serial)
    except DeviceError as exc:
        report.failures.append(f"capability check failed: {exc}")
        report.device_error = exc
        return report
    missing = sorted(name for name, present in capabilities.items() if not present)
    if missing:
        report.failures.append(f"device is missing commands: {', '.join(missing)}")
    return report


def destination_free_bytes(destination: Path) -> int | None:
    """Free bytes on the destination drive, or None when it cannot be read."""
    probe = _nearest_existing_ancestor(destination)
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def _destination_space_failures(config: Config, probe: Path) -> list[str]:
    free = destination_free_bytes(probe)
    if free is None:
        return []
    reserve = config.reserve_windows.reserve_for(free)
    if free < reserve:
        return [
            f"destination drive is low on space: {free} bytes free, "
            f"reserve policy keeps {reserve} bytes"
        ]
    return []
