import tarfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from pixle_backup.config import ReservePolicy
from pixle_backup.core.dedup import extract_secondary_key, sha256_file
from pixle_backup.core.errors import PathGuardError
from pixle_backup.core.models import DestinationIndex
from pixle_backup.pipeline.push import (
    Plan,
    PlanFile,
    build_plan,
    create_archive,
    list_source_files,
    make_batch_id,
    max_batch_bytes,
)

NO_RESERVE = ReservePolicy(percent_free=0.0, absolute_bytes=0)


def write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def _jpeg_with_exif(path: Path, when: str = "2024:05:01 10:00:00") -> None:
    image = Image.new("RGB", (8, 6), "red")
    exif = Image.Exif()
    exif[36867] = when
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, exif=exif)


def test_max_batch_bytes_applies_two_times_and_reserve() -> None:
    assert max_batch_bytes(1000, NO_RESERVE) == 500
    assert max_batch_bytes(1000, ReservePolicy(percent_free=0.0, absolute_bytes=200)) == 400
    assert max_batch_bytes(1000, ReservePolicy(percent_free=0.5, absolute_bytes=0)) == 250
    assert max_batch_bytes(100, ReservePolicy(percent_free=0.0, absolute_bytes=100)) == 0


def test_capacity_boundary_exact_fit_and_one_byte_short(tmp_path: Path) -> None:
    source = tmp_path / "src"
    write(source / "f.bin", b"x" * 100)
    fits = build_plan(
        source,
        destination_root=tmp_path / "dest",
        destination_hashes=set(),
        index=DestinationIndex(),
        free_bytes=200,
        reserve=NO_RESERVE,
    )
    assert len(fits.selected) == 1
    short = build_plan(
        source,
        destination_root=tmp_path / "dest",
        destination_hashes=set(),
        index=DestinationIndex(),
        free_bytes=199,
        reserve=NO_RESERVE,
    )
    assert short.selected == []
    assert len(short.no_space) == 1


def test_smallest_first_selection_and_no_space_bucket(tmp_path: Path) -> None:
    source = tmp_path / "src"
    write(source / "large.bin", b"x" * 3000)
    write(source / "small.bin", b"x" * 1000)
    write(source / "medium.bin", b"x" * 2000)
    plan = build_plan(
        source,
        destination_root=tmp_path / "dest",
        destination_hashes=set(),
        index=DestinationIndex(),
        free_bytes=6000,
        reserve=NO_RESERVE,
    )
    assert [entry.rel_path for entry in plan.selected] == ["small.bin", "medium.bin"]
    assert [entry.rel_path for entry in plan.no_space] == ["large.bin"]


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
        )


def test_scan_excludes_junk_files(tmp_path: Path) -> None:
    source = tmp_path / "src"
    for name in ("Thumbs.db", "desktop.ini", "x.tmp", "y.TEMP", "keep.jpg"):
        write(source / name, b"x")
    names = {path.name for path in list_source_files(source)}
    assert names == {"keep.jpg"}


def test_create_archive_preserves_relative_layout(tmp_path: Path) -> None:
    source = tmp_path / "src"
    write(source / "2024" / "a.jpg", b"aaa")
    write(source / "b.jpg", b"bb")
    plan = Plan(
        selected=[
            PlanFile("2024/a.jpg", source / "2024" / "a.jpg", 3, "h1"),
            PlanFile("b.jpg", source / "b.jpg", 2, "h2"),
        ]
    )
    archive = tmp_path / "batch.tar.gz"
    create_archive(plan, archive)
    with tarfile.open(archive) as bundle:
        assert sorted(bundle.getnames()) == ["2024/a.jpg", "b.jpg"]
        assert bundle.extractfile("2024/a.jpg").read() == b"aaa"


def test_make_batch_id_contains_time_and_is_unique() -> None:
    now = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    one = make_batch_id(now)
    two = make_batch_id(now)
    assert one.startswith("b20260501_120000")
    assert one != two
