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


def test_capabilities_reflect_device(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    assert all(device.capabilities(SERIAL).values())
    fake_env.state["capabilities"]["am"] = False
    fake_env.save()
    assert device.capabilities(SERIAL)["am"] is False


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
    device.mkdir(SERIAL, "/sdcard/nope/empty")
    device.prune_empty_dirs(SERIAL, "/sdcard/nope")
    assert not (fake_env.device_root / "sdcard" / "nope" / "empty").exists()


def test_device_has_no_pull_operation(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    assert not hasattr(device, "pull")


def test_trigger_media_scan_records_scan_call(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    device.mkdir(SERIAL, STAGING)
    device.trigger_media_scan(SERIAL, STAGING)
    assert fake_env.calls_for("scan")


def test_battery_temp_reads_celsius(fake_env: FakeEnv) -> None:
    device = fake_env.make_device()
    fake_env.state["battery_temp_c"] = 32.0
    fake_env.save()
    assert device.battery_temp_c(SERIAL) == 32.0
