# 停止本项目启动的全部本地服务（Redis 默认保留，加 -IncludeRedis 一起停）。
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File tools\stop-all.ps1
param(
    [switch]$IncludeRedis
)

$ErrorActionPreference = 'SilentlyContinue'
$tools = $PSScriptRoot

# 本项目占用的端口：端口 -> 允许被结束的进程名（白名单，避免误杀别人的进程）
$targets = @{
    8011 = @('nginx')
    9000 = @('php-cgi'); 9001 = @('php-cgi'); 9002 = @('php-cgi'); 9003 = @('php-cgi')
    8021 = @('python', 'python3')
    2024 = @('python', 'python3', 'langgraph')
    3000 = @('node')
    8080 = @('node')
    1619 = @('node')
}

foreach ($port in ($targets.Keys | Sort-Object)) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if (-not $conns) {
        Write-Host ("[skip ] :{0} 未在监听" -f $port) -ForegroundColor DarkGray
        continue
    }
    $stopped = 0
    foreach ($conn in $conns) {
        $proc = Get-Process -Id $conn.OwningProcess -ErrorAction SilentlyContinue
        if (-not $proc) { continue }
        if ($targets[$port] -notcontains $proc.ProcessName) {
            Write-Host ("[keep ] :{0} 被 {1}(pid={2}) 占用，不在白名单，跳过" -f $port, $proc.ProcessName, $proc.Id) -ForegroundColor Yellow
            continue
        }
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        $stopped++
    }
    if ($stopped -gt 0) { Write-Host ("[stop ] :{0} 已结束 {1} 个进程" -f $port, $stopped) -ForegroundColor Green }
}

# nginx 有 master/worker，master 停了 worker 会随退出；残留的按名字兜底
Get-Process nginx -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Get-Process php-cgi -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
# langgraph 是 python 宿主，父进程被杀后子进程可能残留，按名字兜底
Get-Process langgraph -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue

if ($IncludeRedis) {
    Write-Host '[warn ] Redis 在 WSL 里，未自动停止；需要时执行：wsl.exe -d Ubuntu-22.04 -u root -- bash -lc "redis-cli -a <密码> shutdown nosave"' -ForegroundColor Yellow
}

Write-Host ''
Write-Host '已停止。若还有残留 node 进程（npm 父进程），用任务管理器结束即可。' -ForegroundColor Cyan
exit 0
