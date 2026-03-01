$ErrorActionPreference = 'Stop'
$log = 'C:\Users\spenn\Documents\Repositories\Pixel\Pixle_Photo_Backup_2\logs\auto_resume.log'
$ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss.fff')
Add-Content -Path $log -Value "[$ts] auto-resume start"
$env:PIXLE_AUTO_CLEANUP = '1'
$appRoot = 'C:\Users\spenn\Documents\Repositories\Pixel\Pixle_Photo_Backup_2'
Push-Location $appRoot
try {
    $env:PYTHONPATH = $appRoot
    & 'C:\Users\spenn\Documents\Repositories\Pixel\Pixle_Photo_Backup_2\.pixel_venv\Scripts\python.exe' -m src.pixle_backup.cli resume *>> $log
    $code = $LASTEXITCODE
} finally {
    $tsDone = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss.fff')
    Add-Content -Path $log -Value "[$tsDone] auto-resume exit $code"
    Pop-Location
}
exit $code