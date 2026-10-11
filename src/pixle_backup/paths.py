"""Application directories (dev vs packaged), with env overrides."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def app_root() -> Path:
    """Directory the app treats as home: exe dir when frozen, repo root in dev."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def config_dir() -> Path:
    return Path(os.environ.get("PIXLE_CONFIG_DIR") or app_root() / "config")


def state_dir() -> Path:
    return Path(os.environ.get("PIXLE_STATE_DIR") or app_root() / "state")


def log_dir() -> Path:
    override = os.environ.get("PIXLE_LOG_DIR")
    if override:
        return Path(override)
    if getattr(sys, "frozen", False) and os.name == "nt":
        local_appdata = os.environ.get("LOCALAPPDATA")
        if local_appdata:
            return Path(local_appdata) / "PixleBackup" / "logs"
    return app_root() / "logs"
