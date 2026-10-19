"""Shared harness for CLI-subprocess end-to-end tests.

Every test drives the real CLI (``sys.executable -m pixle_backup``) with
``PIXLE_DEVICE=sim`` and ``PIXLE_FAKE_NOW``. Time moves only via the fake
clock; no mocking of internal modules, no real adb, no sleeping.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

T0 = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
WAIT_MINUTES = 10
ANDROID_PATH = "/sdcard/DCIM/PixleBackup"


def _tree(root: Path) -> dict[str, str]:
    """Map of posix rel path -> sha256 for every file under root."""
    out: dict[str, str] = {}
    if not root.exists():
        return out
    for path in sorted(root.rglob("*")):
        if path.is_file():
            out[path.relative_to(root).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return out


@dataclass
class E2EEnv:
    tmp_path: Path
    source: Path
    dest: Path
    config_dir: Path
    state_dir: Path
    logs_dir: Path
    sim_root: Path
    env: dict[str, str] = field(default_factory=dict)

    def write_source(self, rel: str, data: bytes) -> Path:
        target = self.source / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def snapshot(self) -> dict:
        state = self.state_dir / "batches.json"
        index = self.state_dir / "index.json"
        review = self.state_dir / "files-to-review.json"
        return {
            "source": _tree(self.source),
            "dest": _tree(self.dest),
            "sim": _tree(self.sim_root),
            "batches": state.read_bytes() if state.exists() else None,
            "index": index.read_bytes() if index.exists() else None,
            "review": review.read_bytes() if review.exists() else None,
        }

    def run_cli(
        self,
        *args: str,
        now: datetime | None = None,
        faults: dict | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        environment = {**os.environ, **self.env}
        if extra_env:
            environment.update(extra_env)
        if now is not None:
            environment["PIXLE_FAKE_NOW"] = now.isoformat()
        if faults is not None:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            faults_path = self.state_dir / "sim_faults.json"
            faults_path.write_text(json.dumps(faults), encoding="utf-8")
            environment["PIXLE_SIM_FAULTS"] = str(faults_path)
        else:
            environment.pop("PIXLE_SIM_FAULTS", None)
        return subprocess.run(
            [sys.executable, "-m", "pixle_backup", *args],
            capture_output=True,
            text=True,
            env={**environment, "LC_ALL": "C"},
        )

    def ready_at(self) -> datetime:
        raw = json.loads((self.state_dir / "batches.json").read_text(encoding="utf-8"))
        batch = next(b for b in raw["batches"] if b["batch_id"] == raw["current_batch"])
        return datetime.fromisoformat(batch["ready_at"])

    def push_now(self, now: datetime = T0) -> subprocess.CompletedProcess[str]:
        return self.run_cli("push", now=now)


@pytest.fixture
def e2e(tmp_path: Path) -> E2EEnv:
    source = tmp_path / "source"
    source.mkdir()
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "pixle.config.json").write_text(
        json.dumps(
            {
                "sourcePath": str(source),
                "destinationPath": str(tmp_path / "destination"),
                "androidPath": ANDROID_PATH,
                "waitTimePolicy": {"minWaitMinutes": WAIT_MINUTES, "minutesPerGB": 0},
                "reservePolicy": {
                    "android": {"percentFree": 0.0, "absoluteBytes": 0},
                    "windows": {"percentFree": 0.0, "absoluteBytes": 0},
                },
            }
        ),
        encoding="utf-8",
    )
    env = E2EEnv(
        tmp_path=tmp_path,
        source=source,
        dest=tmp_path / "destination",
        config_dir=config_dir,
        state_dir=tmp_path / "state",
        logs_dir=tmp_path / "logs",
        sim_root=tmp_path / "sim",
    )
    env.env = {
        "PIXLE_CONFIG_DIR": str(config_dir),
        "PIXLE_STATE_DIR": str(env.state_dir),
        "PIXLE_LOG_DIR": str(env.logs_dir),
        "PIXLE_DEVICE": "sim",
        "PIXLE_SIM_ROOT": str(env.sim_root),
    }
    return env


def after_ready(env: E2EEnv, **kwargs) -> datetime:
    """A timestamp safely past ready_at (default +60s)."""
    delta = kwargs.pop("delta", timedelta(seconds=60))
    return env.ready_at() + delta


def nfc(rel: str) -> str:
    return unicodedata.normalize("NFC", rel)
