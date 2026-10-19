import hashlib
import json
import shutil
from dataclasses import replace

import pytest

from pixle_backup.config import ReservePolicy
from pixle_backup.core.dedup import sha256_file
from pixle_backup.core.errors import (
    PathGuardError,
    PreflightError,
    StateError,
    WaitNotElapsedError,
)
from pixle_backup.core.manifest import (
    BATCHES_FILENAME,
    INDEX_FILENAME,
    abandon_batch,
    begin_finalize,
    load_batches,
    load_index,
    save_batches,
)
from pixle_backup.core.models import BatchStatus
from pixle_backup.device.base import DeviceOfflineError, DeviceState

from .conftest import PushEnv, advance_past_wait, run_finalize, run_push, write_file

STAGING = "/sdcard/DCIM/PixleBackup"


def test_resume_refuses_before_ready_at_with_zero_mutations(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    state_path = env.state_dir / BATCHES_FILENAME
    before = state_path.read_bytes()
    with pytest.raises(WaitNotElapsedError):
        run_finalize(env)
    assert state_path.read_bytes() == before
    assert (env.config.source_path / "a.jpg").exists()
    assert not env.config.destination_path.exists()
    assert env.device.list_files(env.device.serial, STAGING) == ["a.jpg"]


def test_resume_happy_path_copies_verifies_deletes_and_completes(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "2024" / "IMG_1.jpg", b"one")
    write_file(env.config.source_path / "top.txt", b"two")
    run_push(env)
    advance_past_wait(env)
    outcome = run_finalize(env)
    assert outcome.performed
    assert outcome.verified_count == 2
    assert outcome.deleted_count == 2
    assert outcome.failures == []
    destination = env.config.destination_path
    assert (destination / "2024" / "IMG_1.jpg").read_bytes() == b"one"
    assert (destination / "top.txt").read_bytes() == b"two"
    assert sha256_file(destination / "2024/IMG_1.jpg") == hashlib.sha256(b"one").hexdigest()
    assert sha256_file(destination / "top.txt") == hashlib.sha256(b"two").hexdigest()
    assert [path for path in env.config.source_path.rglob("*") if path.is_file()] == []
    assert env.device.list_files(env.device.serial, STAGING) == []
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    assert state.current_batch is None
    batch = state.batch(outcome.batch_id)
    assert batch.status is BatchStatus.COMPLETE
    assert state.statistics.total_files_backed_up == 2
    assert state.statistics.total_bytes_backed_up == 6
    assert state.statistics.total_batches_completed == 1
    index = load_index(env.state_dir / INDEX_FILENAME)
    # Text/raw-byte fixtures carry no EXIF secondary key, so the
    # secondary-only index stays empty here (hash dedup uses destination re-hash).
    assert index.by_secondary == {}


def test_missing_wait_metadata_is_a_hard_stop(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    state_path = env.state_dir / BATCHES_FILENAME
    state = load_batches(state_path)
    batch = state.batch(state.current_batch)
    batch.push_completed_at = None
    batch.ready_at = None
    save_batches(state, state_path)
    before = state_path.read_bytes()
    with pytest.raises(StateError):
        run_finalize(env)
    assert state_path.read_bytes() == before
    assert (env.config.source_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == ["a.jpg"]


def test_missing_push_completed_at_alone_is_a_hard_stop(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    state_path = env.state_dir / BATCHES_FILENAME
    state = load_batches(state_path)
    batch = state.batch(state.current_batch)
    batch.push_completed_at = None
    save_batches(state, state_path)
    before = state_path.read_bytes()
    with pytest.raises(StateError):
        run_finalize(env)
    assert state_path.read_bytes() == before
    assert (env.config.source_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == ["a.jpg"]


def test_source_changed_before_verify_is_a_hard_failure(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    write_file(env.config.source_path / "a.jpg", b"changed")
    outcome = run_finalize(env)
    assert outcome.verified_count == 0
    assert outcome.failures == ["a.jpg: source changed since push"]
    assert (env.config.source_path / "a.jpg").read_bytes() == b"changed"
    assert not (env.config.destination_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == ["a.jpg"]


def test_missing_destination_copy_is_rechecked_before_delete(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    env.device.faults.fail_next_remove = True
    first = run_finalize(env)
    assert "remote delete failed" in first.failures[0]
    (env.config.destination_path / "a.jpg").unlink()
    outcome = run_finalize(env)
    assert outcome.failures == ["a.jpg: destination copy missing at delete time"]
    assert (env.config.source_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == ["a.jpg"]


def test_modified_destination_copy_is_rechecked_before_delete(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    env.device.faults.fail_next_remove = True
    run_finalize(env)
    write_file(env.config.destination_path / "a.jpg", b"tampered")
    outcome = run_finalize(env)
    assert outcome.failures == ["a.jpg: destination copy changed since verification"]
    assert (env.config.source_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == ["a.jpg"]


def test_source_changed_after_verify_keeps_local_copy(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    env.device.faults.fail_next_remove = True
    run_finalize(env)
    write_file(env.config.source_path / "a.jpg", b"changed")
    outcome = run_finalize(env)
    assert outcome.failures == []
    assert any("source changed since push" in message for message in outcome.warnings)
    assert (env.config.source_path / "a.jpg").read_bytes() == b"changed"
    assert (env.config.destination_path / "a.jpg").read_bytes() == b"one"
    assert env.device.list_files(env.device.serial, STAGING) == []
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    assert state.current_batch is None


def test_resume_dry_run_leaves_the_stale_archive_on_device(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    state_path = env.state_dir / BATCHES_FILENAME
    state = load_batches(state_path)
    batch = state.batch(state.current_batch)
    # Simulate a batch from the old archive flow: a leftover archive sits on
    # the device and the finalize must leave it alone on a dry run.
    batch.archive_name = "pixle_batch_old.tar.gz"
    save_batches(state, state_path)
    staging = env.device.root / "sdcard/DCIM/PixleBackup"
    write_file(staging / batch.archive_name, b"stale archive")
    outcome = run_finalize(env, dry_run=True)
    assert outcome.performed is False
    assert outcome.pending_files == 1
    assert (staging / batch.archive_name).exists()
    assert (env.config.source_path / "a.jpg").exists()


def test_nfd_named_source_file_round_trips(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "cafe\u0301.jpg", b"nfd bytes")
    outcome = run_push(env)
    assert outcome.selected_count == 1
    advance_past_wait(env)
    final = run_finalize(env)
    assert final.failures == []
    assert final.deleted_count == 1
    assert not any(path.is_file() for path in env.config.source_path.rglob("*"))
    assert (env.config.destination_path / "caf\u00e9.jpg").read_bytes() == b"nfd bytes"
    assert env.device.list_files(env.device.serial, STAGING) == []


def test_offline_device_blocks_all_deletion(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    state_path = env.state_dir / BATCHES_FILENAME
    before = state_path.read_bytes()
    env.device.device_state = DeviceState.OFFLINE
    with pytest.raises(DeviceOfflineError):
        run_finalize(env)
    assert state_path.read_bytes() == before
    assert (env.config.source_path / "a.jpg").exists()
    staging = env.device.root / "sdcard/DCIM/PixleBackup"
    assert [path.name for path in staging.iterdir()] == ["a.jpg"]


def test_mixed_batch_deletes_only_verified_files(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    write_file(env.config.source_path / "b.jpg", b"two")
    run_push(env)
    advance_past_wait(env)
    (env.config.source_path / "b.jpg").unlink()
    outcome = run_finalize(env)
    assert outcome.verified_count == 1
    assert len(outcome.failures) == 1
    assert outcome.failures[0].startswith("b.jpg: source file missing")
    assert not (env.config.source_path / "a.jpg").exists()
    assert (env.config.destination_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == ["b.jpg"]
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    assert state.batch(state.current_batch).status is BatchStatus.FINALIZING


def test_remote_delete_failure_keeps_local_file_and_retries(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    env.device.faults.fail_next_remove = True
    outcome = run_finalize(env)
    assert outcome.verified_count == 1
    assert len(outcome.failures) == 1
    assert "remote delete failed" in outcome.failures[0]
    assert (env.config.source_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == ["a.jpg"]
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    assert state.batch(state.current_batch).status is BatchStatus.FINALIZING
    retry = run_finalize(env)
    assert retry.failures == []
    assert retry.deleted_count == 1
    assert not (env.config.source_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == []
    final_state = load_batches(env.state_dir / BATCHES_FILENAME)
    assert final_state.current_batch is None


def test_device_file_absent_at_resume_reconciles_and_completes(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    env.device.faults.fail_next_remove = True
    first = run_finalize(env)
    assert "remote delete failed" in first.failures[0]
    env.device.remove(env.device.serial, f"{STAGING}/a.jpg")
    outcome = run_finalize(env)
    assert outcome.failures == []
    assert outcome.deleted_count == 1
    assert not (env.config.source_path / "a.jpg").exists()
    assert (env.config.destination_path / "a.jpg").read_bytes() == b"one"
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    assert state.current_batch is None


def test_abandon_drops_a_stuck_batch_without_deleting(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    write_file(env.config.source_path / "b.jpg", b"two")
    run_push(env)
    advance_past_wait(env)
    (env.config.source_path / "b.jpg").unlink()
    outcome = run_finalize(env)
    assert len(outcome.failures) == 1
    state_path = env.state_dir / BATCHES_FILENAME
    state = load_batches(state_path)
    assert state.current_batch is not None
    abandon_batch(state, state.current_batch)
    save_batches(state, state_path)
    state = load_batches(state_path)
    assert state.current_batch is None
    assert state.batch(outcome.batch_id).status is BatchStatus.ABANDONED
    assert state.statistics.total_files_backed_up == 1
    assert (env.config.destination_path / "a.jpg").exists()
    assert (env.device.root / "sdcard/DCIM/PixleBackup" / "b.jpg").exists()
    follow = run_push(env)
    assert follow.performed is False


def test_crash_between_deletes_reconciles_on_rerun(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    write_file(env.config.source_path / "b.jpg", b"two")
    run_push(env)
    advance_past_wait(env)
    state_path = env.state_dir / BATCHES_FILENAME
    state = load_batches(state_path)
    batch = state.batch(state.current_batch)
    begin_finalize(batch)
    destination = env.config.destination_path
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy2(env.config.source_path / "a.jpg", destination / "a.jpg")
    batch.mark_verified("a.jpg")
    batch.mark_remote_deleted("a.jpg")
    env.device.remove(env.device.serial, f"{STAGING}/a.jpg")
    save_batches(state, state_path)
    outcome = run_finalize(env)
    assert outcome.verified_count == 1
    assert outcome.deleted_count == 2
    assert not (env.config.source_path / "a.jpg").exists()
    assert not (env.config.source_path / "b.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == []
    assert (destination / "a.jpg").read_bytes() == b"one"
    assert (destination / "b.jpg").read_bytes() == b"two"


def test_duplicate_rerun_is_a_noop(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    run_finalize(env)
    state_path = env.state_dir / BATCHES_FILENAME
    index_path = env.state_dir / INDEX_FILENAME
    state_before = state_path.read_bytes()
    index_before = index_path.read_bytes()
    outcome = run_finalize(env)
    assert not outcome.performed
    assert outcome.failures == []
    assert state_path.read_bytes() == state_before
    assert index_path.read_bytes() == index_before
    assert env.device.list_files(env.device.serial, STAGING) == []


def test_skip_wait_still_verifies_before_deleting(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    outcome = run_finalize(env, skip_wait=True)
    assert outcome.verified_count == 1
    assert outcome.deleted_count == 1
    assert not (env.config.source_path / "a.jpg").exists()
    assert (env.config.destination_path / "a.jpg").read_bytes() == b"one"
    assert env.device.list_files(env.device.serial, STAGING) == []


def test_resume_without_a_batch_is_a_noop(push_env: PushEnv) -> None:
    outcome = run_finalize(push_env)
    assert not outcome.performed
    assert outcome.batch_id is None


def test_duplicates_are_moved_to_duplicates_folder(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"dup")
    run_push(env)
    advance_past_wait(env)
    write_file(env.config.destination_path / "a.jpg", b"dup")
    outcome = run_finalize(env)
    assert outcome.duplicates_moved == 1
    assert not (env.config.source_path / "a.jpg").exists()
    moved = env.config.source_path.parent / "duplicates" / "a.jpg"
    assert moved.read_bytes() == b"dup"
    assert env.device.list_files(env.device.serial, STAGING) == []
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    assert state.current_batch is None


@pytest.mark.parametrize("bad_rel", ["../escape.jpg", "*.jpg", "/abs.jpg"])
def test_unsafe_manifest_paths_are_a_hard_stop(push_env: PushEnv, bad_rel: str) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    state_path = env.state_dir / BATCHES_FILENAME
    state = load_batches(state_path)
    batch = state.batch(state.current_batch)
    batch.files[0].rel_path = bad_rel
    save_batches(state, state_path)
    with pytest.raises(PathGuardError):
        run_finalize(env)
    assert (env.config.source_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == ["a.jpg"]
    assert not env.config.destination_path.exists()


def test_audit_log_records_every_delete(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    run_finalize(env)
    lines = (env.log_dir / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines]
    assert [(event["scope"], event["result"]) for event in events] == [
        ("remote", "deleted"),
        ("local", "deleted"),
    ]
    assert all(event["path"] == "a.jpg" for event in events)
    assert all(event["batch"] for event in events)


def test_audit_log_records_failed_deletes(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    env.device.faults.fail_next_remove = True
    run_finalize(env)
    events = [
        json.loads(line)
        for line in (env.log_dir / "audit.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [(event["scope"], event["result"]) for event in events] == [("remote", "failed")]


def test_refusals_write_no_audit_lines(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    with pytest.raises(WaitNotElapsedError):
        run_finalize(env)
    advance_past_wait(env)
    env.device.device_state = DeviceState.OFFLINE
    with pytest.raises(DeviceOfflineError):
        run_finalize(env)
    assert not (env.log_dir / "audit.jsonl").exists()


def test_resume_refuses_when_destination_is_low_on_space(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    env.config = replace(env.config, reserve_windows=ReservePolicy(0.0, 10**18))
    with pytest.raises(PreflightError, match="low on space"):
        run_finalize(env)
    assert (env.config.source_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == ["a.jpg"]


def test_resume_without_cloud_confirm_copies_but_deletes_nothing(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    outcome = run_finalize(env, confirm_cloud=False)
    assert outcome.performed
    assert outcome.verified_count == 1
    assert any("cloud backup not confirmed" in failure for failure in outcome.failures)
    assert outcome.deleted_count == 0
    # The PC copy landed, but both the source and the device copy are kept.
    assert (env.config.source_path / "a.jpg").exists()
    assert (env.config.destination_path / "a.jpg").read_bytes() == b"one"
    assert env.device.list_files(env.device.serial, STAGING) == ["a.jpg"]
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    batch = state.batch(state.current_batch)
    assert batch.status is BatchStatus.FINALIZING
    assert batch.cloud_confirmed is False

    final = run_finalize(env)
    assert final.failures == []
    assert final.deleted_count == 1
    assert not (env.config.source_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == []


def test_resume_pauses_when_device_is_hot(push_env: PushEnv) -> None:
    env = push_env
    write_file(env.config.source_path / "a.jpg", b"one")
    run_push(env)
    advance_past_wait(env)
    env.device.battery_temp_celsius = 44.0
    with pytest.raises(WaitNotElapsedError, match="hot"):
        run_finalize(env)
    assert (env.config.source_path / "a.jpg").exists()
    assert env.device.list_files(env.device.serial, STAGING) == ["a.jpg"]
    state = load_batches(env.state_dir / BATCHES_FILENAME)
    assert state.batch(state.current_batch).status is BatchStatus.PUSHED
