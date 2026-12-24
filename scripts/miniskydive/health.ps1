# Secret-free readiness and live daemon health check for Friday x MiniSkydive.
param(
    [switch]$CheckDaemon
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$VenvPy = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $VenvPy)) {
    $AltVenv = Join-Path (Split-Path $RepoRoot -Parent) 'aoi\.venv\Scripts\python.exe'
    if (Test-Path $AltVenv) { $VenvPy = $AltVenv } else { $VenvPy = 'python' }
}

$Flag = if ($CheckDaemon) { 'True' } else { 'False' }
$env:PYTHONPATH = $RepoRoot
$PyCode = @"
import json
from integrations.miniskydive.configuration import load_flags
from integrations.miniskydive.health import probe_health
flags = load_flags()
print(json.dumps(probe_health(flags, check_daemon=$Flag), indent=2))
"@
& $VenvPy -c $PyCode
exit $LASTEXITCODE
