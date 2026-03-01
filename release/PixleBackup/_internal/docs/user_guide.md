# Pixle Backup User Guide

## What is Pixle Backup?

Pixle Backup helps you back up your photos by transferring them from your computer through your Google Pixle 1 (2016) phone (where they get automatically backed up to the cloud), and then copies them to your backup folder on your computer.

## Why Use This Approach?

- **Automatic Cloud Backup (free, original quality)**: Uploading from a Google Pixle 1 (2016) goes into Google Photos at original quality and **does not count** against the 15 GB quota.
- **Local Backup**: You also get a local backup copy on your computer
- **No Manual Uploads**: No need to manually transfer thousands of photos to your Pixle in batches which can take weeks.

## Getting Started

### Prerequisites

1. **Pixle Phone with USB Debugging Enabled**
   - Go to Settings → About Phone → Tap "Build Number" 7 times to enable Developer Mode
   - Go to Settings → Developer Options → Enable "USB Debugging"
   - Connect your phone and accept the authorization prompt on your phone

2. **Folders Setup**
   - **Source Folder**: Where your photos currently are (not backed up yet)
   - **Destination Folder**: Where backed-up photos will be stored

### First Time Setup

1. Launch **Pixle Backup UI**
2. Click **Browse** next to "Source" and select your folder with photos to back up
3. Click **Browse** next to "Destination" and select where you want backups stored
4. Set your preferred **Batch Size** (default: 10 GB)
   - Smaller batches = more frequent cloud backups
   - Larger batches = fewer transfers but longer wait times
5. Set your **Wait Time** (default: 4 hours)
   - This is how long to wait after transferring to your phone before copying to backup
   - Gives your phone time to back up photos to the cloud

### Running a Backup

1. **Connect your Pixle phone** via USB cable
2. **Unlock your phone** (must be unlocked at least once after connecting)
3. Click **Start**

### What Happens During Backup

The program will automatically:

1. **Select a batch** of photos (up to your batch size limit)
2. **Transfer to phone**: Copy photos to your phone's `/sdcard/DCIM/PixleBackup` folder
3. **Wait period**: Wait for your specified time (so your phone backs up to cloud)
4. **Copy to backup**: Copy verified photos to your destination folder
5. **Verify**: Check that all files copied correctly using SHA-256 hashes
6. **Clean up**: Delete files from your phone and source folder (only verified files)
7. **Repeat**: Automatically continue with the next batch until all photos are backed up

### Stopping a Backup

Click **Stop** at any time. The program will:
- Finish transferring the current file
- Save its progress
- Stop gracefully

You can click **Start** again later to resume where you left off.

### Understanding the Log Window

The log shows real-time progress:
- `📁 Selecting batch...` - Choosing which files to transfer
- `📤 Pushing to device...` - Copying files to your phone
- `⏳ Waiting X seconds...` - Wait period for cloud backup
- `📥 Copying to destination...` - Copying from phone to backup folder
- `✅ Batch complete!` - Batch finished successfully
- `📊 Overall Statistics` - Shows files/data backed up in this run

### Duplicate Detection

The program automatically:
- **Skips files already in destination** (using SHA-256 hash comparison)
- **Moves duplicates** to a `duplicates` folder next to your source folder
- **Prevents re-backing up** the same photos multiple times

### Tips for Best Results

1. **Keep your phone plugged in** during transfers
2. **Use a good quality USB cable** (poor cables cause transfer failures)
3. **Don't lock your phone immediately** - keep it unlocked at least once after connecting
4. **Ensure adequate space** - Keep at least 10-15% free space on your phone
5. **Check your cloud backup settings** - Make sure your phone is set to auto-backup photos
6. **Wait the full wait period** - Don't manually interrupt; let the cloud backup complete

### Troubleshooting

**"No device found"**
- Check USB cable connection
- Ensure USB Debugging is enabled
- Accept the authorization prompt on your phone
- Try a different USB port

**"Device locked or unavailable"**
- Unlock your phone
- Keep screen on during transfers

**Transfer failed/Space errors**
- Reduce batch size
- Free up space on your phone
- Try again with smaller batches

**Program stops after wait period**
- Click **Start** to resume
- The program saves progress automatically

### Configuration Files

Settings are saved in:
- `config/pixle.config.json` - Your preferences
- `state/manifest.json` - Transfer progress and history

You can manually edit the config file for advanced settings.

### Getting Help

- Check the log window for error messages
- Review this guide using the help button (?) in the UI
- Check `%LOCALAPPDATA%\PixleBackup\logs\` for detailed logs

---

**Version 1.0** - Simple, automatic photo backup through your Pixle device
