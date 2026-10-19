import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from pixle_backup.core.lock import RunLock

T0 = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)


def run_cli(
    args: list[str], env: dict[str, str], now: datetime | None
) -> subprocess.CompletedProcess[str]:
    environment = {**os.environ, **env}
    if now is not None:
        environment["PIXLE_FAKE_NOW"] = now.isoformat()
    return subprocess.run(
        [sys.executable, "-m", "pixle_backup", *args],
        capture_output=True,
        text=True,
        env=environment,
    )


@pytest.fixture
def cli_env(tmp_path: Path) -> dict:
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.jpg").write_bytes(b"one")
    (source / "sub").mkdir()
    (source / "sub" / "b.jpg").write_bytes(b"two")
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "pixle.config.json").write_text(
        json.dumps(
            {
                "sourcePath": str(source),
                "destinationPath": str(tmp_path / "destination"),
                "reservePolicy": {
                    "android": {"percentFree": 0.0, "absoluteBytes": 0},
                    "windows": {"percentFree": 0.0, "absoluteBytes": 0},
                },
            }
        ),
        encoding="utf-8",
    )
    env = {
        "PIXLE_CONFIG_DIR": str(config_dir),
        "PIXLE_STATE_DIR": str(tmp_path / "state"),
        "PIXLE_LOG_DIR": str(tmp_path / "logs"),
        "PIXLE_DEVICE": "sim",
        "PIXLE_SIM_ROOT": str(tmp_path / "sim"),
    }
    return {"tmp_path": tmp_path, "source": source, "env": env}


def test_cli_full_cycle(cli_env: dict) -> None:
    env = cli_env["env"]
    tmp_path = cli_env["tmp_path"]
    source = cli_env["source"]
    state_path = tmp_path / "state" / "batches.json"

    preflight = run_cli(["preflight"], env, T0)
    assert preflight.returncode == 0, preflight.stdout + preflight.stderr

    push = run_cli(["push"], env, T0)
    assert push.returncode == 0, push.stdout + push.stderr
    assert "ready for resume at" in push.stdout
    assert state_path.exists()

    status = run_cli(["status"], env, T0)
    assert status.returncode == 0, status.stdout + status.stderr
    assert "no batch in progress" not in status.stdout
    assert "resume armed:" in status.stdout

    before = state_path.read_bytes()
    early = run_cli(["resume"], env, T0)
    assert early.returncode == 4, early.stdout + early.stderr
    assert state_path.read_bytes() == before
    assert (source / "a.jpg").exists()

    late = run_cli(["resume", "--confirm-cloud"], env, T0 + timedelta(minutes=11))
    assert late.returncode == 0, late.stdout + late.stderr
    assert not (source / "a.jpg").exists()
    assert not (source / "sub" / "b.jpg").exists()
    assert (tmp_path / "destination" / "a.jpg").read_bytes() == b"one"
    assert (tmp_path / "destination" / "sub" / "b.jpg").read_bytes() == b"two"

    stats = run_cli(["stats"], env, T0 + timedelta(minutes=11))
    assert stats.returncode == 0
    assert "files backed up: 2" in stats.stdout

    again = run_cli(["resume"], env, T0 + timedelta(minutes=11))
    assert again.returncode == 0
    assert "nothing to resume" in again.stdout


def test_cli_resume_skip_wait(cli_env: dict) -> None:
    env = cli_env["env"]
    tmp_path = cli_env["tmp_path"]
    assert run_cli(["push"], env, T0).returncode == 0
    resume = run_cli(["resume", "--skip-wait", "--confirm-cloud"], env, T0)
    assert resume.returncode == 0, resume.stdout + resume.stderr
    assert (tmp_path / "destination" / "a.jpg").read_bytes() == b"one"


def test_cli_abandon_drops_the_batch(cli_env: dict) -> None:
    env = cli_env["env"]
    tmp_path = cli_env["tmp_path"]
    source = cli_env["source"]
    assert run_cli(["push"], env, T0).returncode == 0
    abandon = run_cli(["resume", "--abandon"], env, T0)
    assert abandon.returncode == 0, abandon.stdout + abandon.stderr
    assert "abandoned batch" in abandon.stdout
    assert (source / "a.jpg").exists()
    assert not (tmp_path / "destination").exists()
    nothing = run_cli(["resume", "--abandon"], env, T0)
    assert nothing.returncode == 0
    assert "nothing to abandon" in nothing.stdout
    again = run_cli(["push"], env, T0 + timedelta(minutes=1))
    assert again.returncode == 0, again.stdout + again.stderr
    status = run_cli(["status"], env, T0 + timedelta(minutes=1))
    assert "no batch in progress" not in status.stdout


def test_cli_refuses_when_another_run_holds_the_lock(cli_env: dict) -> None:
    env = cli_env["env"]
    state_dir = cli_env["tmp_path"] / "state"
    with RunLock(state_dir):
        result = run_cli(["push"], env, T0)
    assert result.returncode == 7, result.stdout + result.stderr
    assert "another pixle-backup run" in result.stdout


def test_cli_missing_device_exits_5(cli_env: dict) -> None:
    tmp_path = cli_env["tmp_path"]
    fake_state = tmp_path / "fake_adb.json"
    fake_state.write_text(
        json.dumps(
            {
                "serial": "S1",
                "state": "device",
                "attached": False,
                "free_bytes": 10**9,
                "device_root": str(tmp_path / "devroot"),
                "capabilities": {},
            }
        ),
        encoding="utf-8",
    )
    repo_root = Path(__file__).resolve().parents[2]
    env = {key: value for key, value in cli_env["env"].items() if key != "PIXLE_DEVICE"}
    env["FAKE_ADB_STATE"] = str(fake_state)
    env["PIXLE_ADB"] = str(repo_root / "tools" / "fake_adb" / "fake_adb")

    push = run_cli(["push"], env, None)
    assert push.returncode == 5, push.stdout + push.stderr
    assert "no device connected" in push.stdout

    preflight = run_cli(["preflight"], env, None)
    assert preflight.returncode == 3, preflight.stdout + preflight.stderr
    assert "no device connected" in preflight.stdout


def test_cli_unknown_device_mode_is_a_preflight_error(cli_env: dict) -> None:
    env = {**cli_env["env"], "PIXLE_DEVICE": "bogus"}
    result = run_cli(["preflight"], env, T0)
    assert result.returncode == 3
    assert "unknown PIXLE_DEVICE" in result.stdout


def test_cli_fake_now_requires_sim(cli_env: dict) -> None:
    env = {key: value for key, value in cli_env["env"].items() if key != "PIXLE_DEVICE"}
    result = run_cli(["status"], env, T0)
    assert result.returncode == 3
    assert "PIXLE_FAKE_NOW" in result.stdout
