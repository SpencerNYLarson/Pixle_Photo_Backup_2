import hashlib
from pathlib import Path

from PIL import Image

from pixle_backup.core.dedup import (
    directory_hash_set,
    extract_secondary_key,
    media_type,
    sha256_file,
)


def test_sha256_known_vector(tmp_path: Path) -> None:
    path = tmp_path / "abc.bin"
    path.write_bytes(b"abc")
    assert sha256_file(path) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


def test_sha256_streams_large_files(tmp_path: Path) -> None:
    data = bytes(range(256)) * (3 * 1024 * 1024 // 256)
    path = tmp_path / "big.bin"
    path.write_bytes(data)
    assert sha256_file(path) == hashlib.sha256(data).hexdigest()


def test_media_type() -> None:
    assert media_type("a.jpg") == "image"
    assert media_type("a.MP4") == "video"
    assert media_type("a.txt") == "other"


def _write_jpeg(path: Path, *, taken: str | None) -> None:
    image = Image.new("RGB", (8, 6), "red")
    if taken is None:
        image.save(path)
    else:
        exif = Image.Exif()
        exif[36867] = taken
        image.save(path, exif=exif)


def test_directory_hash_set(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.bin").write_bytes(b"abc")
    (tmp_path / "b.bin").write_bytes(b"def")
    assert directory_hash_set(tmp_path) == {
        hashlib.sha256(b"abc").hexdigest(),
        hashlib.sha256(b"def").hexdigest(),
    }
    assert directory_hash_set(tmp_path / "missing") == set()


def test_secondary_key_requires_datetime_original(tmp_path: Path) -> None:
    no_exif = tmp_path / "plain.jpg"
    _write_jpeg(no_exif, taken=None)
    assert extract_secondary_key(no_exif) is None


def test_secondary_key_is_stable_and_content_based(tmp_path: Path) -> None:
    one = tmp_path / "one.jpg"
    two = tmp_path / "two.jpg"
    _write_jpeg(one, taken="2024:05:01 10:00:00")
    _write_jpeg(two, taken="2024:05:01 10:00:00")
    key = extract_secondary_key(one)
    assert key is not None
    assert key == extract_secondary_key(one)
    assert key == extract_secondary_key(two)


def test_secondary_key_differs_with_timestamp(tmp_path: Path) -> None:
    one = tmp_path / "one.jpg"
    two = tmp_path / "two.jpg"
    _write_jpeg(one, taken="2024:05:01 10:00:00")
    _write_jpeg(two, taken="2025:06:02 11:00:00")
    assert extract_secondary_key(one) != extract_secondary_key(two)


def test_secondary_key_none_for_videos_and_corrupt_files(tmp_path: Path) -> None:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"not really a video")
    assert extract_secondary_key(video) is None
    corrupt = tmp_path / "corrupt.jpg"
    corrupt.write_bytes(b"not an image at all")
    assert extract_secondary_key(corrupt) is None
