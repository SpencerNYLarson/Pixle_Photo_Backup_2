"""PIXLE_FAKE_NOW is honored only under PIXLE_DEVICE=sim."""

from __future__ import annotations

from .conftest import T0, E2EEnv


def test_fake_now_without_sim_is_rejected(e2e: E2EEnv) -> None:
    env = {k: v for k, v in e2e.env.items() if k != "PIXLE_DEVICE"}
    env["PIXLE_FAKE_NOW"] = T0.isoformat()
    import os
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "-m", "pixle_backup", "status"],
        capture_output=True,
        text=True,
        env={**os.environ, **env},
    )
    assert result.returncode == 3
    assert "PIXLE_FAKE_NOW" in result.stdout
