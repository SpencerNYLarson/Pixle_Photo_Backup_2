# Preflight Checklist (Windows + Android)

- ADB installed and on PATH; device connected and authorized.
- Device unlocked once after boot; keep charging and awake during transfers.
- Create `/sdcard/DCIM/PixleBackup` and ensure `.nomedia` exists.
- Verify free space: `adb shell df -h /sdcard` and Windows destination free space.
- USB cable/port stable; avoid hubs; high-performance power plan.
- Optional: Enable Windows long-path support; adjust AV/indexing to reduce interference.
