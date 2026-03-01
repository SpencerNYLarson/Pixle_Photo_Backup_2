import argparse
import os
import sys
import subprocess
from pathlib import Path
from typing import List

from .app_paths import app_root, platform_tools_dir, ensure_dirs, is_frozen, logs_dir
from . import __version__
from .config import load_config, save_config
from .adb import (
    devices, wait_for_device, list_files, df_sdcard,
    validate_device_selection, check_device_commands, test_android_write,
    mkdir_p, ensure_nomedia, kill_server, start_server
)
from .batching import select_batch, list_source_files, compute_capacity, build_destination_index, get_reserve_policy
from .transfer import push_batch
from .verify import copy_and_verify, check_windows_space, test_windows_read, test_windows_write
from .cleanup import cleanup
from .manifest import load_manifest, save_manifest, get_current_batch, update_file_status, add_files_to_batch, mark_batch_complete, load_index, save_index, update_dedup_stats, mark_files_waited, record_cleanup_results
from .metadata import extract_metadata, build_secondary_key
from .hashing import sha256_file
from .scheduler import create_scheduled_resume, delete_scheduled_task, get_task_status_message
from .cancellation import CancelledError, should_cancel


def calculate_wait_time(cfg: dict, batch_size_bytes: int) -> float:
    """Calculate dynamic wait time based on batch size.

    Uses config waitTimePolicy.minutesPerGB per GB, with minimum of waitTimePolicy.minWaitMinutes.
    """
    policy = cfg.get("waitTimePolicy", {})
    minutes_per_gb = policy.get("minutesPerGB", 20)
    min_wait_minutes = policy.get("minWaitMinutes", 10)
    
    batch_size_gb = batch_size_bytes / (1024 ** 3)
    wait_minutes = batch_size_gb * minutes_per_gb
    wait_minutes = max(min_wait_minutes, wait_minutes)
    wait_minutes = round(wait_minutes)
    return wait_minutes / 60.0


def print_safe(msg: str) -> None:
    """Print text safely even when stdout encoding can't emit Unicode.
    Falls back to ASCII-only by stripping unsupported characters.
    """
    try:
        print(msg)
    except UnicodeEncodeError:
        try:
            print(msg.encode('ascii', 'ignore').decode('ascii'))
        except Exception:
            # As a last resort, avoid crashing
            print(str(msg).encode('ascii', 'ignore').decode('ascii'))

def resolve_path(path_str: str) -> str:
    p = Path(path_str)
    if not p.is_absolute():
        p = app_root() / p
    return str(p.resolve())


def prompt_for_directory(prompt_text: str, default: str = None) -> str:
    while True:
        suffix = f" [{default}]" if default else ""
        response = input(f"{prompt_text}{suffix}: ").strip()
        candidate = response or default
        if not candidate:
            print_safe("Path is required.")
            continue
        candidate_path = Path(candidate).expanduser()
        if not candidate_path.is_absolute():
            candidate_path = app_root() / candidate_path
        candidate_path = candidate_path.resolve()
        if candidate_path.is_dir():
            return str(candidate_path)
        print_safe(f"Path does not exist or is not a directory: {candidate_path}")


def ensure_source_dest_paths(cfg, force_prompt: bool = False):
    def resolve_dir(value):
        if not value:
            return None
        try:
            return Path(resolve_path(value)).expanduser()
        except Exception:
            return None

    source_raw = cfg.get("sourcePath")
    dest_raw = cfg.get("destinationPath")
    source_resolved = resolve_dir(source_raw)
    dest_resolved = resolve_dir(dest_raw)

    source_default = str(source_resolved) if source_resolved else source_raw
    dest_default = str(dest_resolved) if dest_resolved else dest_raw

    needs_prompt = force_prompt
    if not (source_resolved and source_resolved.is_dir()):
        needs_prompt = True
    if not (dest_resolved and dest_resolved.is_dir()):
        needs_prompt = True

    if not needs_prompt:
        return cfg

    print_safe("\nConfigure your Windows folders:")
    cfg["sourcePath"] = prompt_for_directory(
        "Enter source folder (files to back up)", default=source_default
    )
    cfg["destinationPath"] = prompt_for_directory(
        "Enter destination folder (backups go here)", default=dest_default
    )
    save_config(cfg)
    return cfg


def get_fix_instructions(failure_msg: str) -> str:
    """Return actionable fix instructions based on failure type."""
    
    # ADB not found
    if "ADB not found" in failure_msg or "adb" in failure_msg.lower() and "not found" in failure_msg.lower():
        return (
            "FIX: Install ADB (Android Debug Bridge)\n"
            "   1. Download Android Platform Tools from:\n"
            "      https://developer.android.com/tools/releases/platform-tools\n"
            "   2. Extract and add to your system PATH, or\n"
            "   3. Place platform-tools/ folder in the project root directory\n"
            "   4. Run 'preflight' again"
        )
    
    # Multiple devices
    if "multiple devices" in failure_msg.lower() or "Multiple devices detected" in failure_msg:
        return (
            "FIX: Set the target device serial\n"
            "   1. Run: adb devices\n"
            "   2. Copy the device serial from the list\n"
            "   3. Edit config/pixle.config.json and set \"adbSerial\": \"<serial>\"\n"
            "   4. Run 'preflight' again"
        )
    
    # No devices
    if "no devices" in failure_msg.lower() or "No devices detected" in failure_msg:
        return (
            "FIX: Connect Android device\n"
            "   1. Connect device to computer via USB cable\n"
            "   2. On device: enable USB Debugging (Settings > Developer Options)\n"
            "   3. On device: tap \"Allow\" when USB debugging prompt appears\n"
            "   4. Run 'preflight' again"
        )
    
    # Device unauthorized
    if "unauthorized" in failure_msg.lower():
        return (
            "FIX: Authorize device\n"
            "   1. Unlock your Android device\n"
            "   2. When 'Allow USB Debugging?' prompt appears, tap 'Allow'\n"
            "   3. On Windows, run: adb devices (to confirm authorization)\n"
            "   4. Run 'preflight' again"
        )
    
    # Device offline
    if "offline" in failure_msg.lower():
        return (
            "FIX: Reconnect device\n"
            "   1. Disconnect USB cable from device\n"
            "   2. Wait 5 seconds\n"
            "   3. Reconnect USB cable (try different port if available)\n"
            "   4. Unlock device and confirm USB debugging prompt\n"
            "   5. Run 'preflight' again"
        )
    
    # Android staging folder setup failed
    if "staging folder" in failure_msg.lower() or "mkdir" in failure_msg.lower():
        return (
            "FIX: Check device permissions\n"
            "   1. Ensure device is connected and unlocked\n"
            "   2. Try: adb shell mkdir -p /sdcard/DCIM/PixleBackup\n"
            "   3. If permission error: some devices require specific Android version\n"
            "   4. Check that /sdcard is accessible and writable\n"
            "   5. Run 'preflight' again"
        )
    
    # Android insufficient space
    if "insufficient" in failure_msg.lower() and "device" in failure_msg.lower():
        return (
            "FIX: Free up device storage\n"
            "   1. Delete unused files on device\n"
            "   2. Clear app cache: Settings > Apps > Storage Usage\n"
            "   3. Or reduce batch size in config/pixle.config.json: \"maxBatchSizeGb\"\n"
            "   4. Run 'preflight' again"
        )
    
    # Android write permissions
    if "write" in failure_msg.lower() and "permission" in failure_msg.lower():
        return (
            "FIX: Check device write access\n"
            "   1. Ensure device is connected and unlocked\n"
            "   2. Try: adb shell touch /sdcard/DCIM/PixleBackup/.test\n"
            "   3. If permission error: verify device isn't in restricted mode\n"
            "   4. Try with different Android version/device if available\n"
            "   5. Run 'preflight' again"
        )
    
    # Missing device commands
    if "tar" in failure_msg.lower() or "find" in failure_msg.lower() or "sha256sum" in failure_msg.lower():
        if "tar" in failure_msg.lower():
            return (
                "FIX: Enable tar support on device\n"
                "   1. This device may not have tar installed\n"
                "   2. Run with non-strict mode: Set \"preflightStrict\": false in config\n"
                "   3. System will fall back to individual file transfers (slower)\n"
                "   4. Run 'preflight' again"
            )
        elif "find" in failure_msg.lower():
            return (
                "FIX: Enable find support on device\n"
                "   1. This device may not have find installed\n"
                "   2. Run with non-strict mode: Set \"preflightStrict\": false in config\n"
                "   3. System will use alternative listing method\n"
                "   4. Run 'preflight' again"
            )
        else:  # sha256sum
            return (
                "FIX: sha256sum not critical\n"
                "   1. Device doesn't have sha256sum (optional for verification)\n"
                "   2. System will use file size-only verification instead\n"
                "   3. Run 'preflight' again (should show as warning, not critical)"
            )
    
    # Windows source path issues
    if "source" in failure_msg.lower() and ("not exist" in failure_msg.lower() or "permission" in failure_msg.lower()):
        return (
            "FIX: Check Windows source path\n"
            "   1. Verify source path in config/pixle.config.json: \"sourcePath\"\n"
            "   2. Path should point to folder containing files to backup\n"
            "   3. Check folder exists and is readable\n"
            "   4. Try absolute path instead of relative path\n"
            "   5. Run 'preflight' again"
        )
    
    # Windows destination path issues
    if "destination" in failure_msg.lower() and ("not exist" in failure_msg.lower() or "permission" in failure_msg.lower()):
        return (
            "FIX: Check Windows destination path\n"
            "   1. Verify destination path in config/pixle.config.json: \"destinationPath\"\n"
            "   2. Path should be where backed-up files will be stored\n"
            "   3. Create the folder if it doesn't exist\n"
            "   4. Try absolute path instead of relative path\n"
            "   5. Check folder is writable (not read-only)\n"
            "   6. Run 'preflight' again"
        )
    
    # Windows insufficient space
    if "insufficient" in failure_msg.lower() and ("windows" in failure_msg.lower() or "destination" in failure_msg.lower()):
        return (
            "FIX: Free up Windows storage\n"
            "   1. Delete files on the destination drive\n"
            "   2. Empty Recycle Bin\n"
            "   3. Or reduce batch size in config/pixle.config.json: \"maxBatchSizeGb\"\n"
            "   4. Or use a different destination drive with more space\n"
            "   5. Run 'preflight' again"
        )
    
    # Generic fallback
    return (
        "FIX: Troubleshooting steps\n"
        "   1. Check device connection: adb devices\n"
        "   2. Ensure device is unlocked\n"
        "   3. Verify config paths are correct\n"
        "   4. Try disconnecting and reconnecting device\n"
        "   5. Review error message above for clues\n"
        "   6. Run 'preflight' again"
    )


def cmd_preflight(cfg):
    """Comprehensive preflight validation with strict mode support."""
    strict = cfg.get("preflightStrict", True)
    serial = cfg.get("adbSerial")
    source = resolve_path(cfg["sourcePath"])
    dest = resolve_path(cfg["destinationPath"])
    android_path = cfg["androidPath"]
    
    failures = []
    warnings = []
    
    print_safe("\n" + "="*60)
    print_safe("  PIXLE BACKUP - PREFLIGHT CHECK")
    print_safe("="*60 + "\n")
    
    # 1. ADB Availability
    print_safe("🔍 Checking ADB availability...")
    try:
        devices_output = devices(cfg["timeouts"]["devices"]["hardSeconds"])
        print_safe("   ✓ ADB found and accessible")
    except Exception as e:
        msg = f"ADB not found or inaccessible: {e}"
        failures.append(msg)
        print_safe(f"   ✗ {msg}")
        if strict:
            print_safe("\n❌ Preflight FAILED (strict mode)\n")
            return False
    
    # 2. Device Selection & Authorization
    print_safe("\n🔍 Validating device selection...")
    valid, err_msg = validate_device_selection(serial, cfg["timeouts"]["devices"]["hardSeconds"], strict)
    if not valid:
        if strict:
            failures.append(err_msg)
            print_safe(f"   ✗ {err_msg}")
        else:
            warnings.append(err_msg)
            print_safe(f"   ⚠️  {err_msg}")
    else:
        if serial:
            print_safe(f"   ✓ Device connected and authorized (serial: {serial})")
        else:
            print_safe(f"   ✓ Single device connected and authorized")
    
    # 3. Wait for device to be fully ready
    if not failures:
        print_safe("\n🔍 Waiting for device to be ready...")
        try:
            wait_for_device(serial, cfg["timeouts"]["waitForDevice"]["hardSeconds"])
            print_safe("   ✓ Device is ready")
        except Exception as e:
            msg = f"Device wait failed: {e}"
            failures.append(msg)
            print_safe(f"   ✗ {msg}")
    
    # 4. Android Path Setup
    if not failures:
        print_safe(f"\n🔍 Setting up Android staging folder: {android_path}")
        try:
            mkdir_p(serial, android_path, cfg["timeouts"]["mkdir"]["hardSeconds"])
            ensure_nomedia(serial, android_path, cfg["timeouts"]["mkdir"]["hardSeconds"])
            print_safe(f"   ✓ Staging folder created with .nomedia file")
        except Exception as e:
            msg = f"Failed to setup Android staging folder: {e}"
            failures.append(msg)
            print_safe(f"   ✗ {msg}")
    
    # 5. Android Free Space
    if not failures:
        print_safe("\n🔍 Checking Android device free space...")
        try:
            android_reserve_percent, android_reserve_abs = get_reserve_policy(cfg, "android")
            effective, avail = compute_capacity(serial, android_reserve_percent, android_reserve_abs)
            print_safe(f"   Available: {avail/(1024**3):.2f} GB")
            print_safe(f"   Reserve: {(avail - effective)/(1024**3):.2f} GB ({android_reserve_percent*100:.0f}% or {android_reserve_abs/(1024**3):.1f} GB)")
            print_safe(f"   ✓ Effective capacity: {effective/(1024**3):.2f} GB")
        except Exception as e:
            msg = f"Failed to check Android space: {e}"
            if strict:
                failures.append(msg)
                print_safe(f"   ✗ {msg}")
            else:
                warnings.append(msg)
                print_safe(f"   ⚠️  Warning: {msg}")
    
    # 6. Android Write Permissions
    if not failures:
        print_safe("\n🔍 Testing Android write permissions...")
        write_ok, write_err = test_android_write(serial, android_path, cfg["timeouts"]["mkdir"]["hardSeconds"])
        if not write_ok:
            if strict:
                failures.append(write_err)
                print_safe(f"   ✗ {write_err}")
            else:
                warnings.append(write_err)
                print_safe(f"   ⚠️  Warning: {write_err}")
        else:
            print_safe(f"   ✓ Write permissions OK")
    
    # 7. Device Command Availability
    if not failures:
        print_safe("\n🔍 Checking device command availability...")
        cmd_avail = check_device_commands(serial, cfg["timeouts"]["mkdir"]["hardSeconds"], strict)
        
        for cmd_name, available in cmd_avail.items():
            if available:
                print_safe(f"   ✓ {cmd_name}: available")
            else:
                msg = f"{cmd_name}: NOT available"
                if strict and cmd_name in ["tar", "find"]:
                    # tar and find are required in strict mode
                    failures.append(msg)
                    print_safe(f"   ✗ {msg}")
                else:
                    # Allow fallback in non-strict mode
                    warnings.append(msg)
                    if cmd_name == "tar":
                        print_safe(f"   ⚠️  {msg} (will use individual file transfer)")
                    elif cmd_name == "sha256sum":
                        print_safe(f"   ⚠️  {msg} (will use size-only verification)")
                    else:
                        print_safe(f"   ⚠️  {msg}")
    
    # 8. Windows Source Path
    print_safe(f"\n🔍 Checking Windows source path: {source}")
    read_ok, read_err = test_windows_read(source)
    if not read_ok:
        if strict:
            failures.append(read_err)
            print_safe(f"   ✗ {read_err}")
        else:
            warnings.append(read_err)
            print_safe(f"   ⚠️  Warning: {read_err}")
    else:
        print_safe(f"   ✓ Source path accessible")
    
    # 9. Windows Destination Path & Space
    print_safe(f"\n🔍 Checking Windows destination path: {dest}")
    write_ok, write_err = test_windows_write(dest)
    if not write_ok:
        if strict:
            failures.append(write_err)
            print_safe(f"   ✗ {write_err}")
        else:
            warnings.append(write_err)
            print_safe(f"   ⚠️  Warning: {write_err}")
    else:
        print_safe(f"   ✓ Destination path writable")
    
    # Check destination free space
    print_safe("\n🔍 Checking Windows destination free space...")
    try:
        windows_reserve_percent, windows_reserve_abs = get_reserve_policy(cfg, "windows")
        space_ok, space_msg, effective_windows = check_windows_space(
            dest, 0, windows_reserve_percent, windows_reserve_abs, strict
        )
        if not space_ok:
            if strict:
                failures.append(space_msg)
                print_safe(f"   ✗ {space_msg}")
            else:
                warnings.append(space_msg)
                print_safe(f"   ⚠️  {space_msg}")
        else:
            usage = __import__('shutil').disk_usage(dest)
            print_safe(f"   Available: {usage.free/(1024**3):.2f} GB")
            print_safe(f"   Reserve: {(usage.free - effective_windows)/(1024**3):.2f} GB ({windows_reserve_percent*100:.0f}% or {windows_reserve_abs/(1024**3):.1f} GB)")
            print_safe(f"   ✓ Effective capacity: {effective_windows/(1024**3):.2f} GB")
    except Exception as e:
        msg = f"Failed to check Windows space: {e}"
        if strict:
            failures.append(msg)
            print_safe(f"   ✗ {msg}")
        else:
            warnings.append(msg)
            print_safe(f"   ⚠️  Warning: {msg}")
    
    # 10. Summary
    print_safe("\n" + "="*60)
    if failures:
        print_safe("❌ PREFLIGHT FAILED")
        print_safe("="*60)
        print_safe(f"\n{len(failures)} critical issue(s) found:\n")
        for i, failure in enumerate(failures, 1):
            print_safe(f"{i}. {failure}")
        
        # Show fix instructions for each failure
        print_safe("\n" + "-"*60)
        print_safe("HOW TO FIX:\n")
        for i, failure in enumerate(failures, 1):
            instructions = get_fix_instructions(failure)
            print_safe(f"\n{i}. {instructions}\n")
        
        if warnings:
            print_safe("\n" + "-"*60)
            print_safe(f"{len(warnings)} warning(s):\n")
            for i, warning in enumerate(warnings, 1):
                print_safe(f"{i}. {warning}")
        
        print_safe("\nAfter making changes, run 'pixle-backup preflight' again to verify.\n")
        return False
    elif warnings:
        print_safe("⚠️  PREFLIGHT PASSED WITH WARNINGS")
        print_safe("="*60)
        print_safe(f"\n{len(warnings)} warning(s) found:\n")
        for i, warning in enumerate(warnings, 1):
            print_safe(f"{i}. {warning}")
        print_safe("\nYou may proceed, but consider addressing the warnings above.\n")
        return True
    else:
        print_safe("✅ PREFLIGHT PASSED")
        print_safe("="*60)
        print_safe("\nAll checks passed! Ready to run 'pixle-backup run'.\n")
        return True


def cmd_run(cfg, cancel_event=None, schedule_resume: bool = True, auto_continue: bool = True, session_stats: dict = None):
    if session_stats is None:
        session_stats = {"files": 0, "bytes": 0, "batches": 0, "dedup_files": 0, "dedup_bytes": 0}
    
    # Auto-invoke preflight if strict mode is enabled
    if cfg.get("preflightStrict", True):
        print_safe("Running preflight checks (preflightStrict=true)...\n")
        preflight_passed = cmd_preflight(cfg)
        if not preflight_passed:
            print_safe("❌ Aborting 'run' due to preflight failures.\n")
            return
        print_safe("\n" + "-"*60 + "\n")
    
    serial = cfg.get("adbSerial")
    source = resolve_path(cfg["sourcePath"])
    dest = resolve_path(cfg["destinationPath"])
    # Keep device awake while plugged in to avoid adb stalls
    try:
        subprocess.run(
            ["powershell", "-Command", "adb shell svc power stayon usb > $null 2>&1"],
            capture_output=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
        )
    except Exception:
        pass
    print("Selecting batch...")
    android_reserve_percent, android_reserve_abs = get_reserve_policy(cfg, "android")
    if should_cancel(cancel_event):
        raise CancelledError("Cancelled before batch selection")

    batch_files, batch_id, dedup_files, dedup_bytes = select_batch(serial, source, cfg["maxBatchSizeGb"], android_reserve_percent, android_reserve_abs, dest) 
    
    # Update session dedup stats
    if dedup_files > 0:
        session_stats["dedup_files"] += dedup_files
        session_stats["dedup_bytes"] += dedup_bytes
    
    if not batch_files:
        print("No files to transfer.")
        return
    print(f"Selected {len(batch_files)} files (batch: {batch_id}).")

    print("Pushing to device...")
    try:
        push_results = push_batch(batch_files, serial, cfg["androidPath"], cfg, batch_id, source, cancel_event=cancel_event)
    except CancelledError:
        print_safe("🛑 Stopped after current file (push phase).")
        return
    except RuntimeError as e:
        print_safe("\n❌ Transfer aborted: " + str(e))
        print_safe("   Tip: Reduce batch size or free up device space and try again.")
        return
    print(f"Pushed {len(push_results)} files to device.")
    
    # Update manifest with pushed status
    manifest = load_manifest()
    for p in batch_files:
        rel_path = str(p.relative_to(source)).replace("\\", "/")
        update_file_status(manifest, batch_id, rel_path, "pushed")
    
    if should_cancel(cancel_event):
        raise CancelledError("Cancelled after push")

    # Mark push as complete and store calculated wait time for resume
    from .manifest import mark_push_complete, set_batch_wait_hours
    mark_push_complete(manifest, batch_id)

    batch_size_bytes = sum(f.stat().st_size for f in batch_files)
    wait_hours = calculate_wait_time(cfg, batch_size_bytes)
    set_batch_wait_hours(manifest, batch_id, wait_hours)
    save_manifest(manifest)

    print(f"\nBatch {batch_id} pushed successfully.")
    print(f"Batch size: {batch_size_bytes / (1024**3):.2f} GB")
    
    # Calculate resume time (handles timezone and DST automatically)
    from datetime import datetime, timedelta
    resume_time = datetime.now() + timedelta(hours=wait_hours)
    
    # Format wait period message
    wait_h = int(wait_hours)
    wait_m = int(round((wait_hours - wait_h) * 60))
    if wait_m == 60:
        wait_h += 1
        wait_m = 0
    if wait_h > 0:
        wait_display = f"{wait_h}h {wait_m}m" if wait_m else f"{wait_h}h"
    else:
        wait_display = f"{wait_m}m"

    print_safe(f"\n📸 Google Photos sync complete time: {resume_time.strftime('%Y-%m-%d %H:%M:%S')} (local time)")
    print_safe(f"⏳ Wait period: {wait_display} before copying to backup.")
    
    # Show the wait time policy used
    wait_policy = cfg.get("waitTimePolicy", {})
    minutes_per_gb = wait_policy.get("minutesPerGB", 20)
    print_safe(f"   (Configured: {minutes_per_gb} min per GB, minimum {wait_policy.get('minWaitMinutes', 10)} min)")
    
    # Skip scheduling if wait time is zero or scheduling disabled
    if schedule_resume and wait_hours > 0:
        # Create scheduled task for automatic resume
        print_safe(f"\n📅 Scheduling automatic resume...")
        success, status = create_scheduled_resume(wait_hours)
        
        if success:
            if status == "success_user_level":
                print_safe(f"✅ Automatic resume scheduled (user-level privilege)")
                print_safe(f"   Note: This task will only run while you are logged in.")
                print_safe(f"   Keep your computer running or logged in, or run 'resume' manually if needed.")
            else:
                print_safe(f"✅ Automatic resume scheduled.")
                print_safe(f"   The backup will complete automatically after the wait period.")
                print_safe(f"   You can also run 'resume' manually at any time after {resume_time.strftime('%H:%M')}.")
            try:
                from .scheduler import get_task_status_message
                print_safe("   " + get_task_status_message())
                print_safe(f"   Log: {logs_dir() / 'auto_resume.log'} (created when the task runs)")
            except Exception:
                pass
        elif status == "need_admin":
            # Need administrator privileges - attempt auto-elevation
            print_safe(f"\n🔐 Administrator privileges required for automatic scheduling.")
            print_safe(f"   Requesting elevation...")
            
            from .scheduler import elevate_and_relaunch
            if elevate_and_relaunch():
                print_safe(f"\n   Elevated process launched. This window will close.")
                print_safe(f"   Check the new administrator window for task creation status.")
                sys.exit(0)  # Exit current non-admin process
            else:
                # User declined UAC or elevation failed
                print_safe(f"\n⚠️  Elevation declined or unavailable. Automatic scheduling disabled.")
                print_safe(f"\n   You must run 'resume' manually after {wait_display}:")
                print_safe(f"      python -m src.pixle_backup.cli resume")
                print_safe(f"\n   Or re-run this command as administrator to enable auto-scheduling:")
                print_safe(f"   1. Close this window")
                print_safe(f"   2. Right-click PowerShell → 'Run as Administrator'")
                print_safe(f"   3. Run: python -m src.pixle_backup.cli run")
        else:
            # Other failure
            print_safe(f"⚠️  Could not schedule automatic resume (task creation failed).")
            print_safe(f"\n   You must run 'resume' manually after {wait_display}:")
            print_safe(f"      python -m src.pixle_backup.cli resume")


def cmd_resume(cfg, cancel_event=None, schedule_resume: bool = False, auto_continue: bool = False, session_stats: dict = None):
    from datetime import datetime, timedelta
    
    if session_stats is None:
        session_stats = {"files": 0, "bytes": 0, "batches": 0, "dedup_files": 0, "dedup_bytes": 0}
    
    # Clean up scheduled task if it exists (whether manual or auto-triggered)
    delete_scheduled_task()
    
    # Quick device check before resume (lightweight preflight)
    serial = cfg.get("adbSerial")
    print_safe("Checking device availability...")
    try:
        valid, err_msg = validate_device_selection(serial, cfg["timeouts"]["devices"]["hardSeconds"], strict=True)
        if not valid:
            print_safe(f"❌ Device check failed: {err_msg}")
            print_safe("Ensure device is connected and authorized before resuming.\n")
            return
        wait_for_device(serial, cfg["timeouts"]["waitForDevice"]["hardSeconds"])
        print_safe("✓ Device ready\n")
    except Exception as e:
        print_safe(f"❌ Device check failed: {e}")
        print_safe("Ensure device is connected and authorized before resuming.\n")
        return
    
    source = resolve_path(cfg["sourcePath"])
    dest = resolve_path(cfg["destinationPath"])
    
    # Load manifest and check for incomplete batch
    manifest = load_manifest()
    batch = get_current_batch(manifest)
    
    if not batch:
        print("No incomplete batch found. Run 'run' first.")
        return
    
    batch_id = batch["batch_id"]
    print(f"Resuming batch {batch_id}...")
    
    # Check wait period
    push_completed_at = batch.get("push_completed_at")
    wait_hours = batch.get("calculated_wait_hours")
    if wait_hours is None:
        # Fallback for legacy batches without stored wait time
        batch_size_bytes = sum(f.get("size", 0) for f in batch.get("files", []))
        wait_hours = calculate_wait_time(cfg, batch_size_bytes)
        print_safe(f"⚠️  Using calculated wait time (not stored in manifest): {wait_hours:.2f}h")
    
    if push_completed_at:
        push_time = datetime.fromisoformat(push_completed_at)
        wait_until = push_time + timedelta(hours=wait_hours)
        now = datetime.now()
        
        # Allow a tolerance of 60 seconds to account for scheduling delays
        tolerance_seconds = 60
        if now < (wait_until - timedelta(seconds=tolerance_seconds)):
            remaining = wait_until - now
            hours = int(remaining.total_seconds() // 3600)
            minutes = int((remaining.total_seconds() % 3600) // 60)
            seconds = int(remaining.total_seconds() % 60)
            
            print_safe(f"\n⏳ Wait period not complete yet.")
            print_safe(f"   Push completed: {push_time.strftime('%Y-%m-%d %H:%M:%S')}")
            print_safe(f"   Can resume after: {wait_until.strftime('%Y-%m-%d %H:%M:%S')}")
            print_safe(f"   Time remaining: {hours}h {minutes}m {seconds}s")
            print_safe(f"\n   The wait period ensures photos are backed up to the cloud before cleanup.")
            print_safe(f"   Run 'resume' again after the wait period completes.")
            return
        else:
            elapsed = now - push_time
            print_safe(f"✅ Wait period complete ({elapsed.total_seconds() / 3600:.1f}h elapsed).")
            # Mark all pushed files as waited
            waited_files = [f["path"] for f in batch["files"] if f["status"] == "pushed"]
            if waited_files:
                mark_files_waited(manifest, batch_id, waited_files)
                save_manifest(manifest)
    else:
        print_safe("⚠️  No push timestamp found - proceeding with resume.")
    
    if should_cancel(cancel_event):
        raise CancelledError("Cancelled before listing device files")

    # Get files on device
    device_files = set(list_files(serial, cfg["androidPath"], 30))
    print_safe(f"Found {len(device_files)} files on device.")

    # Sanity check: all pushed/waited/copied_to_backup files must still exist on device and at source
    missing_device = [f for f in batch["files"] if f["status"] in ("pushed", "waited", "copied_to_backup") and f["path"] not in device_files]
    missing_source = [f for f in batch["files"] if f["status"] in ("queued", "pushed", "waited", "copied_to_backup") and not (Path(source) / f["path"]).exists()]
    if missing_device:
        print("\n❌ Device is missing files from the current batch. Reconnect and re-run resume.")
        for f in missing_device[:5]:
            print(f"   missing on device: {f['path']}")
        if len(missing_device) > 5:
            print(f"   ...and {len(missing_device) - 5} more")
        return
    if missing_source:
        print("\n❌ Source is missing files from the current batch. Restore them before resuming.")
        for f in missing_source[:5]:
            print(f"   missing at source: {f['path']}")
        if len(missing_source) > 5:
            print(f"   ...and {len(missing_source) - 5} more")
        return
    
    # Update manifest for files found on device
    for f in batch["files"]:
        if f["status"] == "queued" and f["path"] in device_files:
            update_file_status(manifest, batch_id, f["path"], "pushed")
    save_manifest(manifest)
    
    # Collect files marked as pushed, waited, copied_to_backup, or verified_on_backup (for retry after cancelled cleanup)
    # - pushed: files on device, not yet copied to backup
    # - waited: files that completed wait period, ready to copy
    # - copied_to_backup: files that were copied but failed hash verification (retry)
    # - verified_on_backup: files that were verified but cleanup was cancelled (retry cleanup)
    pushed_files = [Path(source) / f["path"] for f in batch["files"] if f["status"] in ("pushed", "waited", "copied_to_backup", "verified_on_backup")]
    
    # Check if we can add more files to fill remaining capacity
    queued_files = [f for f in batch["files"] if f["status"] == "queued"]
    if queued_files:
        print(f"{len(queued_files)} files not yet pushed. Checking capacity...")
        android_reserve_percent, android_reserve_abs = get_reserve_policy(cfg, "android")
        effective, avail = compute_capacity(serial, android_reserve_percent, android_reserve_abs)
        current_size = sum(f["size"] for f in batch["files"] if f["status"] in ("pushed", "waited", "copied_to_backup"))
        remaining = effective - current_size
        
        if remaining > 100 * 1024 * 1024:  # At least 100MB free
            print(f"Adding more files to batch (up to {remaining / (1024**3):.2f} GB)...")
            dest_hashes = build_destination_index(dest)
            try:
                idx = load_index()
            except Exception:
                idx = {"by_sha256": {}, "by_secondary": {}}
            all_source = list_source_files(source)
            queued_paths = {f["path"] for f in batch["files"] if f["status"] == "queued"}
            
            additional = []
            for p in all_source:
                rel = str(p.relative_to(source)).replace("\\", "/")
                if rel in queued_paths:
                    try:
                        # Secondary-key dedup against destination index
                        skey = build_secondary_key(extract_metadata(p))
                        if skey and skey in idx.get("by_secondary", {}):
                            continue
                        h = sha256_file(str(p))
                        if h not in dest_hashes:
                            sz = p.stat().st_size
                            if current_size + sz <= effective:
                                additional.append(p)
                                current_size += sz
                    except Exception:
                        pass
            
            if additional:
                print(f"Pushing {len(additional)} additional files...")
                try:
                    push_batch(additional, serial, cfg["androidPath"], cfg, batch_id, source, cancel_event=cancel_event)
                except CancelledError:
                    print_safe("🛑 Stopped after current file (push additional).")
                    return
                except RuntimeError as e:
                    print_safe("\n⚠️  Could not push additional files: " + str(e))
                    print_safe("   Continuing with already pushed files.")
                pushed_files.extend(additional)
    
    if not pushed_files:
        print("No files to verify.")
        return
    
    print(f"Copying {len(pushed_files)} files to destination...")
    results = copy_and_verify(pushed_files, source, dest, cancel_event=cancel_event)
    # Update lightweight destination index with verified files
    try:
        idx = load_index()
    except Exception:
        idx = {"by_sha256": {}, "by_secondary": {}}
    for r in results:
        file_rel = str(Path(r["source"]).relative_to(source)).replace("\\", "/")
        if r.get("verified"):
            rel = str(Path(r["destination"]).relative_to(dest))
            idx.setdefault("by_sha256", {})[r["src_sha256"]] = rel
            skey = build_secondary_key(extract_metadata(r["source"]))
            if skey:
                idx.setdefault("by_secondary", {})[skey] = rel
            # Update file status in manifest to verified_on_backup
            update_file_status(manifest, batch_id, file_rel, "verified_on_backup")
        else:
            # Mark as copied but not verified
            update_file_status(manifest, batch_id, file_rel, "copied_to_backup", error="Hash mismatch after copy")
    save_index(idx)
    save_manifest(manifest)
    verified = [Path(r["source"]) for r in results if r["verified"]]
    print_safe(f"Verified {len(verified)} files; preparing cleanup...")
    
    if len(verified) > 0:
        print_safe(f"\n⚠️  About to delete {len(verified)} files from phone and source.")
        print_safe("   If device was disconnected during the wait period, cancel this prompt and reconnect,")
        print_safe("   then manually run 'resume' again.")
        
        # Check if running under scheduled task (PIXLE_AUTO_CLEANUP environment variable is set)
        # If so, auto-answer yes since files are already verified and we're in automated mode
        import os
        auto_cleanup = os.environ.get("PIXLE_AUTO_CLEANUP") == "1"
        if auto_cleanup:
            response = "yes"
            # Don't print in scheduled context to keep logs clean
        else:
            # Interactive mode - prompt user
            response = input("\nContinue with cleanup? (yes/no): ").strip().lower()
        
        if response != "yes":
            print_safe("Cleanup cancelled. Source files and phone files preserved.")
            return
    
    try:
        clean = cleanup(verified, serial, cfg["androidPath"], source, cfg["timeouts"]["rm"]["hardSeconds"], manifest)
        cleaned_count = sum(1 for c in clean if c.get('local_deleted') and c.get('remote_deleted'))
        
        # Report detailed cleanup results
        if cleaned_count > 0:
            print_safe(f"✓ Cleanup complete: {cleaned_count} files processed.")
            duplicates_count = sum(1 for c in clean if c.get('is_duplicate'))
            if duplicates_count > 0:
                print_safe(f"   • Duplicates moved to: {Path(source).parent / 'duplicates'}")
            non_duplicates = cleaned_count - duplicates_count
            if non_duplicates > 0:
                print_safe(f"   • Files deleted: {non_duplicates}")
        else:
            print_safe(f"⚠️  Cleanup report: {len(clean)} files processed")
            # Show any failures
            failures = [c for c in clean if not c.get('local_deleted') or not c.get('remote_deleted')]
            if failures:
                print_safe(f"\n⚠️  {len(failures)} file(s) had cleanup issues:")
                for f in failures[:5]:  # Show first 5
                    remote_status = "✓ deleted from phone" if f.get('remote_deleted') else "✗ NOT deleted from phone"
                    local_status = "✓ deleted from source" if f.get('local_deleted') else "✗ NOT deleted from source"
                    print_safe(f"   {Path(f['path']).name}: {remote_status}, {local_status}")
                    if f.get('error'):
                        print_safe(f"      Error: {f['error']}")
                if len(failures) > 5:
                    print_safe(f"   ...and {len(failures) - 5} more")
        
        # Record cleanup results back to manifest
        record_cleanup_results(manifest, batch_id, clean)
        
        # Mark batch as complete
        mark_batch_complete(manifest, batch_id)
        save_manifest(manifest)
        
        # Display batch statistics
        batch_size = sum(r["size"] for r in results if r.get("verified"))
        print_safe(f"\n✅ Batch {batch_id} complete!")
        print(f"   Files backed up: {len(verified)}")
        print(f"   Total size: {batch_size / (1024**3):.2f} GB")
        
        # Update session statistics
        session_stats["files"] += len(verified)
        session_stats["bytes"] += batch_size
        session_stats["batches"] += 1
        
        # Display session statistics (this run only)
        print_safe(f"\n📊 Overall Statistics (This Run):")
        print(f"   Total files backed up: {session_stats['files']}")
        print(f"   Total data backed up: {session_stats['bytes'] / (1024**3):.2f} GB")
        print(f"   Batches completed: {session_stats['batches']}")
        if session_stats.get('dedup_files', 0) > 0:
            print_safe(f"   Files skipped (dedup): {session_stats['dedup_files']}")
            print_safe(f"   Space saved (dedup): {session_stats['dedup_bytes'] / (1024**3):.2f} GB")
        
        if any(c.get('error') for c in clean):
            print_safe("\n⚠️  Some cleanup errors occurred:")
            for c in clean:
                if c.get('error'):
                    print(f"  {c['path']}: {c['error']}")
        
        # Check if there are more files to process (optional auto-continue)
        if auto_continue:
            print_safe("\n" + "-"*60)
            print_safe("Checking for more files to backup...")
            remaining_files = list_source_files(source)
            if remaining_files:
                print_safe(f"✓ Found {len(remaining_files)} more files in source folder")
                print_safe("  Starting next batch automatically...\n")
                print_safe("="*60 + "\n")
                # Start next batch with same flags and session stats
                cmd_run(cfg, cancel_event=cancel_event, schedule_resume=schedule_resume, auto_continue=auto_continue, session_stats=session_stats)
            else:
                print_safe(f"✓ No more files in source folder - all backups complete!")
                print_safe("\n🎉 All files from 'not_backed_up' have been successfully backed up!\n")
            
    except RuntimeError as e:
        print(f"\n❌ ERROR: {e}")
        print("   Source files in 'not_backed_up' and destination are SAFE.")
        print("   Phone files in '/sdcard/DCIM/PixleBackup' remain unchanged.")


def cmd_debug(cfg):
    """Debug command to check paths and ADB."""
    from .adb import _get_adb_path, devices
    from .app_paths import config_dir, state_dir
    import sys
    
    print("\n🔧 Debug Information")
    print("=" * 50)
    print(f"Frozen: {is_frozen()}")
    print(f"App root: {app_root()}")
    print(f"Platform tools dir: {platform_tools_dir()}")
    print(f"Platform tools exists: {platform_tools_dir().exists()}")
    if platform_tools_dir().exists():
        print(f"Platform tools contents: {list(platform_tools_dir().iterdir())[:5]}")
    print(f"Config dir: {config_dir()}")
    print(f"State dir: {state_dir()}")
    print(f"Logs dir: {logs_dir()}")
    if is_frozen():
        print(f"_MEIPASS: {sys._MEIPASS}")
    try:
        adb_path = _get_adb_path()
        print(f"\nADB path: {adb_path}")
        print(f"ADB exists: {Path(adb_path).exists()}")
        
        # Try calling adb devices directly
        print(f"\nTrying 'adb devices'...")
        output = devices(timeout=10)
        print(f"Raw output:\n{output}")
    except Exception as e:
        print(f"\nADB error: {e}")
        import traceback
        traceback.print_exc()


def cmd_stats(cfg):
    """Display backup statistics and history."""
    manifest = load_manifest()
    stats = manifest.get("statistics", {})
    batches = manifest.get("batches", [])
    
    print("\n📊 Pixle Backup Statistics")
    print("=" * 50)
    
    # Overall stats
    print(f"\nTotal files backed up: {stats.get('total_files_backed_up', 0):,}")
    print(f"Total data backed up: {stats.get('total_bytes_backed_up', 0) / (1024**3):.2f} GB")
    print(f"Batches completed: {stats.get('total_batches_completed', 0)}")
    
    if stats.get('total_files_deduplicated', 0) > 0:
        print(f"\nDeduplication savings:")
        print(f"  Files skipped: {stats.get('total_files_deduplicated', 0):,}")
        print(f"  Space saved: {stats.get('total_bytes_saved_by_dedup', 0) / (1024**3):.2f} GB")
    
    # Recent batches
    completed_batches = [b for b in batches if b.get("completed_at")]
    if completed_batches:
        print(f"\nRecent batches (last 10):")
        print("=" * 50)
        for batch in completed_batches[-10:]:
            batch_files = len(batch.get("files", []))
            batch_size = sum(f.get("size", 0) for f in batch.get("files", [])) / (1024**3)
            created = batch.get("created_at", "Unknown")[:19].replace("T", " ")
            completed = batch.get("completed_at", "Unknown")[:19].replace("T", " ")
            print(f"\n{batch.get('batch_id', 'Unknown')}")
            print(f"  Files: {batch_files}, Size: {batch_size:.2f} GB")
            print(f"  Started: {created}")
            print(f"  Completed: {completed}")
    
    # Current batch status
    current = manifest.get("current_batch")
    if current:
        print(f"\n⚠️  Active batch in progress: {current}")
        print("   Run 'resume' to continue.")
    else:
        print(f"\n✅ No active batch. Ready for next run.")


def main():
    # Ensure required directories exist and stabilize working dir when frozen
    ensure_dirs()
    if is_frozen():
        # When frozen, change to exe directory so relative paths work
        os.chdir(app_root())
    
    platform_tools = platform_tools_dir()
    if platform_tools.exists():
        os.environ["PATH"] = str(platform_tools) + os.pathsep + os.environ.get("PATH", "")
    
    parser = argparse.ArgumentParser(prog="pixle-backup")
    parser.add_argument("-v", "--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--set-paths", action="store_true", help="Prompt to set Windows source/destination paths")
    parser.add_argument("command", choices=["preflight", "run", "resume", "stats", "debug"], help="Action to perform")
    args = parser.parse_args()
    cfg = load_config()
    cfg = ensure_source_dest_paths(cfg, force_prompt=args.set_paths)
    if args.command == "preflight":
        cmd_preflight(cfg)
    elif args.command == "run":
        cmd_run(cfg)
    elif args.command == "resume":
        cmd_resume(cfg)
    elif args.command == "stats":
        cmd_stats(cfg)
    elif args.command == "debug":
        cmd_debug(cfg)


if __name__ == "__main__":
    main()
