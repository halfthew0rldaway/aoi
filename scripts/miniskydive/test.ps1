# Runs separated MiniSkydive test tiers with honest labels (unit/mocked vs real loopback integration vs TS vs upstream).
param(
    [ValidateSet('all', 'python', 'loopback', 'ts', 'upstream')]
    [string]$Suite = 'all'
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$VenvPy = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $VenvPy)) {
    $AltVenv = Join-Path (Split-Path $RepoRoot -Parent) 'aoi\.venv\Scripts\python.exe'
    if (Test-Path $AltVenv) { $VenvPy = $AltVenv } else { $VenvPy = 'python' }
}
$CacheDir = Join-Path $RepoRoot '.pytest_cache'

if ($Suite -in @('all', 'python')) {
    Write-Output "=== [1/4] Unit & Mocked Adapter Tests (Python) ==="
    Push-Location $RepoRoot
    & $VenvPy -m pytest -o "cache_dir=$CacheDir" tests/integrations/miniskydive/test_miniskydive_integration.py -v
    $rc = $LASTEXITCODE; Pop-Location
    if ($rc -ne 0) { exit $rc }
}

if ($Suite -in @('all', 'loopback')) {
    Write-Output "=== [2/4] REAL Loopback HTTP / Process / AOI Router Integration Tests ==="
    Push-Location $RepoRoot
    & $VenvPy -m pytest -o "cache_dir=$CacheDir" tests/integrations/miniskydive/test_miniskydive_loopback_e2e.py -v
    $rc = $LASTEXITCODE; Pop-Location
    if ($rc -ne 0) { exit $rc }
}

if ($Suite -in @('all', 'upstream')) {
    $UpDir = Join-Path $RepoRoot 'integrations\miniskydive\upstream'
    if (Test-Path (Join-Path $UpDir 'tests\test_security_guard.py')) {
        Write-Output "=== [3/4] Upstream MiniSkydive Security & Windows Tests ==="
        Push-Location $UpDir
        $env:PYTHONPATH = 'src'
        & $VenvPy -m pytest -o "cache_dir=$CacheDir" tests/test_security_guard.py tests/test_windows_and_android.py -q
        $rc = $LASTEXITCODE; Pop-Location
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
        if ($rc -ne 0) { exit $rc }
    } else {
        Write-Output "=== [3/4] SKIPPED: Upstream not cloned yet (run setup.ps1) ==="
    }
}

if ($Suite -in @('all', 'ts')) {
    Write-Output "=== [4/4] Friday Desktop TypeScript Adapter Tests ==="
    Push-Location (Join-Path $RepoRoot 'friday-desktop')
    npm test -- src/__tests__/miniskydiveAdapter.test.ts
    $rc = $LASTEXITCODE; Pop-Location
    if ($rc -ne 0) { exit $rc }
}
