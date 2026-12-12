# 一键拉起本项目全部本地服务（幂等：端口已在监听就跳过）。
# 覆盖：Redis 6379 / 壳后端 nginx 8011 + php-cgi 9000-9003 / 识别中台 8021 /
#       问答后端 LangGraph 2024 / Deep Agents UI 3000 / H5 8080 / 管理端 1619。
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File tools\start-all.ps1
#      加 -NoRedis 跳过 Redis；加 -NoCheck 只启动不做健康检查。
# 注意（problem.md P87）：在受限/沙箱会话里由 Start-Process 拉起的 php-cgi 连不上本机
#       MySQL/Redis，健康检查会报 503；那种情况下改用前台进程逐个起。
param(
    [switch]$NoRedis,
    [switch]$NoCheck
)

$ErrorActionPreference = 'SilentlyContinue'
$tools = $PSScriptRoot
$root = Split-Path $tools -Parent
$logs = Join-Path $tools 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null

$php = Join-Path $tools 'php84\php-cgi.exe'
$phpIni = Join-Path $tools 'php84\php.ini'
$api = Join-Path $root 'middle-platform\recognition-api'
$agent = Join-Path $root 'middle-platform\deepagent-backend'
$ui = Join-Path $root 'middle-platform\deep-agents-ui'
$h5 = Join-Path $root 'crmeb-v8\frontend\uni-app'
$admin = Join-Path $root 'crmeb-v8\frontend\admin'

function Test-Port([int]$port) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conn) { return $true }
    return (Test-NetConnection -ComputerName 127.0.0.1 -Port $port -WarningAction SilentlyContinue).TcpTestSucceeded
}

function Start-Svc([string]$name, [int[]]$ports, [string]$file, [string[]]$arguments, [string]$cwd) {
    $alive = @($ports | Where-Object { Test-Port $_ })
    if ($alive.Count -eq $ports.Count) {
        Write-Host ("[skip ] {0} :{1}" -f $name, ($ports -join ',')) -ForegroundColor DarkGray
        return
    }
    Start-Process -FilePath $file -ArgumentList $arguments -WorkingDirectory $cwd -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $logs "$name.out.log") `
        -RedirectStandardError (Join-Path $logs "$name.err.log")
    Write-Host ("[start] {0} :{1}" -f $name, ($ports -join ',')) -ForegroundColor Green
    Start-Sleep -Seconds 2
}

# 1) Redis（WSL 里的 redis-server，密码从 backend/.env 读）
if (-not $NoRedis -and -not (Test-Port 6379)) {
    & (Join-Path $tools 'start-redis.ps1')
    Start-Sleep -Seconds 2
    if (Test-Port 6379) { Write-Host '[start] redis :6379' -ForegroundColor Green }
    else { Write-Host '[warn ] redis :6379 未就绪（WSL 是否已启动？）' -ForegroundColor Yellow }
}

# 2) 壳后端：4 个 php-cgi + nginx（复用现有脚本，避免两套口径）
if (-not (Test-Port 8011)) {
    & (Join-Path $tools 'start-backend.ps1')
    Start-Sleep -Seconds 3
    Write-Host '[start] shell-backend :8011 (+9000-9003)' -ForegroundColor Green
} else {
    Write-Host '[skip ] shell-backend :8011' -ForegroundColor DarkGray
}

# 3) 识别中台
Start-Svc 'recognition-api' @(8021) (Join-Path $api '.venv\Scripts\python.exe') `
    @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8021') $api

# 4) 问答后端（LangGraph dev）
Start-Svc 'langgraph' @(2024) (Join-Path $agent '.venv\Scripts\langgraph.exe') `
    @('dev', '--port', '2024') $agent

# 5) Deep Agents UI（Next.js）
Start-Svc 'deep-agents-ui' @(3000) 'npm.cmd' @('run', 'dev') $ui

# 6) H5
Start-Svc 'h5' @(8080) 'npm.cmd' @('run', 'dev:h5', '--', '--port', '8080') $h5

# 7) 管理端
Start-Svc 'admin' @(1619) 'npm.cmd' @('run', 'dev') $admin

if ($NoCheck) { exit 0 }

Write-Host ''
Write-Host '等待前端编译（首次启动较慢）...' -ForegroundColor DarkGray
$deadline = (Get-Date).AddSeconds(150)
$checks = @(
    @{ Name = 'redis 6379'; Port = 6379 },
    @{ Name = 'shell-backend 8011'; Port = 8011; Url = 'http://127.0.0.1:8011/health.php' },
    @{ Name = 'recognition-api 8021'; Port = 8021; Url = 'http://127.0.0.1:8021/health' },
    @{ Name = 'langgraph 2024'; Port = 2024; Url = 'http://127.0.0.1:2024/ok' },
    @{ Name = 'deep-agents-ui 3000'; Port = 3000; Url = 'http://127.0.0.1:3000/' },
    @{ Name = 'h5 8080'; Port = 8080; Url = 'http://127.0.0.1:8080/' },
    @{ Name = 'admin 1619'; Port = 1619; Url = 'http://127.0.0.1:1619/' }
)

while ($true) {
    $pending = @($checks | Where-Object { -not $_.Url -or (curl.exe -s -o NUL -w '%{http_code}' --max-time 4 $_.Url) -ne '000' })
    if ($pending.Count -eq $checks.Count -or (Get-Date) -gt $deadline) { break }
    Start-Sleep -Seconds 3
}

$failed = @()
Write-Host ''
Write-Host '服务                端口   状态' -ForegroundColor Cyan
Write-Host '----------------------------------------'
foreach ($c in $checks) {
    $ok = Test-Port $c.Port
    $code = ''
    if ($c.Url) { $code = curl.exe -s -o NUL -w '%{http_code}' --max-time 5 $c.Url }
    $state = 'OK'
    if (-not $ok) { $state = 'DOWN'; $failed += $c.Name }
    elseif ($c.Url -and $code -eq '000') { $state = 'NO-HTTP'; $failed += $c.Name }
    $color = 'Green'
    if ($state -ne 'OK') { $color = 'Red' }
    Write-Host ("{0,-26}{1,-8}{2} {3}" -f $c.Name, $c.Port, $state, $code) -ForegroundColor $color
}

$health = curl.exe -s --max-time 5 http://127.0.0.1:8011/health.php
if ($health -and $health -notmatch '"status"\s*:\s*"ok"') {
    Write-Host ''
    Write-Host '壳后端健康检查不是 ok：' -ForegroundColor Yellow
    Write-Host $health
    Write-Host '若 database/redis 都是 error，见 problem.md P87（受限会话里 Start-Process 起的 php-cgi 连不上本机 DB），' -ForegroundColor Yellow
    Write-Host '改用手工方式：tools\php84\php-cgi.exe -b 127.0.0.1:9000..9003 -c .\php.ini + nginx -p . -c conf\nginx.conf。' -ForegroundColor Yellow
    $failed += 'shell-backend-health'
}

Write-Host ''
Write-Host '访问入口' -ForegroundColor Cyan
Write-Host '  H5        http://127.0.0.1:8080'
Write-Host '  管理端    http://127.0.0.1:1619'
Write-Host '  中台文档  http://127.0.0.1:8021/docs'
Write-Host '  问答 UI   http://127.0.0.1:3000'
Write-Host "  日志      $logs"

if ($failed.Count -gt 0) {
    Write-Host ''
    Write-Host ('未就绪：' + ($failed -join '、')) -ForegroundColor Red
    exit 1
}
Write-Host ''
Write-Host '全部服务已就绪。' -ForegroundColor Green
exit 0
