param([string]$Installer = (Join-Path (Split-Path $PSScriptRoot) '.work\tauri-release\RoadScope-Setup-x64.exe'))
$ErrorActionPreference = 'Stop'
$setup = (Resolve-Path -LiteralPath $Installer).Path
$root = Split-Path $PSScriptRoot
$trial = Join-Path $root ('.work\desktop-check-' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
$app = Join-Path $trial 'Installed RoadScope'
New-Item -ItemType Directory -Path $trial | Out-Null

# NSIS uses the remainder of the command line as the destination; /D must be last and unquoted.
$install = Start-Process -FilePath $setup -ArgumentList "/S /D=$app" -WindowStyle Hidden -PassThru -Wait
if ($install.ExitCode -ne 0) { throw "NSIS returned $($install.ExitCode)." }

$payload = Join-Path $app 'sidecar'
$python = Join-Path $payload 'runtime\python.exe'
Push-Location $payload
$previousConfig = $env:YOLO_CONFIG_DIR
try {
    $env:YOLO_CONFIG_DIR = Join-Path $trial 'ultralytics'
    & $python -E -s -X utf8 -m scripts.verify_install
    if ($LASTEXITCODE -ne 0) { throw 'Installed model verification failed.' }
} finally {
    $env:YOLO_CONFIG_DIR = $previousConfig
    Pop-Location
}

node (Join-Path $root 'desktop\tests\release.mjs') (Join-Path $app 'RoadScope.exe') $trial
if ($LASTEXITCODE -ne 0) { throw "Release EXE test failed. Diagnostics: $trial" }
