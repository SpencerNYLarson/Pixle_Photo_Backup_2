from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from pixle_backup.config import RetryPolicy
from pixle_backup.device.adb import AdbDevice

FAKE_ADB = Path(__file__).resolve().parents[2] / "tools" / "fake_adb" / "fake_adb"
SERIAL = "FAKE0001"


@dataclass
class FakeEnv:
    state_path: Path
    state: dict
    device_root: Path
    adb_path: Path
    sleeps: list[float] = field(default_factory=list)

    def save(self) -> None:
        self.state_path.write_text(json.dumps(self.state), encoding="utf-8")

    def calls(self) -> list[dict]:
        return json.loads(self.state_path.read_text(encoding="utf-8"))["calls"]

    def calls_for(self, key: str) -> list[dict]:
        return [call for call in self.calls() if call["key"] == key]

    def make_device(self, *, max_attempts: int = 3) -> AdbDevice:
        return AdbDevice(
            self.adb_path,
            retry=RetryPolicy(max_attempts=max_attempts),
            sleep=self.sleeps.append,
        )


@pytest.fixture
def fake_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeEnv:
    state_path = tmp_path / "fake_adb_state.json"
    device_root = tmp_path / "device"
    device_root.mkdir()
    state = {
        "serial": SERIAL,
        "state": "device",
        "attached": True,
        "free_bytes": 100 * 1024**3,
        "device_root": str(device_root),
        "capabilities": {"tar": True, "find": True, "rm": True, "df": True, "mkdir": True},
        "fail_next": {},
        "delay_ms": {},
        "calls": [],
    }
    state_path.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setenv("FAKE_ADB_STATE", str(state_path))
    return FakeEnv(
        state_path=state_path,
        state=state,
        device_root=device_root,
        adb_path=FAKE_ADB,
    )
