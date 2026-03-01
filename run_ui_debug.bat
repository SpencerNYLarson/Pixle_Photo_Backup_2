@echo off
cd /d "%~dp0"
echo Running PixleBackupUI.exe...
PixleBackupUI.exe > ui_debug_output.txt 2>&1
echo Exit code: %ERRORLEVEL%
echo.
echo Output saved to ui_debug_output.txt
echo Contents:
type ui_debug_output.txt
echo.
pause
