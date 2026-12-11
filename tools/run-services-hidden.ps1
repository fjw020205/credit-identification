# 后台常驻：启动 8011 后端与 8021 识别服务，然后保持父进程存活。
# 用途：从工具会话里拉起服务时，避免子进程随会话结束被回收。
$ErrorActionPreference = 'SilentlyContinue'
$tools = $PSScriptRoot
$root = Split-Path $tools -Parent

& (Join-Path $tools 'start-backend.ps1')

function Test-Port([int]$port) {
    (Test-NetConnection -ComputerName 127.0.0.1 -Port $port -WarningAction SilentlyContinue).TcpTestSucceeded
}

if (-not (Test-Port 8021)) {
    $api = Join-Path $root 'middle-platform\recognition-api'
    $py = Join-Path $api '.venv\Scripts\python.exe'
    if (Test-Path $py) {
        Start-Process -FilePath $py -ArgumentList @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8021') -WorkingDirectory $api -WindowStyle Hidden
    }
}

while ($true) {
    Start-Sleep -Seconds 3600
}
