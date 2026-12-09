# Log rotation.
#
# Scheduled daily at 03:30 by task CreditRecognitionLogRotate. Manual run:
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools\rotate-logs.ps1
# Rules:
#   - shell backend runtime\log: .log older than 7 days -> archive\yyyyMM\<name>.log.gz, then delete source
#   - archive\*.gz older than 30 days -> delete
#   - ops logs ops-*.log older than 14 days -> delete
#   - middle-platform recognition.log rotates in-process (5MB x 5), not handled here
param(
    [int]$ShellKeepDays = 7,
    [int]$ArchiveKeepDays = 30,
    [int]$OpsKeepDays = 14
)

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$opsDir = Join-Path $root 'middle-platform\data\ops'
New-Item -ItemType Directory -Force -Path $opsDir | Out-Null
$opsLog = Join-Path $opsDir ('ops-' + (Get-Date -Format 'yyyyMMdd') + '.log')
$shellLogDir = Join-Path $root 'crmeb-v8\backend\runtime\log'
$archiveDir = Join-Path $shellLogDir 'archive'

$compressed = 0
$removedArchive = 0
$removedOps = 0

function Compress-ToGzip([string]$src, [string]$dst) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dst) | Out-Null
    $in = [System.IO.File]::OpenRead($src)
    try {
        $out = [System.IO.File]::Create($dst)
        try {
            $gzip = New-Object System.IO.Compression.GZipStream($out, [System.IO.Compression.CompressionMode]::Compress)
            try { $in.CopyTo($gzip) } finally { $gzip.Dispose() }
        } finally { $out.Dispose() }
    } finally { $in.Dispose() }
}

if (Test-Path $shellLogDir) {
    Get-ChildItem -Path $shellLogDir -Filter '*.log' -File |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$ShellKeepDays) } |
        ForEach-Object {
            $monthDir = Join-Path $archiveDir $_.LastWriteTime.ToString('yyyyMM')
            $dst = Join-Path $monthDir ($_.Name + '.gz')
            try {
                Compress-ToGzip $_.FullName $dst
                Remove-Item $_.FullName -Force
                $script:compressed++
            } catch {
                ('compress failed ' + $_.FullName + ' ' + $_.Exception.Message) | Out-File -FilePath $opsLog -Append -Encoding utf8
            }
        }
}

if (Test-Path $archiveDir) {
    Get-ChildItem -Path $archiveDir -Filter '*.gz' -File -Recurse |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$ArchiveKeepDays) } |
        ForEach-Object {
            Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue
            $script:removedArchive++
        }
}

Get-ChildItem -Path $opsDir -Filter 'ops-*.log' -File |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$OpsKeepDays) } |
    ForEach-Object {
        Remove-Item $_.FullName -Force -ErrorAction SilentlyContinue
        $script:removedOps++
    }

$line = '{0} ROTATE compressed={1} archive_removed={2} ops_removed={3}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $compressed, $removedArchive, $removedOps
$line | Out-File -FilePath $opsLog -Append -Encoding utf8
Write-Output $line
exit 0
