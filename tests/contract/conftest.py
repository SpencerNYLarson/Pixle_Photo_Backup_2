from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from pixle_backup.device.base import Device, DeviceState
from pixle_backup.device.sim import SimDevice


@dataclass
class Harness:
    """Generic test control surface every adapter must provide."""

    device: Device
    serial: str
    _root: Path
    _sim: SimDevice

    def root(self) -> Path:
        return self._root

    def set_state(self, state: DeviceState) -> None:
        self._sim.device_state = state

    def detach(self) -> None:
        self._sim.attached = False

    def set_free_bytes(self, value: int) -> None:
        self._sim.free_space_bytes = value


def _make_sim(tmp_path: Path) -> Harness:
    root = tmp_path / "device"
    sim = SimDevice(root=root)
    return Harness(device=sim, serial=sim.serial, _root=root, _sim=sim)


_FACTORIES = {"sim": _make_sim}


@pytest.fixture(params=sorted(_FACTORIES))
def harness(request: pytest.FixtureRequest, tmp_path: Path) -> Harness:
    return _FACTORIES[request.param](tmp_path)
