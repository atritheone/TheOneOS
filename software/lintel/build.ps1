#Requires -Version 7.2
[CmdletBinding()]
param(
    [ValidatePattern('^Lintel(-Lab-[A-Za-z0-9]+)?$')][string]$Name = 'Lintel',
    [string]$BuildDistro = 'Ubuntu',
    [switch]$FromWorkspace,
    [switch]$Publish,
    [string]$OutputDirectory = (Join-Path $PSScriptRoot "../../environment/software/lintel/$Name")
)
$ErrorActionPreference = 'Stop'
if ($Publish -and $Name -ne 'Lintel') { throw 'A test distribution cannot be published.' }
$vswhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio/Installer/vswhere.exe"
$tools = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (!$tools) { throw "Install the Visual C++ x64 build tools." }
$output = (New-Item -ItemType Directory -Path $OutputDirectory -Force).FullName
if ($output.TrimEnd('\') -eq $PSScriptRoot.TrimEnd('\')) { throw 'Use a separate build directory.' }
& "$PSScriptRoot/windows/compile.cmd" $tools $output $Name
if ($LASTEXITCODE) { throw 'Could not build the Windows launcher.' }
$destination = & wsl.exe --distribution $BuildDistro --exec wslpath -a -u "$output\boot"
if ($LASTEXITCODE -or !$destination) { throw 'Could not find the Linux build directory.' }
& wsl.exe --distribution $BuildDistro --cd $PSScriptRoot --exec gcc -std=c11 -O2 -Wall -Wextra -Werror -static -s -o $destination guest/boot.c
if ($LASTEXITCODE) { throw 'Could not build the WSL bootstrap.' }
$seed = $null
try {
    $options = @()
    $fonts = Join-Path $PSScriptRoot '../../resource/fonts/Fira_Code_v6.2/ttf'
    if (!$FromWorkspace) {
        # Git deliberately excludes generated OS files. Reuse only the pinned
        # dependencies and fonts from the installer. Always rebuild guest code.
        $setup = Join-Path $PSScriptRoot 'LintelSetup.exe'
        $check = (Get-Content -LiteralPath "$setup.sha256" -Raw).Trim()
        $hash = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($check -cne "$hash  LintelSetup.exe") { throw "Unexpected installer digest." }
        $seed = Join-Path $output ("seed-" + [Guid]::NewGuid().ToString('N'))
        & $setup --extract $seed
        if ($LASTEXITCODE) { throw 'Could not unpack the verified runtime.' }
        $fonts = $seed
        $options = @('--seed', $seed)
    }
    & python.exe -I -B -X utf8 "$PSScriptRoot/package.py" $output --name $Name @options
    if ($LASTEXITCODE) { throw 'Could not package the One OS runtime.' }
    if ($Name -eq 'Lintel') {
        & "$PSScriptRoot/windows/package.ps1" -Directory $output -Fonts $fonts
        & python.exe -I -B -X utf8 "$PSScriptRoot/release.py" --record $output
        if ($LASTEXITCODE) { throw 'Could not verify the installer against the source files.' }
        if ($Publish) {
            foreach ($file in 'LintelSetup.exe','LintelSetup.exe.sha256','LintelSetup.json') {
                Copy-Item -LiteralPath (Join-Path $output $file) -Destination (Join-Path $PSScriptRoot $file) -Force
            }
        }
    }
} finally {
    if ($seed -and (Test-Path -LiteralPath $seed -PathType Container)) {
        $folder = Get-Item -LiteralPath $seed -Force
        if ($folder.Parent.FullName -ne $output -or $folder.Name -notmatch '^seed-[0-9a-f]{32}$' -or $folder.LinkType) {
            throw 'Unexpected dependency directory.'
        }
        Get-ChildItem -LiteralPath $folder.FullName -File | ForEach-Object { Remove-Item -LiteralPath $_.FullName }
        Remove-Item -LiteralPath $folder.FullName
    }
}
