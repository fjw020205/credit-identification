# Credit recognition chain health check + alert.
#
# Scheduled hourly (plus 2 minutes after logon) by task CreditRecognitionOpsCheck. Manual run:
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\ops-check.ps1
# Results go to middle-platform\data\ops\ops-<date>.log (kept 14 days).
# Failures append to alerts.log and, if OPS_ALERT_WEBHOOK is set, POST to it.
param(
    [int]$TimeoutSec = 5,
    [string]$WebhookUrl = $env:OPS_ALERT_WEBHOOK
)

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $root 'middle-platform\data\ops'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir ('ops-' + (Get-Date -Format 'yyyyMMdd') + '.log')
$alertFile = Join-Path $logDir 'alerts.log'

$results = New-Object System.Collections.Generic.List[string]
$failures = New-Object System.Collections.Generic.List[string]

function Add-Result([string]$line) {
    $results.Add($line)
}

function Check([string]$name, [scriptblock]$probe) {
    try {
        $detail = & $probe
        Add-Result ('OK   ' + $name + ' ' + $detail)
    } catch {
        $message = $_.Exception.Message
        Add-Result ('FAIL ' + $name + ' ' + $message)
        $failures.Add($name + ': ' + $message)
    }
}

Check 'recognition-api /health' {
    $r = Invoke-RestMethod -Uri 'http://127.0.0.1:8021/health' -TimeoutSec $TimeoutSec
    if ($r.status -ne 'ok') { throw ('status=' + $r.status) }
    'status=ok'
}

Check 'shell /health.php' {
    $r = Invoke-RestMethod -Uri 'http://127.0.0.1:8011/health.php' -TimeoutSec $TimeoutSec
    if ($r.status -ne 'ok') { throw ('status=' + $r.status) }
    'status=ok db=' + $r.database + ' redis=' + $r.redis
}

Check 'H5 8080' {
    $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/' -UseBasicParsing -TimeoutSec $TimeoutSec
    if ($r.StatusCode -ne 200) { throw ('http=' + $r.StatusCode) }
    'http=200'
}

Check 'admin 1619' {
    $r = Invoke-WebRequest -Uri 'http://127.0.0.1:1619/admin/' -UseBasicParsing -TimeoutSec $TimeoutSec
    if ($r.StatusCode -ne 200) { throw ('http=' + $r.StatusCode) }
    'http=200'
}

Check 'redis PING' {
    $pong = & (Join-Path $root 'tools\php.cmd') (Join-Path $root 'tools\redis_ping.php') 2>&1
    if (($pong | Out-String).Trim() -ne 'PONG') { throw (($pong | Out-String).Trim()) }
    'PONG'
}

Check 'backup task' {
    $info = Get-ScheduledTaskInfo -TaskName 'CreditRecognitionBackup' -ErrorAction Stop
    if ($info.LastTaskResult -ne 0) { throw ('LastTaskResult=' + $info.LastTaskResult) }
    'last=' + $info.LastRunTime
}

$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
($results | ForEach-Object { $stamp + ' ' + $_ }) | Out-File -FilePath $logFile -Append -Encoding utf8

# Keep only 14 days of check logs.
Get-ChildItem -Path $logDir -Filter 'ops-*.log' |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-14) } |
    Remove-Item -Force -ErrorAction SilentlyContinue

if ($failures.Count -gt 0) {
    $alertLine = $stamp + ' ALERT ' + ($failures -join ' | ')
    $alertLine | Out-File -FilePath $alertFile -Append -Encoding utf8

    if ($WebhookUrl) {
        try {
            $text = '[credit-recognition] check failed: ' + ($failures -join '; ')
            $targetHost = ([uri]$WebhookUrl).Host
            if ($targetHost -match 'feishu\.cn|larksuite\.com') {
                # Feishu / Lark custom bot
                $payload = @{ msg_type = 'text'; content = @{ text = $text } }
            } elseif ($targetHost -match 'qyapi\.weixin\.qq\.com') {
                # WeCom (WeChat Work) group bot
                $payload = @{ msgtype = 'text'; text = @{ content = $text } }
            } else {
                $payload = @{ text = $text }
            }
            $body = $payload | ConvertTo-Json -Compress -Depth 5
            $bytes = [System.Text.Encoding]::UTF8.GetBytes($body)
            Invoke-RestMethod -Uri $WebhookUrl -Method Post -ContentType 'application/json; charset=utf-8' -Body $bytes -TimeoutSec $TimeoutSec | Out-Null
        } catch {
            ($stamp + ' ALERT webhook failed ' + $_.Exception.Message) | Out-File -FilePath $alertFile -Append -Encoding utf8
        }
    }
    $failures | ForEach-Object { Write-Output ('FAIL ' + $_) }
    exit 1
}

Write-Output ('OK ' + $results.Count + ' checks')
exit 0
