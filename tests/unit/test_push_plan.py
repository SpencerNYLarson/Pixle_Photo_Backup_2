import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from pixle_backup.config import BatchPolicy, ReservePolicy
from pixle_backup.core.dedup import extract_secondary_key, sha256_file
from pixle_backup.core.errors import PathGuardError
from pixle_backup.core.models import DestinationIndex
from pixle_backup.pipeline.push import (
    build_plan,
    classify_for_photos,
    list_source_files,
    make_batch_id,
    max_batch_bytes,
)

NO_RESERVE = ReservePolicy(percent_free=0.0, absolute_bytes=0)
OPEN_BATCH = BatchPolicy()


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _jpeg_with_exif(path: Path, when: str = "2024:05:01 10:00:00") -> None:
    image = Image.new("RGB", (8, 6), "red")
    exif = Image.Exif()
    exif[36867] = when
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, exif=exif)


def test_max_batch_bytes_applies_reserve_without_halving() -> None:
    assert max_batch_bytes(1000, NO_RESERVE) == 1000
    assert max_batch_bytes(1000, ReservePolicy(percent_free=0.0, absolute_bytes=200)) == 800
    assert max_batch_bytes(1000, ReservePolicy(percent_free=0.5, absolute_bytes=0)) == 500
    assert max_batch_bytes(100, ReservePolicy(percent_free=0.0, absolute_bytes=100)) == 0


def test_capacity_boundary_exact_fit_and_one_byte_short(tmp_path: Path) -> None:
    source = tmp_path / "src"
    write(source / "f.jpg", b"x" * 100)
    fits = build_plan(
        source,
        destination_root=tmp_path / "dest",
        destination_hashes=set(),
        index=DestinationIndex(),
        free_bytes=100,
        reserve=NO_RESERVE,
        batch=OPEN_BATCH,
    )
    assert len(fits.selected) == 1
    short = build_plan(
        source,
        destination_root=tmp_path / "dest",
        destination_hashes=set(),
        index=DestinationIndex(),
        free_bytes=99,
        reserve=NO_RESERVE,
        batch=OPEN_BATCH,
    )
    assert short.selected == []
    assert len(short.no_space) == 1


def test_smallest_first_selection_and_no_space_bucket(tmp_path: Path) -> None:
    source = tmp_path / "src"
    write(source / "large.jpg", b"x" * 3000)
    write(source / "small.jpg", b"x" * 1000)
    write(source / "medium.jpg", b"x" * 2000)
    plan = build_plan(
        source,
        destination_root=tmp_path / "dest",
        destination_hashes=set(),
        index=DestinationIndex(),
        free_bytes=5000,
        reserve=NO_RESERVE,
        batch=OPEN_BATCH,
    )
    assert [entry.rel_path for entry in plan.selected] == ["small.jpg", "medium.jpg"]
    assert [entry.rel_path for entry in plan.no_space] == ["large.jpg"]


def test_dedup_by_destination_hash_and_secondary_key(tmp_path: Path) -> None:
    source = tmp_path / "src"
    destination = tmp_path / "dest"
    write(source / "a.jpg", b"already-backed-up")
    write(source / "c.jpg", b"brand new")
    b_path = source / "b.jpg"
    _jpeg_with_exif(b_path)
    key = extract_secondary_key(b_path)
    assert key is not None
    write(destination / "somewhere" / "b.jpg", b"indexed copy")
    index = DestinationIndex(by_secondary={key: "somewhere/b.jpg"})
    plan = build_plan(
        source,
        destination_root=destination,
        destination_hashes={sha256_file(source / "a.jpg")},
        index=index,
        free_bytes=10**9,
        reserve=NO_RESERVE,
        batch=OPEN_BATCH,
    )
    assert [entry.rel_path for entry in plan.selected] == ["c.jpg"]
    assert {entry.rel_path for entry in plan.dedup_skipped} == {"a.jpg", "b.jpg"}


def test_stale_secondary_index_does_not_skip_missing_destination_copy(tmp_path: Path) -> None:
    source = tmp_path / "src"
    destination = tmp_path / "dest"
    b_path = source / "b.jpg"
    _jpeg_with_exif(b_path)
    key = extract_secondary_key(b_path)
    assert key is not None
    index = DestinationIndex(by_secondary={key: "somewhere/b.jpg"})
    plan = build_plan(
        source,
        destination_root=destination,
        destination_hashes=set(),
        index=index,
        free_bytes=10**9,
        reserve=NO_RESERVE,
        batch=OPEN_BATCH,
    )
    assert [entry.rel_path for entry in plan.selected] == ["b.jpg"]
    assert plan.dedup_skipped == []


def test_nfc_collision_between_source_files_is_a_hard_stop(tmp_path: Path) -> None:
    source = tmp_path / "src"
    write(source / "caf\u00e9.jpg", b"nfc")
    write(source / "cafe\u0301.jpg", b"nfd")
    with pytest.raises(PathGuardError, match="normalize to the same path"):
        build_plan(
            source,
            destination_root=tmp_path / "dest",
            destination_hashes=set(),
            index=DestinationIndex(),
            free_bytes=10**9,
            reserve=NO_RESERVE,
            batch=OPEN_BATCH,
        )


def test_scan_excludes_junk_files(tmp_path: Path) -> None:
    source = tmp_path / "src"
    for name in ("Thumbs.db", "desktop.ini", "x.tmp", "y.TEMP", "takeout.json", "keep.jpg"):
        write(source / name, b"x")
    names = {path.name for path in list_source_files(source)}
    assert names == {"keep.jpg"}


def test_classify_for_photos_caps_and_types() -> None:
    from pixle_backup.pipeline.push import PHOTO_MAX_BYTES, VIDEO_MAX_BYTES

    assert classify_for_photos("a.jpg", 100) is None
    assert classify_for_photos("a.MP4", 100) is None
    assert classify_for_photos("a.txt", 100) is not None
    assert classify_for_photos("noext", 100) is not None
    assert classify_for_photos("big.jpg", PHOTO_MAX_BYTES + 1) is not None
    assert classify_for_photos("big.mp4", VIDEO_MAX_BYTES + 1) is not None
    assert classify_for_photos("ok.mp4", VIDEO_MAX_BYTES) is None


def test_oversize_files_go_to_review_and_stay_out_of_the_batch(tmp_path: Path) -> None:
    from pixle_backup.pipeline.push import PHOTO_MAX_BYTES

    source = tmp_path / "src"
    huge = source / "huge.jpg"
    write(huge, b"x")
    os.truncate(huge, PHOTO_MAX_BYTES + 1)
    write(source / "ok.jpg", b"y" * 10)
    plan = build_plan(
        source,
        destination_root=tmp_path / "dest",
        destination_hashes=set(),
        index=DestinationIndex(),
        free_bytes=10**12,
        reserve=NO_RESERVE,
        batch=OPEN_BATCH,
    )
    assert [entry.rel_path for entry in plan.selected] == ["ok.jpg"]
    assert [entry.rel_path for entry in plan.no_space] == []
    assert [entry.rel_path for entry in plan.review_skipped] == ["huge.jpg"]


def test_unsupported_small_files_are_reviewed_but_still_backed_up(tmp_path: Path) -> None:
    source = tmp_path / "src"
    write(source / "notes.txt", b"x" * 10)
    plan = build_plan(
        source,
        destination_root=tmp_path / "dest",
        destination_hashes=set(),
        index=DestinationIndex(),
        free_bytes=10**9,
        reserve=NO_RESERVE,
        batch=OPEN_BATCH,
    )
    assert [entry.rel_path for entry in plan.selected] == ["notes.txt"]
    assert [entry.rel_path for entry in plan.review_skipped] == ["notes.txt"]


def test_batch_file_cap_and_single_large_file_runs_alone(tmp_path: Path) -> None:
    source = tmp_path / "src"
    for name in ("a.jpg", "b.jpg", "c.jpg"):
        write(source / name, b"x" * 10)
    capped = build_plan(
        source,
        destination_root=tmp_path / "dest",
        destination_hashes=set(),
        index=DestinationIndex(),
        free_bytes=10**9,
        reserve=NO_RESERVE,
        batch=BatchPolicy(max_files=2, max_bytes=10**9),
    )
    assert len(capped.selected) == 2
    assert len(capped.no_space) == 1

    lone_source = tmp_path / "lone"
    write(lone_source / "big.mp4", b"x" * 100)
    lone = build_plan(
        lone_source,
        destination_root=tmp_path / "dest",
        destination_hashes=set(),
        index=DestinationIndex(),
        free_bytes=1000,
        reserve=NO_RESERVE,
        batch=BatchPolicy(max_files=200, max_bytes=50),
    )
    assert [entry.rel_path for entry in lone.selected] == ["big.mp4"]


def test_make_batch_id_contains_time_and_is_unique() -> None:
    now = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    one = make_batch_id(now)
    two = make_batch_id(now)
    assert one.startswith("b20260501_120000")
    assert one != two
