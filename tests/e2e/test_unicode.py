"""Unicode/NFC filenames survive the CLI under an ascii-only console."""

from __future__ import annotations

import unicodedata

from .conftest import E2EEnv, after_ready, nfc


def test_nfd_names_round_trip_end_to_end(e2e: E2EEnv) -> None:
    nfd_name = unicodedata.normalize("NFD", "café.jpg")
    assert nfd_name != nfc(nfd_name)
    e2e.write_source(nfd_name, b"unicode-bytes")
    e2e.write_source("日本語.jpg", b"cjk-bytes")

    push = e2e.push_now()
    assert push.returncode == 0, push.stdout + push.stderr

    resume = e2e.run_cli("resume", "--confirm-cloud", now=after_ready(e2e))
    assert resume.returncode == 0, resume.stdout + resume.stderr

    snap = e2e.snapshot()
    assert snap["source"] == {}
    assert snap["sim"] == {}
    assert sorted(snap["dest"]) == [nfc(nfd_name), "日本語.jpg"]
    assert (e2e.dest / nfc(nfd_name)).read_bytes() == b"unicode-bytes"
    assert (e2e.dest / "日本語.jpg").read_bytes() == b"cjk-bytes"
