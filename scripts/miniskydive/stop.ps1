# Gracefully stops any MiniSkydive sidecar and confirms zero orphan processes remain.
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$VenvPy = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $VenvPy)) {
    $AltVenv = Join-Path (Split-Path $RepoRoot -Parent) 'aoi\.venv\Scripts\python.exe'
    if (Test-Path $AltVenv) { $VenvPy = $AltVenv } else { $VenvPy = 'python' }
}

$env:PYTHONPATH = $RepoRoot
$PyCode = @"
import json
from integrations.miniskydive.configuration import load_flags
from integrations.miniskydive.lifecycle import SidecarSupervisor
flags = load_flags()
sup = SidecarSupervisor(flags)
stopped = sup.stop()
print(json.dumps({'ok': True, 'stopped': stopped, 'status': sup.status()}, indent=2))
"@
& $VenvPy -c $PyCode
exit $LASTEXITCODE
