param(
    [string]$DbHost = '127.0.0.1',
    [int]$DbPort = 3306,
    [string]$DbName = 'crmeb',
    [string]$DbUser = 'crmeb',
    [string]$DbPwd,
    [string]$DbPrefix = 'eb_',
    [string]$AdminUser = 'admin',
    [string]$AdminPwd = 'crmeb.com',
    [string]$RedisHost = '127.0.0.1',
    [int]$RedisPort = 6379,
    [string]$RedisPwd = '',
    [string]$BaseUrl = 'http://127.0.0.1:8011/install/index.php'
)

$ErrorActionPreference = 'Stop'

if ([string]::IsNullOrWhiteSpace($RedisPwd)) {
    $envFile = Join-Path (Split-Path $PSScriptRoot -Parent) 'crmeb-v8\backend\.env'
    if (Test-Path $envFile) {
        $line = Select-String -Path $envFile -Pattern '^REDIS_PASSWORD\s*=' | Select-Object -First 1
        if ($line) { $RedisPwd = ($line.Line -split '=', 2)[1].Trim() }
    }
}
if ([string]::IsNullOrWhiteSpace($RedisPwd)) {
    throw 'RedisPwd 不能为空：请传 -RedisPwd，或先配置 backend/.env 的 REDIS_PASSWORD'
}

if (-not $DbPwd) { throw 'DbPwd is required' }

$body = @{
    dbhost       = $DbHost
    dbport       = "$DbPort"
    dbname       = $DbName
    dbuser       = $DbUser
    dbpw         = $DbPwd
    dbprefix     = $DbPrefix
    manager      = $AdminUser
    manager_pwd  = $AdminPwd
    manager_ckpwd = $AdminPwd
    cache_type   = '1'
    rbhost       = $RedisHost
    rbport       = "$RedisPort"
    rbpw         = $RedisPwd
    rbselect     = '0'
}

$phase = 'tables'
$n = -1
$guard = 0

while ($true) {
    $guard++
    if ($guard -gt 600) { throw 'install loop exceeded 600 requests' }

    $url = "$BaseUrl`?step=4&install=1&n=$n&phase=$phase"
    $resp = Invoke-RestMethod -Uri $url -Method Post -Body $body -ContentType 'application/x-www-form-urlencoded' -TimeoutSec 60

    $next = [int]$resp.n
    $nextPhase = if ($resp.phase) { [string]$resp.phase } else { $phase }
    Write-Host ("[{0} n={1}] {2}" -f $phase, $n, $resp.msg)

    if ($next -eq 999999) { break }
    if ($next -lt 0) { throw ("install failed: " + $resp.msg) }

    $n = $next
    $phase = $nextPhase
}

Invoke-WebRequest -Uri "$BaseUrl`?step=5" -UseBasicParsing -TimeoutSec 30 | Out-Null
Write-Host 'install completed'
