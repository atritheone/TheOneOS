#Requires -Version 5.1
<#
.SYNOPSIS
Verify the installed Windows Terminal profile and run a local Brick JSON request.
No Python, source build, removable media, or separate Linux distribution is needed.
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$release = Get-Content -LiteralPath (Join-Path $PSScriptRoot '../LintelSetup.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$homeDir = Join-Path $env:LOCALAPPDATA 'Programs\Lintel'
$exe = Join-Path $homeDir 'bin\lintel.exe'
$receipt = Get-Content -LiteralPath (Join-Path $homeDir 'install.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$fragment = Join-Path $env:LOCALAPPDATA 'Microsoft\Windows Terminal\Fragments\Lintel\lintel.json'
if ($receipt.image -ne $release.payload.image -or (Get-FileHash -LiteralPath $exe).Hash -ne $release.payload.launcher) {
    throw 'This checkout and the installed Lintel version differ. Install the matching LintelSetup.exe.'
}
if ((Get-FileHash -LiteralPath $receipt.command).Hash -ne $release.payload.launcher) {
    throw 'The installed Windows command does not match the bundled launcher.'
}
$command = Get-Command lintel.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (!$command) {
    Write-Warning 'Reopen Windows Terminal to pick up the new user PATH.'
} elseif ((Get-FileHash -LiteralPath $command.Source).Hash -ne $release.payload.launcher) {
    throw 'Another copy of lintel.exe is first on PATH.'
}
$doc = Get-Content -LiteralPath $fragment -Raw -Encoding UTF8 | ConvertFrom-Json
$tab = $doc.profiles[0]
if ($doc.profiles.Count -ne 1 -or $tab.name -cne 'The One OS' -or $tab.tabTitle -cne $tab.name -or
    $tab.hidden -or $tab.commandline -cne ('"' + $exe + '" --cd 1/') -or $tab.font.face -cne 'Fira Code' -or
    $tab.background -ne '#000000' -or $tab.foreground -ne '#EFEFEF' -or
    (Get-FileHash -LiteralPath $fragment).Hash -ne $receipt.profile -or
    (Get-FileHash -LiteralPath $tab.icon).Hash -ne $receipt.icon) {
    throw 'The Windows Terminal fragment or tab icon does not match the installed profile.'
}
$info = & $exe --local --status | ConvertFrom-Json
if ($LASTEXITCODE -or $info.distribution -cne 'Lintel' -or $info.shell -cne 'Brick' -or
    $info.catalogue -ne $release.catalogue -or $info.directives -ne $release.directives -or
    $info.drives[0].source -ne 'local' -or $info.drives[0].path -ne '1/' -or
    $info.drives[1].path -ne '2/' -or $info.drives[1].windows -ne $env:SystemDrive) {
    throw 'Local One OS startup, the Brick catalogue or the Windows drive mapping failed.'
}
$reply = & $exe --local execute 'list directives available here then count' | ConvertFrom-Json
if ($LASTEXITCODE -or !$reply.passed -or $reply.items[0].count -ne $info.headless) {
    throw 'Could not verify the headless Brick protocol.'
}
Write-Output "Verified The One OS in Windows Terminal and Brick on WSL 2."
Write-Output "$($info.directives) directives, $($info.headless) available headlessly. Windows is drive 2/."
