#requires -Version 5.1
<#
.SYNOPSIS
Build and install Lintel from this checkout, then refresh Codex's Brick MCP and skill.
.DESCRIPTION
Run as your usual Windows user after closing Lintel sessions and disconnecting its MCP.
The current working tree is used, including uncommitted changes. No Git pull is performed.
Existing MCP execution and project test permissions are preserved.
.PARAMETER CheckOnly
Build and verify in isolation and check Codex compatibility without installing or registering.
.PARAMETER Offline
Use only the existing cache of pinned Python packages.
.PARAMETER NoPause
Do not prompt for an access repair or wait after a failure. See %TEMP%\Lintel-update.log.
#>
[CmdletBinding()]
param(
    [switch] $CheckOnly,
    [switch] $Offline,
    [switch] $NoPause
)

$ErrorActionPreference = 'Stop'
$logFile = Join-Path ([IO.Path]::GetTempPath()) 'Lintel-update.log'
$interactive = -not $NoPause -and $Host.Name -eq 'ConsoleHost' -and -not [Console]::IsInputRedirected

function Write-LintelUpdate {
    param([string] $Message)
    Write-Host $Message
    [IO.File]::AppendAllText($logFile, $Message + [Environment]::NewLine)
}

function Confirm-LintelAccess {
    $folder = Join-Path $env:LOCALAPPDATA 'Programs\Lintel'
    if (-not [IO.Directory]::Exists($folder)) { return }
    $manifest = Join-Path $folder 'install.json'
    try {
        [IO.File]::OpenRead($manifest).Dispose()
        return
    } catch [UnauthorizedAccessException] {
        Write-LintelUpdate "Windows denied access to $manifest"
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
    Write-LintelUpdate "Windows can grant $($user.Name) Modify access to $folder and its contents."
    Write-LintelUpdate 'Only the Windows permissions tool will request administrator approval.'
    if ((Read-Host 'Repair this installation folder and continue? [y/N]') -notmatch '^(y|yes)$') {
        throw 'Access repair declined. Lintel was not installed.'
    }
    $icacls = Join-Path ([Environment]::SystemDirectory) 'icacls.exe'
    $arguments = '"{0}" /grant "*{1}:(OI)(CI)M" /L' -f $folder, $user.User.Value
    $repair = Start-Process -FilePath $icacls -ArgumentList $arguments -Verb RunAs -Wait -PassThru -WindowStyle Hidden
    if ($repair.ExitCode -ne 0) { throw "Windows access repair failed (exit $($repair.ExitCode))." }
    [IO.File]::OpenRead($manifest).Dispose()
    [IO.File]::OpenRead($launcher).Dispose()
    Write-LintelUpdate 'Access to the installed application verified.'
}

function Invoke-LintelPython {
    param([string] $File, [string[]] $Options = @())
    & $python -I -B (Join-Path $source $File) @Options 2>&1 | ForEach-Object { Write-LintelUpdate "$_" }
    if ($LASTEXITCODE -ne 0) {
        throw "$File failed (exit $LASTEXITCODE). If files are in use, close Lintel and disconnect its MCP before retrying."
    }
}

function Sync-LintelCodex {
    param([switch] $Preview)
    # Codex can append "enabled = true" to a managed registration.
    # Let Lintel validate the entire block before normalising that one default.
    $mode = if ($Preview) { 'preview' } else { 'apply' }
    $integration = @'
import os, re, subprocess, sys, tomllib
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import codex

exe = Path(sys.argv[2])
home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
config = home / "config.toml"
original = codex.contents(config)
prepared = original
try:
    codex.registration(exe, original, False)
except RuntimeError:
    prepared, count = re.subn(rb"(?m)^enabled = true\r?\n(?=# END Lintel managed MCP\r?$)", b"", original or b"")
    if count != 1:
        raise
    codex.registration(exe, prepared, False)
codex.skill_changes(home, False, False)
def permissions(data):
    server = tomllib.loads((data or b"").decode("utf-8-sig")).get("mcp_servers", {}).get("lintel", {})
    args = server.get("args", [])
    if "--host-managed" in args:
        return "Codex-managed", True
    return next((s for s in args if s.startswith("--exec=")), "--exec=off"), "--allow-tests" in args

prior = permissions(prepared) if prepared and "lintel" in tomllib.loads(
    prepared.decode("utf-8-sig")).get("mcp_servers", {}) else None
if prior:
    print("Preserving", prior[0], "and project tests", prior[1])
if sys.argv[3] == "apply":
    if prepared != original:
        codex.replace(config, original, prepared)
    try:
        subprocess.run([exe, "--codex"], check=True)
        if prior and permissions(codex.contents(config)) != prior:
            raise RuntimeError("Unexpected Lintel permission change during registration.")
    except BaseException:
        if prepared != original:
            codex.replace(config, prepared, original)
        raise
    subprocess.run([exe, "--codex", "--check"], check=True)
'@
    $integration | & $python -I -B - $source $launcher $mode 2>&1 | ForEach-Object { Write-LintelUpdate "$_" }
    if ($LASTEXITCODE -ne 0) { throw "Lintel Codex integration failed during $mode. See the error above." }
}

try {
    [IO.File]::WriteAllText($logFile, "Lintel update $(Get-Date -Format s)" + [Environment]::NewLine)
    $source = Join-Path (Split-Path -Parent $PSScriptRoot) 'software\lintel'
    $python = if ($env:LINTEL_PYTHON) { $env:LINTEL_PYTHON } else { (Get-Command python.exe).Source }
    $launcher = Join-Path $env:LOCALAPPDATA 'Programs\Lintel\bin\lintel.exe'
    Write-LintelUpdate "Log: $logFile"
    Write-LintelUpdate 'Checking Codex registration and skill ownership...'
    Sync-LintelCodex -Preview
    Write-LintelUpdate 'Building Lintel from the local checkout...'
    $buildOptions = @()
    if ($Offline) { $buildOptions += '--offline' }
    Invoke-LintelPython -File 'build.py' -Options $buildOptions
    Write-LintelUpdate 'Verifying the release and testing a disposable installation...'
    Invoke-LintelPython -File 'build.py' -Options @('verify')
    Write-LintelUpdate 'Checking access to the installed application...'
    Confirm-LintelAccess
    if ($CheckOnly) {
        Write-LintelUpdate 'Checks passed. The installed application and Codex settings were left alone.'
        return
    }

    Write-LintelUpdate 'Installing Lintel for the current Windows user...'
    Invoke-LintelPython -File 'dist\LintelSetup.pyz'
    Write-LintelUpdate 'Updating and checking the Brick MCP and Lintel skill...'
    Sync-LintelCodex
    Write-LintelUpdate 'Lintel updated. Reconnect the Lintel MCP in Codex to load the new version.'
} catch {
    $message = "Update stopped: $($_.Exception.Message)"
    Write-Host $message -ForegroundColor Red
    Write-Host "Log: $logFile"
    try { [IO.File]::AppendAllText($logFile, $message + [Environment]::NewLine) } catch {}
    if ($interactive) {
        try { [void](Read-Host 'Press Enter to close') } catch {}
    }
    throw
}
