"""Exit codes and typed errors.

The exit code table is the contract documented in docs/design.md.
"""

from __future__ import annotations

from enum import IntEnum
from typing import ClassVar


class ExitCode(IntEnum):
    SUCCESS = 0
    USAGE = 2
    PREFLIGHT_FAILED = 3
    WAIT_NOT_ELAPSED = 4
    DEVICE_UNAVAILABLE = 5
    VERIFICATION_FAILED = 6
    STATE_INCONSISTENT = 7


class PixleError(Exception):
    """Base class for expected failures carrying an exit code."""

    exit_code: ClassVar[ExitCode]


class PreflightError(PixleError):
    """A preflight check failed (environment not ready)."""

    exit_code = ExitCode.PREFLIGHT_FAILED


class ConfigError(PreflightError):
    """Configuration missing, malformed, or unsafe."""


class StateError(PixleError):
    """State files missing, corrupt, or inconsistent: hard stop."""

    exit_code = ExitCode.STATE_INCONSISTENT


class WaitNotElapsedError(PixleError):
    """The batch wait period has not elapsed; nothing was mutated."""

    exit_code = ExitCode.WAIT_NOT_ELAPSED


class PathGuardError(StateError):
    """A path failed a containment or safety guard."""
