# Cleanly stops the local-only Friday x MiniSkydive voice daemon tree (releases mic hardware & port 18792).
param([int]$Port = 18792)
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$RuntimeDir = Join-Path $RepoRoot 'integrations\miniskydive\.runtime'
$PidFile = Join-Path $RuntimeDir 'voice_daemon.pid'

if (Test-Path $PidFile) {
    $DaemonPid = (Get-Content $PidFile -ErrorAction SilentlyContinue).Trim()
    if ($DaemonPid) {
        & taskkill /PID $DaemonPid /T /F 2>$null | Out-Null
        Write-Output "Stopped voice daemon process tree PID=$DaemonPid"
    }
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
}

# Fallback sweep for any child python.exe launched through Windows venv trampoline
$Orphans = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'integrations\.miniskydive\.voice\.daemon' }
foreach ($o in $Orphans) {
    Stop-Process -Id $o.ProcessId -Force -ErrorAction SilentlyContinue
    Write-Output "Stopped residual voice daemon PID=$($o.ProcessId)"
}
Start-Sleep -Milliseconds 300
$Busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($Busy) {
    Write-Warning "Port $Port still listening (PID=$($Busy.OwningProcess))."
    exit 1
}
Write-Output "Port $Port closed; zero voice daemon processes running."
