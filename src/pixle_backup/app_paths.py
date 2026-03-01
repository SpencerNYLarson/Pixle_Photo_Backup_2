"""
Centralized path resolution for Pixle Backup.

Handles both development (normal Python) and packaged (PyInstaller) environments.
Ensures config, state, and logs are stored in user-writable, persistent locations.
"""

import sys
import os
from pathlib import Path


def is_frozen() -> bool:
    """Check if running as a PyInstaller frozen executable."""
    return getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS')


def app_root() -> Path:
    """
    Get the application root directory.
    
    - If frozen (PyInstaller): Use the directory containing the .exe
    - If development: Use project root (parent of src/)
    
    Returns:
        Path object pointing to app root
    """
    if is_frozen():
        # Frozen: exe is in sys.executable directory
        # sys.executable = C:\path\to\PixleBackup.exe
        return Path(sys.executable).parent
    else:
        # Development: find project root from this file's location
        # This file is at: src/pixle_backup/app_paths.py
        # Project root is 2 levels up
        return Path(__file__).resolve().parents[2]


def _get_meipass() -> Path:
    """Get PyInstaller's temporary extraction folder for bundled data."""
    if is_frozen():
        # PyInstaller extracts bundled files to sys._MEIPASS at runtime
        return Path(getattr(sys, '_MEIPASS', Path(sys.executable).parent))
    return app_root()


def platform_tools_dir() -> Path:
    """
    Get the platform-tools directory for ADB.
    
    - If frozen: Extracted to _MEIPASS/platform-tools (PyInstaller temp dir)
    - If development: In project root/platform-tools
    
    Returns:
        Path object, may not exist if not bundled
    """
    return _get_meipass() / "platform-tools"


def config_dir() -> Path:
    """
    Get the config directory for pixle.config.json.
    
    - If frozen: %LOCALAPPDATA%/PixleBackup/config (user-writable)
    - If development: project root/config
    
    Note: Bundled config template is in _MEIPASS/config (read-only)
    
    Returns:
        Path object, creates if needed
    """
    if is_frozen():
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "PixleBackup" / "config"
    return app_root() / "config"


def config_template_dir() -> Path:
    """
    Get the bundled config template directory (read-only).
    
    - If frozen: _MEIPASS/config (PyInstaller temp dir)
    - If development: project root/config
    """
    return _get_meipass() / "config"


def state_dir() -> Path:
    """
    Get the state directory for manifest, index, and logs.
    
    - If frozen: %LOCALAPPDATA%/PixleBackup/state (writable even under Program Files)
    - If development: project root/state
    
    Returns:
        Path object, creates if needed
    """
    if is_frozen():
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "PixleBackup" / "state"
    return app_root() / "state"


def logs_dir() -> Path:
    """Location for runtime logs."""
    if is_frozen():
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "PixleBackup" / "logs"
    return app_root() / "logs"


def docs_dir() -> Path:
    """
    Get the docs directory for bundled documentation.
    
    - If frozen: _MEIPASS/docs (PyInstaller temp dir, read-only)
    - If development: project root/docs
    
    Returns:
        Path object pointing to bundled docs
    """
    return _get_meipass() / "docs"


def ensure_dirs() -> None:
    """Ensure all critical directories exist."""
    for d in [config_dir(), state_dir(), logs_dir()]:
        d.mkdir(parents=True, exist_ok=True)
