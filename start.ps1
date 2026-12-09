param(
    [string]$Python,
    [string]$Data = (Join-Path $PSScriptRoot '.work\data'),
    [switch]$Browser
)
$ErrorActionPreference = 'Stop'
if (-not $Python) {
    if (Test-Path (Join-Path $PSScriptRoot '.venv\Scripts\python.exe')) {
        $Python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        $Python = (Get-Command python).Source
        if ($Python -like '*\Microsoft\WindowsApps\*') {
            $installed = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python" -Filter python.exe -File -Depth 1 -ErrorAction SilentlyContinue |
                Sort-Object FullName -Descending | Select-Object -First 1
            if ($installed) { $Python = $installed.FullName }
        }
    } else {
        throw 'Укажите путь к Python 3.11+ через параметр -Python.'
    }
}
$source = if (Test-Path -LiteralPath $Python) { (Resolve-Path -LiteralPath $Python).Path } else { $Python }
$dataPath = [IO.Path]::GetFullPath($Data)
$env:YOLO_CONFIG_DIR = Join-Path $dataPath 'ultralytics'
Push-Location $PSScriptRoot
try {
    $appArgs = @('-m', 'backend.app.server', '--data', $dataPath)
    if (-not $Browser) { $appArgs += '--desktop' }
    & $source @appArgs
    if ($LASTEXITCODE) { throw "RoadScope завершился с кодом $LASTEXITCODE." }
} finally {
    Pop-Location
}
