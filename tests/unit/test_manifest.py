from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from pixle_backup.core import jsonio
from pixle_backup.core.errors import StateError
from pixle_backup.core.manifest import (
    begin_finalize,
    complete_batch,
    load_batches,
    load_index,
    record_dedup,
    record_index_entries,
    record_push_completed,
    save_batches,
    save_index,
    start_batch,
)
from pixle_backup.core.models import (
    Batch,
    BatchesState,
    BatchFile,
    BatchStatus,
    DestinationIndex,
)
from pixle_backup.core.wait import GIB, WaitPolicy

T0 = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def make_batch(size: int = 100, rel: str = "a/photo.jpg") -> Batch:
    return Batch(
        batch_id="b-1",
        status=BatchStatus.PUSHING,
        created_at=T0,
        device_dir="/sdcard/DCIM/PixleBackup",
        archive_name="pixle_batch_b-1.tar.gz",
        files=[BatchFile(rel_path=rel, size_bytes=size, sha256="deadbeef")],
    )


def test_missing_state_loads_fresh(tmp_path: Path) -> None:
    state = load_batches(tmp_path / "batches.json")
    assert state == BatchesState()
    assert state.schema == 2
    assert state.current_batch is None


@pytest.mark.parametrize(
    "content",
    [
        '{"schema": 2, "batches": [',
        '{"batches": [], "current_batch": null, "statistics": {}}',
        '{"schema": 1, "batches": []}',
        '"just a string"',
    ],
)
def test_load_never_accepts_or_mutates_bad_state(tmp_path: Path, content: str) -> None:
    path = tmp_path / "batches.json"
    path.write_text(content, encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(StateError):
        load_batches(path)
    assert path.read_bytes() == before


def test_state_roundtrip(tmp_path: Path) -> None:
    state = BatchesState()
    batch = make_batch()
    start_batch(state, batch)
    record_push_completed(batch, T0, WaitPolicy())
    begin_finalize(batch)
    batch.mark_pushed("a/photo.jpg")
    batch.mark_verified("a/photo.jpg")
    batch.mark_remote_deleted("a/photo.jpg")
    batch.mark_local_deleted("a/photo.jpg")
    complete_batch(state, batch)
    path = tmp_path / "batches.json"
    save_batches(state, path)
    assert load_batches(path) == state


def test_failed_write_preserves_original(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "batches.json"
    save_batches(BatchesState(), path)
    before = path.read_bytes()

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(jsonio.json, "dump", boom)
    with pytest.raises(RuntimeError):
        save_batches(BatchesState(current_batch="b-x"), path)
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["batches.json"]


def test_successful_write_leaves_no_temp_files(tmp_path: Path) -> None:
    path = tmp_path / "batches.json"
    save_batches(BatchesState(), path)
    save_batches(BatchesState(current_batch="b-1"), path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["batches.json"]


def test_start_batch_sets_current_and_refuses_second() -> None:
    state = BatchesState()
    start_batch(state, make_batch())
    assert state.current_batch == "b-1"
    with pytest.raises(StateError):
        start_batch(state, make_batch())


def test_record_push_completed_computes_ready_at() -> None:
    batch = make_batch(size=GIB)
    record_push_completed(batch, T0, WaitPolicy())
    assert batch.status is BatchStatus.PUSHED
    assert batch.push_completed_at == T0
    assert batch.ready_at == T0 + timedelta(minutes=20)
    with pytest.raises(StateError):
        record_push_completed(batch, T0, WaitPolicy())


def test_illegal_transitions_raise() -> None:
    batch = make_batch()
    with pytest.raises(StateError):
        batch.advance(BatchStatus.COMPLETE)
    batch.advance(BatchStatus.PUSHED)
    complete_later = make_batch()
    complete_later.advance(BatchStatus.PUSHED)
    complete_later.advance(BatchStatus.FINALIZING)
    complete_later.advance(BatchStatus.COMPLETE)
    with pytest.raises(StateError):
        complete_later.advance(BatchStatus.FINALIZING)


def test_per_file_flag_order_is_enforced() -> None:
    batch = make_batch()
    with pytest.raises(StateError):
        batch.mark_verified("a/photo.jpg")
    with pytest.raises(StateError):
        batch.mark_remote_deleted("a/photo.jpg")
    batch.mark_pushed("a/photo.jpg")
    with pytest.raises(StateError):
        batch.mark_remote_deleted("a/photo.jpg")
    batch.mark_verified("a/photo.jpg")
    with pytest.raises(StateError):
        batch.mark_local_deleted("a/photo.jpg")
    batch.mark_remote_deleted("a/photo.jpg")
    batch.mark_local_deleted("a/photo.jpg")
    entry = batch.file("a/photo.jpg")
    assert entry.pushed and entry.destination_verified
    assert entry.remote_deleted and entry.local_deleted
    with pytest.raises(StateError):
        batch.mark_pushed("missing.jpg")


def test_complete_updates_statistics_with_verified_only() -> None:
    state = BatchesState()
    batch = make_batch(size=100)
    batch.files.append(BatchFile(rel_path="b/fail.jpg", size_bytes=500, sha256="cafe"))
    start_batch(state, batch)
    record_push_completed(batch, T0, WaitPolicy())
    begin_finalize(batch)
    batch.mark_pushed("a/photo.jpg")
    batch.mark_verified("a/photo.jpg")
    complete_batch(state, batch)
    assert batch.status is BatchStatus.COMPLETE
    assert state.current_batch is None
    assert state.statistics.total_files_backed_up == 1
    assert state.statistics.total_bytes_backed_up == 100
    assert state.statistics.total_batches_completed == 1


def test_record_dedup_updates_statistics() -> None:
    state = BatchesState()
    record_dedup(state, files=3, bytes_saved=42)
    assert state.statistics.total_files_deduplicated == 3
    assert state.statistics.total_bytes_saved_by_dedup == 42


def test_success_clears_previous_error() -> None:
    batch = make_batch()
    batch.mark_pushed("a/photo.jpg")
    batch.mark_error("a/photo.jpg", "boom")
    assert batch.file("a/photo.jpg").error == "boom"
    batch.mark_verified("a/photo.jpg")
    assert batch.file("a/photo.jpg").error is None
    batch.mark_error("a/photo.jpg", "boom again")
    batch.mark_remote_deleted("a/photo.jpg")
    assert batch.file("a/photo.jpg").error is None


def test_index_roundtrip_and_entries(tmp_path: Path) -> None:
    index = DestinationIndex()
    record_index_entries(index, [("skey1", "2024/a.jpg"), ("skey2", "b.jpg")])
    path = tmp_path / "index.json"
    save_index(index, path)
    loaded = load_index(path)
    assert loaded == index
    assert loaded.by_secondary == {"skey1": "2024/a.jpg", "skey2": "b.jpg"}


def test_index_ignores_legacy_by_sha256(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy.json"
    legacy.write_text(
        '{"schema": 2, "by_sha256": {"hash1": "2024/a.jpg"}, "by_secondary": {"s1": "b.jpg"}}',
        encoding="utf-8",
    )
    loaded = load_index(legacy)
    assert loaded.by_secondary == {"s1": "b.jpg"}


def test_index_missing_and_v1_shaped_are_handled(tmp_path: Path) -> None:
    assert load_index(tmp_path / "index.json") == DestinationIndex()
    v1 = tmp_path / "v1.json"
    v1.write_text('{"by_sha256": {}, "by_secondary": {}}', encoding="utf-8")
    with pytest.raises(StateError):
        load_index(v1)
