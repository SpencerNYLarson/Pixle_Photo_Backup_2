"""SimDevice: a directory-backed Device for tests. No sleeping, no adb.

The sim maps device paths onto a real directory (``/sdcard/x`` -> ``root/sdcard/x``),
so tar extraction, hashing, and file contents are genuinely exercised. Faults
are injected through ``SimFaults``; every knob fires once and resets itself.
"""

from __future__ import annotations

import tarfile
from dataclasses import dataclass
from pathlib import Path

from pixle_backup.core.pathguard import validate_device_path
from pixle_backup.device.base import (
    DeviceError,
    DeviceInfo,
    DeviceNotFoundError,
    DeviceOfflineError,
    DeviceState,
    DeviceUnauthorizedError,
    DeviceWriteError,
)

DEFAULT_SERIAL = "SIM0001"
DEFAULT_FREE_BYTES = 100 * 1024**3
DEFAULT_CAPABILITIES = {"find": True, "rm": True, "df": True, "mkdir": True, "am": True}


@dataclass
class SimFaults:
    fail_next_push: bool = False
    fail_next_extract: bool = False
    fail_next_list: bool = False
    fail_next_remove: bool = False
    corrupt_write: bool = False
    disconnect_mid_transfer: bool = False


class SimDevice:
    def __init__(
        self,
        root: Path,
        *,
        serial: str = DEFAULT_SERIAL,
        attached: bool = True,
        device_state: DeviceState = DeviceState.DEVICE,
        free_space_bytes: int = DEFAULT_FREE_BYTES,
        capabilities: dict[str, bool] | None = None,
        faults: SimFaults | None = None,
        battery_temp_c: float | None = 30.0,
    ) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.serial = serial
        self.attached = attached
        self.device_state = device_state
        self.free_space_bytes = free_space_bytes
        self.capabilities_map = dict(
            DEFAULT_CAPABILITIES if capabilities is None else capabilities
        )
        self.faults = faults or SimFaults()
        self.battery_temp_celsius = battery_temp_c
        self.scanned_dirs: list[str] = []

    def list_devices(self, timeout: float | None = None) -> list[DeviceInfo]:
        if not self.attached:
            return []
        return [DeviceInfo(serial=self.serial, state=self.device_state)]

    def state(self, serial: str, timeout: float | None = None) -> DeviceState:
        self._require_serial(serial)
        if not self.attached:
            raise DeviceNotFoundError(f"device not found: {serial}")
        return self.device_state

    def wait_ready(self, serial: str, timeout: float) -> None:
        self._require_serial(serial)
        self._require_online()

    def capabilities(self, serial: str, timeout: float | None = None) -> dict[str, bool]:
        self._require_online()
        return dict(self.capabilities_map)

    def free_bytes(self, serial: str, path: str, timeout: float | None = None) -> int:
        self._require_online()
        validate_device_path(path)
        return self.free_space_bytes

    def mkdir(self, serial: str, path: str, timeout: float | None = None) -> None:
        self._require_online()
        self._local(path).mkdir(parents=True, exist_ok=True)

    def push(
        self, serial: str, local_file: Path, remote_dir: str, timeout: float | None = None
    ) -> str:
        self._require_online()
        if self._take_fault("fail_next_push"):
            raise DeviceWriteError("simulated push failure")
        source = Path(local_file)
        destination_dir = self._local(remote_dir)
        if not destination_dir.is_dir():
            raise DeviceWriteError(f"remote directory not found: {remote_dir}")
        data = source.read_bytes()
        destination = destination_dir / source.name
        if self._take_fault("disconnect_mid_transfer"):
            destination.write_bytes(data[: max(1, len(data) // 2)])
            self.device_state = DeviceState.OFFLINE
            raise DeviceOfflineError(f"device disconnected during push of {source.name!r}")
        if self._take_fault("corrupt_write"):
            data = b"\x00" + data[1:] if data else b"\x00"
        destination.write_bytes(data)
        return remote_dir.rstrip("/") + "/" + source.name

    def extract_archive(
        self, serial: str, dir: str, archive: str, timeout: float | None = None
    ) -> None:
        self._require_online()
        if self._take_fault("fail_next_extract"):
            raise DeviceWriteError("simulated extract failure")
        target_dir = self._local(dir)
        archive_path = target_dir / archive
        if not archive_path.is_file():
            raise DeviceError(f"archive not found on device: {dir.rstrip('/')}/{archive}")
        with tarfile.open(archive_path) as bundle:
            bundle.extractall(target_dir, filter="data")

    def list_files(self, serial: str, dir: str, timeout: float | None = None) -> list[str]:
        self._require_online()
        if self._take_fault("fail_next_list"):
            raise DeviceError("simulated list failure")
        base = self._local(dir)
        if not base.is_dir():
            raise DeviceError(f"directory not found on device: {dir}")
        return sorted(
            path.relative_to(base).as_posix() for path in base.rglob("*") if path.is_file()
        )

    def remove(self, serial: str, path: str, timeout: float | None = None) -> None:
        self._require_online()
        if self._take_fault("fail_next_remove"):
            raise DeviceError("simulated remove failure")
        target = self._local(path)
        if not target.exists():
            return
        if target.is_dir():
            raise DeviceError(f"remove targets a directory, refusing: {path}")
        target.unlink()

    def prune_empty_dirs(self, serial: str, dir: str, timeout: float | None = None) -> None:
        self._require_online()
        base = self._local(dir)
        if not base.is_dir():
            return
        directories = sorted(
            (path for path in base.rglob("*") if path.is_dir()),
            key=lambda path: len(path.parts),
            reverse=True,
        )
        for directory in directories:
            try:
                directory.rmdir()
            except OSError:
                pass

    def trigger_media_scan(
        self, serial: str, dir: str, timeout: float | None = None
    ) -> None:
        self._require_online()
        validate_device_path(dir)
        self.scanned_dirs.append(dir)

    def battery_temp_c(self, serial: str, timeout: float | None = None) -> float | None:
        self._require_online()
        return self.battery_temp_celsius

    def _require_serial(self, serial: str) -> None:
        if serial != self.serial:
            raise DeviceNotFoundError(f"device not found: {serial}")

    def _require_online(self) -> None:
        if not self.attached:
            raise DeviceNotFoundError(f"device not found: {self.serial}")
        if self.device_state is DeviceState.UNAUTHORIZED:
            raise DeviceUnauthorizedError(f"device is unauthorized: {self.serial}")
        if self.device_state is not DeviceState.DEVICE:
            raise DeviceOfflineError(f"device is not ready (state={self.device_state})")

    def _local(self, remote: str) -> Path:
        normalized = validate_device_path(remote)
        return self.root.joinpath(*normalized.strip("/").split("/"))

    def _take_fault(self, name: str) -> bool:
        if getattr(self.faults, name):
            setattr(self.faults, name, False)
            return True
        return False
