"""Cloud-confirm gate: the timer alone never authorizes deletion."""

from __future__ import annotations

from .conftest import E2EEnv, after_ready


def test_unconfirmed_resume_copies_and_verifies_but_deletes_nothing(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0

    resume = e2e.run_cli("resume", now=after_ready(e2e))
    assert resume.returncode == 6, resume.stdout + resume.stderr
    assert "cloud backup not confirmed" in resume.stdout

    snap = e2e.snapshot()
    assert list(snap["dest"]) == ["a.jpg"]
    assert list(snap["source"]) == ["a.jpg"]
    assert [p.split("/")[-1] for p in snap["sim"]] == ["a.jpg"]

    confirm = e2e.run_cli("resume", "--confirm-cloud", now=after_ready(e2e))
    assert confirm.returncode == 0, confirm.stdout + confirm.stderr
    assert e2e.snapshot()["source"] == {}
    assert e2e.snapshot()["sim"] == {}


def test_status_reports_cloud_confirmation(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0

    assert "cloud confirmed: no" in e2e.run_cli("status", now=after_ready(e2e)).stdout

    assert e2e.run_cli("resume", now=after_ready(e2e)).returncode == 6
    assert "cloud confirmed: no" in e2e.run_cli("status", now=after_ready(e2e)).stdout

    assert e2e.run_cli("resume", "--confirm-cloud", now=after_ready(e2e)).returncode == 0
