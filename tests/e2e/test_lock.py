"""A second instance is blocked by the run lock."""

from __future__ import annotations

from pixle_backup.core.lock import RunLock

from .conftest import T0, E2EEnv


def test_second_instance_blocked_by_lock(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    with RunLock(e2e.state_dir):
        result = e2e.run_cli("push", now=T0)
    assert result.returncode == 7, result.stdout + result.stderr
    assert "another pixle-backup run" in result.stdout
    assert not (e2e.state_dir / "batches.json").exists()
    assert list(e2e.snapshot()["source"]) == ["a.jpg"]
