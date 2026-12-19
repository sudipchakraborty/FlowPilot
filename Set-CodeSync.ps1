<#
.SYNOPSIS
Enable FlowPilot source sync for this checkout at Windows sign-in and start it now.
.PARAMETER Status
Show registration, watcher activity and the latest sync result without changing them.
.PARAMETER Disable
Stop watching this checkout and remove its sign-in shortcut.
.PARAMETER Library
Also create a separate FlowPilot (source) desktop shortcut for this existing library.
#>
[CmdletBinding(DefaultParameterSetName='Enable')]
param(
    [Parameter(ParameterSetName='Status')][switch]$Status,
    [Parameter(ParameterSetName='Disable')][switch]$Disable,
    [Parameter(ParameterSetName='Enable')][ValidateNotNullOrEmpty()][string]$Library
)

$ErrorActionPreference = 'Stop'

function Get-FlowPilotWatcherState([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return 'stopped' }
    try {
        $stream = [System.IO.File]::Open($Path, 'Open', 'Read', 'ReadWrite')
        try {
            $stream.Lock(0, 1)
            $stream.Unlock(0, 1)
            return 'stopped'
        } finally {
            $stream.Dispose()
        }
    } catch [System.IO.IOException] {
        if (($_.Exception.HResult -band 65535) -eq 33) { return 'running' } # ERROR_LOCK_VIOLATION
        return 'unknown'
    }
}

$repo = $PSScriptRoot
$gitFolder = Join-Path $repo '.git'
if (-not (Test-Path -LiteralPath $gitFolder -PathType Container)) {
    throw 'Run this script from a FlowPilot source checkout with its own .git directory.'
}
$marker = Join-Path $gitFolder 'flowpilot-source.enabled'
$hadMarker = Test-Path -LiteralPath $marker -PathType Leaf
$latest = Join-Path $gitFolder 'flowpilot-source-status.json'
$desktop = Join-Path $repo 'desktop'
$python = Join-Path $desktop '.venv\Scripts\pythonw.exe'
$command = '-m flowpilot_desktop.source_sync watch'
$shell = New-Object -ComObject WScript.Shell
$shortcut = Join-Path $shell.SpecialFolders.Item('Startup') 'FlowPilot Code Sync.lnk'
$exists = Test-Path -LiteralPath $shortcut -PathType Leaf
$link = $shell.CreateShortcut($shortcut)
$ours = $exists -and $link.TargetPath -eq $python -and $link.Arguments -ceq $command -and
        $link.WorkingDirectory -eq $desktop
$reserved = 'The FlowPilot Code Sync sign-in shortcut belongs to another checkout or program. Disable it there first.'

if ($Status) {
    $enabled = $hadMarker -and ([string](Get-Content -LiteralPath $marker -Encoding UTF8 -Raw)).Trim() -eq $repo
    Write-Output "Checkout: $repo"
    Write-Output "Enabled: $enabled"
    Write-Output "Registered at sign-in: $ours"
    Write-Output "Watcher: $(Get-FlowPilotWatcherState (Join-Path $gitFolder 'flowpilot-watch.lock'))"
    if ($exists -and -not $ours) { Write-Warning $reserved }
    if (Test-Path -LiteralPath $latest -PathType Leaf) { Get-Content -LiteralPath $latest -Encoding UTF8 -Raw }
    return
}

if ($Disable) {
    if ($hadMarker) { Remove-Item -LiteralPath $marker }
    if ($ours) { Remove-Item -LiteralPath $shortcut }
    if ($exists -and -not $ours) { Write-Warning $reserved }
    Write-Output 'Code sync disabled for this checkout. The watcher will stop on its next check.'
    return
}

if ($exists -and -not $ours) { throw $reserved }
if (-not (Test-Path -LiteralPath (Join-Path $desktop 'flowpilot_desktop\source_sync.py') -PathType Leaf)) {
    throw 'This checkout is missing the FlowPilot source sync module.'
}
$origin = 'https://github.com/sudipchakraborty/FlowPilot.git'
$top = git -C $repo rev-parse --show-toplevel
if ($LASTEXITCODE -ne 0 -or [System.IO.Path]::GetFullPath($top) -ne $repo) {
    throw 'Git could not verify this FlowPilot checkout.'
}
$fetch = @(git -C $repo remote get-url --all origin)
$push = @(git -C $repo remote get-url --push --all origin)
if ($fetch.Count -ne 1 -or $push.Count -ne 1 -or $fetch[0] -cne $origin -or $push[0] -cne $origin) {
    throw "Both fetch and push must use $origin as the only origin URL."
}
if ((git -C $repo branch --show-current) -cne 'main' -or
    (git -C $repo config --get branch.main.remote) -cne 'origin' -or
    (git -C $repo config --get branch.main.merge) -cne 'refs/heads/main' -or
    (git -C $repo rev-parse --verify --quiet --symbolic-full-name '@{upstream}') -cne 'refs/remotes/origin/main') {
    throw 'Switch to main tracking origin/main before enabling code sync.'
}
foreach ($key in 'user.name', 'user.email') {
    if ([string]::IsNullOrWhiteSpace((git -C $repo config --get $key))) {
        throw "Set Git $key before enabling code sync."
    }
}

$createAppLink = $false
if ($Library) {
    if (-not (Test-Path -LiteralPath $Library -PathType Leaf)) { throw 'Choose an existing FlowPilot home workspace.' }
    $homeFile = (Get-Item -LiteralPath $Library).FullName
    $appShortcut = Join-Path $shell.SpecialFolders.Item('Desktop') 'FlowPilot (source).lnk'
    $appArguments = '-m flowpilot_desktop --library "' + $homeFile + '"'
    $createAppLink = -not (Test-Path -LiteralPath $appShortcut)
    $appLink = $shell.CreateShortcut($appShortcut)
    if (-not $createAppLink -and ($appLink.TargetPath -ne $python -or
            $appLink.WorkingDirectory -ne $desktop -or $appLink.Arguments -ne $appArguments)) {
        throw 'FlowPilot (source) already points to a different app or library. Rename that shortcut first.'
    }
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    & (Join-Path $repo 'Run-Desktop.ps1') -PrepareOnly
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Could not prepare desktop Python.' }
}
try {
    if ($createAppLink) {
        $appLink.TargetPath = $python
        $appLink.Arguments = $appArguments
        $appLink.WorkingDirectory = $desktop
        $appLink.Description = 'Open FlowPilot from this source checkout'
        $appLink.Save()
    }
    if (-not $exists) {
        $link.TargetPath = $python
        $link.Arguments = $command
        $link.WorkingDirectory = $desktop
        $link.Description = 'Watch this FlowPilot source checkout for code changes'
        $link.Save()
    }
    Set-Content -LiteralPath $marker -Encoding UTF8 -Value $repo -NoNewline
    Start-Process -FilePath $python -ArgumentList $command -WorkingDirectory $desktop -WindowStyle Hidden
} catch {
    if ($createAppLink -and (Test-Path -LiteralPath $appShortcut -PathType Leaf)) { Remove-Item -LiteralPath $appShortcut }
    if (-not $hadMarker -and (Test-Path -LiteralPath $marker -PathType Leaf)) { Remove-Item -LiteralPath $marker }
    if (-not $exists -and (Test-Path -LiteralPath $shortcut -PathType Leaf)) { Remove-Item -LiteralPath $shortcut }
    throw
}
Write-Output 'Code sync enabled for this checkout. Use .\Set-CodeSync.ps1 -Status to check the watcher.'
