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
Copy-Item "$PSScriptRoot\video_story.py", "$PSScriptRoot\editor.html" $Tools -Force

# Fixed versions, used only if the download is exactly the file named here. To update one, change its address and its SHA-256.
function Get-Tool($name, $url, $sha, $exe) {
    $mark = "$Tools\$name\version.txt"
    if ((Test-Path $mark) -and (Get-Content $mark) -eq $sha) { return }
    Write-Host "$name..."
    $zip = "$Tools\temp\$name.zip"; $new = "$Tools\temp\$name-new"
    Invoke-WebRequest $url -OutFile $zip -UseBasicParsing
    if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha) { Remove-Item $zip; throw "$name is not the expected file: the download was cut short or the file has changed. Nothing was replaced." }
    if (Test-Path $new) { Remove-Item $new -Recurse -Force }
    Expand-Archive $zip $new
    $from = (Get-ChildItem $new -Recurse -Filter $exe | Select-Object -First 1).Directory.FullName
    if (Test-Path "$Tools\$name") { Remove-Item "$Tools\$name" -Recurse -Force }   # the program only, never a clip
    New-Item -ItemType Directory "$Tools\$name" | Out-Null
    Move-Item $from "$Tools\$name\bin"
    Set-Content $mark $sha
    Remove-Item $zip, $new -Recurse -Force
}
Get-Tool "ffmpeg" "https://github.com/GyanD/codexffmpeg/releases/download/8.1.2/ffmpeg-8.1.2-essentials_build.zip" "db580001caa24ac104c8cb856cd113a87b0a443f7bdf47d8c12b1d740584a2ec" "ffmpeg.exe"
Get-Tool "uv" "https://files.pythonhosted.org/packages/bf/58/06a44d31faa6c149eb8ff52b5f8788a1a7ab49a99600d648c49c96d0f53d/uv-0.14.0-py3-none-win_amd64.whl" "bf2aa77b0798ddc74520593c4a89f37deca603761eec08a792587a934f42ecb3" "uv.exe"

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
    & "$Tools\uv\bin\uv.exe" venv --seed --managed-python --python 3.12 "$Tools\venv"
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
& "$Tools\video-story.cmd" render "$t\story.json" --work "$t\work" --out "$t\work\film.mp4" --preview
if ($LASTEXITCODE) { throw "self-check: render failed" }
Write-Host "READY. Film check: $t\work\film.mp4"
