# 启动本地后端：4 个 php-cgi（9000-9003）+ nginx（8011）。
# 作为计划任务运行，避免窗口和 NGINX 环境变量干扰。
# 工作目录固定到 php84、并显式给 extension_dir，避免依赖调用者的 cwd。
# 注意：在受限的工具会话里用 Start-Process 起 php-cgi，进程能起、能接请求，
# 但连不上本机 MySQL/Redis，/health.php 会报 database/redis error（problem.md P87）。
$ErrorActionPreference = 'SilentlyContinue'
$tools = $PSScriptRoot
$phpDir = Join-Path $tools 'php84'
$php = Join-Path $phpDir 'php-cgi.exe'
$ini = Join-Path $phpDir 'php.ini'
$ext = Join-Path $phpDir 'ext'
$nginx = Join-Path $tools 'nginx\nginx.exe'
$prefix = Join-Path $tools 'nginx'

Remove-Item Env:\NGINX -ErrorAction SilentlyContinue

function Test-Port([int]$port) {
    (Test-NetConnection -ComputerName 127.0.0.1 -Port $port -WarningAction SilentlyContinue).TcpTestSucceeded
}

foreach ($port in 9000, 9001, 9002, 9003) {
    if (-not (Test-Port $port)) {
        Start-Process -FilePath $php -WorkingDirectory $phpDir -WindowStyle Hidden -ArgumentList @(
            '-b', "127.0.0.1:$port", '-c', $ini, '-d', "extension_dir=$ext"
        )
    }
}

Start-Sleep -Seconds 2

if (-not (Test-Port 8011)) {
    Start-Process -FilePath $nginx -ArgumentList @('-p', '.') -WorkingDirectory $prefix -WindowStyle Hidden
}
