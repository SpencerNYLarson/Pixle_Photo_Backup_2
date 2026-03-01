# Wait Period Implementation

## Overview
The wait period feature ensures that photos are safely backed up to the cloud (Google Photos, OneDrive, etc.) before they are deleted from both the Android device and the source Windows folder.

## How It Works

### Workflow
1. **Run Phase** (`pixle-backup run`):
   - Selects a batch of files
   - Pushes files to Android device at `/sdcard/DCIM/PixleBackup`
   - Records `push_completed_at` timestamp in manifest
   - Displays wait period duration and next steps

2. **Wait Period**:
   - Default: 4 hours (configurable via `waitHours` in config)
   - Files remain on Android device where they can be synced to cloud
   - User waits before proceeding with resume

3. **Resume Phase** (`pixle-backup resume`):
   - Checks if wait period has elapsed
   - If not elapsed: Displays remaining time and instructions
   - If elapsed: Proceeds with copy to backup folder, verification, and cleanup

### Status Transitions
```
queued → pushed → [wait period] → verified_on_backup → cleaned_up
```

## Configuration

In `config/pixle.config.json`:

```json
{
  "waitHours": .01,
  ...
}
```

- **Default**: 4 hours
- **Testing**: Use 0.01 hours (36 seconds) for quick tests
- **Production**: 4-8 hours recommended for cloud sync completion

## Manifest Structure

Each batch now includes:

```json
{
  "batch_id": "batch_20231226_123456",
  "created_at": "2023-12-26T12:34:56",
  "push_completed_at": "2023-12-26T12:45:00",
  "source": "...",
  "files": [...]
}
```

The `push_completed_at` timestamp is used to calculate wait period completion.

## Usage Examples

### Normal Workflow
```bash
# 1. Start a batch transfer
python -m src.pixle_backup.cli run

# Output:
# ✅ Pushed 150 files to device.
# ⏳ Wait period: 4.0 hours before copying to backup.
#    Run 'resume' after the wait period to complete the backup.

# 2. Wait for the configured period (4 hours by default)

# 3. Resume too early
python -m src.pixle_backup.cli resume

# Output:
# ⏳ Wait period not complete yet.
#    Push completed: 2023-12-26 12:45:00
#    Can resume after: 2023-12-26 16:45:00
#    Time remaining: 3h 45m 12s
#
#    The wait period ensures photos are backed up to the cloud before cleanup.
#    Run 'resume' again after the wait period completes.

# 4. Resume after wait period
python -m src.pixle_backup.cli resume

# Output:
# ✅ Wait period complete (4.1h elapsed).
# Copying 150 files to destination...
# [... verification and cleanup proceed normally ...]
```

### Testing with Short Wait Period
```json
{
  "waitHours": 0.01  // 36 seconds for testing
}
```

## Safety Features

1. **Non-destructive Wait**: Files remain on device and source during wait
2. **Resume Protection**: Cannot proceed with cleanup until wait period completes
3. **Timestamp Validation**: Uses ISO-formatted timestamps for accurate tracking
4. **User Feedback**: Clear messaging about wait status and remaining time

## Edge Cases Handled

1. **No Timestamp**: If `push_completed_at` is missing, warns but allows resume
2. **Clock Changes**: Uses datetime for accurate time calculations
3. **Multiple Resumes**: Can safely run `resume` multiple times during wait
4. **Interrupted Transfers**: Wait period starts only after push completes successfully

## Technical Implementation

### Files Modified
- **manifest.py**: Added `mark_push_complete()` function and `push_completed_at` field
- **cli.py**: 
  - Updated `cmd_run()` to record push completion timestamp
  - Updated `cmd_resume()` to check wait period before proceeding
  - Added countdown display with hours/minutes/seconds

### Dependencies
- Python `datetime` module (standard library)
- No additional external dependencies required

## Future Enhancements

Potential improvements:
- [ ] Add `--force` flag to override wait period
- [ ] Send notification when wait period completes
- [ ] Add `status` command showing wait progress
- [ ] Support per-batch custom wait periods
- [ ] Log wait period compliance for audit trail
