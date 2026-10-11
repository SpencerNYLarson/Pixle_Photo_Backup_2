import unicodedata
from pathlib import Path

import pytest

from pixle_backup.core.errors import PathGuardError
from pixle_backup.core.pathguard import (
    is_safe_rel_path,
    normalize_rel_path,
    resolve_under,
    roots_disjoint,
    validate_device_path,
)


def test_nfd_and_nfc_compare_equal() -> None:
    nfd = unicodedata.normalize("NFD", "café.jpg")
    nfc = unicodedata.normalize("NFC", "café.jpg")
    assert nfd != nfc
    assert normalize_rel_path(nfd) == normalize_rel_path(nfc)
    assert normalize_rel_path(nfd) == nfc


def test_backslashes_normalize_to_posix() -> None:
    assert normalize_rel_path("a\\b\\c.jpg") == "a/b/c.jpg"


@pytest.mark.parametrize("good", ["a.jpg", "dir/a.jpg", "dir/sub/a.jpg", "a\\b.jpg"])
def test_safe_relative_paths(good: str) -> None:
    assert is_safe_rel_path(good)


@pytest.mark.parametrize(
    "bad",
    ["", "/abs.jpg", "a//b.jpg", "a/../b.jpg", "..", "a/", "a/*.jpg", "a/?.jpg", "./a.jpg"],
)
def test_unsafe_relative_paths(bad: str) -> None:
    assert not is_safe_rel_path(bad)


def test_validate_device_path_accepts_absolute_posix() -> None:
    assert validate_device_path("/sdcard/DCIM/PixleBackup") == "/sdcard/DCIM/PixleBackup"


@pytest.mark.parametrize("bad", ["sdcard/DCIM", "/sdcard/..", "/sdcard/*", "/sdcard/a//b"])
def test_validate_device_path_rejects(bad: str) -> None:
    with pytest.raises(ValueError):
        validate_device_path(bad)


def test_resolve_under_blocks_traversal_and_wildcards(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    for bad in ["../escape.jpg", "a/../../x.jpg", "*.jpg"]:
        with pytest.raises(PathGuardError):
            resolve_under(root, bad)


def test_resolve_under_blocks_symlink_escape(tmp_path: Path) -> None:
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(PathGuardError):
        resolve_under(root, "link/photo.jpg")


def test_resolve_under_allows_plain_child(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    assert resolve_under(root, "sub/photo.jpg") == (root / "sub/photo.jpg").resolve()


def test_roots_disjoint(tmp_path: Path) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    assert roots_disjoint(a, b)
    assert not roots_disjoint(a, a)
    assert not roots_disjoint(a, a / "inner")
    assert not roots_disjoint(a / "inner", a)
