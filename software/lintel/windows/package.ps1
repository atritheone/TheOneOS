#Requires -Version 7.2
[CmdletBinding()]
param([Parameter(Mandatory)][string]$Directory, [Parameter(Mandatory)][string]$Fonts)
$ErrorActionPreference = 'Stop'
$folder = (Resolve-Path -LiteralPath $Directory).Path
$compiler = "$env:WINDIR/Microsoft.NET/Framework64/v4.0.30319/csc.exe"
$logo = (Resolve-Path -LiteralPath "$PSScriptRoot/../../../flash/T1OS Logo.ico").Path
& python.exe -I -B -X utf8 "$PSScriptRoot/payload.py" $folder $Fonts
if ($LASTEXITCODE) { throw 'Could not assemble the installer payload.' }
$target = Join-Path $folder 'LintelSetup.exe'
& $compiler /nologo /platform:x64 /target:exe /optimize+ /warnaserror+ /r:System.Drawing.dll /r:System.IO.Compression.dll /r:System.Web.Extensions.dll "/resource:$folder\payload.zip,Lintel.payload" "/out:$target" "/win32manifest:$PSScriptRoot\setup.manifest" "/win32icon:$logo" "$PSScriptRoot\setup.cs" "$PSScriptRoot\terminal-icon.cs"
if ($LASTEXITCODE) { throw 'Could not build LintelSetup.exe.' }
& $target --check
if ($LASTEXITCODE) { throw 'Installer self-test failed.' }
Get-FileHash -LiteralPath $target -Algorithm SHA256 | ForEach-Object {
    [IO.File]::WriteAllText("$target.sha256", "$($_.Hash.ToLowerInvariant())  LintelSetup.exe`n")
}
Write-Output $target
