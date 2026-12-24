# Setup script for optional Friday x MiniSkydive integration (Windows PowerShell 5.1)
# Clones the pinned Apache-2.0 upstream commit into gitignored integrations/miniskydive/upstream/
# and verifies local Python dependencies without installing paid services or changing global config.
param(
    [switch]$SkipClone
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$MetaPath = Join-Path $RepoRoot 'integrations\miniskydive\UPSTREAM.json'
$UpstreamDir = Join-Path $RepoRoot 'integrations\miniskydive\upstream'
$Meta = Get-Content $MetaPath -Raw | ConvertFrom-Json

Write-Output "=== Friday x MiniSkydive Setup ==="
Write-Output "Repo root   : $RepoRoot"
Write-Output "Pinned repo : $($Meta.upstream_repo)"
Write-Output "Pinned SHA  : $($Meta.commit_sha) (v$($Meta.version), $($Meta.license))"

# Locate Python venv
$VenvPy = Join-Path $RepoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $VenvPy)) {
    $AltVenv = Join-Path (Split-Path $RepoRoot -Parent) 'aoi\.venv\Scripts\python.exe'
    if (Test-Path $AltVenv) { $VenvPy = $AltVenv }
}
if (-not (Test-Path $VenvPy)) {
    $VenvPy = (Get-Command python -ErrorAction SilentlyContinue).Source
}
if (-not $VenvPy) { throw "Python 3.11+ not found. Install Python or run 'uv venv'." }
Write-Output "Python      : $VenvPy"

if (-not $SkipClone) {
    if (-not (Test-Path (Join-Path $UpstreamDir '.git'))) {
        Write-Output "Cloning pinned upstream commit into gitignored $UpstreamDir ..."
        git clone --no-checkout $Meta.upstream_repo $UpstreamDir
        if ($LASTEXITCODE -ne 0) { throw "git clone failed" }
    }
    git -C $UpstreamDir checkout $Meta.commit_sha
    if ($LASTEXITCODE -ne 0) { throw "git checkout $($Meta.commit_sha) failed" }
    $ActualSha = (git -C $UpstreamDir rev-parse HEAD).Trim()
    if ($ActualSha -ne $Meta.commit_sha) {
        throw "SHA mismatch! Expected $($Meta.commit_sha), got $ActualSha"
    }
    Write-Output "Upstream OK : $ActualSha"
}

Write-Output ""
Write-Output "Checking optional Python packages:"
$CheckCode = "import importlib.util, json; pkgs=('httpx','starlette','uvicorn','websockets','numpy','onnxruntime','sherpa_onnx','sounddevice','openwakeword','PIL','pydantic'); print(json.dumps({p: bool(importlib.util.find_spec(p)) for p in pkgs}))"
& $VenvPy -c $CheckCode

Write-Output ""
Write-Output "Notes:"
Write-Output "  - Feature flags stay OFF by default. Copy scripts\miniskydive\.env.miniskydive.example to .env.miniskydive to enable."
Write-Output "  - SenseVoice (upstream) has NO Indonesian ASR; keep Friday cloud-first STT for ID+EN."
Write-Output "  - Upstream has NO wake-word engine and NO HTTP login token; keep host=127.0.0.1 only."
