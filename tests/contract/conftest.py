from __future__ import annotations

import json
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
    _root: Path
    set_state: Callable[[DeviceState], None]
    detach: Callable[[], None]
    set_free_bytes: Callable[[int], None]

    def root(self) -> Path:
        return self._root


def _make_sim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Harness:
    root = tmp_path / "device"
    sim = SimDevice(root=root)
    return Harness(
        device=sim,
        serial=sim.serial,
        _root=root,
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
        _root=device_root,
        set_state=lambda new_state: (state.update(state=str(new_state)), write()),
        detach=lambda: (state.update(attached=False), write()),
        set_free_bytes=lambda value: (state.update(free_bytes=value), write()),
    )


_FACTORIES: dict[str, Callable[[Path, pytest.MonkeyPatch], Harness]] = {
    "sim": _make_sim,
    "fake_adb": _make_fake_adb,
}


@pytest.fixture(
    params=sorted(_FACTORIES)
)
def harness(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Harness:
    return _FACTORIES[request.param](tmp_path, monkeypatch)
