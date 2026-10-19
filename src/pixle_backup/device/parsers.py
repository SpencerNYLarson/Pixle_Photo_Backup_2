"""Device output parsers and adb failure classification.

Pure functions over adb stdout/stderr — no subprocesses, no retries.
Kept separate from the transport so fixture tests never touch a process.
"""

from __future__ import annotations

from pixle_backup.device.base import (
    DeviceError,
    DeviceInfo,
    DeviceNotFoundError,
    DeviceOfflineError,
    DevicePermissionError,
    DeviceState,
    DeviceUnauthorizedError,
    DeviceWriteError,
)

_STATE_MAP = {
    "device": DeviceState.DEVICE,
    "offline": DeviceState.OFFLINE,
    "unauthorized": DeviceState.UNAUTHORIZED,
}


def parse_devices_output(stdout: str) -> list[DeviceInfo]:
    devices: list[DeviceInfo] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if (
            not stripped
            or stripped.startswith("List of devices")
            or "daemon" in stripped
            or stripped.startswith("adb server")
        ):
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        devices.append(
            DeviceInfo(serial=parts[0], state=_STATE_MAP.get(parts[1], DeviceState.UNKNOWN))
        )
    return devices


def parse_df_output(stdout: str, what: str = "df") -> int:
    """Available space in bytes from ``df -k`` output.

    Scans for the last parseable data row instead of trusting a line index.
    """
    available_blocks: int | None = None
    for line in stdout.splitlines()[1:]:
        columns = line.split()
        if len(columns) < 4:
            continue
        try:
            available_blocks = int(columns[3])
        except ValueError:
            continue
    if available_blocks is None:
        raise DeviceError(f"cannot parse {what} output: {stdout!r}")
    return available_blocks * 1024


def parse_find_output(stdout: str, dir_path: str) -> list[str]:
    """Relative file paths from ``find <dir> -type f`` output."""
    prefix = dir_path.rstrip("/") + "/"
    files: list[str] = []
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped or stripped == dir_path:
            continue
        if stripped.startswith(prefix):
            files.append(stripped[len(prefix) :])
    return sorted(files)


def parse_battery_temp(stdout: str, what: str = "dumpsys battery") -> float | None:
    """Battery temperature in Celsius from ``dumpsys battery`` output.

    Android reports tenths of a degree (``temperature: 320`` = 32.0 C).
    Returns None when the value is absent or unparseable.
    """
    for line in stdout.splitlines():
        stripped = line.strip()
        if not stripped.startswith("temperature:"):
            continue
        try:
            return int(stripped.split(":", 1)[1].strip()) / 10.0
        except ValueError:
            return None
    return None


def classify_adb_failure(
    stderr: str, stdout: str = "", what: str = "", write: bool = False
) -> DeviceError:
    message = (stderr or stdout).strip() or what or "adb command failed"
    lowered = message.lower()
    if "unauthorized" in lowered:
        return DeviceUnauthorizedError(f"{what}: {message}")
    if ("not found" in lowered and "device" in lowered) or "no devices/emulators found" in lowered:
        return DeviceNotFoundError(f"{what}: {message}")
    if "offline" in lowered:
        return DeviceOfflineError(f"{what}: {message}")
    if "permission denied" in lowered:
        return DevicePermissionError(f"{what}: {message}")
    if write:
        return DeviceWriteError(f"{what}: {message}")
    return DeviceError(f"{what}: {message}")
