"""Wait-boundary rules: early refusal, inclusive boundary, skip-wait honesty."""

from __future__ import annotations

from datetime import timedelta

from .conftest import T0, E2EEnv


def test_resume_one_second_before_ready_refuses_without_mutation(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0

    before = e2e.snapshot()
    early = e2e.run_cli("resume", "--confirm-cloud", now=e2e.ready_at() - timedelta(seconds=1))
    assert early.returncode == 4, early.stdout + early.stderr
    assert "wait period not elapsed" in early.stdout
    assert e2e.snapshot() == before


def test_resume_at_exact_ready_finalizes(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0

    at = e2e.run_cli("resume", "--confirm-cloud", now=e2e.ready_at())
    assert at.returncode == 0, at.stdout + at.stderr
    assert (e2e.dest / "a.jpg").read_bytes() == b"one"
    assert e2e.snapshot()["source"] == {}


def test_skip_wait_still_runs_sanity_and_verification(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0

    resume = e2e.run_cli("resume", "--skip-wait", "--confirm-cloud", now=T0)
    assert resume.returncode == 0, resume.stdout + resume.stderr
    assert (e2e.dest / "a.jpg").read_bytes() == b"one"
    assert e2e.snapshot()["source"] == {}


def test_skip_wait_with_tampered_source_fails_without_deleting(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0
    (e2e.source / "a.jpg").write_bytes(b"tampered")

    before = e2e.snapshot()
    resume = e2e.run_cli("resume", "--skip-wait", "--confirm-cloud", now=T0)
    assert resume.returncode == 6, resume.stdout + resume.stderr
    after = e2e.snapshot()
    assert after["source"] == before["source"]
    assert after["sim"] == before["sim"]
    assert after["dest"] == {}
