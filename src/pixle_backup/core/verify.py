"""Copy source files to the PC destination with SHA-256 verification."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from pixle_backup.core.dedup import sha256_file
from pixle_backup.core.pathguard import resolve_under


@dataclass(frozen=True)
class CopyResult:
    rel_path: str
    verified: bool
    duplicate: bool
    error: str | None = None
    source_hash: str | None = None


def copy_verify(source_root: Path, destination_root: Path, rel_path: str) -> CopyResult:
    """Copy one file into the destination and verify hashes.

    A destination file with identical content is a duplicate: it is left as it
    is and reported (the caller decides how to treat the local source copy).
    Unsafe rel_path values raise PathGuardError (hard stop upstream).
    """
    source = resolve_under(source_root, rel_path)
    destination = resolve_under(destination_root, rel_path)
    if not source.is_file():
        return CopyResult(rel_path, verified=False, duplicate=False, error="source file missing")
    source_hash = sha256_file(source)
    if destination.is_file():
        try:
            if sha256_file(destination) == source_hash:
                return CopyResult(rel_path, True, True, None, source_hash)
        except OSError as exc:
            return CopyResult(rel_path, False, False, f"cannot read destination: {exc}")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    except OSError as exc:
        return CopyResult(rel_path, False, False, f"copy failed: {exc}")
    if sha256_file(destination) != source_hash:
        return CopyResult(rel_path, False, False, "hash mismatch after copy")
    return CopyResult(rel_path, True, False, None, source_hash)
