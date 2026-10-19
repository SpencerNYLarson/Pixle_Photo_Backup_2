"""Mixed-batch verification: only verified files are ever deleted."""

from __future__ import annotations

from .conftest import E2EEnv, after_ready


def test_failed_file_kept_verified_files_deleted(e2e: E2EEnv) -> None:
    e2e.write_source("good.jpg", b"good")
    e2e.write_source("bad.jpg", b"original")
    assert e2e.push_now().returncode == 0

    (e2e.source / "bad.jpg").write_bytes(b"changed after push")
    done_at = after_ready(e2e)

    resume = e2e.run_cli("resume", "--confirm-cloud", now=done_at)
    assert resume.returncode == 6, resume.stdout + resume.stderr
    assert "bad.jpg" in resume.stdout

    snap = e2e.snapshot()
    assert list(snap["dest"]) == ["good.jpg"]
    assert sorted(snap["source"]) == ["bad.jpg"]
    assert [p.split("/")[-1] for p in snap["sim"]] == ["bad.jpg"]

    (e2e.source / "bad.jpg").write_bytes(b"original")
    retry = e2e.run_cli("resume", "--confirm-cloud", now=done_at)
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert e2e.snapshot()["source"] == {}
    assert e2e.snapshot()["sim"] == {}
    assert sorted(e2e.snapshot()["dest"]) == ["bad.jpg", "good.jpg"]


def test_duplicate_content_moved_to_duplicates_never_deleted(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"dup")
    e2e.write_source("b.jpg", b"fresh")
    assert e2e.push_now().returncode == 0

    (e2e.dest / "a.jpg").parent.mkdir(parents=True, exist_ok=True)
    (e2e.dest / "a.jpg").write_bytes(b"dup")
    done_at = after_ready(e2e)

    resume = e2e.run_cli("resume", "--confirm-cloud", now=done_at)
    assert resume.returncode == 0, resume.stdout + resume.stderr
    assert "duplicates moved: 1" in resume.stdout

    moved = e2e.tmp_path / "duplicates" / "a.jpg"
    assert moved.read_bytes() == b"dup"
    assert not (e2e.source / "a.jpg").exists()
    assert (e2e.dest / "b.jpg").read_bytes() == b"fresh"
    assert e2e.snapshot()["sim"] == {}
