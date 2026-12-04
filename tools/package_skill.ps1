# Build dist\lunii-pack-skill.zip (skill + bundled lunii_maker) and install it in %USERPROFILE%\.claude\skills\lunii-pack
# Run from anywhere:  powershell -ExecutionPolicy Bypass -File tools\package_skill.ps1 [-NoInstall]
param([switch]$NoInstall)
$ErrorActionPreference = "Stop"
$repo = Split-Path $PSScriptRoot -Parent
$stage = Join-Path $repo "dist\lunii-pack"
$zip = Join-Path $repo "dist\lunii-pack-skill.zip"

if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory -Force "$stage\scripts" | Out-Null
Copy-Item "$repo\skills\lunii-pack\*" $stage -Recurse
Copy-Item "$repo\tools\lunii_maker" "$stage\scripts\lunii_maker" -Recurse
Copy-Item "$repo\tools\requirements.txt", "$repo\tools\requirements-tts.txt", "$repo\tools\setup_tts.ps1" "$stage\scripts"
Get-ChildItem $stage -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force

if (Test-Path $zip) { Remove-Item $zip -Force }
# Python's zipfile writes "/" separators (Compress-Archive in PowerShell 5.1 writes "\", which breaks on claude.ai)
python -c "import os,sys,zipfile; s,z=sys.argv[1],sys.argv[2]; b=os.path.dirname(s); zf=zipfile.ZipFile(z,'w',zipfile.ZIP_DEFLATED); [zf.write(os.path.join(r,f), os.path.relpath(os.path.join(r,f),b).replace(os.sep,'/')) for r,_,fs in os.walk(s) for f in fs]; zf.close()" $stage $zip
Write-Host "Skill package: $zip"

if (-not $NoInstall) {
    $target = Join-Path $env:USERPROFILE ".claude\skills\lunii-pack"
    if (Test-Path $target) { Remove-Item $target -Recurse -Force }
    New-Item -ItemType Directory -Force (Split-Path $target) | Out-Null
    Copy-Item $stage $target -Recurse
    Write-Host "Installed for Claude Code: $target  (use /lunii-pack <name>)"
}
