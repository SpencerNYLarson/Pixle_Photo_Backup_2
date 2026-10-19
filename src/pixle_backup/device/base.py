"""Device port: the single seam between the pipeline and the phone.

Every adapter (AdbDevice, SimDevice, fake adb, emulator) must satisfy this
Protocol; tests/contract/ is the conformance suite. Rules baked in:

- Every operation takes a timeout, with per-call overrides on top of configured
  defaults.
- ``list_files`` returns recursive file paths relative to ``dir``, POSIX
  separators; a missing directory raises, an empty one returns ``[]``.
- ``remove`` is idempotent for already-missing files and never removes
  directories.
- Device-side failures raise a ``DeviceError`` subtype (exit code 5); the
  taxonomy makes refuse-vs-proceed decisions explicit.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from pixle_backup.core.errors import ExitCode, PixleError


class DeviceState(StrEnum):
    DEVICE = "device"
    OFFLINE = "offline"
    UNAUTHORIZED = "unauthorized"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class DeviceInfo:
    serial: str
    state: DeviceState


class DeviceError(PixleError):
    """Base class for device-side failures."""

    exit_code = ExitCode.DEVICE_UNAVAILABLE


class DeviceOfflineError(DeviceError):
    """The device is present but not usable (offline, booting, ...)."""


class DeviceUnauthorizedError(DeviceError):
    """USB debugging authorization has not been granted on the device."""


class DeviceNotFoundError(DeviceError):
    """The requested serial is not attached."""


class DevicePermissionError(DeviceError):
    """The device refused an operation (permissions on the device)."""


class DeviceTimeoutError(DeviceError):
    """An operation exceeded its timeout."""


class DeviceWriteError(DeviceError):
    """A transfer or extraction failed on the device."""


class Device(Protocol):
    def list_devices(self, timeout: float | None = None) -> list[DeviceInfo]: ...

    def state(self, serial: str, timeout: float | None = None) -> DeviceState: ...

    def wait_ready(self, serial: str, timeout: float) -> None:
        """Block until the device is usable, or raise on timeout."""
        ...

    def capabilities(self, serial: str, timeout: float | None = None) -> dict[str, bool]:
        """Report which shell commands exist on the device (tar, find, ...)."""
        ...

    def free_bytes(self, serial: str, path: str, timeout: float | None = None) -> int: ...

    def mkdir(self, serial: str, path: str, timeout: float | None = None) -> None: ...

    def push(
        self, serial: str, local_file: Path, remote_dir: str, timeout: float | None = None
    ) -> str:
        """Copy local_file into remote_dir; returns the remote file path."""
        ...

    def extract_archive(
        self, serial: str, dir: str, archive: str, timeout: float | None = None
    ) -> None:
        """Extract archive (a file name inside dir) into dir."""
        ...

    def list_files(self, serial: str, dir: str, timeout: float | None = None) -> list[str]: ...

    def remove(self, serial: str, path: str, timeout: float | None = None) -> None: ...

    def prune_empty_dirs(self, serial: str, dir: str, timeout: float | None = None) -> None:
        """Remove empty subdirectories of dir (bottom-up); dir itself stays."""
        ...

    def trigger_media_scan(
        self, serial: str, dir: str, timeout: float | None = None
    ) -> None:
        """Ask the device to index dir so backup apps see new files."""
        ...

    def battery_temp_c(self, serial: str, timeout: float | None = None) -> float | None:
        """Battery temperature in Celsius, or None when it cannot be read."""
        ...


def remote_join(dir_path: str, name: str) -> str:
    """Join a device directory and entry name with POSIX separators."""
    return f"{dir_path.rstrip('/')}/{name}"


def best_effort_remove(device: Device, serial: str, path: str) -> None:
    """Remove a device path, ignoring any device-side failure."""
    try:
        device.remove(serial, path)
    except DeviceError:
        pass
