[CmdletBinding()]
param([switch]$DeploymentPayloadOnly)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$root = & wsl.exe -d Ubuntu --exec wslpath -a $project
if ($LASTEXITCODE -or !$root) { throw 'Could not resolve the project in Ubuntu WSL.' }

# Only the verified inventory JSON may reach callers on the success stream.
$null = & wsl.exe -d Ubuntu --exec python3 -B "$root/scripts/audits/validate profiled python entrypoints.py" --repo $root --policy-only
if ($LASTEXITCODE) { throw "Python entrypoint policy validation failed (exit $LASTEXITCODE)." }
$mode = if ($DeploymentPayloadOnly) { 'verify-deployment' } else { 'verify' }
& wsl.exe -d Ubuntu --exec python3 -B "$root/development/promote python 3.14 runtime.py" $mode
if ($LASTEXITCODE) { throw "Python runtime verification failed (exit $LASTEXITCODE)." }
