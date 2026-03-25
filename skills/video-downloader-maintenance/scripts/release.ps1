$ErrorActionPreference = "Stop"

$projectRoot = "F:\codex\video_proj"
Set-Location -Path $projectRoot

python -m pytest -q
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
