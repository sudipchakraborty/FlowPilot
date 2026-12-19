param(
    [string]$Workspace,
    [string]$ImportFrom,
    [string]$Python = 'python',
    [switch]$Console,
    [switch]$PrepareOnly,
    [string]$Wheelhouse
)

$ErrorActionPreference = 'Stop'
$desktop = Join-Path $PSScriptRoot 'desktop'
$environmentPath = Join-Path $desktop '.venv'
$requirements = Join-Path $desktop 'requirements.txt'
$interpreter = Join-Path $environmentPath 'Scripts\python.exe'
$installStamp = Join-Path $environmentPath 'flowpilot-requirements.sha256'

if (-not (Test-Path -LiteralPath $interpreter)) {
    & $Python -c 'import sys; sys.exit(not ((3, 11) <= sys.version_info[:2] < (3, 15)))'
    if ($LASTEXITCODE -ne 0) { throw 'FlowPilot requires Python 3.11 through 3.14. Use -Python to select an installed interpreter.' }
    & $Python -m venv $environmentPath
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the FlowPilot Python environment.' }
}

$requirementsHash = (Get-FileHash -LiteralPath $requirements).Hash
$installedHash = if (Test-Path -LiteralPath $installStamp) { (Get-Content -LiteralPath $installStamp -Raw).Trim() }
if ($installedHash -ne $requirementsHash) {
    if ($Wheelhouse) {
        $wheelDirectory = (Resolve-Path -LiteralPath $Wheelhouse).Path
        & $interpreter -m pip install --disable-pip-version-check --no-index --find-links $wheelDirectory -r $requirements
    } else {
        & $interpreter -m pip install --disable-pip-version-check -r $requirements
    }
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the FlowPilot desktop dependencies.' }
    Set-Content -LiteralPath $installStamp -Value $requirementsHash -Encoding ascii
}

if ($PrepareOnly) { return }

$priorWorkspace = $env:FLOWPILOT_DESKTOP_WORKSPACE
$priorImport = $env:FLOWPILOT_DESKTOP_IMPORT_FROM
try {
    if ($Workspace) { $env:FLOWPILOT_DESKTOP_WORKSPACE = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Workspace) }
    if ($ImportFrom) { $env:FLOWPILOT_DESKTOP_IMPORT_FROM = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ImportFrom) }

    if ($Console) {
        Push-Location -LiteralPath $desktop
        try {
            & $interpreter -m flowpilot_desktop
            if ($LASTEXITCODE -ne 0) { throw "FlowPilot exited with code $LASTEXITCODE." }
        } finally {
            Pop-Location
        }
    } else {
        $windowedInterpreter = Join-Path $environmentPath 'Scripts\pythonw.exe'
        Start-Process -FilePath $windowedInterpreter -ArgumentList '-m', 'flowpilot_desktop' -WorkingDirectory $desktop -WindowStyle Normal
    }
} finally {
    $env:FLOWPILOT_DESKTOP_WORKSPACE = $priorWorkspace
    $env:FLOWPILOT_DESKTOP_IMPORT_FROM = $priorImport
}
