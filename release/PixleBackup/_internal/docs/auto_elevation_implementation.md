# Auto-Elevation Implementation Summary

## Changes Made

### 1. scheduler.py Enhancements

**New Function: `elevate_and_relaunch()`**
- Detects current command-line arguments
- Reconstructs the Python command (handles both script and module execution)
- Uses Windows `ShellExecuteEx` with `runas` verb to trigger UAC elevation
- Returns `True` if elevation attempted (caller should exit), `False` if failed

**Updated Function: `create_scheduled_resume()`**
- Changed return type from `bool` to `tuple[bool, str]`
- Returns status codes: `"success"`, `"need_admin"`, or `"failed"`
- Added `/RL HIGHEST` flag to `schtasks /Create` command
- Detects access-denied errors (code 1314) and returns `"need_admin"`
- Returns `(False, "failed")` instead of printing warnings

### 2. cli.py Enhancements

**Updated: `cmd_run()` scheduling section**
- Unpacks tuple result: `success, status = create_scheduled_resume()`
- Three-branch handling:
  1. **Success**: Display scheduled time, log location, task status
  2. **Need Admin**: Attempt auto-elevation via `elevate_and_relaunch()`:
     - If accepted: Exit current process (elevated process continues)
     - If declined: Show manual resume instructions and admin re-run guidance
  3. **Failed**: Show manual resume instructions (other error)

## User Experience Flow

### Non-Admin User (First Run)
1. User runs: `python -m src.pixle_backup.cli run`
2. Files push to device successfully
3. App attempts task creation → access denied
4. App displays: "🔐 Administrator privileges required"
5. App automatically triggers UAC prompt
6. User clicks "Yes" on UAC dialog
7. New elevated window opens and continues
8. Task is created successfully
9. Original window exits with message

### Admin User
1. User runs: `python -m src.pixle_backup.cli run`
2. Files push to device successfully
3. App creates scheduled task immediately
4. Displays: "✅ Automatic resume scheduled for: [time]"
5. Done

### User Declines Elevation
1. User runs: `python -m src.pixle_backup.cli run`
2. Files push to device successfully
3. App attempts task creation → access denied
4. UAC prompt appears → user clicks "No"
5. App displays fallback instructions:
   - Manual resume command
   - How to re-run as admin if desired
6. Batch is safe on device, user can resume manually

## Testing

**Test Script**: `test_auto_elevation.py`
- Validates return signature (tuple[bool, str])
- Checks status codes are valid
- Confirms `elevate_and_relaunch()` is available
- Reports current admin status

**Run Test**:
```powershell
python test_auto_elevation.py
```

## Key Benefits

1. **Zero friction for admin users**: Immediate scheduling, no extra steps
2. **Minimal friction for non-admin users**: One UAC prompt, auto-continues
3. **Graceful degradation**: If elevation declined, clear manual instructions
4. **Works in dev and packaged modes**: Command reconstruction handles both
5. **Clean process management**: Original process exits after spawning elevated copy

## Technical Details

- Uses Windows `ctypes` and `ShellExecuteEx` API
- Preserves working directory and command-line structure
- `/RL HIGHEST` ensures scheduled task runs with admin privileges
- Status codes enable precise branching without verbose checks
- Module execution (`python -m module`) properly reconstructed
