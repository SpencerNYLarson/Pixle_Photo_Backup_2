"""Path normalization and containment guards."""

from __future__ import annotations

import unicodedata
from pathlib import Path

from pixle_backup.core.errors import PathGuardError

_UNSAFE_REL_CHARS = ("*", "?")


def normalize_name(value: str) -> str:
    """Normalize to NFC for stable comparisons across platforms."""
    return unicodedata.normalize("NFC", value)


def normalize_rel_path(raw: str) -> str:
    """Manifest/device relative path: POSIX separators, NFC names."""
    return normalize_name(raw.replace("\\", "/"))


def is_safe_rel_path(raw: str) -> bool:
    """True if raw is a relative POSIX path with no traversal or wildcards."""
    value = normalize_rel_path(raw)
    if not value or value.startswith("/") or value.endswith("/"):
        return False
    segments = value.split("/")
    if any(segment in ("", ".", "..") for segment in segments):
        return False
    return not any(char in segment for segment in segments for char in _UNSAFE_REL_CHARS)


def validate_device_path(raw: str) -> str:
    """Validate and normalize an absolute POSIX device path (e.g. /sdcard/DCIM/x)."""
    value = normalize_name(raw)
    if not value.startswith("/"):
        raise ValueError(f"device path must be absolute: {raw!r}")
    segments = value.split("/")
    for segment in segments[1:]:
        if segment in ("", ".", ".."):
            raise ValueError(f"device path has an unsafe segment: {raw!r}")
        if any(char in segment for char in _UNSAFE_REL_CHARS):
            raise ValueError(f"device path contains a wildcard: {raw!r}")
    return value


def is_within(candidate: Path, root: Path) -> bool:
    """True if candidate resolves to root or is inside root."""
    resolved_root = root.resolve()
    resolved_candidate = candidate.resolve()
    return resolved_candidate == resolved_root or resolved_root in resolved_candidate.parents


def roots_disjoint(a: Path, b: Path) -> bool:
    """True if the two directories share no ancestry in either direction."""
    return not is_within(a, b) and not is_within(b, a)


def resolve_under(root: Path, rel_path: str) -> Path:
    """Resolve a safe relative path under root, refusing escapes."""
    if not is_safe_rel_path(rel_path):
        raise PathGuardError(f"unsafe relative path: {rel_path!r}")
    resolved_root = root.resolve()
    candidate = (resolved_root / normalize_rel_path(rel_path)).resolve()
    if not is_within(candidate, resolved_root):
        raise PathGuardError(f"path escapes root: {rel_path!r} not under {root}")
    return candidate
