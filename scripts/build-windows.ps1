param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
$required = 'npm.cmd', 'cargo', 'rustc'
foreach ($command in $required) {
    if (-not (Get-Command $command -ErrorAction SilentlyContinue)) {
        throw "Не найдена команда сборки $command."
    }
}
$root = Split-Path $PSScriptRoot
$Python = if (Test-Path -LiteralPath $Python) { (Resolve-Path -LiteralPath $Python).Path } else { $Python }
$desktop = Join-Path $root 'desktop'
$work = Join-Path $root '.work'
$binaries = Join-Path $desktop 'src-tauri\binaries'
$sidecar = Join-Path $binaries 'sidecar'
New-Item -ItemType Directory -Force -Path $binaries, $work | Out-Null

# Keep generated files from previous Python environments out of the installer.
$stage = Join-Path $binaries ('stage-' + [Guid]::NewGuid().ToString('N'))
& $Python -I (Join-Path $PSScriptRoot 'stage_sidecar.py') $root $stage
if ($LASTEXITCODE -ne 0) { throw 'Не удалось подготовить Python sidecar.' }
if (Test-Path -LiteralPath $sidecar) {
    $existing = Get-Item -LiteralPath $sidecar -Force
    if ($existing.FullName -ne $sidecar -or ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Неожиданный путь к каталогу Python sidecar.'
    }
    Remove-Item -LiteralPath $sidecar -Recurse -Force
}
Move-Item -LiteralPath $stage -Destination $sidecar

$target = Join-Path $work ('tauri-' + [Guid]::NewGuid().ToString('N'))
$previousTarget = $env:CARGO_TARGET_DIR
Push-Location $desktop
try {
    $env:CARGO_TARGET_DIR = $target
    npm.cmd run desktop -- --target x86_64-pc-windows-msvc
    if ($LASTEXITCODE -ne 0) { throw 'Не удалось собрать установщик Tauri.' }
    $bundle = Join-Path $target 'x86_64-pc-windows-msvc\release\bundle\nsis'
    $setups = @(Get-ChildItem -LiteralPath $bundle -File -Filter '*x64-setup.exe')
    if ($setups.Count -ne 1) { throw 'Сборка Tauri не создала ровно один установщик x64.' }
    $output = Join-Path $work 'tauri-release'
    New-Item -ItemType Directory -Force -Path $output | Out-Null
    Copy-Item -LiteralPath $setups[0].FullName -Destination (Join-Path $output 'RoadScope-Setup-x64.exe')
} finally {
    $env:CARGO_TARGET_DIR = $previousTarget
    Pop-Location
}
