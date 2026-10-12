from pathlib import Path

import pytest

from pixle_backup.core.errors import StateError
from pixle_backup.core.lock import LOCK_FILENAME, RunLock


def test_second_acquire_refuses_and_release_allows_reacquire(tmp_path: Path) -> None:
    with RunLock(tmp_path):
        with pytest.raises(StateError, match="another pixle-backup run"):
            RunLock(tmp_path).acquire()
    again = RunLock(tmp_path)
    again.acquire()
    again.release()
    with RunLock(tmp_path):
        pass


def test_lock_file_holds_pid(tmp_path: Path) -> None:
    with RunLock(tmp_path):
        text = (tmp_path / LOCK_FILENAME).read_text(encoding="utf-8")
        assert text.isdigit()


def test_acquire_creates_missing_state_directory(tmp_path: Path) -> None:
    target = tmp_path / "deep" / "state"
    with RunLock(target):
        assert (target / LOCK_FILENAME).exists()
