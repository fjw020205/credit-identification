# 登录后启动 WSL 里的 Redis；幂等：已在运行则不重复启动。
# 密码从 backend/.env 读取，不写进脚本。
$ErrorActionPreference = "Stop"

$envFile = Join-Path $PSScriptRoot "..\crmeb-v8\backend\.env"
$section = ""
$conf = @{}
foreach ($line in Get-Content -Path $envFile -Encoding UTF8) {
    $line = $line.Trim()
    if (!$line -or $line.StartsWith(";") -or $line.StartsWith("#")) { continue }
    if ($line -match '^\[(.+)\]$') { $section = $matches[1]; continue }
    $pos = $line.IndexOf("=")
    if ($pos -lt 0) { continue }
    $key = $line.Substring(0, $pos).Trim()
    $value = $line.Substring($pos + 1).Trim().Trim('"').Trim("'")
    if ($section -eq "REDIS") { $conf[$key] = $value }
}

$password = $conf["REDIS_PASSWORD"]
if (-not $password) { Write-Error "backend/.env 缺少 REDIS_PASSWORD"; exit 1 }

$command = "redis-cli -a '$password' --no-auth-warning ping 2>/dev/null | grep -q PONG || redis-server /etc/redis/credit.conf --daemonize yes"
wsl.exe -d Ubuntu-22.04 -u root -- bash -lc $command
exit $LASTEXITCODE
