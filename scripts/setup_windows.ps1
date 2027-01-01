# One-time setup of Video Studio on a Windows PC. Everything goes in $Root: nothing is installed on C, no admin rights.
# Safe to run again: it skips what is already there. It never touches a video.
param([Parameter(Mandatory)][string]$Root)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Tools = "$Root\9 Studio files\tools"
foreach ($d in "$Root\1 Inbox", "$Root\2 Films", "$Root\7 Archive", "$Root\8 To delete", $Tools, "$Tools\temp") { New-Item -ItemType Directory -Force $d | Out-Null }
$free = [math]::Round((Get-PSDrive (Split-Path -Qualifier $Root).TrimEnd(":")).Free / 1GB)
Write-Host "free space: $free GB"
if ($free -lt 6) { throw "Less than 6 GB free: stopping before downloading anything." }
Copy-Item "$PSScriptRoot\video_story.py" $Tools -Force

if (-not (Test-Path "$Tools\ffmpeg\bin\ffmpeg.exe")) {
    Write-Host "ffmpeg..."
    Invoke-WebRequest "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip" -OutFile "$Tools\temp\ffmpeg.zip" -UseBasicParsing
    Expand-Archive "$Tools\temp\ffmpeg.zip" "$Tools\temp\ff" -Force
    Move-Item (Get-ChildItem "$Tools\temp\ff" -Directory | Select-Object -First 1).FullName "$Tools\ffmpeg"
}
if (-not (Test-Path "$Tools\uv\uv.exe")) {
    Write-Host "Python..."
    Invoke-WebRequest "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip" -OutFile "$Tools\temp\uv.zip" -UseBasicParsing
    Expand-Archive "$Tools\temp\uv.zip" "$Tools\uv" -Force
}

# the one command used from now on: "video-story.cmd scan ...", with every path on this drive
@"
@echo off
set "VIDEO_STORY_HOME=%~dp0model"
set "TEMP=%~dp0temp"
set "TMP=%~dp0temp"
set "PIP_CACHE_DIR=%~dp0temp\pip"
set "PATH=%~dp0ffmpeg\bin;%PATH%"
"%~dp0venv\Scripts\python.exe" "%~dp0video_story.py" %*
"@ | Set-Content "$Tools\video-story.cmd" -Encoding ascii

# for a double click: choose an event, then Claude or Muse as director
@"
@echo off
cd /d "%~dp0"
call "9 Studio files\tools\video-story.cmd" go .
pause
"@ | Set-Content "$Root\Video Studio.cmd" -Encoding ascii

$env:UV_PYTHON_INSTALL_DIR = "$Tools\python"
$env:UV_CACHE_DIR = "$Tools\temp\uv"
if (-not (Test-Path "$Tools\venv\Scripts\python.exe")) {
    & "$Tools\uv\uv.exe" venv --seed --managed-python --python 3.12 "$Tools\venv"
    if ($LASTEXITCODE) { throw "could not create the Python environment" }
}
& "$Tools\video-story.cmd" setup
if ($LASTEXITCODE) { throw "video_story.py setup failed" }

# self-check on a made-up clip, kept out of the inbox
$t = "$Tools\temp\check"
New-Item -ItemType Directory -Force "$t\in" | Out-Null
& "$Tools\ffmpeg\bin\ffmpeg.exe" -v error -y -f lavfi -i "testsrc2=s=1920x1080:r=25:d=8" -f lavfi -i "sine=300:d=8" -c:v libx264 -preset ultrafast -pix_fmt yuv420p -c:a aac "$t\in\prova.mp4"
& "$Tools\video-story.cmd" scan "$t\in" --work "$t\work"
if ($LASTEXITCODE) { throw "self-check: scan failed" }
'{"title":"Prova","subtitle":"si parte","shots":[{"clip":"prova.mp4","in":1,"out":4,"steady":true},{"clip":"prova.mp4","in":4,"out":7,"into":"dissolve"}]}' | Set-Content "$t\story.json" -Encoding ascii
& "$Tools\video-story.cmd" render "$t\story.json" --work "$t\work" --out "$t\film.mp4" --preview
if ($LASTEXITCODE) { throw "self-check: render failed" }
Write-Host "READY. Film check: $t\film.mp4"
