# Starts the local-only Friday x MiniSkydive acoustic wake-word & streaming English voice daemon (127.0.0.1:18792).
param(
    [string]$WakePhrase = 'friday',
    [double]$Sensitivity = 0.65,
    [switch]$NoMic,
    [int]$Port = 18792
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Py = Join-Path $RepoRoot '.venv-voice\Scripts\python.exe'
if (-not (Test-Path $Py)) {
    throw "Voice venv missing at $Py. Run scripts\miniskydive\setup.ps1 or install .venv-voice."
}

$RuntimeDir = Join-Path $RepoRoot 'integrations\miniskydive\.runtime'
New-Item -ItemType Directory -Force -Path $RuntimeDir | Out-Null
$PidFile = Join-Path $RuntimeDir 'voice_daemon.pid'

if (Test-Path $PidFile) {
    $ExistingPid = (Get-Content $PidFile -ErrorAction SilentlyContinue).Trim()
    if ($ExistingPid -and (Get-Process -Id $ExistingPid -ErrorAction SilentlyContinue)) {
        Write-Output "Voice daemon already running (PID=$ExistingPid)."
        exit 0
    }
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
}

$ArgsList = @('-m', 'integrations.miniskydive.voice.daemon', '--host', '127.0.0.1', '--port', "$Port", '--wake-phrase', $WakePhrase, '--sensitivity', "$Sensitivity")
if ($NoMic) { $ArgsList += '--no-mic' }

$env:PYTHONPATH = $RepoRoot
$Proc = Start-Process -FilePath $Py -ArgumentList $ArgsList -WorkingDirectory $RepoRoot -WindowStyle Hidden -PassThru
$Proc.Id | Set-Content -Path $PidFile -Encoding ascii
Start-Sleep -Seconds 2
try {
    $h = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 4
    Write-Output "Voice daemon started (PID=$($Proc.Id)): $($h | ConvertTo-Json -Compress)"
} catch {
    Write-Output "Voice daemon spawned (PID=$($Proc.Id)), still loading models..."
}
