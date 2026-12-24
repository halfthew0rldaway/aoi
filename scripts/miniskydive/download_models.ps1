# Downloads official Apache-2.0 Sherpa-ONNX English KWS and Streaming Zipformer models onto D: (gitignored).
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$ModelsDir = Join-Path $RepoRoot 'integrations\miniskydive\.runtime\models'
New-Item -ItemType Directory -Force -Path $ModelsDir | Out-Null

$Models = @(
    @{
        Name = 'sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01'
        Url  = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2'
    },
    @{
        Name = 'sherpa-onnx-streaming-zipformer-en-2023-06-26'
        Url  = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-zipformer-en-2023-06-26.tar.bz2'
    }
)

foreach ($m in $Models) {
    $Dest = Join-Path $ModelsDir $m.Name
    if (Test-Path (Join-Path $Dest 'tokens.txt')) {
        Write-Output "Already present: $($m.Name)"
        continue
    }
    $Tar = Join-Path $ModelsDir "$($m.Name).tar.bz2"
    Write-Output "Downloading $($m.Name)..."
    curl.exe -L --fail --silent --show-error -o $Tar $m.Url
    tar -xjf $Tar -C $ModelsDir
    Remove-Item $Tar -Force
    Write-Output "Extracted: $Dest"
}
