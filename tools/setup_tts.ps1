# One-time setup of lunii_maker (run from the repo root:  powershell -ExecutionPolicy Bypass -File tools\setup_tts.ps1)
#  1. ffmpeg (audio conversion)          2. main Python dependencies
#  3. separate venv with Chatterbox (free local voice cloning, several GB download, CPU is fine)
$ErrorActionPreference = "Stop"
$tools = $PSScriptRoot

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host "Installing ffmpeg..."
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements --silent
}

Write-Host "Installing lunii_maker dependencies..."
python -m pip install -r "$tools\requirements.txt"

$venv = Join-Path $tools ".venv-tts"
if (-not (Test-Path "$venv\Scripts\python.exe")) {
    Write-Host "Creating TTS venv (Python 3.13)..."
    py -3.13 -m venv $venv
}
& "$venv\Scripts\python.exe" -m pip install --upgrade pip
& "$venv\Scripts\python.exe" -m pip install -r "$tools\requirements-tts.txt"

Write-Host ""
Write-Host "Done. Next: record 10-30 s of your voice reading French, then:"
Write-Host "  cd tools; python -m lunii_maker set-voice <your-recording.wav|m4a|mp3>"
Write-Host "  python -m lunii_maker tts `"Bonjour, ceci est un test.`" test.mp3"
