import subprocess
import shlex
import os
import shutil
import time
from typing import Optional, Tuple, Dict
from pathlib import Path

from .app_paths import platform_tools_dir


def _setup_adb_environment() -> None:
    """
    Configure environment for bundled ADB to ensure authorization keys persist.
    
    Sets ANDROID_USER_HOME to a writable location so ADB can store/retrieve
    device authorization keys (adbkey, adbkey.pub) in %LOCALAPPDATA%\PixleBackup\.android
    instead of the default %USERPROFILE%\.android which may have permission issues.
    """
    # Use a dedicated .android folder in LocalAppData for keys
    android_home = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "PixleBackup" / ".android"
    android_home.mkdir(parents=True, exist_ok=True)

    # Set environment variable so ADB uses this location for keys
    os.environ["ANDROID_USER_HOME"] = str(android_home)
    
    # Use a unique ADB server port to avoid conflicts with other ADB installations
    os.environ["ANDROID_ADB_SERVER_PORT"] = "5038"


def _get_adb_path() -> str:
    """
    Resolve ADB executable path.
    
    1. Check bundled platform-tools/ directory
    2. Fall back to PATH
    
    Returns:
        Path to adb executable (or just 'adb' if not found bundled)
        
    Raises:
        RuntimeError if adb is not found anywhere
    """
    # Setup ADB environment on first call
    _setup_adb_environment()
    
    # Try bundled first
    bundled_adb = platform_tools_dir() / "adb.exe"
    if bundled_adb.exists():
        return str(bundled_adb)
    
    # Fall back to PATH
    adb_on_path = shutil.which("adb")
    if adb_on_path:
        return adb_on_path
    
    # Not found
    raise RuntimeError("ADB not found on PATH. Install platform-tools and ensure 'adb' is accessible.")


def _is_transient_error(err: Exception) -> bool:
    """Best-effort transient classifier for adb hiccups."""
    msg = str(err).lower()
    signals = [
        "offline",
        "device not found",
        "no devices/emulators",
        "connection reset",
        "closed",
        "timeout",
        "killed",
    ]
    return any(s in msg for s in signals)


def _with_retry(op, retry_policy: Optional[dict]):
    policy = retry_policy or {}
    max_attempts = int(policy.get("maxAttempts", 1))
    backoff = policy.get("backoffSeconds", [])
    last_err = None
    for attempt in range(1, max_attempts + 1):
        try:
            return op()
        except Exception as err:
            last_err = err
            if attempt >= max_attempts or not _is_transient_error(err):
                raise
            delay = backoff[min(attempt - 1, len(backoff) - 1)] if backoff else 0
            if delay > 0:
                time.sleep(delay)
    if last_err:
        raise last_err


def _adb_base(serial: Optional[str]) -> list[str]:
    base = [_get_adb_path(), "-P", "5038"]
    if serial:
        base += ["-s", serial]
    return base


def run(cmd: list[str], timeout: int) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd, 
            stdout=subprocess.PIPE, 
            stderr=subprocess.PIPE, 
            text=True, 
            timeout=timeout,
            env=os.environ.copy(),  # Explicitly pass environment (includes ANDROID_* vars)
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        raise RuntimeError("ADB not found on PATH. Install platform-tools and ensure 'adb' is accessible.")


def kill_server() -> None:
    """
    Kill any running ADB server.
    
    This ensures the bundled ADB starts fresh without conflicts from
    other ADB installations (Android Studio, SDK, etc.).
    """
    try:
        adb_path = _get_adb_path()
        subprocess.run(
            [adb_path, "-P", "5038", "kill-server"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
        )
        time.sleep(1)  # Brief pause to let server shut down
    except Exception:
        # Not critical if this fails
        pass


def start_server() -> None:
    """
    Explicitly start the ADB server.
    
    Ensures our bundled ADB is the active server after killing any conflicts.
    """
    try:
        adb_path = _get_adb_path()
        subprocess.run(
            [adb_path, "-P", "5038", "start-server"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
        )
    except Exception:
        # Server will start on first command anyway
        pass


def get_state(serial: Optional[str], timeout: int = 5) -> str:
    """Get device state: 'device', 'offline', 'unauthorized', or 'unknown'."""
    try:
        cmd = _adb_base(serial) + ["get-state"]
        rc, out, err = run(cmd, timeout)
        state = out.strip()
        if not state:
            # Debug: show raw stderr if stdout is empty
            print(f"DEBUG: adb get-state returned empty. stderr: {err}, rc: {rc}")
            return "unknown"
        return state
    except Exception as e:
        print(f"DEBUG: adb get-state exception: {e}")
        return "unknown"


def devices(timeout: int = 5) -> str:
    try:
        adb_path = _get_adb_path()
        rc, out, err = run([adb_path, "-P", "5038", "devices"], timeout)
    except RuntimeError:
        raise
    if rc != 0:
        raise RuntimeError(f"adb devices failed: {err}")
    return out


def wait_for_device(serial: Optional[str], timeout: int = 90) -> None:
    cmd = _adb_base(serial) + ["wait-for-device"]
    rc, out, err = run(cmd, timeout)
    if rc != 0:
        raise RuntimeError(f"wait-for-device failed: {err}")


def shell(serial: Optional[str], command: str, timeout: int) -> str:
    cmd = _adb_base(serial) + ["shell", command]
    rc, out, err = run(cmd, timeout)
    if rc != 0:
        raise RuntimeError(f"adb shell error: {err}")
    return out


def df_sdcard(serial: Optional[str], timeout: int = 10) -> Tuple[int, int]:
    out = shell(serial, "df /sdcard", timeout)
    # Parse: Filesystem, 1K-blocks, Used, Available, Use%, Mounted on
    lines = [l for l in out.splitlines() if l.strip()]
    if len(lines) < 2:
        raise RuntimeError("Unexpected df output")
    parts = lines[1].split()
    total_1k = int(parts[1])
    avail_1k = int(parts[3])
    total = total_1k * 1024
    avail = avail_1k * 1024
    return total, avail


def mkdir_p(serial: Optional[str], path: str, timeout: int = 10) -> None:
    shell(serial, f"mkdir -p {shlex.quote(path)}", timeout)


def ensure_nomedia(serial: Optional[str], folder: str, timeout: int = 10) -> None:
    shell(serial, f"touch {shlex.quote(os.path.join(folder, '.nomedia'))}", timeout)


def push_file(serial: Optional[str], local_path: str, remote_folder: str, timeout_cfg: dict, retry_policy: Optional[dict] = None) -> None:
    def _op():
        size_bytes = os.path.getsize(local_path)
        size_mb = max(1, int(size_bytes / (1024 * 1024)))
        base = int(timeout_cfg.get("baseSeconds", 15))
        mbps = int(timeout_cfg.get("throughputMBps", 30))
        min_s = int(timeout_cfg.get("minSeconds", 90))
        max_s = int(timeout_cfg.get("maxSeconds", 5400))
        dyn = base + int(size_mb / max(1, mbps)) * 6
        timeout = max(min_s, min(max_s, dyn))
        cmd = _adb_base(serial) + ["push", local_path, remote_folder + "/"]
        rc, out, err = run(cmd, timeout)
        if rc != 0:
            raise RuntimeError(f"adb push failed: {err}")

    _with_retry(_op, retry_policy)


def calculate_extraction_timeout(archive_size_mb: int) -> int:
    """Calculate timeout for tar extraction based on archive size.
    Uses 30 MB/s decompression throughput with conservative multiplier.
    Returns timeout in seconds with 120s minimum, no maximum."""
    base = 15
    mbps = 30
    min_s = 120
    dyn = base + int(archive_size_mb / max(1, mbps)) * 12
    timeout = max(min_s, dyn)
    return timeout


def sha256sum(serial: Optional[str], remote_path: str, timeout_cfg: dict) -> Optional[str]:
    # Attempt on-device checksum via toybox; fallback None on errors
    size_bytes = int(shell(serial, f"stat -c %s {shlex.quote(remote_path)}", 5).strip())
    size_mb = max(1, int(size_bytes / (1024 * 1024)))
    base = int(timeout_cfg.get("baseSeconds", 10))
    mbps = int(timeout_cfg.get("throughputMBps", 80))
    min_s = int(timeout_cfg.get("minSeconds", 60))
    max_s = int(timeout_cfg.get("maxSeconds", 900))
    dyn = base + int(size_mb / max(1, mbps)) * 2
    timeout = max(min_s, min(max_s, dyn))
    try:
        out = shell(serial, f"sha256sum {shlex.quote(remote_path)}", timeout)
        return out.split()[0]
    except Exception:
        return None


def list_files(serial: Optional[str], remote_folder: str, timeout: int = 30) -> list[str]:
    """List all files in remote folder recursively. Returns relative paths."""
    try:
        # Use find command to get all files (not directories)
        quoted = shlex.quote(remote_folder)
        out = shell(serial, f"find {quoted} -type f", timeout)
        files = [line.strip() for line in out.splitlines() if line.strip()]
        # Convert absolute paths to relative (remove remote_folder prefix)
        prefix = remote_folder.rstrip('/') + '/'
        return [f.replace(prefix, '', 1) if f.startswith(prefix) else f for f in files]
    except Exception:
        return []


def rm_file(serial: Optional[str], remote_path: str, timeout: int = 10) -> None:
    # Use shell with full command to handle spaces and special chars
    quoted = shlex.quote(remote_path)
    out = shell(serial, f"rm -f {quoted}", timeout)


def count_devices(timeout: int = 5) -> int:
    """Count the number of connected devices."""
    out = devices(timeout)
    lines = [line.strip() for line in out.splitlines() if line.strip() and not line.startswith("List of")]
    # Filter to only lines with device info (format: serial\tstate)
    device_lines = [line for line in lines if '\t' in line]
    return len(device_lines)


def validate_device_selection(serial: Optional[str], timeout: int = 5, strict: bool = True) -> Tuple[bool, str]:
    """Validate device selection is unambiguous and device is authorized.
    
    Returns:
        Tuple of (is_valid, error_message)
    """
    try:
        device_count = count_devices(timeout)
        
        # Check for multiple devices without serial specified
        if device_count > 1 and not serial:
            msg = (
                f"Multiple devices detected ({device_count} devices). "
                f"Set 'adbSerial' in config to target a specific device.\n"
                f"Run 'adb devices' to see available serials."
            )
            if strict:
                return False, msg
            else:
                return False, f"Warning: {msg}"
        
        # Check for no devices
        if device_count == 0:
            msg = "No devices detected. Connect device and enable USB debugging."
            if strict:
                return False, msg
            else:
                return False, f"Warning: {msg}"
        
        # Check device state
        state = get_state(serial, timeout)
        if state == "unauthorized":
            msg = (
                "Device is unauthorized. Unlock the device and accept the USB debugging prompt."
            )
            if strict:
                return False, msg
            else:
                return False, f"Warning: {msg}"
        
        if state == "offline":
            msg = "Device is offline. Check USB connection and try reconnecting."
            if strict:
                return False, msg
            else:
                return False, f"Warning: {msg}"
        
        if state != "device":
            msg = f"Device state is '{state}' (expected 'device'). Check device connection."
            if strict:
                return False, msg
            else:
                return False, f"Warning: {msg}"
        
        return True, ""
        
    except Exception as e:
        msg = f"Device validation failed: {e}"
        if strict:
            return False, msg
        else:
            return False, f"Warning: {msg}"


def check_device_commands(serial: Optional[str], timeout: int = 10, strict: bool = True) -> Dict[str, bool]:
    """Check availability of required commands on device.
    
    Returns:
        Dict mapping command name to availability status
    """
    commands = ["tar", "find", "sha256sum"]
    availability = {}
    
    for cmd in commands:
        try:
            # Use 'which' to check if command exists
            result = shell(serial, f"which {cmd}", timeout)
            availability[cmd] = bool(result.strip())
        except Exception:
            availability[cmd] = False
    
    return availability


def test_android_write(serial: Optional[str], remote_dir: str, timeout: int = 10) -> Tuple[bool, str]:
    """Test write permissions on Android device.
    
    Returns:
        Tuple of (success, error_message)
    """
    test_file = os.path.join(remote_dir, ".pixle_write_test")
    test_file_quoted = shlex.quote(test_file)
    
    try:
        # Try to create a test file
        shell(serial, f"touch {test_file_quoted}", timeout)
        
        # Try to delete the test file
        shell(serial, f"rm -f {test_file_quoted}", timeout)
        
        return True, ""
    except Exception as e:
        return False, f"Write test failed: {e}"

