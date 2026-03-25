$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$rootExePath = Join-Path $PSScriptRoot "video_downloader.exe"

function Stop-RunningDownloader {
  $targets = Get-Process video_downloader -ErrorAction SilentlyContinue
  if (-not $targets) { return }
  foreach ($proc in $targets) {
    try {
      Stop-Process -Id $proc.Id -Force -ErrorAction Stop
    }
    catch {}
  }
  Start-Sleep -Seconds 2
}

function Copy-WithRetry {
  param(
    [Parameter(Mandatory = $true)][string]$Source,
    [Parameter(Mandatory = $true)][string]$Destination
  )

  for ($i = 0; $i -lt 10; $i++) {
    try {
      Copy-Item $Source $Destination -Force
      return $true
    }
    catch {
      Start-Sleep -Milliseconds 800
    }
  }
  return $false
}

Stop-RunningDownloader

try {
  python -m pip install -r requirements.txt
}
catch {
  Write-Host "Default index failed, fallback to pypi.org ..."
  python -m pip install -r requirements.txt -i https://pypi.org/simple
}

$distPath = ".\\artifacts\\pyinstaller\\dist"
$workPath = ".\\artifacts\\pyinstaller\\build"
$specPath = ".\\artifacts\\pyinstaller"

New-Item -ItemType Directory -Force -Path $distPath, $workPath, $specPath | Out-Null

$pyiArgs = @(
  "--name", "video_downloader",
  "--noconfirm",
  "--clean",
  "--windowed",
  "--onefile",
  "--distpath", $distPath,
  "--workpath", $workPath,
  "--specpath", $specPath,
  "--collect-all", "yt_dlp"
)

$assetsPath = Resolve-Path ".\\app\\gui\\assets" -ErrorAction SilentlyContinue
if ($assetsPath) {
  $pyiArgs += @("--add-data", "$($assetsPath.Path);app\\gui\\assets")
}

$iconPath = ".\\app\\gui\\assets\\d_video.ico"
$iconResolved = Resolve-Path $iconPath -ErrorAction SilentlyContinue
if ($iconResolved) {
  $pyiArgs += @("--icon", $iconResolved.Path)
  Write-Host "Use app icon: $($iconResolved.Path)"
}
else {
  Write-Host "Icon not found, continue without custom exe icon."
}

function Resolve-FfmpegExePath {
  $candidates = @()
  try {
    $whereOut = & where.exe ffmpeg 2>$null
    if ($whereOut) {
      $candidates += $whereOut
    }
  }
  catch {}

  $pyPath = (python -c "import shutil;print(shutil.which('ffmpeg') or '')").Trim()
  if ($pyPath) {
    $candidates += $pyPath
  }

  foreach ($item in $candidates) {
    $path = $item.Trim()
    if (-not $path) { continue }
    if (-not (Test-Path $path)) { continue }
    if (-not $path.ToLower().EndsWith("ffmpeg.exe")) { continue }
    if ($path -like "*\WindowsApps\*") { continue }
    return $path
  }
  return ""
}

$ffmpeg = Resolve-FfmpegExePath
if ($ffmpeg) {
  $ffmpegDir = Split-Path $ffmpeg -Parent
  $ffprobe = Join-Path $ffmpegDir "ffprobe.exe"
  $pyiArgs += @("--add-binary", "$ffmpeg;ffmpeg_bin")
  if (Test-Path $ffprobe) {
    $pyiArgs += @("--add-binary", "$ffprobe;ffmpeg_bin")
  }
  Write-Host "Include ffmpeg binary: $ffmpeg"
}
else {
  Write-Host "No real ffmpeg.exe found in PATH, build will rely on runtime install."
}

python -m PyInstaller @pyiArgs app/main.py
$exePath = Join-Path $distPath "video_downloader.exe"
if (Test-Path $exePath) {
  Stop-RunningDownloader
  if (-not (Copy-WithRetry -Source $exePath -Destination $rootExePath)) {
    throw "Failed to overwrite root video_downloader.exe"
  }
  Start-Process -FilePath $rootExePath
}
Write-Host "Build finished: video_downloader.exe (root)"
