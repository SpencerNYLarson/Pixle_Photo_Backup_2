from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from pixle_backup.config import RetryPolicy
from pixle_backup.device.adb import AdbDevice
from pixle_backup.device.base import Device, DeviceState
from pixle_backup.device.sim import SimDevice

FAKE_ADB = Path(__file__).resolve().parents[2] / "tools" / "fake_adb" / "fake_adb"
FAKE_SERIAL = "FAKE0001"


@dataclass
class Harness:
    """Generic test control surface every adapter must provide."""

    device: Device
    serial: str
    exists: Callable[[str], bool]
    read_bytes: Callable[[str], bytes]
    set_state: Callable[[DeviceState], None]
    detach: Callable[[], None]
    set_free_bytes: Callable[[int], None]


def _mapped(root: Path, device_path: str) -> Path:
    return root.joinpath(*device_path.strip("/").split("/"))


def _make_sim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    root = tmp_path / "device"
    sim = SimDevice(root=root)
    return Harness(
        device=sim,
        serial=sim.serial,
        exists=lambda path: _mapped(root, path).exists(),
        read_bytes=lambda path: _mapped(root, path).read_bytes(),
        set_state=lambda state: setattr(sim, "device_state", state),
        detach=lambda: setattr(sim, "attached", False),
        set_free_bytes=lambda value: setattr(sim, "free_space_bytes", value),
    )


def _make_fake_adb(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    state_path = tmp_path / "fake_adb_state.json"
    device_root = tmp_path / "device"
    device_root.mkdir()
    state = {
        "serial": FAKE_SERIAL,
        "state": "device",
        "attached": True,
        "free_bytes": 100 * 1024**3,
        "device_root": str(device_root),
        "capabilities": {"tar": True, "find": True, "rm": True, "df": True, "mkdir": True},
        "fail_next": {},
        "delay_ms": {},
        "calls": [],
    }

    def write() -> None:
        state_path.write_text(json.dumps(state), encoding="utf-8")

    write()
    monkeypatch.setenv("FAKE_ADB_STATE", str(state_path))
    device = AdbDevice(FAKE_ADB, retry=RetryPolicy(max_attempts=1), sleep=lambda seconds: None)
    return Harness(
        device=device,
        serial=FAKE_SERIAL,
        exists=lambda path: _mapped(device_root, path).exists(),
        read_bytes=lambda path: _mapped(device_root, path).read_bytes(),
        set_state=lambda new_state: (state.update(state=str(new_state)), write()),
        detach=lambda: (state.update(attached=False), write()),
        set_free_bytes=lambda value: (state.update(free_bytes=value), write()),
    )


def _make_emulator(emulator: dict) -> Harness:
    serial = emulator["serial"]
    adb_path = emulator["adb_path"]

    def adb(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(adb_path), "-s", serial, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    # The emulator persists across tests: start each one from a clean staging dir.
    adb("shell", "rm -rf /sdcard/DCIM/PixleBackup")

    def exists(path: str) -> bool:
        return adb("shell", f"test -e {path}").returncode == 0

    def read_bytes(path: str) -> bytes:
        return subprocess.run(
            [str(adb_path), "-s", serial, "exec-out", "cat", path],
            capture_output=True,
            timeout=30,
        ).stdout

    def unsupported(what: str):
        def _skip(*args: object) -> None:
            pytest.skip(f"emulator tier cannot {what}")

        return _skip

    device = AdbDevice(adb_path, retry=RetryPolicy(max_attempts=1), sleep=lambda seconds: None)
    return Harness(
        device=device,
        serial=serial,
        exists=exists,
        read_bytes=read_bytes,
        set_state=unsupported("change device state"),
        detach=unsupported("detach the device"),
        set_free_bytes=unsupported("set free space"),
    )


_FACTORIES: dict[str, Callable[[Path, pytest.MonkeyPatch], Harness]] = {
    "sim": _make_sim,
    "fake_adb": _make_fake_adb,
}


@pytest.fixture(scope="session")
def emulator() -> dict | None:
    if not os.environ.get("PIXLE_EMULATOR"):
        yield None
        return
    from tests.emulator.emulator_runner import start_emulator, stop_emulator

    info = start_emulator()
    try:
        yield info
    finally:
        stop_emulator(info)


@pytest.fixture(
    params=sorted(_FACTORIES) + (["emulator"] if os.environ.get("PIXLE_EMULATOR") else [])
)
def harness(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    emulator: dict | None,
) -> Harness:
    if request.param == "emulator":
        assert emulator is not None
        return _make_emulator(emulator)
    return _FACTORIES[request.param](tmp_path, monkeypatch)
