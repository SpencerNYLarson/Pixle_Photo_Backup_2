"""Preflight checks: local paths and device readiness, as findings not exceptions."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from pixle_backup.config import Config
from pixle_backup.core.errors import PreflightError
from pixle_backup.device.base import Device, DeviceError, DeviceInfo, DeviceState


@dataclass
class PreflightReport:
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def select_device(device: Device, config: Config) -> DeviceInfo:
    """Pick the target device: configured serial, or exactly one attached."""
    try:
        devices = device.list_devices()
    except DeviceError as exc:
        raise PreflightError(f"cannot list devices: {exc}") from exc
    if config.adb_serial:
        matches = [info for info in devices if info.serial == config.adb_serial]
        if not matches:
            raise PreflightError(f"configured device not connected: {config.adb_serial}")
        target = matches[0]
    else:
        if not devices:
            raise PreflightError("no device connected")
        if len(devices) > 1:
            serials = ", ".join(info.serial for info in devices)
            raise PreflightError(f"multiple devices connected ({serials}); set adbSerial")
        target = devices[0]
    if target.state is not DeviceState.DEVICE:
        raise PreflightError(f"device not ready: {target.serial} is {target.state}")
    return target


def run_preflight(config: Config, device: Device) -> PreflightReport:
    report = PreflightReport()
    if not config.source_path.is_dir():
        report.failures.append(f"source folder not found: {config.source_path}")
    probe = config.destination_path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    if not probe.is_dir():
        report.failures.append(f"destination path is not a directory: {probe}")
    elif not os.access(probe, os.W_OK):
        report.failures.append(f"destination path is not writable: {probe}")
    try:
        info = select_device(device, config)
    except PreflightError as exc:
        report.failures.append(str(exc))
        return report
    try:
        capabilities = device.capabilities(info.serial)
    except DeviceError as exc:
        report.failures.append(f"capability check failed: {exc}")
        return report
    missing = sorted(name for name, present in capabilities.items() if not present)
    if missing:
        report.failures.append(f"device is missing commands: {', '.join(missing)}")
    return report
