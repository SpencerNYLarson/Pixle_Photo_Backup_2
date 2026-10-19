"""Device-port conformance suite. Every adapter must pass this unchanged."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from pixle_backup.device.base import (
    DeviceError,
    DeviceInfo,
    DeviceNotFoundError,
    DeviceOfflineError,
    DeviceState,
    DeviceUnauthorizedError,
)

from .conftest import Harness

STAGING = "/sdcard/DCIM/PixleBackup"


def seed_tar(tmp_path: Path, layout: dict[str, bytes]) -> Path:
    tar_path = tmp_path / "pixle_batch_test.tar.gz"
    with tarfile.open(tar_path, "w:gz") as bundle:
        for name, data in layout.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            bundle.addfile(info, io.BytesIO(data))
    return tar_path


def test_list_devices_reports_attached_device(harness: Harness) -> None:
    assert harness.device.list_devices() == [
        DeviceInfo(serial=harness.serial, state=DeviceState.DEVICE)
    ]


def test_list_devices_reports_unauthorized_state(harness: Harness) -> None:
    harness.set_state(DeviceState.UNAUTHORIZED)
    assert harness.device.list_devices() == [
        DeviceInfo(serial=harness.serial, state=DeviceState.UNAUTHORIZED)
    ]


def test_list_devices_empty_when_detached(harness: Harness) -> None:
    harness.detach()
    assert harness.device.list_devices() == []


def test_state_of_missing_serial_raises(harness: Harness) -> None:
    with pytest.raises(DeviceNotFoundError):
        harness.device.state("does-not-exist")


def test_wait_ready_returns_when_online(harness: Harness) -> None:
    harness.device.wait_ready(harness.serial, timeout=1.0)


def test_wait_ready_offline_raises(harness: Harness) -> None:
    harness.set_state(DeviceState.OFFLINE)
    with pytest.raises(DeviceOfflineError):
        harness.device.wait_ready(harness.serial, timeout=1.0)


def test_wait_ready_unauthorized_raises(harness: Harness) -> None:
    harness.set_state(DeviceState.UNAUTHORIZED)
    with pytest.raises(DeviceUnauthorizedError):
        harness.device.wait_ready(harness.serial, timeout=1.0)


def test_capabilities_reports_command_support(harness: Harness) -> None:
    capabilities = harness.device.capabilities(harness.serial)
    assert capabilities["find"] is True
    assert capabilities["am"] is True
    assert all(isinstance(value, bool) for value in capabilities.values())


def test_mkdir_creates_and_is_idempotent(harness: Harness) -> None:
    harness.device.mkdir(harness.serial, STAGING)
    harness.device.mkdir(harness.serial, STAGING)
    assert harness.exists(STAGING)


def test_free_bytes_reports_device_space(harness: Harness) -> None:
    harness.set_free_bytes(12 * 1024 * 1024)
    assert harness.device.free_bytes(harness.serial, "/sdcard") == 12 * 1024 * 1024


def test_push_returns_remote_path_and_transfers_bytes(harness: Harness, tmp_path: Path) -> None:
    local = tmp_path / "photo.jpg"
    local.write_bytes(b"payload")
    harness.device.mkdir(harness.serial, STAGING)
    remote = harness.device.push(harness.serial, local, STAGING)
    assert remote == f"{STAGING}/photo.jpg"
    assert harness.read_bytes(f"{STAGING}/photo.jpg") == b"payload"


def test_push_into_missing_directory_raises(harness: Harness, tmp_path: Path) -> None:
    local = tmp_path / "photo.jpg"
    local.write_bytes(b"payload")
    with pytest.raises(DeviceError):
        harness.device.push(harness.serial, local, STAGING)


def test_list_files_empty_directory_returns_empty(harness: Harness) -> None:
    harness.device.mkdir(harness.serial, STAGING)
    assert harness.device.list_files(harness.serial, STAGING) == []


def test_list_files_missing_directory_raises_not_empty(harness: Harness) -> None:
    with pytest.raises(DeviceError):
        harness.device.list_files(harness.serial, STAGING)


def test_list_files_is_recursive_relative_and_sorted(harness: Harness, tmp_path: Path) -> None:
    tar_path = seed_tar(tmp_path, {"2024/IMG_1.jpg": b"a", "top.txt": b"b"})
    harness.device.mkdir(harness.serial, STAGING)
    harness.device.push(harness.serial, tar_path, STAGING)
    harness.device.extract_archive(harness.serial, STAGING, tar_path.name)
    assert harness.device.list_files(harness.serial, STAGING) == [
        "2024/IMG_1.jpg",
        "pixle_batch_test.tar.gz",
        "top.txt",
    ]


def test_extract_archive_restores_nested_layout(harness: Harness, tmp_path: Path) -> None:
    tar_path = seed_tar(tmp_path, {"2024/IMG_1.jpg": b"nested", "top.txt": b"top"})
    harness.device.mkdir(harness.serial, STAGING)
    harness.device.push(harness.serial, tar_path, STAGING)
    harness.device.extract_archive(harness.serial, STAGING, tar_path.name)
    assert harness.read_bytes(f"{STAGING}/2024/IMG_1.jpg") == b"nested"
    assert harness.read_bytes(f"{STAGING}/top.txt") == b"top"


def test_extract_missing_archive_raises(harness: Harness) -> None:
    harness.device.mkdir(harness.serial, STAGING)
    with pytest.raises(DeviceError):
        harness.device.extract_archive(harness.serial, STAGING, "missing.tar.gz")


def test_remove_deletes_file_and_is_idempotent(harness: Harness, tmp_path: Path) -> None:
    local = tmp_path / "gone.txt"
    local.write_bytes(b"x")
    harness.device.mkdir(harness.serial, STAGING)
    remote = harness.device.push(harness.serial, local, STAGING)
    harness.device.remove(harness.serial, remote)
    assert harness.device.list_files(harness.serial, STAGING) == []
    harness.device.remove(harness.serial, remote)


def test_remove_refuses_directories(harness: Harness) -> None:
    harness.device.mkdir(harness.serial, STAGING)
    with pytest.raises(DeviceError):
        harness.device.remove(harness.serial, STAGING)


def test_prune_empty_dirs_keeps_staging_and_nonempty(harness: Harness, tmp_path: Path) -> None:
    device, serial = harness.device, harness.serial
    device.mkdir(serial, f"{STAGING}/a/b/c")
    device.mkdir(serial, f"{STAGING}/keep")
    local = tmp_path / "f.txt"
    local.write_bytes(b"x")
    device.push(serial, local, f"{STAGING}/keep")
    device.prune_empty_dirs(serial, STAGING)
    assert harness.exists(STAGING)
    assert not harness.exists(f"{STAGING}/a")
    assert harness.exists(f"{STAGING}/keep/f.txt")


def test_offline_device_operations_raise(harness: Harness, tmp_path: Path) -> None:
    device, serial = harness.device, harness.serial
    local = tmp_path / "f.txt"
    local.write_bytes(b"x")
    harness.set_state(DeviceState.OFFLINE)
    operations = [
        lambda: device.capabilities(serial),
        lambda: device.free_bytes(serial, "/sdcard"),
        lambda: device.mkdir(serial, STAGING),
        lambda: device.push(serial, local, STAGING),
        lambda: device.extract_archive(serial, STAGING, "a.tar.gz"),
        lambda: device.list_files(serial, STAGING),
        lambda: device.remove(serial, f"{STAGING}/f.txt"),
        lambda: device.prune_empty_dirs(serial, STAGING),
        lambda: device.trigger_media_scan(serial, STAGING),
        lambda: device.battery_temp_c(serial),
    ]
    for operation in operations:
        with pytest.raises(DeviceOfflineError):
            operation()


def test_unauthorized_device_operations_raise(harness: Harness) -> None:
    device, serial = harness.device, harness.serial
    harness.set_state(DeviceState.UNAUTHORIZED)
    for operation in [
        lambda: device.mkdir(serial, STAGING),
        lambda: device.list_files(serial, STAGING),
        lambda: device.trigger_media_scan(serial, STAGING),
        lambda: device.battery_temp_c(serial),
    ]:
        with pytest.raises(DeviceUnauthorizedError):
            operation()


def test_detached_device_operations_raise_not_found(harness: Harness) -> None:
    device, serial = harness.device, harness.serial
    harness.detach()
    for operation in [
        lambda: device.state(serial),
        lambda: device.mkdir(serial, STAGING),
        lambda: device.trigger_media_scan(serial, STAGING),
        lambda: device.battery_temp_c(serial),
    ]:
        with pytest.raises(DeviceNotFoundError):
            operation()


def test_trigger_media_scan_succeeds_on_staging_dir(harness: Harness) -> None:
    harness.device.mkdir(harness.serial, STAGING)
    harness.device.trigger_media_scan(harness.serial, STAGING)


def test_battery_temp_returns_celsius(harness: Harness) -> None:
    temp = harness.device.battery_temp_c(harness.serial)
    assert temp is None or isinstance(temp, float)
