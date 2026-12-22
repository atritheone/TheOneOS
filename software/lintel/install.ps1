#Requires -Version 5.1
<#
.SYNOPSIS
Check the downloaded Lintel installer and run it for the current Windows user.
Use -Build from PowerShell 7.2+ to install a local development build instead.
#>
[CmdletBinding()]
param(
    [switch]$Build,
    [string]$BuildDistro = 'Ubuntu',
    [string]$PackageDirectory
)
$ErrorActionPreference = 'Stop'
if (!$PackageDirectory) {
    $PackageDirectory = if ($Build) {
        Join-Path $PSScriptRoot '../../environment/software/lintel/Lintel'
    } else {
        $PSScriptRoot
    }
}
if ($Build) {
    & "$PSScriptRoot/build.ps1" -BuildDistro $BuildDistro -OutputDirectory $PackageDirectory
}
$setup = (Resolve-Path -LiteralPath (Join-Path $PackageDirectory 'LintelSetup.exe')).Path
$expected = (Get-Content -LiteralPath "$setup.sha256" -Raw).Trim()
$actual = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant()
if ($expected -cne "$actual  LintelSetup.exe") { throw 'LintelSetup.exe failed SHA-256 verification.' }
& $setup --quiet
if ($LASTEXITCODE) { throw 'Lintel setup failed.' }
