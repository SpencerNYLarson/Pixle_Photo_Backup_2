import io
import tarfile

import pytest

from pixle_backup.device.base import (
    DeviceNotFoundError,
    DeviceOfflineError,
    DeviceState,
    DeviceTimeoutError,
    DeviceUnauthorizedError,
    DeviceWriteError,
)

from .conftest import SERIAL, FakeEnv

STAGING = "/sdcard/DCIM/PixleBackup"


def test_list_devices_maps_state(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    devices = device.list_devices()
    assert devices[0].serial == SERIAL
    assert devices[0].state is DeviceState.DEVICE


def test_push_argv_is_exact_with_awkward_names(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    device.mkdir(SERIAL, "/sdcard/DCIM/Pixle Backup")
    local_dir = fake_env.device_root.parent / "My Photos"
    local_dir.mkdir()
    local = local_dir / "café 画像 'x'.jpg"
    local.write_bytes(b"jpeg-bytes")
    remote = device.push(SERIAL, local, "/sdcard/DCIM/Pixle Backup")
    assert remote == "/sdcard/DCIM/Pixle Backup/café 画像 'x'.jpg"
    assert fake_env.calls_for("push")[-1]["argv"] == [
        "-s",
        SERIAL,
        "push",
        str(local),
        "/sdcard/DCIM/Pixle Backup",
    ]
    stored = fake_env.device_root / "sdcard/DCIM/Pixle Backup/café 画像 'x'.jpg"
    assert stored.read_bytes() == b"jpeg-bytes"


def test_extract_quotes_device_paths_exactly(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    device.mkdir(SERIAL, "/sdcard/DCIM/Pixle Backup")
    archive_name = "pixle batch 1.tar.gz"
    archive_path = fake_env.device_root.parent / archive_name
    with tarfile.open(archive_path, "w:gz") as bundle:
        data = b"inner"
        info = tarfile.TarInfo("2024/IMG_1.jpg")
        info.size = len(data)
        bundle.addfile(info, io.BytesIO(data))
    device.push(SERIAL, archive_path, "/sdcard/DCIM/Pixle Backup")
    device.extract_archive(SERIAL, "/sdcard/DCIM/Pixle Backup", archive_name)
    assert fake_env.calls_for("tar")[-1]["argv"] == [
        "-s",
        SERIAL,
        "shell",
        "cd '/sdcard/DCIM/Pixle Backup' && tar -xzf 'pixle batch 1.tar.gz'",
    ]
    assert "2024/IMG_1.jpg" in device.list_files(SERIAL, "/sdcard/DCIM/Pixle Backup")


def test_retry_succeeds_after_transient_failure(fake_env: FakeEnv) -> None:
    device = fake_env.make_device(max_attempts=3)
    fake_env.state["fail_next"] = {"push": 1}
    fake_env.save()
    local = fake_env.device_root.parent / "photo.jpg"
    local.write_bytes(b"payload")
    device.mkdir(SERIAL, STAGING)
    remote = device.push(SERIAL, local, STAGING)
    assert remote == f"{STAGING}/photo.jpg"
    assert fake_env.sleeps == [1.0]


def test_retry_exhaustion_raises_write_error(fake_env: FakeEnv) -> None:
    device = fake_env.make_device(max_attempts=3)
    fake_env.state["fail_next"] = {"push": 5}
    fake_env.save()
    local = fake_env.device_root.parent / "photo.jpg"
    local.write_bytes(b"payload")
    device.mkdir(SERIAL, STAGING)
    with pytest.raises(DeviceWriteError):
        device.push(SERIAL, local, STAGING)
    assert fake_env.sleeps == [1.0, 3.0]


def test_not_found_is_not_retried(fake_env: FakeEnv) -> None:
    device = fake_env.make_device(max_attempts=3)
    fake_env.state["serial"] = "OTHER"
    fake_env.save()
    with pytest.raises(DeviceNotFoundError):
        device.mkdir(SERIAL, STAGING)
    assert fake_env.sleeps == []


def test_timeout_raises_device_timeout(fake_env: FakeEnv) -> None:
    device = fake_env.make_device(max_attempts=1)
    fake_env.state["delay_ms"] = {"df": 500}
    fake_env.save()
    with pytest.raises(DeviceTimeoutError):
        device.free_bytes(SERIAL, "/sdcard", timeout=0.05)
    assert fake_env.sleeps == []


def test_capabilities_reflect_device(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    assert all(device.capabilities(SERIAL).values())
    fake_env.state["capabilities"]["tar"] = False
    fake_env.save()
    assert device.capabilities(SERIAL)["tar"] is False


def test_state_maps_offline_and_unauthorized(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    fake_env.state["state"] = "offline"
    fake_env.save()
    assert device.state(SERIAL) is DeviceState.OFFLINE
    with pytest.raises(DeviceOfflineError):
        device.wait_ready(SERIAL, timeout=1.0)
    fake_env.state["state"] = "unauthorized"
    fake_env.save()
    assert device.state(SERIAL) is DeviceState.UNAUTHORIZED
    with pytest.raises(DeviceUnauthorizedError):
        device.wait_ready(SERIAL, timeout=1.0)


def test_push_into_missing_directory_raises(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    local = fake_env.device_root.parent / "photo.jpg"
    local.write_bytes(b"payload")
    with pytest.raises(DeviceWriteError):
        device.push(SERIAL, local, STAGING)


def test_prune_tolerates_missing_directory(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    device.prune_empty_dirs(SERIAL, "/sdcard/nope")


def test_remove_is_idempotent_through_adapter(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    local = fake_env.device_root.parent / "photo.jpg"
    local.write_bytes(b"payload")
    device.mkdir(SERIAL, STAGING)
    remote = device.push(SERIAL, local, STAGING)
    device.remove(SERIAL, remote)
    device.remove(SERIAL, remote)
    assert device.list_files(SERIAL, STAGING) == []


def test_device_has_no_pull_operation(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    assert not hasattr(device, "pull")


def test_unknown_serial_state_raises_not_found(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    with pytest.raises(DeviceNotFoundError):
        device.state("nope")
