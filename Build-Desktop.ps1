<#
.SYNOPSIS
Build FlowPilot.exe and a per-user, offline Windows x64 installer.
.PARAMETER Python
Path to a 64-bit Python 3.11-3.14 interpreter used to create the isolated build environment.
.PARAMETER Version
Three-part Windows version. The default comes from package.json.
.PARAMETER UpgradeLibrary
Optional existing home JSON file. Also produce a machine-specific MSI with
shortcuts to that library. Only the path is included in the second package.
#>
param(
    [string]$Python = 'python',
    [string]$Version,
    [string]$UpgradeLibrary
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
if ($UpgradeLibrary) {
    if (-not (Test-Path -LiteralPath $UpgradeLibrary -PathType Leaf)) {
        throw 'The library home file is missing.'
    }
    $UpgradeLibrary = (Resolve-Path -LiteralPath $UpgradeLibrary).Path
    if ($UpgradeLibrary -match '[\[\]]') {
        throw 'MSI shortcut arguments interpret square brackets as property names. Choose a path without brackets.'
    }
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
    --add-data "$build\desktop-version.txt:." `
    (Join-Path $windows 'start.py')
if ($LASTEXITCODE -ne 0) { throw 'Cannot package the standalone executable.' }

function New-FlowPilotInstaller([string]$Definition, [string]$Destination) {
    & $wix build -arch x64 -pdbtype none -d "Version=$Version" -d "Icon=$icon" -d "Executable=$executable" `
        $Definition -out $Destination
    if ($LASTEXITCODE -ne 0) { throw "Cannot build $Destination." }
}

$definition = Join-Path $windows 'FlowPilot.wxs'
New-FlowPilotInstaller $definition $installer
$artifacts = @($executable, $installer)
if ($UpgradeLibrary) {
    # Keep the general installer portable. Only this local upgrade carries a library path.
    $localDefinition = Join-Path $build 'LocalUpgrade.wxs'
    $localInstaller = Join-Path $output 'FlowPilot-Update-This-PC.msi'
    $document = New-Object System.Xml.XmlDocument
    $document.Load($definition)
    foreach ($shortcut in $document.GetElementsByTagName('Shortcut')) {
        $shortcut.SetAttribute('Arguments', ('--library "{0}"' -f $UpgradeLibrary))
    }
    $document.Save($localDefinition)
    New-FlowPilotInstaller $localDefinition $localInstaller
    $artifacts += $localInstaller
}
Get-FileHash -LiteralPath $artifacts -Algorithm SHA256
