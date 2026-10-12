"""Single-instance lock: one push/resume at a time per state directory.

The lock is an OS-held file lock, so it is released automatically when the
process exits (even on crash): there is no stale-lock cleanup. Acquiring while
another run holds it raises StateError (exit 7).
"""

from __future__ import annotations

import os
from pathlib import Path
from types import TracebackType
from typing import IO

from pixle_backup.core.errors import StateError

LOCK_FILENAME = "run.lock"


class RunLock:
    """Exclusive lock over the state directory (context manager)."""

    def __init__(self, state_dir: Path) -> None:
        self._path = Path(state_dir) / LOCK_FILENAME
        self._handle: IO[str] | None = None

    def acquire(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self._path, "a+", encoding="utf-8")
        try:
            if handle.seek(0, os.SEEK_END) == 0:
                handle.write("0")
                handle.flush()
            handle.seek(0)
            self._lock(handle)
        except OSError as exc:
            handle.close()
            raise StateError(
                f"another pixle-backup run is in progress (lock held on {self._path})"
            ) from exc
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
        self._handle = handle

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            self._unlock(self._handle)
        finally:
            self._handle.close()
            self._handle = None

    def __enter__(self) -> RunLock:
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()

    @staticmethod
    def _lock(handle: IO[str]) -> None:
        if os.name == "nt":  # pragma: no cover - Windows only
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _unlock(handle: IO[str]) -> None:
        if os.name == "nt":  # pragma: no cover - Windows only
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
