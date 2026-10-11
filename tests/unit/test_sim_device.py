import pytest

from pixle_backup.device.base import (
    DeviceError,
    DeviceNotFoundError,
    DeviceOfflineError,
    DeviceState,
    DeviceWriteError,
)
from pixle_backup.device.sim import SimDevice

STAGING = "/sdcard/DCIM/PixleBackup"


def make_sim(tmp_path, **kwargs) -> SimDevice:
    return SimDevice(root=tmp_path / "device", **kwargs)


def test_state_of_unknown_serial_raises(tmp_path) -> None:
    sim = make_sim(tmp_path)
    with pytest.raises(DeviceNotFoundError):
        sim.state("other-serial")


def test_fail_next_push_fires_once_then_succeeds(tmp_path) -> None:
    sim = make_sim(tmp_path)
    local = tmp_path / "a.txt"
    local.write_bytes(b"x")
    sim.mkdir(sim.serial, STAGING)
    sim.faults.fail_next_push = True
    with pytest.raises(DeviceWriteError):
        sim.push(sim.serial, local, STAGING)
    assert sim.push(sim.serial, local, STAGING) == f"{STAGING}/a.txt"


def test_fail_next_list_fires_once(tmp_path) -> None:
    sim = make_sim(tmp_path)
    sim.mkdir(sim.serial, STAGING)
    sim.faults.fail_next_list = True
    with pytest.raises(DeviceError):
        sim.list_files(sim.serial, STAGING)
    assert sim.list_files(sim.serial, STAGING) == []


def test_fail_next_remove_fires_once(tmp_path) -> None:
    sim = make_sim(tmp_path)
    local = tmp_path / "a.txt"
    local.write_bytes(b"x")
    sim.mkdir(sim.serial, STAGING)
    remote = sim.push(sim.serial, local, STAGING)
    sim.faults.fail_next_remove = True
    with pytest.raises(DeviceError):
        sim.remove(sim.serial, remote)
    sim.remove(sim.serial, remote)
    assert sim.list_files(sim.serial, STAGING) == []


def test_fail_next_extract_fires_once(tmp_path) -> None:
    sim = make_sim(tmp_path)
    sim.mkdir(sim.serial, STAGING)
    sim.faults.fail_next_extract = True
    with pytest.raises(DeviceWriteError):
        sim.extract_archive(sim.serial, STAGING, "missing.tar.gz")
    with pytest.raises(DeviceError):
        sim.extract_archive(sim.serial, STAGING, "missing.tar.gz")


def test_corrupt_write_corrupts_exactly_one_push(tmp_path) -> None:
    sim = make_sim(tmp_path)
    local = tmp_path / "a.bin"
    local.write_bytes(b"payload")
    sim.mkdir(sim.serial, STAGING)
    sim.faults.corrupt_write = True
    remote = sim.push(sim.serial, local, STAGING)
    stored = sim.root / "sdcard/DCIM/PixleBackup/a.bin"
    assert stored.read_bytes() != b"payload"
    assert len(stored.read_bytes()) == len(b"payload")
    sim.remove(sim.serial, remote)
    sim.push(sim.serial, local, STAGING)
    assert stored.read_bytes() == b"payload"


def test_disconnect_mid_transfer_writes_partial_and_goes_offline(tmp_path) -> None:
    sim = make_sim(tmp_path)
    local = tmp_path / "big.bin"
    local.write_bytes(b"0123456789")
    sim.mkdir(sim.serial, STAGING)
    sim.faults.disconnect_mid_transfer = True
    with pytest.raises(DeviceOfflineError):
        sim.push(sim.serial, local, STAGING)
    assert sim.device_state is DeviceState.OFFLINE
    stored = sim.root / "sdcard/DCIM/PixleBackup/big.bin"
    assert stored.read_bytes() == b"01234"
    with pytest.raises(DeviceOfflineError):
        sim.list_files(sim.serial, STAGING)
