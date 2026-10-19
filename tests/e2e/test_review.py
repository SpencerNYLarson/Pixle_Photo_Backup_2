"""Review flow: unsupported media is recorded, small files still back up."""

from __future__ import annotations

import json
import os

from .conftest import E2EEnv, after_ready


def test_unsupported_small_file_backed_up_and_recorded(e2e: E2EEnv) -> None:
    e2e.write_source("photo.jpg", b"pixels")
    e2e.write_source("notes.xyz", b"unknown but small")
    push = e2e.push_now()
    assert push.returncode == 0, push.stdout + push.stderr
    assert "review: 1 file(s) need a human decision" in push.stdout

    done_at = after_ready(e2e)
    resume = e2e.run_cli("resume", "--confirm-cloud", now=done_at)
    assert resume.returncode == 0, resume.stdout + resume.stderr
    assert (e2e.dest / "photo.jpg").read_bytes() == b"pixels"
    assert (e2e.dest / "notes.xyz").read_bytes() == b"unknown but small"

    review = json.loads((e2e.state_dir / "files-to-review.json").read_text(encoding="utf-8"))
    assert [item["rel_path"] for item in review["reviews"]] == ["notes.xyz"]

    rerun = e2e.run_cli("push", now=done_at)
    assert rerun.returncode == 0
    review2 = json.loads(
        (e2e.state_dir / "files-to-review.json").read_text(encoding="utf-8")
    )
    assert review2 == review


def test_oversize_photo_left_in_source_and_recorded(e2e: E2EEnv) -> None:
    e2e.write_source("ok.jpg", b"pixels")
    big = e2e.source / "huge.jpg"
    big.write_bytes(b"")
    os.truncate(big, 201 * 1024 * 1024)

    push = e2e.push_now()
    assert push.returncode == 0, push.stdout + push.stderr
    assert "review: 1 file(s) need a human decision" in push.stdout

    resume = e2e.run_cli("resume", "--confirm-cloud", now=after_ready(e2e))
    assert resume.returncode == 0, resume.stdout + resume.stderr
    assert (e2e.dest / "ok.jpg").read_bytes() == b"pixels"
    assert (e2e.source / "huge.jpg").exists()
    assert not (e2e.dest / "huge.jpg").exists()

    review = json.loads((e2e.state_dir / "files-to-review.json").read_text(encoding="utf-8"))
    assert [item["rel_path"] for item in review["reviews"]] == ["huge.jpg"]
