"""Hard stops: corrupt state or missing wait metadata mutates nothing."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from .conftest import T0, E2EEnv


def _rewrite_batches(e2e: E2EEnv, mutate) -> None:
    path = e2e.state_dir / "batches.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    mutate(raw)
    path.write_text(json.dumps(raw), encoding="utf-8")


def test_missing_wait_metadata_hard_stops_before_mutation(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0
    _rewrite_batches(e2e, lambda raw: raw["batches"][0].__setitem__("ready_at", None))

    before = e2e.snapshot()
    resume = e2e.run_cli("resume", "--confirm-cloud", now=T0 + timedelta(minutes=11))
    assert resume.returncode == 7, resume.stdout + resume.stderr
    assert e2e.snapshot() == before


def test_missing_wait_metadata_hard_stops_with_skip_wait(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0
    _rewrite_batches(
        e2e, lambda raw: raw["batches"][0].__setitem__("push_completed_at", None)
    )

    before = e2e.snapshot()
    resume = e2e.run_cli("resume", "--skip-wait", "--confirm-cloud", now=T0)
    assert resume.returncode == 7, resume.stdout + resume.stderr
    assert e2e.snapshot() == before


def test_corrupt_batches_file_hard_stops_without_rewrite(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0
    path = e2e.state_dir / "batches.json"
    path.write_bytes(b"{not json")

    before = e2e.snapshot()
    resume = e2e.run_cli("resume", "--confirm-cloud", now=T0 + timedelta(minutes=11))
    assert resume.returncode == 7, resume.stdout + resume.stderr
    assert e2e.snapshot() == before


@pytest.mark.parametrize("schema", [1, 3, "two"])
def test_wrong_state_schema_hard_stops_without_rewrite(e2e: E2EEnv, schema) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0
    _rewrite_batches(e2e, lambda raw: raw.__setitem__("schema", schema))

    before = e2e.snapshot()
    resume = e2e.run_cli("resume", "--confirm-cloud", now=T0 + timedelta(minutes=11))
    assert resume.returncode == 7, resume.stdout + resume.stderr
    status = e2e.run_cli("status", now=T0 + timedelta(minutes=11))
    assert status.returncode == 7, status.stdout + status.stderr
    assert e2e.snapshot() == before


def test_missing_state_schema_hard_stops_without_rewrite(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0
    _rewrite_batches(e2e, lambda raw: raw.pop("schema"))

    before = e2e.snapshot()
    resume = e2e.run_cli("resume", "--confirm-cloud", now=T0 + timedelta(minutes=11))
    assert resume.returncode == 7, resume.stdout + resume.stderr
    assert e2e.snapshot() == before
