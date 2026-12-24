# Starts the optional MiniSkydive loopback sidecar safely via SidecarSupervisor.
# Refuses to start when FRIDAY_MINISKYDIVE_ENABLED is false or host is non-loopback.
param(
    [int]$WaitReadySec = 12,
    [switch]$DryRun = $true
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$VenvPy = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $VenvPy)) {
    $AltVenv = Join-Path (Split-Path $RepoRoot -Parent) 'aoi\.venv\Scripts\python.exe'
    if (Test-Path $AltVenv) { $VenvPy = $AltVenv } else { $VenvPy = 'python' }
}

if (-not $env:FRIDAY_MINISKYDIVE_ENABLED) {
    Write-Output "MiniSkydive is disabled (FRIDAY_MINISKYDIVE_ENABLED is not set to true). Nothing started."
    exit 0
}
if ($DryRun) { $env:FRIDAY_MINISKYDIVE_DRY_RUN = 'true' }

$env:PYTHONPATH = $RepoRoot
$PyCode = @"
import json, sys
from integrations.miniskydive.configuration import load_flags
from integrations.miniskydive.lifecycle import SidecarSupervisor
flags = load_flags()
sup = SidecarSupervisor(flags)
ok, reason = sup.start(wait_ready_s=$WaitReadySec)
print(json.dumps({'ok': ok, 'reason': reason, 'status': sup.status()}, indent=2))
sys.exit(0 if ok else 1)
"@
& $VenvPy -c $PyCode
exit $LASTEXITCODE
