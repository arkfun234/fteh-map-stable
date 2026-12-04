param(
    [ValidateRange(8505,65535)][int]$Port = 8505,
    [switch]$LiveDemo
)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create the local Python 3.11 .venv and install requirements first. See MAP_STABLE.md.'
}
if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $Port) {
    throw "Port $Port is occupied. Use -Port 8506 or another free port."
}
$mode = if ($LiveDemo) { '--live-demo' } else { '--sandbox' }
Push-Location (Join-Path $PSScriptRoot 'student-eval-2026')
try {
    & $python -B -m streamlit run src/eval_main.py --server.address 127.0.0.1 --server.port $Port --server.headless true --browser.gatherUsageStats false -- $mode
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
