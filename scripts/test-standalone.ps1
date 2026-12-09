param([string]$Installer = (Join-Path (Split-Path $PSScriptRoot) '.work\windows-release\RoadScope-Setup-x64.exe'))
$ErrorActionPreference = 'Stop'
$setup = (Resolve-Path -LiteralPath $Installer).Path
$workspace = Split-Path $PSScriptRoot
$work = Join-Path $workspace '.work'
New-Item -ItemType Directory -Force -Path $work | Out-Null
$trial = Join-Path $work ('install check ' + [Guid]::NewGuid().ToString('N').Substring(0, 8))
$flags = @('--quiet', '--no-shortcut', ('--directory "' + $trial + '"'))
$errorFile = "$trial-stderr.log"
$outputFile = "$trial-stdout.log"

function Invoke-Setup {
    $process = Start-Process -FilePath $setup -ArgumentList $flags -WindowStyle Hidden -PassThru -Wait -RedirectStandardError $errorFile
    if ($process.ExitCode -ne 0) { throw "Установщик вернул $($process.ExitCode). $(Get-Content -Raw -LiteralPath $errorFile)" }
}

Invoke-Setup
$launcher = Join-Path $trial 'app\RoadScope.exe'
$verify = Start-Process -FilePath $launcher -ArgumentList '--verify' -WindowStyle Hidden -PassThru -Wait -RedirectStandardError $errorFile -RedirectStandardOutput $outputFile
if ($verify.ExitCode -ne 0) { throw "Проверка запуска вернула $($verify.ExitCode). $(Get-Content -Raw -LiteralPath $errorFile)" }
Get-Content -LiteralPath $outputFile

Push-Location (Join-Path $trial 'app')
try {
    & .\runtime\python.exe -E -s -c 'from pathlib import Path; from backend.app.api import API; a=API(Path("../data")); a.dispatch("POST", ["areas"], {}, {"kind":"radius","center":[40.4,56.13],"radius":500,"name":"Installer test"})'
    if ($LASTEXITCODE) { throw 'Не удалось подготовить базу для проверки обновления.' }
} finally { Pop-Location }
Invoke-Setup
Push-Location (Join-Path $trial 'app')
try {
    & .\runtime\python.exe -E -s -c 'from pathlib import Path; from backend.app.api import API; a=API(Path("../data")); assert [x["name"] for x in a.dispatch("GET", ["areas"], {}, {})] == ["Installer test"]; print("Area persisted across reinstall")'
    if ($LASTEXITCODE) { throw 'Обновление не сохранило данные.' }
} finally { Pop-Location }
