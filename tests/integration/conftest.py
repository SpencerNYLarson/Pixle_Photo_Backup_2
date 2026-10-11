from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pixle_backup.clock import FrozenClock
from pixle_backup.config import Config, ReservePolicy, RetryPolicy
from pixle_backup.core.wait import WaitPolicy
from pixle_backup.device.sim import SimDevice

T0 = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)


@dataclass
class PushEnv:
    config: Config
    device: SimDevice
    state_dir: Path
    workspace: Path
    clock: FrozenClock


@pytest.fixture
def push_env(tmp_path: Path) -> PushEnv:
    source = tmp_path / "source"
    source.mkdir()
    destination = tmp_path / "destination"
    config = Config(
        source_path=source,
        destination_path=destination,
        android_path="/sdcard/DCIM/PixleBackup",
        reserve_android=ReservePolicy(percent_free=0.0, absolute_bytes=0),
        reserve_windows=ReservePolicy(percent_free=0.0, absolute_bytes=0),
        wait=WaitPolicy(),
        retry=RetryPolicy(max_attempts=1),
    )
    device = SimDevice(root=tmp_path / "device")
    return PushEnv(
        config=config,
        device=device,
        state_dir=tmp_path / "state",
        workspace=tmp_path / "workspace",
        clock=FrozenClock(T0),
    )
