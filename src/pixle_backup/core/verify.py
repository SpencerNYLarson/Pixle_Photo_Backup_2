"""Copy source files to the PC destination with SHA-256 verification."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from pixle_backup.core.hashing import sha256_file
from pixle_backup.core.pathguard import resolve_under, resolve_under_fuzzy


@dataclass(frozen=True)
class CopyResult:
    rel_path: str
    verified: bool
    duplicate: bool
    error: str | None = None


def copy_verify(
    source_root: Path,
    destination_root: Path,
    rel_path: str,
    expected_sha256: str | None = None,
) -> CopyResult:
    """Copy one file into the destination and verify hashes.

    ``expected_sha256`` is the hash recorded when the batch was pushed. A
    mismatch means the source changed after the push, so the batch artifact can
    no longer be verified (hard failure; nothing is deleted).

    A destination file with identical content is a duplicate: it is left as it
    is and reported (the caller decides how to treat the local source copy).
    Unsafe rel_path values raise PathGuardError (hard stop upstream).
    """
    source = resolve_under_fuzzy(source_root, rel_path)
    destination = resolve_under(destination_root, rel_path)
    if not source.is_file():
        return CopyResult(rel_path, verified=False, duplicate=False, error="source file missing")
    try:
        source_hash = sha256_file(source)
    except OSError as exc:
        return CopyResult(rel_path, False, False, f"cannot read source: {exc}")
    if expected_sha256 is not None and source_hash != expected_sha256:
        return CopyResult(
            rel_path, verified=False, duplicate=False, error="source changed since push"
        )
    if destination.is_file():
        match = _destination_matches(destination, source_hash)
        if match is True:
            return CopyResult(rel_path, True, True)
        if isinstance(match, str):
            return CopyResult(rel_path, False, False, match)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    except OSError as exc:
        return CopyResult(rel_path, False, False, f"copy failed: {exc}")
    if sha256_file(destination) != source_hash:
        return CopyResult(rel_path, False, False, "hash mismatch after copy")
    return CopyResult(rel_path, True, False)


def _hash_matches(path: Path, expected: str) -> str | None:
    """Return None when path hashes to expected, else an error message."""
    try:
        if sha256_file(path) != expected:
            return "hash mismatch"
    except OSError as exc:
        return f"cannot read destination: {exc}"
    return None


def _destination_matches(destination: Path, source_hash: str) -> bool | str:
    """True when destination holds source_hash; error string when unreadable."""
    if not destination.is_file():
        return False
    problem = _hash_matches(destination, source_hash)
    if problem is None:
        return True
    if problem.startswith("cannot read destination"):
        return problem
    return False


def verify_destination_copy(
    destination_root: Path, rel_path: str, expected_sha256: str
) -> str | None:
    """Re-check a destination copy verified in an earlier run.

    Deletion is authorized only by a hash check that ran in this process; a
    stale ``destination_verified`` flag alone is never trusted. Returns an
    error message when the copy is missing or no longer matches, else None.
    """
    destination = resolve_under(destination_root, rel_path)
    if not destination.is_file():
        return "destination copy missing at delete time"
    problem = _hash_matches(destination, expected_sha256)
    if problem is None:
        return None
    if problem.startswith("cannot read destination"):
        return problem
    return "destination copy changed since verification"
