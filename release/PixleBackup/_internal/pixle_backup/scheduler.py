"""
Windows Task Scheduler integration for automatic resume after wait period.
"""

import subprocess
import sys
import os
from datetime import datetime, timedelta
from pathlib import Path

from .app_paths import state_dir, is_frozen, ensure_dirs, logs_dir


def _append_schedule_log(log_dir: Path, message: str) -> None:
    """Best-effort append to scheduling.log for diagnostics."""
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        scheduling_log = log_dir / "scheduling.log"
        with open(scheduling_log, 'a', encoding='utf-8') as f:
            f.write(f"[{datetime.now().isoformat()}] {message}\n")
    except Exception:
        pass


TASK_NAME = "PixleBackup_AutoResume"


def _set_battery_friendly_settings() -> None:
    """Ensure the scheduled task runs even on battery power and hidden.
    Sets DisallowStartIfOnBatteries=false and StopIfGoingOnBatteries=false,
    enables StartWhenAvailable=true, and configures task to run hidden without window popup.
    """
    try:
        # Use PowerShell ScheduledTasks module to update settings
        ps_script = (
            "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -Hidden; "
            "$s.DisallowStartIfOnBatteries = $false; "
            "$s.StopIfGoingOnBatteries = $false; "
            f"Set-ScheduledTask -TaskName '{TASK_NAME}' -Settings $s"
        )
        ps_cmd = ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script]
        result = subprocess.run(
            ps_cmd,
            capture_output=True,
            text=True,
            timeout=10,
            shell=False,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0,
        )
        if result.returncode != 0:
            _append_schedule_log(logs_dir(), f"Battery settings update failed rc={result.returncode} stderr={result.stderr.strip()} stdout={result.stdout.strip()}")
    except Exception:
        # Best-effort: ignore failures silently; task will still exist
        pass


def _create_user_level_task(ps1_path: str, start_time_str: str, start_date_str: str, log_path: str) -> tuple[bool, str]:
    """Create a hidden user-level scheduled task via PowerShell (no admin required)."""
    try:
        # Build a PowerShell command to register a task that runs hidden
        ps1_safe = ps1_path.replace("'", "''")
        ps_script = (
            "$action = New-ScheduledTaskAction -Execute 'powershell.exe' "
            f"-Argument '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File \"{ps1_safe}\"'; "
            f"$trigger = New-ScheduledTaskTrigger -Once -At '{start_date_str} {start_time_str}'; "
            "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -Hidden; "
            "$settings.DisallowStartIfOnBatteries = $false; "
            "$settings.StopIfGoingOnBatteries = $false; "
            f"Register-ScheduledTask -TaskName '{TASK_NAME}' -Action $action -Trigger $trigger "
            "-Settings $settings -Force"
        )

        result = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )

        if result.returncode == 0:
            _append_schedule_log(logs_dir(), "Task created (user-level, hidden)")
            _set_battery_friendly_settings()
            return (True, "success_user_level")
        else:
            _append_schedule_log(logs_dir(), f"User-level task creation failed rc={result.returncode} stderr={result.stderr.strip()} stdout={result.stdout.strip()} cmd={ps_script}")
            return (False, "failed")
    except Exception:
        _append_schedule_log(logs_dir(), "User-level task creation raised exception")
        return (False, "failed")


def elevate_and_relaunch() -> bool:
    """
    Attempt to re-launch the current Python process with administrator privileges.
    Uses Windows ShellExecuteEx with 'runas' verb to trigger UAC prompt.
    
    Returns:
        True if elevation was attempted (calling process should exit)
        False if elevation is not possible or failed
    """
    try:
        import ctypes
        from ctypes import wintypes
        
        # Reconstruct the current command line
        script_path = sys.argv[0]
        params = ' '.join(sys.argv[1:])
        
        # Get the Python executable
        python_exe = sys.executable
        
        # Build the command: python script.py args
        # If we're running as a module (python -m src.pixle_backup.cli run)
        # we need to preserve that structure
        if '-m' in sys.argv:
            # Running as module
            module_idx = sys.argv.index('-m')
            module_name = sys.argv[module_idx + 1]
            remaining_args = sys.argv[module_idx + 2:]
            lpParameters = f'-m {module_name} {" ".join(remaining_args)}'
        else:
            # Running as script
            lpParameters = f'"{script_path}" {params}'
        
        # Use ShellExecuteEx to run with elevation
        class ShellExecuteInfo(ctypes.Structure):
            _fields_ = [
                ('cbSize', wintypes.DWORD),
                ('fMask', ctypes.c_ulong),
                ('hwnd', wintypes.HWND),
                ('lpVerb', ctypes.c_wchar_p),
                ('lpFile', ctypes.c_wchar_p),
                ('lpParameters', ctypes.c_wchar_p),
                ('lpDirectory', ctypes.c_wchar_p),
                ('nShow', ctypes.c_int),
                ('hInstApp', wintypes.HINSTANCE),
                ('lpIDList', ctypes.c_void_p),
                ('lpClass', ctypes.c_wchar_p),
                ('hKeyClass', wintypes.HKEY),
                ('dwHotKey', wintypes.DWORD),
                ('hIcon', wintypes.HANDLE),
                ('hProcess', wintypes.HANDLE),
            ]
        
        SEE_MASK_NOCLOSEPROCESS = 0x00000040
        
        sei = ShellExecuteInfo()
        sei.cbSize = ctypes.sizeof(ShellExecuteInfo)
        sei.fMask = SEE_MASK_NOCLOSEPROCESS
        sei.hwnd = None
        sei.lpVerb = 'runas'  # Trigger elevation
        sei.lpFile = python_exe
        sei.lpParameters = lpParameters
        sei.lpDirectory = os.getcwd()
        sei.nShow = 1  # SW_SHOWNORMAL
        
        result = ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei))
        
        if result:
            # Success - the elevated process is now running
            # Current process should exit
            return True
        else:
            # User cancelled UAC or other error
            return False
            
    except Exception as e:
        print(f"Could not elevate process: {e}")
        return False


def create_scheduled_resume(delay_hours: float, working_dir: str = None) -> tuple[bool, str]:
    """
    Create a Windows scheduled task to run 'resume' after delay_hours.
    
    Requires administrator privileges to create scheduled tasks.
    If task creation fails, the program will continue but user must run 'resume' manually.
    
    Args:
        delay_hours: Hours to wait before running resume
        working_dir: (Deprecated, ignored) Working directory for the task
        
    Returns:
        Tuple of (success: bool, status: str) where status is:
        - "success": Task created successfully
        - "need_admin": Failed due to missing admin privileges (can auto-elevate)
        - "failed": Failed for other reasons
    """
    try:
        ensure_dirs()
        # Delete existing task if present
        delete_scheduled_task()
        
        # Calculate start time with a small safety buffer to ensure wait period has fully elapsed
        safety_seconds = 30
        start_time = datetime.now() + timedelta(hours=delay_hours, seconds=safety_seconds)
        start_time_str = start_time.strftime("%H:%M")
        start_date_str = start_time.strftime("%m/%d/%Y")
        
        # Get Python executable path
        python_exe = sys.executable

        # Use stable state_dir for scripts and logs_dir for runtime logs (LOCALAPPDATA when frozen)
        state_dir_path = state_dir()
        log_dir_path = logs_dir()
        log_path = str((log_dir_path / "auto_resume.log").resolve())
        _append_schedule_log(log_dir_path, f"create_scheduled_resume start delay_hours={delay_hours} start={start_date_str} {start_time_str}")

        # To avoid schtasks /TR 261-char limit and to keep windows hidden, write a PowerShell wrapper script
        ps1_path = str((state_dir_path / "auto_resume_task.ps1").resolve())
        try:
            from .app_paths import app_root as get_app_root
            app_root_path = str(get_app_root())
            lines: list[str] = []
            lines.append("$ErrorActionPreference = 'Stop'")
            lines.append(f"$log = '{log_path}'")
            lines.append("$ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss.fff')")
            lines.append("Add-Content -Path $log -Value \"[$ts] auto-resume start\"")
            lines.append("$env:PIXLE_AUTO_CLEANUP = '1'")
            lines.append(f"$appRoot = '{app_root_path}'")
            lines.append("Push-Location $appRoot")
            lines.append("try {")
            if is_frozen():
                lines.append(f"    & '{python_exe}' resume *>> $log")
            else:
                lines.append("    $env:PYTHONPATH = $appRoot")
                lines.append(f"    & '{python_exe}' -m src.pixle_backup.cli resume *>> $log")
            lines.append("    $code = $LASTEXITCODE")
            lines.append("} finally {")
            lines.append("    $tsDone = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss.fff')")
            lines.append("    Add-Content -Path $log -Value \"[$tsDone] auto-resume exit $code\"")
            lines.append("    Pop-Location")
            lines.append("}")
            lines.append("exit $code")
            with open(ps1_path, 'w', encoding='utf-8') as pf:
                pf.write("\n".join(lines))
        except Exception as e:
            _append_schedule_log(log_dir_path, f"powershell wrapper write failed: {e}")
            return (False, "failed")
        
        # Build elevated scheduled task script: powershell.exe with -File wrapper, hidden
        ps1_safe = ps1_path.replace("'", "''")
        ps_script_elevated = (
            "$action = New-ScheduledTaskAction -Execute 'powershell.exe' "
            f"-Argument '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File \"{ps1_safe}\"'; "
            f"$trigger = New-ScheduledTaskTrigger -Once -At '{start_date_str} {start_time_str}'; "
            "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -Hidden; "
            "$settings.DisallowStartIfOnBatteries = $false; "
            "$settings.StopIfGoingOnBatteries = $false; "
            f"Register-ScheduledTask -TaskName '{TASK_NAME}' -Action $action -Trigger $trigger "
            "-Settings $settings -RunLevel Highest -Force"
        )

        create_cmd_elevated = [
            "powershell",
            "-NoProfile",
            "-WindowStyle", "Hidden",
            "-Command", ps_script_elevated,
        ]
        
        _append_schedule_log(log_dir_path, f"elevated task command: {ps_script_elevated}")

        result = subprocess.run(
            create_cmd_elevated,
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
        
        if result.returncode == 0:
            # Log that elevated task was created
            _append_schedule_log(log_dir_path, f"Task created with HIGHEST privilege level (frozen={is_frozen()})")
            # Apply battery-friendly settings
            _set_battery_friendly_settings()
            return (True, "success")
        else:
            # Check for access denied or privilege errors
            stderr_lower = result.stderr.lower()
            _append_schedule_log(log_dir_path, f"Elevated task creation failed rc={result.returncode} stderr={result.stderr.strip()} stdout={result.stdout.strip()}")
            if any(err in stderr_lower for err in ["access denied", "access is denied", "1314", "privilege"]):
                # Elevation required but not available - try user-level fallback
                return _create_user_level_task(ps1_path, start_time_str, start_date_str, log_path)
            else:
                return (False, "failed")
            
    except Exception as e:
        _append_schedule_log(logs_dir(), f"create_scheduled_resume raised exception: {e}")
        return (False, "failed")


def delete_scheduled_task() -> bool:
    """
    Delete the scheduled resume task if it exists.
    
    Returns:
        True if task deleted or didn't exist, False on error
    """
    try:
        # Check if task exists first
        query_cmd = ["schtasks", "/Query", "/TN", TASK_NAME]
        result = subprocess.run(
            query_cmd,
            capture_output=True,
            text=True,
            timeout=5
        )
        
        # If task doesn't exist, return success
        if result.returncode != 0:
            return True
        
        # Delete the task
        delete_cmd = ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]
        result = subprocess.run(
            delete_cmd,
            capture_output=True,
            text=True,
            timeout=5
        )
        
        return result.returncode == 0
        
    except Exception as e:
        print(f"Warning: Could not delete scheduled task: {e}")
        return False


def check_scheduled_task() -> dict:
    """
    Check if the scheduled resume task exists and get its details.
    
    Returns:
        Dict with 'exists' bool and 'next_run_time' if exists
    """
    try:
        # Query task details
        query_cmd = ["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST", "/V"]
        result = subprocess.run(
            query_cmd,
            capture_output=True,
            text=True,
            timeout=5
        )
        
        if result.returncode != 0:
            return {"exists": False}
        
        # Parse output to get next run time
        lines = result.stdout.split('\n')
        next_run_time = None
        
        for line in lines:
            if "Next Run Time:" in line:
                # Extract time from line like "Next Run Time:        12/26/2025 11:30:00 PM"
                parts = line.split(':', 1)
                if len(parts) > 1:
                    next_run_time = parts[1].strip()
                break
        
        return {
            "exists": True,
            "next_run_time": next_run_time
        }
        
    except Exception:
        return {"exists": False}


def get_task_status_message() -> str:
    """
    Get a user-friendly message about the scheduled task status.
    
    Returns:
        Status message string
    """
    status = check_scheduled_task()
    
    if not status["exists"]:
        return "⚠️  No automatic resume scheduled. Run 'resume' manually after wait period."
    
    next_run = status.get("next_run_time", "Unknown")
    return f"✅ Automatic resume scheduled for: {next_run}"
