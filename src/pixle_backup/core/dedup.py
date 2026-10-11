"""Dedup primitives: content hashing and the EXIF secondary key.

SHA-256 is the primary dedup identity. The EXIF secondary key is a weaker
heuristic used only to skip re-pushing copies the destination already holds;
v2 requires DateTimeOriginal to be present so the key never degrades into a
size+extension match (a false positive would silently skip a real photo).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import ExifTags, Image

CHUNK_SIZE = 1024 * 1024

IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".heic", ".webp", ".tif", ".tiff"})
VIDEO_SUFFIXES = frozenset(
    {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".3gp", ".webm", ".mpg", ".mpeg", ".wmv", ".mts"}
)


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def directory_hash_set(root: str | Path) -> set[str]:
    """SHA-256 of every file under root (v1 fidelity: destination is re-hashed).

    Unreadable files are skipped rather than failing the whole scan; a skipped
    file can only cause a re-push, never a wrong deletion.
    """
    digests: set[str] = set()
    directory = Path(root)
    if not directory.is_dir():
        return digests
    for path in directory.rglob("*"):
        if not path.is_file():
            continue
        try:
            digests.add(sha256_file(path))
        except OSError:
            continue
    return digests


def media_type(path: str | Path) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return "image"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    return "other"


def extract_secondary_key(path: str | Path) -> str | None:
    """Stable EXIF-based key for images, or None when unavailable.

    Best-effort by design: unreadable or metadata-free files return None and
    fall back to hash-only dedup.
    """
    file_path = Path(path)
    if media_type(file_path) != "image":
        return None
    try:
        with Image.open(file_path) as image:
            ifd0: dict[int, object] = dict(image.getexif())
            exif_ifd: dict[int, object] = dict(image.getexif().get_ifd(ExifTags.IFD.Exif))
            merged = {**ifd0, **exif_ifd}
            taken = merged.get(ExifTags.Base.DateTimeOriginal)
            if not taken:
                return None
            fields = [
                str(taken),
                str(merged.get(ExifTags.Base.SubsecTimeOriginal) or ""),
                str(merged.get(ExifTags.Base.Make) or ""),
                str(merged.get(ExifTags.Base.Model) or ""),
                str(merged.get(ExifTags.Base.Orientation) or ""),
                str(image.size[0]),
                str(image.size[1]),
                file_path.suffix.lower(),
            ]
        return "|".join(fields)
    except Exception:
        return None
