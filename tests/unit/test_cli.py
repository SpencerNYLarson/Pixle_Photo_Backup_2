import subprocess
import sys
from pathlib import Path

import pytest

from pixle_backup import __version__
from pixle_backup.cli import main


def test_no_args_is_a_usage_error() -> None:
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2


def test_version_flag_via_module() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "pixle_backup", "--version"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert __version__ in result.stdout


def test_console_script_is_installed_and_reports_version() -> None:
    bindir = Path(sys.executable).parent
    exe = next(
        (p for p in (bindir / "pixle-backup", bindir / "pixle-backup.exe") if p.exists()),
        None,
    )
    assert exe is not None, "pixle-backup console script not found next to the interpreter"
    result = subprocess.run([str(exe), "--version"], capture_output=True, text=True)
    assert result.returncode == 0
    assert __version__ in result.stdout
