"""Real device adapter: adb subprocesses with retries and typed errors.

Path quoting is deliberate: every device path that enters a shell command is
quoted with ``shlex.quote`` (the v1 bug was an unquoted ``cd`` path). Parsers
for ``adb devices``, ``df``, and ``find`` are module-level for fixture tests.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from pixle_backup.config import RetryPolicy
from pixle_backup.core.errors import PreflightError
from pixle_backup.device.base import (
    DeviceError,
    DeviceInfo,
    DeviceNotFoundError,
    DeviceOfflineError,
    DevicePermissionError,
    DeviceState,
    DeviceTimeoutError,
    DeviceUnauthorizedError,
    DeviceWriteError,
)
from pixle_backup.paths import app_root

DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_PUSH_TIMEOUTS = {
    "minSeconds": 90.0,
    "maxSeconds": 1800.0,
    "baseSeconds": 15.0,
    "throughputMBps": 30.0,
}
REQUIRED_COMMANDS = ("tar", "find", "rm", "df", "mkdir")

_STATE_MAP = {
    "device": DeviceState.DEVICE,
    "offline": DeviceState.OFFLINE,
    "unauthorized": DeviceState.UNAUTHORIZED,
}


def resolve_adb_path(config_adb_path: str | None = None) -> str:
    """Resolve the adb executable: config -> PIXLE_ADB -> bundled -> PATH."""
    candidates = [
        config_adb_path,
        os.environ.get("PIXLE_ADB"),
        str(app_root() / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    found = shutil.which("adb")
    if found:
        return found
    raise PreflightError(
        "adb executable not found (checked config adbPath, PIXLE_ADB, "
        "bundled platform-tools, and PATH)"
    )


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


class AdbDevice:
    def __init__(
        self,
        adb_path: str | Path,
        *,
        retry: RetryPolicy | None = None,
        timeouts: Mapping[str, Mapping[str, float]] | None = None,
        default_timeout: float = DEFAULT_TIMEOUT_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.adb_path = str(adb_path)
        self.retry = retry or RetryPolicy()
        self.timeouts = {op: dict(params) for op, params in (timeouts or {}).items()}
        self.default_timeout = default_timeout
        self._sleep = sleep

    def list_devices(self, timeout: float | None = None) -> list[DeviceInfo]:
        result = self._execute(
            ["devices"],
            key="devices",
            timeout=self._timeout("devices", timeout),
            what="adb devices",
        )
        return parse_devices_output(result.stdout)

    def state(self, serial: str, timeout: float | None = None) -> DeviceState:
        result = self._execute(
            ["-s", serial, "get-state"],
            key="state",
            timeout=self._timeout("state", timeout),
            what=f"get-state {serial}",
            fail_on_error=False,
        )
        if result.returncode == 0:
            return _STATE_MAP.get(result.stdout.strip(), DeviceState.UNKNOWN)
        lowered = result.stderr.lower()
        if "unauthorized" in lowered:
            return DeviceState.UNAUTHORIZED
        if "offline" in lowered:
            return DeviceState.OFFLINE
        raise classify_adb_failure(result.stderr, what=f"get-state {serial}")

    def wait_ready(self, serial: str, timeout: float) -> None:
        self._execute(
            ["-s", serial, "wait-for-device"],
            key="wait",
            timeout=timeout,
            what=f"wait-for-device {serial}",
        )

    def capabilities(self, serial: str, timeout: float | None = None) -> dict[str, bool]:
        self._execute(
            ["-s", serial, "shell", "true"],
            key="capability",
            timeout=self._timeout("capability", timeout),
            what="shell probe",
        )
        capabilities: dict[str, bool] = {}
        for command in REQUIRED_COMMANDS:
            result = self._execute(
                ["-s", serial, "shell", f"command -v {command}"],
                key="capability",
                timeout=self._timeout("capability", timeout),
                what=f"command -v {command}",
                fail_on_error=False,
            )
            capabilities[command] = result.returncode == 0 and bool(result.stdout.strip())
        return capabilities

    def free_bytes(self, serial: str, path: str, timeout: float | None = None) -> int:
        result = self._execute(
            ["-s", serial, "shell", f"df -k {shlex.quote(path)}"],
            key="df",
            timeout=self._timeout("df", timeout),
            what=f"df {path}",
        )
        return parse_df_output(result.stdout, what=f"df {path}")

    def mkdir(self, serial: str, path: str, timeout: float | None = None) -> None:
        self._execute(
            ["-s", serial, "shell", f"mkdir -p {shlex.quote(path)}"],
            key="mkdir",
            timeout=self._timeout("mkdir", timeout),
            what=f"mkdir {path}",
        )

    def push(
        self, serial: str, local_file: Path, remote_dir: str, timeout: float | None = None
    ) -> str:
        local = Path(local_file)
        probe = self._execute(
            ["-s", serial, "shell", f"test -d {shlex.quote(remote_dir)}"],
            key="push",
            timeout=self._timeout("push", timeout),
            what=f"test -d {remote_dir}",
            fail_on_error=False,
        )
        if probe.returncode != 0:
            if probe.stderr.strip():
                raise classify_adb_failure(probe.stderr, what=f"test -d {remote_dir}", write=True)
            raise DeviceWriteError(f"remote directory not found: {remote_dir}")
        self._execute(
            ["-s", serial, "push", str(local), remote_dir],
            key="push",
            timeout=self._push_timeout(local, timeout),
            what=f"push {local.name}",
            write=True,
        )
        return remote_dir.rstrip("/") + "/" + local.name

    def extract_archive(
        self, serial: str, dir: str, archive: str, timeout: float | None = None
    ) -> None:
        command = f"cd {shlex.quote(dir)} && tar -xzf {shlex.quote(archive)}"
        self._execute(
            ["-s", serial, "shell", command],
            key="tar",
            timeout=self._timeout("tar", timeout),
            what=f"extract {archive}",
            write=True,
        )

    def list_files(self, serial: str, dir: str, timeout: float | None = None) -> list[str]:
        result = self._execute(
            ["-s", serial, "shell", f"find {shlex.quote(dir)} -type f"],
            key="find",
            timeout=self._timeout("find", timeout),
            what=f"find {dir}",
        )
        return parse_find_output(result.stdout, dir)

    def remove(self, serial: str, path: str, timeout: float | None = None) -> None:
        self._execute(
            ["-s", serial, "shell", f"rm -f {shlex.quote(path)}"],
            key="rm",
            timeout=self._timeout("rm", timeout),
            what=f"rm {path}",
        )

    def prune_empty_dirs(self, serial: str, dir: str, timeout: float | None = None) -> None:
        listing = self._execute(
            ["-s", serial, "shell", f"find {shlex.quote(dir)} -mindepth 1 -type d"],
            key="prune",
            timeout=self._timeout("prune", timeout),
            what=f"prune {dir}",
            fail_on_error=False,
        )
        if listing.returncode != 0:
            if "No such file or directory" in listing.stderr:
                return
            raise classify_adb_failure(listing.stderr, what=f"prune {dir}")
        prefix = dir.rstrip("/") + "/"
        directories = sorted(
            (
                line.strip()
                for line in listing.stdout.splitlines()
                if line.strip().startswith(prefix)
            ),
            key=lambda path: path.count("/"),
            reverse=True,
        )
        for path in directories:
            self._execute(
                ["-s", serial, "shell", f"rmdir {shlex.quote(path)}"],
                key="prune",
                timeout=self._timeout("prune", timeout),
                what=f"rmdir {path}",
                fail_on_error=False,
            )

    def _execute(
        self,
        args: list[str],
        *,
        key: str,
        timeout: float,
        what: str,
        write: bool = False,
        fail_on_error: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        attempts = self.retry.max_attempts
        for attempt in range(1, attempts + 1):
            try:
                result = self._run_once(args, timeout)
                if result.returncode != 0 and fail_on_error:
                    raise classify_adb_failure(result.stderr, what=what, write=write)
                return result
            except (DeviceNotFoundError, DeviceUnauthorizedError):
                raise
            except DeviceError:
                if attempt == attempts:
                    raise
                self._sleep(self._backoff(attempt))
        raise AssertionError("unreachable")  # pragma: no cover

    def _run_once(self, args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(
                [self.adb_path, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise DeviceTimeoutError(
                f"adb timed out after {timeout}s: {' '.join(args)}"
            ) from exc
        except OSError as exc:
            raise DeviceError(f"cannot run adb ({self.adb_path}): {exc}") from exc

    def _backoff(self, attempt: int) -> float:
        backoff = self.retry.backoff_seconds
        return backoff[min(attempt - 1, len(backoff) - 1)]

    def _timeout(self, op: str, override: float | None) -> float:
        if override is not None:
            return override
        block = self.timeouts.get(op) or {}
        if "hardSeconds" in block:
            return float(block["hardSeconds"])
        return self.default_timeout

    def _push_timeout(self, local: Path, override: float | None) -> float:
        if override is not None:
            return override
        block = dict(DEFAULT_PUSH_TIMEOUTS)
        block.update(self.timeouts.get("push") or {})
        size_mb = local.stat().st_size / (1024 * 1024)
        estimate = block["baseSeconds"] + size_mb / block["throughputMBps"]
        return float(min(block["maxSeconds"], max(block["minSeconds"], estimate)))
