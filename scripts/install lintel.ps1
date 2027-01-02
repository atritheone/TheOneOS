#requires -Version 5.1
<#
.SYNOPSIS
Install or update Lintel for this Windows account from a local checkout.
.DESCRIPTION
Run from any directory. Setup locates 64-bit CPython 3.13, 3.14 or 3.15 and uses
the checked-out files, including local edits. No Git, pip or Lintel command
is required. Choose the Terminal profile, .bpl association, Brick directives and Codex options.
A new installation includes the local Codex plugin by default. Setup leaves
AGENTS.md unchanged unless you choose to add the shell preference.
.PARAMETER LintelOnly
Install Lintel without connecting to Codex. No Codex installation is required.
Any existing Codex integration and instructions are left unchanged.
.PARAMETER Bpl
Register Lintel Brick Procedures in Explorer and run them in Windows Terminal.
This is the default when Windows Terminal and pythonw.exe are available.
.PARAMETER NoBpl
Skip or remove Lintel's managed .bpl association. The command line still works.
.PARAMETER CheckOnly
Build and test in a disposable folder without installing or registering.
.PARAMETER Offline
Use the cache only. The normal first run downloads missing packages.
.PARAMETER NoPause
Do not offer access repair or wait at the end. Use saved or default
choices without questions for unattended runs.
.PARAMETER Yes
Use saved or default choices without questions. A new installation uses full
directives and the local Codex plugin unless you specify -LintelOnly.
#>
[CmdletBinding()]
param(
    [switch] $CheckOnly,
    [switch] $Offline,
    [switch] $LintelOnly,
    [switch] $Bpl,
    [switch] $NoBpl,
    [switch] $NoPause,
    [switch] $Yes
)

$ErrorActionPreference = 'Stop'
$logFile = Join-Path ([IO.Path]::GetTempPath()) 'Lintel-install.log'
$interactive = -not ($NoPause -or $Yes -or $CheckOnly) -and
    $Host.Name -eq 'ConsoleHost' -and -not [Console]::IsInputRedirected

function Write-LintelSetup {
    param([string] $Message)
    Write-Host $Message
    [IO.File]::AppendAllText($logFile, $Message + [Environment]::NewLine)
}

function Get-LintelPython {
    # The Store redirect is not an interpreter. Do not open it during setup.
    $candidates = @()
    if ($env:LINTEL_PYTHON) {
        $candidates += $env:LINTEL_PYTHON
    } else {
        $candidates += @(Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue |
            Where-Object { $_.Source -notlike '*\Microsoft\WindowsApps\python.exe' } |
            ForEach-Object { $_.Source })
        foreach ($version in @('3.15', '3.14', '3.13')) {
            foreach ($hive in @('HKCU:', 'HKLM:')) {
                $key = Get-Item -LiteralPath "$hive\Software\Python\PythonCore\$version\InstallPath" -ErrorAction SilentlyContinue
                if ($key) { $candidates += $key.GetValue('ExecutablePath') }
            }
            $folder = 'Python' + $version.Replace('.', '')
            $candidates += Join-Path $env:LOCALAPPDATA "Programs\Python\$folder\python.exe"
            $candidates += Join-Path $env:ProgramFiles "$folder\python.exe"
        }
        $py = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue
        if ($py) {
            # Ask for installed interpreters only. Never request a new runtime.
            try {
                foreach ($line in (& $py.Source -0p 2>$null)) {
                    if ($line -match '([A-Za-z]:\\.*\\python\.exe)\s*$') { $candidates += $Matches[1] }
                }
            } catch { }
        }
    }
    $probe = "import sys,sysconfig; sys.exit(0 if sys.implementation.name=='cpython' and sys.version_info[:2] in ((3,13),(3,14),(3,15)) and sysconfig.get_platform()=='win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED') else 1)"
    foreach ($candidate in ($candidates | Select-Object -Unique)) {
        if (-not $candidate -or -not [IO.Path]::IsPathRooted($candidate) -or
            -not [IO.File]::Exists($candidate) -or [IO.Path]::GetFileName($candidate) -ne 'python.exe') { continue }
        try {
            & $candidate -I -B -S -c $probe 2>$null
            if ($LASTEXITCODE -eq 0) { return $candidate }
        } catch { }
    }
    throw 'Select 64-bit CPython 3.13, 3.14 or 3.15. Set LINTEL_PYTHON to the full path of its python.exe and run this script again.'
}

function Confirm-LintelAccess {
    $folder = Join-Path $env:LOCALAPPDATA 'Programs\Lintel'
    if (-not [IO.Directory]::Exists($folder)) { return }
    $manifest = Join-Path $folder 'install.json'
    try {
        [IO.File]::OpenRead($manifest).Dispose()
        return
    } catch [UnauthorizedAccessException] {
        Write-LintelSetup "Windows denied access to $manifest"
    }

    # Only offer this for the actual per-user application, never a redirected
    # profile, a junction, or a custom path supplied to the updater.
    $local = [Environment]::GetFolderPath('LocalApplicationData')
    $programs = Join-Path $local 'Programs'
    $link = Join-Path $local 'Microsoft\WinGet\Links\lintel.exe'
    if ($folder -ne (Join-Path $programs 'Lintel') -or -not [IO.File]::Exists($link)) {
        throw "Cannot verify the standard Lintel installation. No access changes made."
    }
    foreach ($path in @($programs, $folder)) {
        if ([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint) {
            throw "Refusing to change permissions on a linked directory: $path"
        }
    }
    if ($CheckOnly -or -not $interactive) {
        throw 'Run the updater interactively without -CheckOnly or -NoPause to review the access repair.'
    }

    $user = [Security.Principal.WindowsIdentity]::GetCurrent()
    Write-LintelSetup "Windows can grant $($user.Name) Modify access to $folder and its contents."
    Write-LintelSetup 'Only the Windows permissions tool will request administrator approval.'
    if ((Read-Host 'Repair this installation folder and continue? [y/N]') -notmatch '^(y|yes)$') {
        throw 'Access repair declined. Lintel was not installed.'
    }
    $icacls = Join-Path ([Environment]::SystemDirectory) 'icacls.exe'
    $arguments = '"{0}" /grant "*{1}:(OI)(CI)M" /L' -f $folder, $user.User.Value
    $repair = Start-Process -FilePath $icacls -ArgumentList $arguments -Verb RunAs -Wait -PassThru -WindowStyle Hidden
    if ($repair.ExitCode -ne 0) { throw "Windows access repair failed (exit $($repair.ExitCode))." }
    [IO.File]::OpenRead($manifest).Dispose()
    [IO.File]::OpenRead($launcher).Dispose()
    Write-LintelSetup 'Access to the installed application verified.'
}

try {
    [IO.File]::WriteAllText($logFile, "Lintel setup $(Get-Date -Format s)" + [Environment]::NewLine)
    $source = Join-Path (Split-Path -Parent $PSScriptRoot) 'software\lintel\build.py'
    if (-not [IO.File]::Exists($source)) {
        throw 'Keep this script in the scripts folder of a complete checkout. The Lintel build files are missing.'
    }
    $launcher = Join-Path $env:LOCALAPPDATA 'Programs\Lintel\bin\lintel.exe'
    $python = Get-LintelPython
    Confirm-LintelAccess
    $arguments = @('-I', '-B', '-X', 'utf8', $source, 'install', '--log', $logFile)
    if ($Offline) { $arguments += '--offline' }
    if ($LintelOnly) { $arguments += @('--codex', 'skip') }
    if ($Bpl -and $NoBpl) { throw 'Choose either -Bpl or -NoBpl.' }
    if ($Bpl) { $arguments += '--bpl' }
    if ($NoBpl) { $arguments += '--no-bpl' }
    if ($CheckOnly) { $arguments += '--check-only' }
    elseif ($NoPause -or $Yes) { $arguments += '--yes' }
    else { $arguments += '--interactive' }
    # The installer owns the console so prompts work in PowerShell 5 and 7.
    & $python @arguments
    if ($LASTEXITCODE -ne 0) { throw "Setup returned exit code $LASTEXITCODE." }
} catch {
    $message = "Lintel setup stopped - $($_.Exception.Message)"
    if ([Console]::IsOutputRedirected -or (Test-Path Env:NO_COLOR)) {
        Write-Host $message
    } else {
        Write-Host $message -ForegroundColor Red
    }
    Write-Host "Log - $logFile"
    try { [IO.File]::AppendAllText($logFile, $message + [Environment]::NewLine) } catch { }
    if ($interactive) { try { [void](Read-Host 'Press Enter to close') } catch { } }
    exit 1
}
if ($interactive) { [void](Read-Host 'Press Enter to close') }
