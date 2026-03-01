# Automatic Resume Scheduling

## Overview

Pixle Backup now automatically schedules the `resume` command to run after the wait period completes, eliminating the need for manual intervention. This uses Windows Task Scheduler to reliably execute the backup completion even if the user logs off or restarts their computer.

## How It Works

### Automatic Workflow

1. **User runs:** `pixle-backup run`
   - Batches and pushes files to Android device
   - Records push completion timestamp
   - **Creates Windows scheduled task** for automatic resume
   - Program exits cleanly

2. **Wait Period** (e.g., 4 hours)
   - Files remain on Android device
   - Cloud services sync photos in background
   - Scheduled task waits in Windows Task Scheduler

3. **Automatic Resume**
   - **Windows automatically launches `pixle-backup resume`** at scheduled time
   - Copies files from device to backup folder
   - Verifies with SHA-256 checksums
   - Cleans up device and source folders
   - Removes scheduled task

### Manual Override

Users can still manually run `resume` at any time:
- Before wait period: Shows countdown, exits without cleanup
- After wait period: Proceeds normally, cleans up scheduled task

## Technical Implementation

### Task Scheduler Integration

**Task Properties:**
- **Name:** `PixleBackup_AutoResume`
- **Trigger:** One-time, calculated from current time + `waitHours`
- **Action:** Run Python with `resume` command
- **Privileges:** Highest available (requires admin to create)
- **Cleanup:** Task deletes itself after execution

**Commands Used:**
```powershell
# Create task (frozen exe mode - called directly)
schtasks /Create /SC ONCE /TN PixleBackup_AutoResume /TR "C:\path\to\PixleBackup.exe resume" /ST <time> /SD <date> /RL HIGHEST /F

# Create task (development/module mode - using -m)
schtasks /Create /SC ONCE /TN PixleBackup_AutoResume /TR "python -m src.pixle_backup.cli resume" /ST <time> /SD <date> /RL HIGHEST /F

# Check task
schtasks /Query /TN PixleBackup_AutoResume

# Delete task
schtasks /Delete /TN PixleBackup_AutoResume /F
```

### File: scheduler.py

New module `src/pixle_backup/scheduler.py` provides:

**Functions:**
- `create_scheduled_resume(delay_hours)` - Creates the scheduled task (state/config paths inferred via app_paths)
- `delete_scheduled_task()` - Removes the task
- `check_scheduled_task()` - Queries task status
- `get_task_status_message()` - User-friendly status display

**Error Handling:**
- Gracefully handles missing admin privileges
- Falls back to manual resume workflow
- Provides clear user messaging

**Path Handling:**
- Frozen mode (PyInstaller .exe): calls exe directly
- Development mode: uses `-m src.pixle_backup.cli` module invocation
- State and logs stored in exe directory or `app_root/state` (see app_paths.py)

### Integration Points

**cli.py Updates:**

1. **cmd_run()** - After push completes:
   ```python
   if create_scheduled_resume(wait_hours):
       print("✅ Automatic resume scheduled for: <time>")
   else:
       print("⚠️  Please run 'resume' manually after wait period.")
   ```

2. **cmd_resume()** - At start:
   ```python
   delete_scheduled_task()  # Clean up whether manual or auto-triggered
   ```

## Administrator Privileges

### Why Admin Rights Are Needed

Windows Task Scheduler requires administrator privileges to:
- Create tasks that run with elevated permissions
- Ensure tasks can execute even when user is logged out
- Access system-level scheduling functionality

### Running with Admin Rights

**Option 1: Run PowerShell as Administrator**
```powershell
# Right-click PowerShell → "Run as Administrator"
cd C:\Path\To\Pixle_Photo_Backup_2
python -m src.pixle_backup.cli run
```

**Option 2: UAC Prompt (Packaged Apps)**
When packaged as .exe, the app can request elevation:
- User sees UAC prompt on first run
- Grants admin rights for task creation
- Subsequent runs don't need elevation (task already exists)

**Option 3: Without Admin Rights**
Program works but requires manual resume:
```
⚠️  Could not schedule automatic resume.
    Please run 'resume' manually after the wait period.
```

## User Experience

### With Admin Rights (Recommended)

```powershell
> python -m src.pixle_backup.cli run

Selecting batch...
Selected 150 files (batch: batch_20251226_123456).
Pushing to device...
Pushed 150 files to device.

Batch batch_20251226_123456 pushed successfully.
⏳ Wait period: 4.0 hours before copying to backup.

📅 Scheduling automatic resume...
✅ Automatic resume scheduled for: 2025-12-26 16:34:56
   The backup will complete automatically after the wait period.
   You can also run 'resume' manually at any time after 16:34.
```

### Without Admin Rights

```powershell
> python -m src.pixle_backup.cli run

Selecting batch...
Selected 150 files (batch: batch_20251226_123456).
Pushing to device...
Pushed 150 files to device.

Batch batch_20251226_123456 pushed successfully.
⏳ Wait period: 4.0 hours before copying to backup.

📅 Scheduling automatic resume...
⚠️  Could not schedule automatic resume.
    Please run 'resume' manually after the wait period.
```

## Packaging Considerations

### For Executable Distribution

When packaging with PyInstaller or similar:

1. **Request elevation in manifest:**
   ```xml
   <requestedExecutionLevel level="requireAdministrator" />
   ```

2. **Detect admin status:**
   ```python
   import ctypes
   def is_admin():
       try:
           return ctypes.windll.shell32.IsUserAnAdmin()
       except:
           return False
   ```

3. **Prompt user on first run:**
   ```
   This application needs administrator rights to schedule automatic backups.
   [Allow]  [Run without scheduling]
   ```

### Alternative: Task Creation Script

Create separate admin script users run once:
```powershell
# setup_scheduler.ps1
# Run once as administrator to enable automatic scheduling
```

## Benefits Over Alternatives

**vs. Background Process:**
- ✅ No long-running process consuming resources
- ✅ Survives system restarts/hibernation
- ✅ User can close terminal immediately

**vs. Polling/Sleep:**
- ✅ More battery efficient
- ✅ Cleaner process management
- ✅ Windows handles wake-from-sleep

**vs. Manual Resume:**
- ✅ Set-and-forget user experience
- ✅ No risk of forgetting to resume
- ✅ Professional application behavior

## Troubleshooting

### Task Creation Failed

**Symptom:** "Could not schedule automatic resume"

**Solutions:**
1. Run PowerShell/Terminal as Administrator
2. Check UAC settings aren't blocking task creation
3. Verify Task Scheduler service is running: `Get-Service Schedule`

### Task Not Executing

**Check task exists:**
```powershell
schtasks /Query /TN PixleBackup_AutoResume
```

**View in Task Scheduler:**
1. Open Task Scheduler (taskschd.msc)
2. Look for "PixleBackup_AutoResume"
3. Check "History" tab for execution logs

**Manual trigger:**
```powershell
schtasks /Run /TN PixleBackup_AutoResume
```

### Task Remains After Completion

Should auto-delete but if not:
```powershell
schtasks /Delete /TN PixleBackup_AutoResume /F
```

Or use the cleanup utility:
```python
python -c "from src.pixle_backup.scheduler import delete_scheduled_task; delete_scheduled_task()"
```

## Future Enhancements

- [ ] Desktop notification when resume completes
- [ ] Email/SMS notification support
- [ ] Task creation without admin rights (using user-level tasks)
- [ ] Cross-platform support (Linux cron, macOS launchd)
- [ ] GUI for managing scheduled tasks
- [ ] Retry logic if device disconnected at resume time
