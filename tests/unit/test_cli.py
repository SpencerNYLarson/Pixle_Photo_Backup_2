import subprocess
import sys
from pathlib import Path

from pixle_backup import __version__
from pixle_backup.cli import main


def test_main_returns_zero_with_no_args() -> None:
    assert main([]) == 0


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
