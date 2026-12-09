param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$Python = if (Test-Path -LiteralPath $Python) { (Resolve-Path -LiteralPath $Python).Path } else { $Python }
$binaryDirectory = Join-Path $root 'desktop\src-tauri\binaries'
New-Item -ItemType Directory -Force -Path $binaryDirectory | Out-Null
Push-Location $root
try {
    $uiData = (Join-Path $root 'desktop\ui') + ';desktop/ui'
    $migrationData = (Join-Path $root 'backend\migrations') + ';backend/migrations'
    $configData = (Join-Path $root 'backend\app\detector.json') + ';backend/app'
    $weightsData = (Join-Path $root 'samdutse.pt') + ';.'
    & $Python -m PyInstaller --noconfirm --onefile --name roadscope-backend-x86_64-pc-windows-msvc --distpath $binaryDirectory --workpath .work\pyinstaller --specpath .work --paths $root --add-data $uiData --add-data $migrationData --add-data $configData --add-data $weightsData --collect-all ultralytics --collect-all torchvision --hidden-import torch --hidden-import PIL.ImageOps backend\sidecar_entry.py
    if ($LASTEXITCODE) { throw 'Не удалось собрать Python sidecar.' }
    Push-Location desktop
    try {
        npm run desktop
        if ($LASTEXITCODE) { throw 'Не удалось собрать Tauri Installer.' }
        $setup = Get-ChildItem .\src-tauri\target\release\bundle\nsis -File -Filter '*x64-setup.exe' |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if (-not $setup) { throw 'Сборка не создала установщик x64.' }
        Copy-Item -LiteralPath $setup.FullName -Destination (Join-Path $root '.work\RoadScope-Setup-x64.exe')
    } finally { Pop-Location }
} finally { Pop-Location }
