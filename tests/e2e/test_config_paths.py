"""Config and manifest path guards: overlap and escapes never delete."""

from __future__ import annotations

import json

import pytest

from .conftest import T0, E2EEnv, after_ready


def _rewrite_config(e2e: E2EEnv, source: str, dest: str) -> None:
    path = e2e.config_dir / "pixle.config.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["sourcePath"] = source
    raw["destinationPath"] = dest
    path.write_text(json.dumps(raw), encoding="utf-8")


def test_destination_nested_in_source_rejected_at_load(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    _rewrite_config(e2e, str(e2e.source), str(e2e.source / "dest"))

    before = e2e.snapshot()
    preflight = e2e.run_cli("preflight", now=T0)
    assert preflight.returncode == 3, preflight.stdout + preflight.stderr
    assert "must not overlap" in preflight.stdout
    assert e2e.snapshot() == before


def test_source_nested_in_destination_rejected_at_load(e2e: E2EEnv) -> None:
    nested = e2e.tmp_path / "dest" / "src"
    nested.mkdir(parents=True)
    (nested / "a.jpg").write_bytes(b"one")
    _rewrite_config(e2e, str(nested), str(e2e.tmp_path / "dest"))

    result = e2e.run_cli("push", now=T0)
    assert result.returncode == 3, result.stdout + result.stderr
    assert "must not overlap" in result.stdout
    assert not (e2e.state_dir / "batches.json").exists()


@pytest.mark.parametrize("bad_rel", ["../escape.jpg", "*.jpg", "/abs.jpg"])
def test_manifest_escapes_never_delete_anything(e2e: E2EEnv, bad_rel: str) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0

    path = e2e.state_dir / "batches.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    entry = dict(raw["batches"][0]["files"][0])
    entry["rel_path"] = bad_rel
    raw["batches"][0]["files"] = [entry]
    path.write_text(json.dumps(raw), encoding="utf-8")

    before = e2e.snapshot()
    resume = e2e.run_cli("resume", "--confirm-cloud", now=after_ready(e2e))
    assert resume.returncode == 7, resume.stdout + resume.stderr
    after = e2e.snapshot()
    assert after["source"] == before["source"]
    assert after["sim"] == before["sim"]
    assert after["dest"] == before["dest"]
