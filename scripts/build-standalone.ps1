param(
    [string]$Python,
    [string]$Output = (Join-Path (Split-Path $PSScriptRoot) '.work\windows-release')
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$compiler = Join-Path $framework 'csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw 'Нужен системный компилятор .NET Framework x64.' }
if (-not $Python -and (Test-Path (Join-Path $root '.venv\Scripts\python.exe'))) {
    $Python = Join-Path $root '.venv\Scripts\python.exe'
}
if (-not $Python) {
    $installed = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python" -Filter python.exe -File -Depth 1 -ErrorAction SilentlyContinue |
        Where-Object { Test-Path (Join-Path $_.DirectoryName 'LICENSE.txt') } |
        Sort-Object FullName -Descending | Select-Object -First 1
    if ($installed) { $Python = $installed.FullName }
    else { throw 'Укажите -Python с путём к полной установке CPython 3.11+ x64.' }
}
$Python = (Resolve-Path -LiteralPath $Python).Path
$base = & $Python -I -c 'import struct,sys; assert sys.version_info >= (3,11) and struct.calcsize("P")==8; print(sys.base_prefix)'
if ($LASTEXITCODE) { throw 'Для сборки нужен CPython 3.11+ x64.' }
$base = (Resolve-Path -LiteralPath $base).Path
if (-not (Test-Path -LiteralPath (Join-Path $base 'LICENSE.txt'))) { throw 'В установленном CPython отсутствует LICENSE.txt.' }

$outputDirectory = [IO.Path]::GetFullPath($Output)
New-Item -ItemType Directory -Force -Path $outputDirectory | Out-Null
$stageDirectory = Join-Path $outputDirectory ('stage-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stageDirectory | Out-Null
$launcher = Join-Path $stageDirectory 'RoadScope.exe'
$payload = Join-Path $stageDirectory 'payload.zip'
$icon = Join-Path $root 'desktop\src-tauri\icons\icon.ico'
& $compiler /nologo /target:winexe /platform:x64 /codepage:65001 "/win32icon:$icon" "/out:$launcher" /reference:System.Windows.Forms.dll (Join-Path $root 'desktop\windows\Launcher.cs')
if ($LASTEXITCODE) { throw 'Ошибка сборки RoadScope.exe.' }
& $Python -I (Join-Path $PSScriptRoot 'pack_standalone.py') $root $base $launcher $payload
if ($LASTEXITCODE) { throw 'Ошибка упаковки исходников и CPython.' }

$setup = Join-Path $outputDirectory 'RoadScope-Setup-x64.exe'
& $compiler /nologo /target:winexe /platform:x64 /codepage:65001 "/win32icon:$icon" "/out:$setup" "/resource:$payload,payload.zip" /reference:System.Windows.Forms.dll /reference:System.IO.Compression.dll /reference:System.IO.Compression.FileSystem.dll /reference:Microsoft.CSharp.dll (Join-Path $root 'desktop\windows\Setup.cs')
if ($LASTEXITCODE) { throw 'Ошибка сборки установщика RoadScope.' }
Get-Item -LiteralPath $setup
