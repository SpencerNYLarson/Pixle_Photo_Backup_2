"""Device-side safety through the real CLI with PIXLE_SIM_FAULTS."""

from __future__ import annotations

from .conftest import T0, E2EEnv, after_ready


def test_remote_delete_failure_preserves_local_copy(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0
    done_at = after_ready(e2e)

    resume = e2e.run_cli(
        "resume",
        "--confirm-cloud",
        now=done_at,
        faults={"faults": {"fail_next_remove": True}},
    )
    assert resume.returncode == 6, resume.stdout + resume.stderr
    assert "remote delete failed" in resume.stdout

    snap = e2e.snapshot()
    assert list(snap["source"]) == ["a.jpg"]
    assert [p.split("/")[-1] for p in snap["sim"]] == ["a.jpg"]
    assert list(snap["dest"]) == ["a.jpg"]

    audit = (e2e.logs_dir / "audit.jsonl").read_text(encoding="utf-8")
    assert '"scope": "remote"' in audit and '"result": "failed"' in audit

    retry = e2e.run_cli("resume", "--confirm-cloud", now=done_at)
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert e2e.snapshot()["source"] == {}
    assert e2e.snapshot()["sim"] == {}


def test_offline_device_blocks_resume_without_mutation(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0

    before = e2e.snapshot()
    resume = e2e.run_cli(
        "resume", "--confirm-cloud", now=after_ready(e2e), faults={"device_state": "offline"}
    )
    assert resume.returncode == 5, resume.stdout + resume.stderr
    assert e2e.snapshot() == before


def test_hot_device_pauses_resume_without_mutation(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0

    before = e2e.snapshot()
    resume = e2e.run_cli(
        "resume",
        "--confirm-cloud",
        now=after_ready(e2e),
        faults={"battery_temp_c": 44.0},
    )
    assert resume.returncode == 4, resume.stdout + resume.stderr
    assert "battery is hot" in resume.stdout
    assert e2e.snapshot() == before


def test_hot_device_blocks_push_without_state_write(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    push = e2e.run_cli("push", now=T0, faults={"battery_temp_c": 44.0})
    assert push.returncode == 3, push.stdout + push.stderr
    assert "battery is hot" in push.stdout
    assert not (e2e.state_dir / "batches.json").exists()
    assert e2e.snapshot()["source"] == {"a.jpg": e2e.snapshot()["source"]["a.jpg"]}


def test_cool_device_resume_proceeds(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    assert e2e.push_now().returncode == 0

    resume = e2e.run_cli(
        "resume",
        "--confirm-cloud",
        now=after_ready(e2e),
        faults={"battery_temp_c": 42.0},
    )
    assert resume.returncode == 0, resume.stdout + resume.stderr
    assert e2e.snapshot()["source"] == {}


def test_invalid_sim_faults_file_rejected(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    bad = e2e.run_cli("push", now=T0, faults={"bogus_key": True})
    assert bad.returncode == 3, bad.stdout + bad.stderr
    assert "PIXLE_SIM_FAULTS" in bad.stdout
    assert not (e2e.state_dir / "batches.json").exists()


def test_interrupted_batch_resumes_without_data_loss(e2e: E2EEnv) -> None:
    e2e.write_source("a.jpg", b"one")
    e2e.write_source("b.jpg", b"two")
    e2e.write_source("c.jpg", b"three")
    assert e2e.push_now().returncode == 0
    done_at = after_ready(e2e)

    interrupted = e2e.run_cli(
        "resume",
        "--confirm-cloud",
        now=done_at,
        faults={"faults": {"fail_next_remove": True}},
    )
    assert interrupted.returncode == 6, interrupted.stdout + interrupted.stderr

    mid = e2e.snapshot()
    assert sorted(mid["dest"]) == ["a.jpg", "b.jpg", "c.jpg"]
    assert len(mid["source"]) == 1
    assert len(mid["sim"]) == 1

    retry = e2e.run_cli("resume", "--confirm-cloud", now=done_at)
    assert retry.returncode == 0, retry.stdout + retry.stderr
    final = e2e.snapshot()
    assert final["source"] == {}
    assert final["sim"] == {}
    assert sorted(final["dest"]) == ["a.jpg", "b.jpg", "c.jpg"]
