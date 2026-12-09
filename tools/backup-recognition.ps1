$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$api = Join-Path $root "middle-platform\recognition-api"
$log = Join-Path $root "middle-platform\data\backups\backup.log"
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $log) | Out-Null
Set-Location $api
& ".\.venv\Scripts\python.exe" "scripts\backup_db.py" --keep 7 *>> $log
