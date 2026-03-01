# Quick Start: Automatic Backup

## First-Time Setup

### ⚠️ Important: Administrator Privileges Required

For **automatic resume to work reliably**, you must run as Administrator:
- Windows Task Scheduler requires admin privileges to create scheduled tasks
- User-level tasks only run while you're logged in (won't work if locked/logged out)
- Frozen .exe builds will prompt for elevation automatically

### Running from Source (Development)
```powershell
# 1. Open PowerShell as Administrator (Right-click → Run as Administrator)
cd C:\Path\To\Pixle_Photo_Backup_2

# 2. Activate virtual environment
.\.pixel_venv\Scripts\Activate.ps1

# 3. Run preflight check
python -m src.pixle_backup.cli preflight

# 4. Start backup (automatically schedules resume)
python -m src.pixle_backup.cli run
```

If you're not running as admin, the program will:
- ✅ Work normally but
- ⚠️ Fall back to user-level task scheduling (only runs while logged in)
- 📝 Prompt you to run 'resume' manually after the wait period

### Running from Packaged .exe (After Build)
```powershell
# 1. Open PowerShell as Administrator
cd C:\Path\To\PixleBackup

# 2. Run preflight check (will prompt for admin if needed)
PixleBackup.exe preflight

# 3. Start backup (will prompt for admin if needed for scheduling)
PixleBackup.exe run
```

## What Happens

```
✅ Batch pushed successfully
⏳ Wait period: 4.0 hours
📅 Automatic resume scheduled for: 2025-12-26 16:34:56
   The backup will complete automatically!
```

**You're done!** Close the terminal and let Windows handle the rest.

## Timeline

| Time | What Happens |
|------|--------------|
| **Now** | Files pushed to phone (in `/sdcard/DCIM/PixleBackup`) |
| **+30 min** | Google Photos syncing in background |
| **+2 hours** | Still syncing... |
| **+4 hours** | ✅ Windows automatically runs `resume` |
| **+4h 5min** | Files copied to `backed_up/`, verified, cleaned up |
| **Done!** | Photos backed up, phone + source folders cleaned |

## Manual Check (Optional)

Check wait status anytime:
```powershell
python check_wait_status.py
```

View in Task Scheduler:
```powershell
schtasks /Query /TN PixleBackup_AutoResume
```

## Manual Resume (If Needed)

If auto-scheduling failed or you want to resume early:
```powershell
python -m src.pixle_backup.cli resume
```

## Without Admin Rights

If you can't run as administrator:
1. Program works but can't schedule automatically
2. You'll see: `⚠️ Please run 'resume' manually after wait period`
3. Wait 4 hours, then run: `python -m src.pixle_backup.cli resume`

## Troubleshooting

**"Access is denied" when creating task:**
- Rerun PowerShell as Administrator

**Want to cancel scheduled resume:**
```powershell
schtasks /Delete /TN PixleBackup_AutoResume /F
```

**Check if resume completed:**
```powershell
python -m src.pixle_backup.cli stats
```

## Configuration

Edit `config/pixle.config.json`:

```json
{
  "waitHours": 4,          // Change wait period (4-8 recommended)
  "maxBatchSizeGb": 10,    // Batch size limit
  ...
}
```

**For testing:** Set `waitHours: 0.01` (36 seconds)

## Next Batch

After resume completes, start the next batch:
```powershell
python -m src.pixle_backup.cli run
```

Repeat until all photos are backed up!
