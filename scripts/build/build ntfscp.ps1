[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$root = & wsl.exe -d Ubuntu --exec wslpath -a $project
if ($LASTEXITCODE -or !$root) { throw 'Cannot locate the project in Ubuntu WSL.' }

$build = @'
set -euo pipefail
project=$1
inputs="$project/scripts/roothealth-repair/journal-integration-v2"
manifest="$inputs/ntfscp-provenance.release-qualified.json"
validator="$project/scripts/validate roothealth journal.py"
tools="$project/environment/hardware/tools"
mkdir -p "$tools"
verify() {
    python3 -B "$validator" verify-ntfscp "$1" "$manifest"
}
if [[ -f "$tools/ntfscp" ]]; then
    verify "$tools/ntfscp"
    exit 0
fi

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
revision=d4f481df6926557f7b18b471a43313652dec6f7e
archive="$inputs/ntfsprogs-plus-$revision.tar.gz"
if [[ ! -f "$archive" ]]; then
    archive="$work/source.tar.gz"
    curl -fsSL --retry 2 "https://codeload.github.com/ntfsprogs-plus/ntfsprogs-plus/tar.gz/$revision" -o "$archive"
fi
# The recipe checks the archive before extraction and builds twice.
bash "$inputs/build-ntfscp-repro.sh" "$archive" "$work/build"
verify "$work/build/ntfscp"
install -m 0755 "$work/build/ntfscp" "$tools/ntfscp"
verify "$tools/ntfscp"
'@
($build.Replace("`r", '') + "`n# end") | & wsl.exe -d Ubuntu --exec bash -s -- $root
if ($LASTEXITCODE) { throw "Could not prepare the pinned ntfscp tool (exit $LASTEXITCODE)." }
