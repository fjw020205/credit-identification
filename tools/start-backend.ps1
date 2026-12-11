# 启动本地后端：4 个 php-cgi（9000-9003）+ nginx（8011）。
# 作为计划任务运行，避免窗口和 NGINX 环境变量干扰。
$ErrorActionPreference = 'SilentlyContinue'
$tools = $PSScriptRoot
$php = Join-Path $tools 'php84\php-cgi.exe'
$ini = Join-Path $tools 'php84\php.ini'
$nginx = Join-Path $tools 'nginx\nginx.exe'
$prefix = Join-Path $tools 'nginx'

Remove-Item Env:\NGINX -ErrorAction SilentlyContinue

function Test-Port([int]$port) {
    (Test-NetConnection -ComputerName 127.0.0.1 -Port $port -WarningAction SilentlyContinue).TcpTestSucceeded
}

foreach ($port in 9000, 9001, 9002, 9003) {
    if (-not (Test-Port $port)) {
        Start-Process -FilePath $php -ArgumentList @('-b', "127.0.0.1:$port", '-c', $ini) -WindowStyle Hidden
    }
}

Start-Sleep -Seconds 2

if (-not (Test-Port 8011)) {
    Start-Process -FilePath $nginx -ArgumentList @('-p', '.') -WorkingDirectory $prefix -WindowStyle Hidden
}
