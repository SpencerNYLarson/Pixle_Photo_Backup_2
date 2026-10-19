"""Shared test helpers for all tiers."""

from __future__ import annotations

import json
from pathlib import Path

FAKE_ADB = Path(__file__).resolve().parents[1] / "tools" / "fake_adb" / "fake_adb"
FAKE_SERIAL = "FAKE0001"


def fake_adb_state(device_root: Path) -> dict:
    """Fresh fake-adb state dict; callers re-save it after mutations."""
    return {
        "serial": FAKE_SERIAL,
        "state": "device",
        "attached": True,
        "free_bytes": 100 * 1024**3,
        "battery_temp_c": 30.0,
        "device_root": str(device_root),
        "capabilities": {"find": True, "rm": True, "df": True, "mkdir": True, "am": True},
        "fail_next": {},
        "delay_ms": {},
        "calls": [],
    }


def save_fake_adb_state(state_path: Path, state: dict) -> None:
    state_path.write_text(json.dumps(state), encoding="utf-8")
