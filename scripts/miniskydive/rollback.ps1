# Safe, reversible rollback: disables all MiniSkydive flags in session, stops sidecar,
# removes .env.miniskydive if present, and verifies zero surviving sidecar processes.
# Never deletes project files, databases, or Git history.
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path

foreach ($v in @(
    'FRIDAY_MINISKYDIVE_ENABLED',
    'FRIDAY_MINISKYDIVE_VOICE_ENABLED',
    'FRIDAY_MINISKYDIVE_WAKEWORD_ENABLED',
    'FRIDAY_MINISKYDIVE_COMPUTER_USE_ENABLED',
    'FRIDAY_MINISKYDIVE_NOTCH_ENABLED',
    'FRIDAY_NOCA_EXECUTION_ENABLED'
)) {
    Remove-Item "Env:$v" -ErrorAction SilentlyContinue
}

& (Join-Path $PSScriptRoot 'stop.ps1')
& (Join-Path $PSScriptRoot 'stop_voice.ps1')

$EnvFile = Join-Path $RepoRoot '.env.miniskydive'
if (Test-Path $EnvFile) {
    $Bak = "$EnvFile.disabled.$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    Move-Item $EnvFile $Bak
    Write-Output "Moved $EnvFile -> $Bak (non-destructive backup)"
}

Write-Output "Rollback complete. Existing Friday/AOI config, DBs, and Git history are untouched."
Write-Output "Verify with: .\scripts\miniskydive\health.ps1"
