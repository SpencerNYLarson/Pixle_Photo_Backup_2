from dataclasses import replace
from datetime import timedelta

import pytest

from pixle_backup.config import ReservePolicy
from pixle_backup.core.dedup import sha256_file
from pixle_backup.core.errors import PreflightError, StateError
from pixle_backup.core.manifest import BATCHES_FILENAME, load_batches
from pixle_backup.core.models import BatchStatus
from pixle_backup.core.review import REVIEW_FILENAME, load_review
from pixle_backup.device.base import DeviceWriteError

from .conftest import PushEnv, run_push, write_file

STAGING = "/sdcard/DCIM/PixleBackup"
STAGING_REL = "sdcard/DCIM/PixleBackup"

write = write_file


def test_push_lands_files_with_matching_hashes_and_preserved_layout(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "2024" / "IMG_1.jpg", b"one")
    write(env.config.source_path / "top.txt", b"two")
    outcome = run_push(env)
    assert outcome.performed
    assert outcome.selected_count == 2
    staging = env.device.root / STAGING_REL
    assert (staging / "2024" / "IMG_1.jpg").read_bytes() == b"one"
    assert (staging / "top.txt").read_bytes() == b"two"
    for rel in ("2024/IMG_1.jpg", "top.txt"):
        assert sha256_file(staging / rel) == sha256_file(env.config.source_path / rel)
    assert env.device.list_files(env.device.serial, STAGING) == ["2024/IMG_1.jpg", "top.txt"]


def test_push_records_batch_and_ready_at_exactly(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "photo.jpg", b"payload")
    outcome = run_push(env)
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    assert state.current_batch == outcome.batch_id
    batch = state.batch(outcome.batch_id)
    assert batch.status is BatchStatus.PUSHED
    assert batch.push_completed_at == env.clock.moment
    assert batch.ready_at == env.clock.moment + timedelta(minutes=10)
    assert outcome.ready_at == batch.ready_at
    assert all(entry.pushed for entry in batch.files)


def test_direct_push_leaves_no_archive_and_triggers_media_scan(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "photo.jpg", b"payload")
    outcome = run_push(env)
    assert outcome.performed
    assert outcome.archive_name == ""
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    assert state.batch(outcome.batch_id).archive_name == ""
    assert env.device.list_files(env.device.serial, STAGING) == ["photo.jpg"]
    assert env.device.scanned_dirs == [STAGING]


def test_dry_run_touches_no_state_and_pushes_nothing(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "photo.jpg", b"payload")
    outcome = run_push(env, dry_run=True)
    assert not outcome.performed
    assert outcome.selected_count == 1
    assert outcome.ready_at is None
    assert not (env.device.root / STAGING_REL).exists()
    assert not (env.state_dir / BATCHES_FILENAME).exists()
    assert not env.workspace.exists() or list(env.workspace.iterdir()) == []


def test_not_enough_space_refuses_without_state_changes(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "big.jpg", b"x" * 1000)
    env.device.free_space_bytes = 1000 - 1
    with pytest.raises(PreflightError):
        run_push(env)
    assert not (env.state_dir / BATCHES_FILENAME).exists()
    env.device.free_space_bytes = 1000
    outcome = run_push(env)
    assert outcome.performed and outcome.selected_count == 1


def test_dedup_skips_files_already_in_destination(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "a.jpg", b"same")
    write(env.config.source_path / "b.jpg", b"other")
    write(env.config.destination_path / "a.jpg", b"same")
    outcome = run_push(env)
    assert outcome.selected_count == 1
    assert outcome.dedup_skipped == 1
    assert env.device.list_files(env.device.serial, STAGING) == ["b.jpg"]
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    assert state.statistics.total_files_deduplicated == 1


def test_push_refuses_when_destination_is_low_on_space(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "photo.jpg", b"payload")
    env.config = replace(env.config, reserve_windows=ReservePolicy(0.0, 10**18))
    with pytest.raises(PreflightError, match="low on space"):
        run_push(env)
    assert not (env.state_dir / BATCHES_FILENAME).exists()
    assert not (env.device.root / STAGING_REL).exists()


def test_second_push_refuses_while_batch_is_open(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "photo.jpg", b"payload")
    run_push(env)
    with pytest.raises(StateError):
        run_push(env)


def test_smallest_files_are_selected_first_within_capacity(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "small.jpg", b"x" * 1000)
    write(env.config.source_path / "medium.jpg", b"x" * 2000)
    write(env.config.source_path / "large.jpg", b"x" * 3000)
    env.device.free_space_bytes = 5000
    outcome = run_push(env)
    assert outcome.selected_count == 2
    assert outcome.selected_bytes == 3000
    assert outcome.no_space_skipped == 1
    assert env.device.list_files(env.device.serial, STAGING) == ["medium.jpg", "small.jpg"]


def test_push_failure_then_push_retries_and_recovers(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "photo.jpg", b"payload")
    env.device.faults.fail_next_push = True
    with pytest.raises(DeviceWriteError):
        run_push(env)
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    batch = state.batch(state.current_batch)
    assert batch.status is BatchStatus.PUSHING
    assert batch.ready_at is None
    assert env.device.list_files(env.device.serial, STAGING) == []

    retry = run_push(env)
    assert retry.performed and retry.retried
    assert retry.batch_id == batch.batch_id
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    batch = state.batch(state.current_batch)
    assert batch.status is BatchStatus.PUSHED
    assert batch.ready_at is not None
    assert env.device.list_files(env.device.serial, STAGING) == ["photo.jpg"]
    assert env.device.scanned_dirs == [STAGING]


def test_push_retry_refuses_when_a_source_is_missing(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "photo.jpg", b"payload")
    env.device.faults.fail_next_push = True
    with pytest.raises(DeviceWriteError):
        run_push(env)
    (env.config.source_path / "photo.jpg").unlink()
    with pytest.raises(StateError, match="abandon"):
        run_push(env)


def test_push_refuses_when_device_is_hot(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "photo.jpg", b"payload")
    env.device.battery_temp_celsius = 45.0
    with pytest.raises(PreflightError, match="hot"):
        run_push(env)
    assert not (env.state_dir / BATCHES_FILENAME).exists()


def test_unsupported_files_are_recorded_for_review(push_env: PushEnv) -> None:
    env = push_env
    write(env.config.source_path / "notes.txt", b"x" * 10)
    outcome = run_push(env)
    assert outcome.performed
    assert outcome.selected_count == 1
    assert outcome.review_skipped == 1
    reviews = load_review(env.state_dir / REVIEW_FILENAME)
    assert [entry.rel_path for entry in reviews] == ["notes.txt"]
