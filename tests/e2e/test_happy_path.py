"""Happy path: push -> wait -> verify -> delete via the real CLI."""

from __future__ import annotations

import hashlib
import json

from .conftest import T0, E2EEnv, after_ready


def test_push_wait_resume_deletes_verified_copies(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    e2e.write_source("sub/b.jpg", b"two")
    e2e.write_source("c.mp4", b"three" * 100)
    expected = {
        "a.jpg": hashlib.sha256(b"one").hexdigest(),
        "sub/b.jpg": hashlib.sha256(b"two").hexdigest(),
        "c.mp4": hashlib.sha256(b"three" * 100).hexdigest(),
    }

    assert e2e.run_cli("preflight", now=T0).returncode == 0

    push = e2e.push_now()
    assert push.returncode == 0, push.stdout + push.stderr
    assert "ready for resume at" in push.stdout

    status = e2e.run_cli("status", now=T0)
    assert status.returncode == 0, status.stdout + status.stderr
    assert "no batch in progress" not in status.stdout
    assert "cloud confirmed: no" in status.stdout

    done_at = after_ready(e2e)
    late = e2e.run_cli("resume", "--confirm-cloud", now=done_at)
    assert late.returncode == 0, late.stdout + late.stderr
    assert "verified 3" in late.stdout

    snap = e2e.snapshot()
    assert snap["dest"] == expected
    assert snap["sim"] == {}
    assert snap["source"] == {}

    state = json.loads((e2e.state_dir / "batches.json").read_text(encoding="utf-8"))
    assert state["current_batch"] is None
    assert state["statistics"]["total_files_backed_up"] == 3

    stats = e2e.run_cli("stats", now=done_at)
    assert stats.returncode == 0
    assert "files backed up: 3" in stats.stdout

    again = e2e.run_cli("resume", "--confirm-cloud", now=done_at)
    assert again.returncode == 0
    assert "nothing to resume" in again.stdout

    stats2 = e2e.run_cli("stats", now=done_at)
    assert "files backed up: 3" in stats2.stdout
    assert e2e.snapshot() == snap
