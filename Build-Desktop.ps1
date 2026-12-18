<#
.SYNOPSIS
Build FlowPilot.exe and a per-user, offline Windows x64 installer.
.PARAMETER Python
Path to a 64-bit Python 3.11-3.14 interpreter used to create the isolated build environment.
.PARAMETER Version
Three-part Windows version. The default comes from package.json.
#>
param(
    [string]$Python = 'python',
    [string]$Version
)

$ErrorActionPreference = 'Stop'
$desktop = Join-Path $PSScriptRoot 'desktop'
$windows = Join-Path $desktop 'windows'
$output = Join-Path $desktop 'dist'
$build = Join-Path $PSScriptRoot 'dist\windows-build'
$environmentPath = Join-Path $build '.venv'
$interpreter = Join-Path $environmentPath 'Scripts\python.exe'
$wixPath = Join-Path $build 'wix'
$wix = Join-Path $wixPath 'wix.exe'
$icon = Join-Path $build 'FlowPilot.ico'
$executable = Join-Path $output 'FlowPilot.exe'
$installer = Join-Path $output 'FlowPilot-Setup.msi'
if (-not $Version) {
    $Version = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'package.json') -Raw | ConvertFrom-Json).version
}

if (-not (Test-Path -LiteralPath $interpreter)) {
    & $Python -m venv $environmentPath
    if ($LASTEXITCODE -ne 0) { throw 'Cannot create the Windows packaging environment.' }
}
& $interpreter -c "import sys, platform; sys.exit(not (sys.platform == 'win32' and platform.machine() == 'AMD64' and sys.maxsize > 2**32 and (3, 11) <= sys.version_info[:2] < (3, 15)))"
if ($LASTEXITCODE -ne 0) { throw 'Use 64-bit Python 3.11-3.14 on Windows x64.' }
& $interpreter -m pip install --disable-pip-version-check --no-compile -r (Join-Path $desktop 'requirements.txt') 'pyinstaller==6.22.3'
if ($LASTEXITCODE -ne 0) { throw 'Cannot install desktop packaging dependencies.' }
if (-not (Test-Path -LiteralPath $wix)) {
    & dotnet tool install wix --version 4.0.6 --tool-path $wixPath --allow-roll-forward
    if ($LASTEXITCODE -ne 0) { throw 'Install .NET SDK 9 or newer to download the local WiX compiler.' }
}

& $interpreter (Join-Path $windows 'build_assets.py') $build $Version
if ($LASTEXITCODE -ne 0) { throw 'Cannot create Windows resources.' }
& $interpreter -m PyInstaller --onefile --windowed --noconfirm --noupx --name FlowPilot `
    --distpath $output --workpath $build --specpath $build --paths $desktop `
    --icon $icon --version-file (Join-Path $build 'version.txt') --hidden-import PySide6.QtSvg `
    --add-data "$build\seed.json:data" --add-data "$PSScriptRoot\public\flowpilot.svg:public" `
    (Join-Path $windows 'start.py')
if ($LASTEXITCODE -ne 0) { throw 'Cannot package the standalone executable.' }

& $wix build -arch x64 -pdbtype none -d "Version=$Version" -d "Icon=$icon" -d "Executable=$executable" `
    (Join-Path $windows 'FlowPilot.wxs') -out $installer
if ($LASTEXITCODE -ne 0) { throw 'Cannot build the installer.' }
Get-FileHash -LiteralPath $executable, $installer -Algorithm SHA256
