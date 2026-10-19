from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from pixle_backup.clock import FrozenClock
from pixle_backup.config import Config, ReservePolicy, RetryPolicy
from pixle_backup.core.wait import WaitPolicy
from pixle_backup.device.sim import SimDevice
from pixle_backup.pipeline.finalize import FinalizeOutcome, finalize_batch
from pixle_backup.pipeline.push import PushOutcome, push_batch

T0 = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)


@dataclass
class PushEnv:
    config: Config
    device: SimDevice
    state_dir: Path
    workspace: Path
    clock: FrozenClock
    log_dir: Path


def write_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def run_push(env: PushEnv, *, dry_run: bool = False) -> PushOutcome:
    return push_batch(
        env.config,
        env.device,
        clock=env.clock,
        state_dir=env.state_dir,
        workspace=env.workspace,
        dry_run=dry_run,
    )


def run_finalize(
    env: PushEnv, *, dry_run: bool = False, skip_wait: bool = False, confirm_cloud: bool = True
) -> FinalizeOutcome:
    # confirm_cloud defaults to True: most tests simulate a user who already
    # checked Google Photos. The cloud gate itself is covered by dedicated
    # tests that pass confirm_cloud=False.
    return finalize_batch(
        env.config,
        env.device,
        clock=env.clock,
        state_dir=env.state_dir,
        log_dir=env.log_dir,
        dry_run=dry_run,
        skip_wait=skip_wait,
        confirm_cloud=confirm_cloud,
    )


def advance_past_wait(env: PushEnv) -> None:
    env.clock.advance(timedelta(minutes=11))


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
        log_dir=tmp_path / "logs",
    )
