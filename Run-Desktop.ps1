<#
.SYNOPSIS
Prepare or run FlowPilot from this checkout.
.PARAMETER Library
Restore the last selection in an existing home workspace, just like an installed shortcut.
.PARAMETER DesktopShortcut
Use this checkout for the current user's FlowPilot desktop icon. Combine with
-PrepareOnly to update the shortcut without opening a window.
#>
param(
    [string]$Workspace,
    [string]$ImportFrom,
    [string]$Python = 'python',
    [switch]$Console,
    [switch]$PrepareOnly,
    [string]$Wheelhouse,
    [string]$Library,
    [switch]$DesktopShortcut
)

$ErrorActionPreference = 'Stop'
if (($Library -or $DesktopShortcut) -and ($Workspace -or $ImportFrom)) {
    throw 'A library shortcut cannot be combined with -Workspace or -ImportFrom.'
}
if ($Library) {
    $Library = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Library)
}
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

## @brief Bind the Windows desktop icon to a stable launcher, keeping the installed Start menu entry.
# @param Launcher Absolute path to this checkout's PowerShell entry point.
# @param HomeFile Existing library to restore on every desktop launch.
# @param Register Explicit setup. Later launches only repair a matching installer shortcut.
function Set-FlowPilotDesktopShortcut([string]$Launcher, [string]$HomeFile, [switch]$Register) {
    $preference = Join-Path $env:LOCALAPPDATA 'FlowPilot\source-shortcut.json'
    if (-not $Register) {
        if (-not (Test-Path -LiteralPath $preference -PathType Leaf)) { return }
        $saved = Get-Content -LiteralPath $preference -Encoding UTF8 -Raw | ConvertFrom-Json
        if ($saved.launcher -ne $Launcher) { return }
        $HomeFile = $saved.library
    }
    if (-not (Test-Path -LiteralPath $HomeFile -PathType Leaf)) {
        throw "Cannot find the shortcut's library at $HomeFile."
    }

    $shortcutShell = New-Object -ComObject WScript.Shell
    $folder = $shortcutShell.SpecialFolders.Item('Desktop')
    # The icon's name carries the version. Find it under any earlier version's name.
    $name = 'FlowPilot.lnk'
    $package = Join-Path (Split-Path -Parent $Launcher) 'package.json'
    if (Test-Path -LiteralPath $package -PathType Leaf) {
        $version = (Get-Content -LiteralPath $package -Encoding UTF8 -Raw | ConvertFrom-Json).version
        if ($version -match '^\d+\.\d+\.\d+$') { $name = "FlowPilot $version.lnk" }
    }
    $wanted = Join-Path $folder $name
    $path = $wanted
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        $earlier = Get-ChildItem -LiteralPath $folder -Filter 'FlowPilot*.lnk' -File |
            Where-Object { $_.Name -match '^FlowPilot( \d+\.\d+\.\d+)?\.lnk$' } |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($earlier) { $path = $earlier.FullName }
    }
    $exists = Test-Path -LiteralPath $path -PathType Leaf
    if (-not $exists -and -not $Register) { return }
    $link = $shortcutShell.CreateShortcut($path)
    $installed = Join-Path $env:LOCALAPPDATA 'Programs\FlowPilot\FlowPilot.exe'
    $target = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $arguments = '-NoProfile -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File "{0}" -Library "{1}"' -f $Launcher, $HomeFile
    $ours = $link.TargetPath -eq $target -and $link.Arguments -eq $arguments
    # A standard MSI shortcut has no arguments and uses the installed library's default path.
    $installedHome = Join-Path $env:LOCALAPPDATA 'FlowPilot\data\desktop-workspace.json'
    $installerLink = $link.TargetPath -eq $installed -and (
        $link.Arguments -eq ('--library "{0}"' -f $HomeFile) -or
        # Without a default library, the reset icon would only offer to create a first administrator.
        (-not $link.Arguments -and ($HomeFile -eq $installedHome -or -not (Test-Path -LiteralPath $installedHome)))
    )
    if ($exists -and -not ($ours -or $installerLink)) {
        throw 'The desktop icon (FlowPilot.lnk) points to a different application or library. Left it unchanged.'
    }
    if (-not $ours) {
        $link.TargetPath = $target
        $link.Arguments = $arguments
        $link.WorkingDirectory = Split-Path -Parent $Launcher
        $link.Description = 'Open FlowPilot from the current source checkout'
        if (-not $link.IconLocation -and (Test-Path -LiteralPath $installed)) {
            $link.IconLocation = "$installed,0"
        }
        $link.Save()
    }
    if ($path -ne $wanted) { Move-Item -LiteralPath $path -Destination $wanted }
    if ($Register) {
        $null = [IO.Directory]::CreateDirectory((Split-Path -Parent $preference))
        @{launcher = $Launcher; library = $HomeFile} | ConvertTo-Json |
            Set-Content -LiteralPath $preference -Encoding UTF8
        Write-Output "FlowPilot desktop shortcut uses $Launcher"
    }
}

if ($DesktopShortcut) {
    $homeFile = if ($Library) { $Library } else { Join-Path $PSScriptRoot 'data\desktop-workspace.json' }
    Set-FlowPilotDesktopShortcut -Launcher $PSCommandPath -HomeFile $homeFile -Register
} elseif (-not ($PrepareOnly -or $Library -or $Workspace -or $ImportFrom) -and $env:OS -eq 'Windows_NT') {
    # Only a normal source run needs to check for an MSI reset. The shortcut passes -Library.
    # A broken or unavailable redirected desktop must never prevent launching from source.
    try { Set-FlowPilotDesktopShortcut -Launcher $PSCommandPath }
    catch { Write-Warning $_.Exception.Message }
}
if ($PrepareOnly) { return }

$priorWorkspace = $env:FLOWPILOT_DESKTOP_WORKSPACE
$priorImport = $env:FLOWPILOT_DESKTOP_IMPORT_FROM
try {
    if ($Workspace) { $env:FLOWPILOT_DESKTOP_WORKSPACE = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Workspace) }
    if ($ImportFrom) { $env:FLOWPILOT_DESKTOP_IMPORT_FROM = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ImportFrom) }

    $launchArgs = @('-m', 'flowpilot_desktop')
    if ($Library) { $launchArgs += '--library', $Library }
    if ($Console) {
        Push-Location -LiteralPath $desktop
        try {
            & $interpreter @launchArgs
            if ($LASTEXITCODE -ne 0) { throw "FlowPilot exited with code $LASTEXITCODE." }
        } finally {
            Pop-Location
        }
    } else {
        $windowedInterpreter = Join-Path $environmentPath 'Scripts\pythonw.exe'
        # Start-Process joins arguments into a command line, so quote the library path explicitly.
        if ($Library) { $launchArgs[-1] = '"{0}"' -f $Library }
        Start-Process -FilePath $windowedInterpreter -ArgumentList $launchArgs -WorkingDirectory $desktop -WindowStyle Normal
    }
} finally {
    $env:FLOWPILOT_DESKTOP_WORKSPACE = $priorWorkspace
    $env:FLOWPILOT_DESKTOP_IMPORT_FROM = $priorImport
}
