[CmdletBinding()]
param(
    [switch]$Execute,

    [ValidateRange(2, 64)]
    [int]$ImageSizeGiB = 6,

    [string]$OutputPath
)

$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$environmentRoot = Join-Path $projectRoot 'environment\software'
$canonicalImagePath = Join-Path $environmentRoot 'storage.img'
$pushScript = Join-Path $PSScriptRoot 'push to disk.ps1'
$prepareScript = Join-Path $PSScriptRoot '..\build\prepare prod build.ps1'
$commonScript = Join-Path $PSScriptRoot '..\common.ps1'
$versionPath = Join-Path $projectRoot 'current_version.txt'

if ([string]::IsNullOrWhiteSpace($OutputPath)) {
    $OutputPath = Join-Path $environmentRoot 'storage.rebuilt.img'
}
$OutputPath = [IO.Path]::GetFullPath($OutputPath)
$outputDirectory = [IO.Path]::GetDirectoryName($OutputPath)
$partialPath = "$OutputPath.creating"
$deploymentStatePath = "$OutputPath update state.json"

if (-not $OutputPath.StartsWith(
    ([IO.Path]::GetFullPath($environmentRoot).TrimEnd('\') + '\'),
    [StringComparison]::OrdinalIgnoreCase
)) {
    throw "The rebuilt image must stay inside the software environment directory: $environmentRoot"
}
if ($OutputPath.Equals(
    [IO.Path]::GetFullPath($canonicalImagePath),
    [StringComparison]::OrdinalIgnoreCase
)) {
    throw 'Refusing to build directly over storage.img. Build and validate storage.rebuilt.img first.'
}
if (-not (Test-Path -LiteralPath $outputDirectory -PathType Container)) {
    throw "Output directory not found: $outputDirectory"
}
foreach ($requiredFile in @(
    $pushScript,
    $prepareScript,
    $commonScript,
    $versionPath,
    (Join-Path $projectRoot 'source\settings\runtime paths.json')
)) {
    if (-not (Test-Path -LiteralPath $requiredFile -PathType Leaf)) {
        throw "Required rebuild input not found: $requiredFile"
    }
}
foreach ($reservedPath in @($OutputPath, $partialPath, $deploymentStatePath)) {
    if (Test-Path -LiteralPath $reservedPath) {
        throw "Rebuild output already exists; no file was changed: $reservedPath"
    }
}

. $commonScript
$version = Get-T1OSCurrentVersion -ProjectRoot $projectRoot
$imageBytes = [int64]$ImageSizeGiB * 1GB

Write-Host 'T1OS storage image rebuild plan:' -ForegroundColor Cyan
Write-Host "  1. Create a new $ImageSizeGiB GiB ext4 filesystem at $partialPath"
Write-Host '  2. Bootstrap only the empty runtime/state directory skeleton and WSL terminfo database'
Write-Host '  3. Deploy every managed T1OS source root with full verification'
Write-Host "  4. Reset the candidate to production defaults for version $version"
Write-Host '  5. Run an offline ext4 check and a read-only filesystem inventory check'
Write-Host "Candidate: $OutputPath"
Write-Host "Current image left untouched: $canonicalImagePath"
Write-Host 'Promotion is separate: the fresh filesystem UUID requires rebuilding the VM boot ISO and converted VM disks.'

if (-not $Execute) {
    Write-Host 'Plan only. Re-run with -Execute to create the candidate image.'
    return
}

if (Test-T1OSDiskMounted) {
    throw 'The canonical T1OS mount point is busy. Unmount it before rebuilding a candidate image.'
}

function ConvertTo-WslPath {
    param([Parameter(Mandatory)][string]$WindowsPath)

    $output = & wsl.exe -d Ubuntu --exec wslpath -a $WindowsPath
    if ($LASTEXITCODE -ne 0 -or -not $output) {
        throw "Could not translate path for WSL: $WindowsPath"
    }
    $translated = ([string]($output | Select-Object -First 1)).Trim()
    if ([string]::IsNullOrWhiteSpace($translated)) {
        throw "WSL returned an empty path for: $WindowsPath"
    }
    return $translated
}

$wslPartialPath = ConvertTo-WslPath -WindowsPath $partialPath
$wslOutputPath = ConvertTo-WslPath -WindowsPath $OutputPath
$wslRuntimeContract = ConvertTo-WslPath -WindowsPath (
    Join-Path $projectRoot 'source\settings\runtime paths.json'
)

$dependencyPreflight = @'
set -eu
for command_name in bash cat chmod chown find findmnt grep install losetup mkfs.ext4 \
    mount mountpoint python3 rm rmdir rsync sync truncate umount; do
    command -v "$command_name" >/dev/null 2>&1 || {
        echo "Required rebuild command is unavailable in Ubuntu: $command_name" >&2
        exit 127
    }
done
for terminfo_entry in /usr/share/terminfo/l/linux /usr/share/terminfo/L/LFT-PC850; do
    [ -s "$terminfo_entry" ] || {
        echo "Required terminfo entry is unavailable: $terminfo_entry" >&2
        echo 'Run scripts/deployment/install hardware build dependencies.ps1 first.' >&2
        exit 127
    }
done
'@

Write-Host 'Checking the Ubuntu rebuild prerequisites...'
& wsl.exe -d Ubuntu --exec bash -c $dependencyPreflight
if ($LASTEXITCODE -ne 0) {
    throw "Ubuntu rebuild prerequisite check failed (exit code $LASTEXITCODE)."
}

$bootstrap = @'
set -eu
image=$1
image_bytes=$2
version=$3

for command_name in bash cat chmod chown find findmnt grep install losetup mkfs.ext4 \
    mount mountpoint python3 rm rmdir rsync sync truncate umount; do
    command -v "$command_name" >/dev/null 2>&1 || {
        echo "Required rebuild command is unavailable in Ubuntu: $command_name" >&2
        exit 127
    }
done

work=$(mktemp -d /tmp/t1os-storage-rebuild.XXXXXX)
loop=
mounted=0

cleanup() {
    status=$?
    trap - EXIT HUP INT TERM
    if [ "$mounted" -eq 1 ] && mountpoint -q "$work"; then
        sync
        umount "$work" || status=1
        mounted=0
    fi
    if [ -n "$loop" ] && losetup "$loop" >/dev/null 2>&1; then
        losetup -d "$loop" || status=1
        loop=
    fi
    rmdir "$work" 2>/dev/null || true
    exit "$status"
}
trap cleanup EXIT HUP INT TERM

if losetup -j "$image" 2>/dev/null | grep -q .; then
    echo 'The candidate path already has a loop mapping.' >&2
    exit 1
fi

truncate -s "$image_bytes" "$image"
mkfs.ext4 -F -b 4096 -N 131072 -I 256 -m 5 -U random "$image"
loop=$(losetup --find --show "$image")
mount -o rw "$loop" "$work"
mounted=1

# mkfs.ext4 creates lost+found, but T1OS deliberately ships without it.
rm -rf -- "$work/lost+found"

install -d -o 0 -g 0 -m 0755 \
    "$work/.ephemeral" \
    "$work/.rubbish" \
    "$work/boot" \
    "$work/the one" \
    "$work/the one/build" \
    "$work/the one/catalogue" \
    "$work/the one/drivers" \
    "$work/the one/drivers/nodes" \
    "$work/the one/drivers/processes" \
    "$work/the one/drivers/state" \
    "$work/the one/logs" \
    "$work/the one/resources" \
    "$work/the one/settings" \
    "$work/the one/settings/audio" \
    "$work/the one/settings/brick" \
    "$work/the one/settings/expanse" \
    "$work/the one/software"
install -d -o 1000 -g 1000 -m 0755 "$work/software"
install -d -o 1000 -g 1000 -m 0700 \
    "$work/the one/settings/chromium" \
    "$work/the one/settings/chromium/profile" \
    "$work/the one/settings/chromium/config" \
    "$work/the one/settings/chromium/font-cache"

terminfo_target="$work/the one/settings/terminfo"
install -d -o 0 -g 0 -m 0755 "$terminfo_target"
terminfo_found=0
for terminfo_source in /usr/share/terminfo /usr/lib/terminfo /lib/terminfo /etc/terminfo; do
    [ -d "$terminfo_source" ] || continue
    if find "$terminfo_source" -type f -print -quit | grep -q .; then
        rsync -aL -- "$terminfo_source"/ "$terminfo_target"/
        terminfo_found=1
    fi
done
[ "$terminfo_found" -eq 1 ] || {
    echo 'Ubuntu contains no terminfo database with which to seed T1OS.' >&2
    exit 1
}
[ -s "$terminfo_target/l/linux" ] || {
    echo 'The boot-required linux terminfo entry is missing.' >&2
    exit 1
}
[ -s "$terminfo_target/L/LFT-PC850" ] || {
    echo 'The boot-required LFT-PC850 terminfo entry is missing.' >&2
    exit 1
}

printf '%s\n' "$version" > "$work/the one/settings/t1osversion.txt"
printf '{\n    "autodevice": true,\n    "mastergain": 0.2\n}\n' \
    > "$work/the one/settings/audio/audioserver.json"
printf '[]\n' > "$work/the one/settings/expanse/taskbarpins.json"
printf '[]\n' > "$work/the one/settings/expanse/taskbarorder.json"
chown -R 0:0 "$work/the one/settings/terminfo"
find "$work/the one/settings/terminfo" -type d -exec chmod 0755 {} +
find "$work/the one/settings/terminfo" -type f -exec chmod 0644 {} +

sync
umount "$work"
mounted=0
losetup -d "$loop"
loop=
rmdir "$work"
trap - EXIT HUP INT TERM
'@

$candidatePublished = $false
try {
    Write-Host 'Creating and bootstrapping the fresh ext4 image...'
    & wsl.exe -d Ubuntu -u root --exec bash -c $bootstrap bash `
        $wslPartialPath ([string]$imageBytes) $version
    if ($LASTEXITCODE -ne 0) {
        throw "Fresh filesystem bootstrap failed (exit code $LASTEXITCODE)."
    }

    Move-Item -LiteralPath $partialPath -Destination $OutputPath
    $candidatePublished = $true

    Write-Host 'Deploying the complete managed T1OS source state...'
    & pwsh -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass `
        -File $pushScript -ImagePath $OutputPath -Full
    if ($LASTEXITCODE -ne 0) {
        throw "Managed T1OS deployment failed (exit code $LASTEXITCODE)."
    }

    Write-Host 'Applying and verifying production defaults...'
    & pwsh -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass `
        -File $prepareScript -ImagePath $OutputPath -Version $version
    if ($LASTEXITCODE -ne 0) {
        throw "Production preparation failed (exit code $LASTEXITCODE)."
    }

    Assert-T1OSFilesystemHealthy `
        -ImagePath $OutputPath -Operation 'accepting the rebuilt candidate'

    $verify = @'
set -eu
image=$1
version=$2
contract=$3
work=$(mktemp -d /tmp/t1os-storage-verify.XXXXXX)
loop=
cleanup() {
    status=$?
    trap - EXIT HUP INT TERM
    mountpoint -q "$work" && umount "$work" || true
    [ -z "$loop" ] || losetup -d "$loop" >/dev/null 2>&1 || true
    rmdir "$work" 2>/dev/null || true
    exit "$status"
}
trap cleanup EXIT HUP INT TERM
loop=$(losetup --find --show --read-only "$image")
mount -o ro "$loop" "$work"

for required in \
    "$work/boot" \
    "$work/the one/build" \
    "$work/the one/catalogue/image" \
    "$work/the one/catalogue/python" \
    "$work/the one/drivers" \
    "$work/the one/resources/fonts" \
    "$work/the one/settings/terminfo" \
    "$work/the one/software/chromium" \
    "$work/the one/software/python"; do
    [ -d "$required" ] || { echo "Required rebuilt directory is missing: $required" >&2; exit 1; }
done
for runtime_path in \
    "$work/.ephemeral" \
    "$work/.rubbish" \
    "$work/software" \
    "$work/master" \
    "$work/the one/master" \
    "$work/the one/logs" \
    "$work/the one/drivers/control" \
    "$work/the one/drivers/nodes" \
    "$work/the one/drivers/processes" \
    "$work/the one/drivers/state" \
    "$work/the one/software/python/pip"; do
    [ ! -e "$runtime_path" ] && [ ! -L "$runtime_path" ] || {
        echo "Runtime-created path was packaged in the rebuilt image: $runtime_path" >&2
        exit 1
    }
done
[ ! -e "$work/lost+found" ]
[ -s "$work/the one/settings/terminfo/l/linux" ]
[ -s "$work/the one/settings/terminfo/L/LFT-PC850" ]
[ -s "$work/the one/software/python/manifest.json" ]
[ -s "$work/the one/software/chromium/manifest.json" ]
[ "$(cat "$work/the one/settings/t1osversion.txt")" = "$version" ]

python3 - "$work" "$contract" <<'PY'
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
with open(sys.argv[2], encoding='utf-8') as stream:
    contract = json.load(stream)
for forbidden in contract.get('forbidden_runtime_roots', []):
    if not isinstance(forbidden, str) or not forbidden.startswith('/'):
        raise SystemExit(f'malformed forbidden runtime root: {forbidden!r}')
    candidate = root / forbidden.lstrip('/')
    if candidate.exists() or candidate.is_symlink():
        raise SystemExit(f'forbidden runtime root exists in candidate: {forbidden}')
PY
'@

    Write-Host 'Verifying the rebuilt filesystem inventory read-only...'
    & wsl.exe -d Ubuntu -u root --exec bash -c $verify bash `
        $wslOutputPath $version $wslRuntimeContract
    if ($LASTEXITCODE -ne 0) {
        throw "Rebuilt filesystem inventory verification failed (exit code $LASTEXITCODE)."
    }
}
catch {
    if ($candidatePublished) {
        Write-Warning "The incomplete candidate was retained for diagnosis: $OutputPath"
    }
    throw
}
finally {
    if (-not $candidatePublished -and (Test-Path -LiteralPath $partialPath)) {
        Remove-Item -LiteralPath $partialPath -Force -ErrorAction SilentlyContinue
    }
}

Write-Host 'Rebuilt storage image candidate passed all checks.' -ForegroundColor Green
Write-Host "Candidate: $OutputPath"
Write-Host "Deployment state: $deploymentStatePath"
Write-Host "Current storage.img was not changed: $canonicalImagePath"
Write-Warning 'Before promoting this candidate, plan to rebuild t1os-boot.iso and any VDI/VMDK artifacts for its new filesystem UUID.'
