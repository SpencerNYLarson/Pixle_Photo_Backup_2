import os
import sys
import traceback
from pathlib import Path


def _show_message_box(title: str, message: str) -> None:
    """Show a Windows message box without requiring Qt (works when packaged)."""
    try:
        import ctypes
        MB_ICONERROR = 0x10
        ctypes.windll.user32.MessageBoxW(None, message, title, MB_ICONERROR)
    except Exception:
        pass


def _boot_log_paths() -> list[Path]:
    paths = []
    la = os.environ.get("LOCALAPPDATA")
    if la:
        paths.append(Path(la) / "PixleBackup" / "logs" / "ui_boot.log")
    try:
        paths.append(Path(sys.executable).parent / "ui_boot.log")
    except Exception:
        pass
    return paths


def _append_boot_log(msg: str) -> None:
    for path in _boot_log_paths():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(msg + "\n")
        except Exception:
            continue


def _write_crash_logs(tb: str) -> list[Path]:
    """Attempt to write crash log to multiple locations; return paths written."""
    written = []
    candidates = []
    # Preferred: LOCALAPPDATA\PixleBackup\logs
    la = os.environ.get("LOCALAPPDATA")
    if la:
        candidates.append(Path(la) / "PixleBackup" / "logs" / "ui_app_crash.log")
    # Fallback: directory next to the executable
    candidates.append(Path(sys.executable).parent / "ui_app_crash.log")

    for path in candidates:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(tb, encoding="utf-8")
            written.append(path)
        except Exception:
            pass
    return written


def _run():
    _append_boot_log("starting PixleBackupUI (frozen=%s, exe=%s)" % (getattr(sys, 'frozen', False), sys.executable))
    if not os.environ.get("QT_DEBUG_PLUGINS"):
        os.environ["QT_DEBUG_PLUGINS"] = "1"
    try:
        # Import inside try so import-time errors are captured
        _append_boot_log("importing ui_app")
        from src.pixle_backup.ui_app import main
        _append_boot_log("imported ui_app; entering main()")
        main()
        _append_boot_log("main() returned cleanly")
    except Exception:
        tb = traceback.format_exc()
        log_paths = _write_crash_logs(tb)
        msg = tb
        if log_paths:
            msg += "\n\nSaved to:\n" + "\n".join(str(p) for p in log_paths)
        _show_message_box("Pixle Backup UI crashed", msg)
        raise
    finally:
        _append_boot_log("exiting PixleBackupUI")


if __name__ == "__main__":
    _run()
