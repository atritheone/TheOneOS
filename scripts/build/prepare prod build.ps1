[CmdletBinding()]
param(
    [string]$Version,

    [string]$ImagePath
)

$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$commonScript = Join-Path $PSScriptRoot '..\common.ps1'
$mountScript = Join-Path $PSScriptRoot '..\deployment\mount.ps1'
$unmountScript = Join-Path $PSScriptRoot '..\deployment\unmount.ps1'
$mountPoint = '/mnt/t1fs'
$sourceSettings = Join-Path $projectRoot 'source\settings'
if ([string]::IsNullOrWhiteSpace($ImagePath)) {
    $ImagePath = Join-Path $projectRoot 'environment\software\storage.img'
}
$ImagePath = [IO.Path]::GetFullPath($ImagePath)

foreach ($requiredScript in @($commonScript, $mountScript, $unmountScript)) {
    if (-not (Test-Path -LiteralPath $requiredScript -PathType Leaf)) {
        throw "Required script not found: $requiredScript"
    }
}

if (-not (Test-Path -LiteralPath $sourceSettings -PathType Container)) {
    throw "Source settings directory not found: $sourceSettings"
}

$sourceSettingsWslOutput = & wsl.exe -d Ubuntu --exec wslpath -a $sourceSettings
if ($LASTEXITCODE -ne 0 -or -not $sourceSettingsWslOutput) {
    throw "Could not translate the source settings path for WSL: $sourceSettings"
}
$sourceSettingsWsl = ([string](
    $sourceSettingsWslOutput | Select-Object -First 1
)).Trim()
if ([string]::IsNullOrWhiteSpace($sourceSettingsWsl)) {
    throw 'WSL returned an empty source settings path.'
}

. $commonScript
$Version = Get-T1OSCurrentVersion -ProjectRoot $projectRoot -Version $Version

$shouldUnmount = $false
$operationError = $null
$unmountError = $null

try {
    Write-Host 'Checking the disk mount status...'
    if (-not (Test-T1OSDiskMounted -MountPoint $mountPoint)) {
        Write-Host 'The disk is unmounted. Mounting it now...'
        & pwsh -NoLogo -NoProfile -NonInteractive -File $mountScript -ImagePath $ImagePath
        if ($LASTEXITCODE -ne 0) {
            throw "The disk could not be mounted (exit code $LASTEXITCODE)."
        }
    }
    else {
        Write-Host "The disk is already mounted at $mountPoint."
        & pwsh -NoLogo -NoProfile -NonInteractive -File $mountScript -ImagePath $ImagePath
        if ($LASTEXITCODE -ne 0) {
            throw "The existing mount could not be verified as $ImagePath (exit code $LASTEXITCODE)."
        }
    }

    $shouldUnmount = $true
    Write-Host "Preparing the disk as production version $Version..."

    $prepareCommand = @'
set -eu
mount_point=$1
version=$2
source_settings=$3
one_root="$mount_point/the one"
build_root="$one_root/build"
settings_root="$one_root/settings"
logs_root="$one_root/logs"
drivers_root="$one_root/drivers"
python_root="$one_root/software/python"
rubbish_root="$mount_point/.rubbish"
ephemeral_root="$mount_point/.ephemeral"
software_root="$mount_point/software"
version_file="$settings_root/t1osversion.txt"
settings_stage="$one_root/.settings.production-new-$$"
settings_previous="$one_root/.settings.production-previous-$$"
settings_swap_active=0

cleanup_settings_swap() {
    status=$?
    trap - EXIT HUP INT TERM
    if [ "$settings_swap_active" = 1 ]; then
        rm -rf -- "$settings_root"
        mv -- "$settings_previous" "$settings_root"
        settings_swap_active=0
    fi
    [ ! -e "$settings_stage" ] || rm -rf -- "$settings_stage"
    exit "$status"
}
trap cleanup_settings_swap EXIT HUP INT TERM

mountpoint -q "$mount_point"
[ -d "$build_root" ] || { echo "Build directory not found: $build_root" >&2; exit 1; }
[ -d "$settings_root" ] || { echo "Settings directory not found: $settings_root" >&2; exit 1; }
[ -d "$source_settings" ] || { echo "Source settings directory not found: $source_settings" >&2; exit 1; }
[ ! -e "$settings_stage" ] && [ ! -L "$settings_stage" ]
[ ! -e "$settings_previous" ] && [ ! -L "$settings_previous" ]

echo 'Checking and disabling production debugging flags...'
python3 - "$build_root" <<'PY'
import os
import re
import sys

build_root = sys.argv[1]
pattern = re.compile(
    r'^([ \t]*(?:DEBUG[A-Z0-9_]*|_DEBUG_[A-Z0-9_]*)[ \t]*=[ \t]*)True([ \t]*(?:#.*)?)$',
    re.MULTILINE,
)
changed = []

for directory, subdirectories, filenames in os.walk(build_root):
    subdirectories.sort()
    for filename in sorted(filenames):
        if not filename.endswith('.py'):
            continue
        file_path = os.path.join(directory, filename)
        with open(file_path, 'r+', encoding='utf-8') as handle:
            original = handle.read()
            updated = pattern.sub(r'\1False\2', original)
            if updated == original:
                continue
            handle.seek(0)
            handle.write(updated)
            handle.truncate()
            handle.flush()
            os.fsync(handle.fileno())
        changed.append(os.path.relpath(file_path, build_root))

if changed:
    for file_path in changed:
        print(f'disabled debugging in {file_path}')
else:
    print('debugging was already disabled.')
PY

if grep -R -n -E --include='*.py' '^[[:space:]]*(DEBUG[A-Z0-9_]*|_DEBUG_[A-Z0-9_]*)[[:space:]]*=[[:space:]]*True([[:space:]]*(#.*)?)?$' "$build_root"; then
    echo 'One or more debugging flags remain enabled.' >&2
    exit 1
fi

echo 'Removing Python caches...'
find "$build_root" -type d -name '__pycache__' -prune -exec rm -rf -- {} +

echo 'Removing users and every boot-created runtime/state tier...'
rm -rf -- \
    "$mount_point/master" \
    "$one_root/master" \
    "$mount_point/lost+found" \
    "$software_root" \
    "$rubbish_root" \
    "$ephemeral_root" \
    "$logs_root" \
    "$one_root/drivers/control" \
    "$one_root/drivers/nodes" \
    "$one_root/drivers/processes" \
    "$one_root/drivers/state" \
    "$one_root/software/python/pip" \
    "$one_root/software/python/.t1pip"

echo "Updating the on-disk version to $version..."
printf '%s\n' "$version" > "$version_file"

echo 'Replacing the complete settings namespace with production defaults...'
mkdir -p \
    "$settings_stage/media" \
    "$settings_stage/network" \
    "$settings_stage/virtualbox"

for required_source_setting in \
    "$source_settings/runtime paths.json" \
    "$source_settings/media/hardware diagnostics.json" \
    "$source_settings/media/video decode service.json" \
    "$source_settings/network/cacerts.pem" \
    "$source_settings/network/network.txt" \
    "$source_settings/virtualbox/version.txt"; do
    [ -f "$required_source_setting" ] && [ ! -L "$required_source_setting" ] || {
        echo "Required production source setting is missing or unsafe: $required_source_setting" >&2
        exit 1
    }
done

cp -- "$source_settings/runtime paths.json" "$settings_stage/runtime paths.json"
cp -- "$source_settings/media/hardware diagnostics.json" "$settings_stage/media/hardware diagnostics.json"
cp -- "$source_settings/media/video decode service.json" "$settings_stage/media/video decode service.json"
cp -- "$source_settings/network/cacerts.pem" "$settings_stage/network/cacerts.pem"
cp -- "$source_settings/network/network.txt" "$settings_stage/network/network.txt"
cp -- "$source_settings/virtualbox/version.txt" "$settings_stage/virtualbox/version.txt"
if [ -e "$source_settings/network/tnc.conf" ] || [ -L "$source_settings/network/tnc.conf" ]; then
    [ -f "$source_settings/network/tnc.conf" ] && [ ! -L "$source_settings/network/tnc.conf" ] || {
        echo 'The source network tnc.conf is unsafe.' >&2
        exit 1
    }
    cp -- "$source_settings/network/tnc.conf" "$settings_stage/network/tnc.conf"
fi

[ -d "$settings_root/terminfo" ] && [ ! -L "$settings_root/terminfo" ] || {
    echo 'The system terminfo settings tree is missing or unsafe.' >&2
    exit 1
}
cp -a -- "$settings_root/terminfo" "$settings_stage/terminfo"

printf '%s\n' "$version" > "$settings_stage/t1osversion.txt"

chown -R 0:0 "$settings_stage"
find "$settings_stage" -type d -exec chmod 0755 {} +
find "$settings_stage" -type f -exec chmod 0644 {} +
mv -- "$settings_root" "$settings_previous"
mv -- "$settings_stage" "$settings_root"
settings_swap_active=1

# These are the only persistent parents beneath which first boot creates
# top-level state.  Keep them root-owned and traversable but not writable by
# the desktop identity; PID 1 creates the children before or through the LSM.
chown 0:0 "$mount_point" "$one_root" "$drivers_root" "$settings_root" "$python_root"
chmod 0755 "$mount_point" "$one_root" "$drivers_root" "$settings_root" "$python_root"

# Rebind the version path after the atomic settings-tree replacement.
version_file="$settings_root/t1osversion.txt"

echo 'Verifying the production cleanup...'
[ -z "$(find "$build_root" -type d -name '__pycache__' -print -quit)" ]
for runtime_path in \
    "$mount_point/master" \
    "$one_root/master" \
    "$mount_point/lost+found" \
    "$software_root" \
    "$rubbish_root" \
    "$ephemeral_root" \
    "$logs_root" \
    "$one_root/drivers/control" \
    "$one_root/drivers/nodes" \
    "$one_root/drivers/processes" \
    "$one_root/drivers/state" \
    "$one_root/software/python/pip" \
    "$one_root/software/python/.t1pip"; do
    [ ! -e "$runtime_path" ] && [ ! -L "$runtime_path" ] || {
        echo "Production image retained a runtime-created path: $runtime_path" >&2
        exit 1
    }
done
[ "$(cat "$version_file")" = "$version" ]
for creation_parent in \
    "$mount_point" \
    "$one_root" \
    "$drivers_root" \
    "$settings_root" \
    "$python_root"; do
    [ "$(stat -c '%u:%g:%a' "$creation_parent")" = '0:0:755' ] || {
        echo "Production creation parent has unsafe metadata: $creation_parent" >&2
        exit 1
    }
done

python3 - "$settings_root" <<'PY'
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
expected_top_level = {
    'media',
    'network',
    'runtime paths.json',
    't1osversion.txt',
    'terminfo',
    'virtualbox',
}
actual_top_level = {entry.name for entry in root.iterdir()}
if actual_top_level != expected_top_level:
    raise SystemExit(
        'production settings inventory mismatch: ' +
        repr(sorted(actual_top_level))
    )

for path in root.rglob('*'):
    if path.is_symlink():
        raise SystemExit(f'production settings contain a symbolic link: {path}')

PY

cmp -s -- "$source_settings/runtime paths.json" "$settings_root/runtime paths.json"
cmp -s -- "$source_settings/media/hardware diagnostics.json" "$settings_root/media/hardware diagnostics.json"
cmp -s -- "$source_settings/media/video decode service.json" "$settings_root/media/video decode service.json"
cmp -s -- "$source_settings/network/cacerts.pem" "$settings_root/network/cacerts.pem"
cmp -s -- "$source_settings/network/network.txt" "$settings_root/network/network.txt"
cmp -s -- "$source_settings/virtualbox/version.txt" "$settings_root/virtualbox/version.txt"
[ "$(tr -d '\r\n' < "$settings_root/network/network.txt")" = 'dhcp=true' ]
expected_network_entries='cacerts.pem network.txt '
if [ -f "$source_settings/network/tnc.conf" ]; then
    cmp -s -- "$source_settings/network/tnc.conf" "$settings_root/network/tnc.conf"
    expected_network_entries='cacerts.pem network.txt tnc.conf '
fi
[ "$(find "$settings_root/network" -mindepth 1 -maxdepth 1 -printf '%f\n' | sort | tr '\n' ' ')" = "$expected_network_entries" ]
[ "$(find "$settings_root/media" -mindepth 1 -maxdepth 1 -printf '%f\n' | sort | tr '\n' ' ')" = 'hardware diagnostics.json video decode service.json ' ]
[ "$(find "$settings_root/virtualbox" -mindepth 1 -maxdepth 1 -printf '%f\n' | sort | tr '\n' ' ')" = 'version.txt ' ]
[ -n "$(find "$settings_root/terminfo" -type f -print -quit)" ]

rm -rf -- "$settings_previous"
settings_swap_active=0

sync
echo 'Production cleanup verification passed.'
'@

    & wsl.exe -u root --exec nsenter -t 1 -m -- sh -c $prepareCommand sh $mountPoint $Version $sourceSettingsWsl
    if ($LASTEXITCODE -ne 0) {
        throw "Production preparation failed (exit code $LASTEXITCODE)."
    }
}
catch {
    $operationError = $_
}
finally {
    if ($shouldUnmount) {
        Write-Host 'Unmounting the prepared production disk...'
        & pwsh -NoLogo -NoProfile -NonInteractive -File $unmountScript -ImagePath $ImagePath
        if ($LASTEXITCODE -ne 0) {
            $unmountError = "The disk could not be unmounted (exit code $LASTEXITCODE)."
        }
    }
}

if ($operationError -and $unmountError) {
    throw "$($operationError.Exception.Message) $unmountError"
}
if ($operationError) {
    throw $operationError
}
if ($unmountError) {
    throw $unmountError
}

Write-Host "Production disk preparation completed for version $Version."
exit 0
