[CmdletBinding()]
param(
    [ValidatePattern('^[A-Za-z]$')]
    [string]$BaselineDrive = 'D',

    [ValidatePattern('^[0-9]+(?:\.[0-9]+)*(?:[a-z]+)?$')]
    [string]$FromVersion = '0.32',

    [ValidatePattern('^[0-9]+(?:\.[0-9]+)*(?:[a-z]+)?$')]
    [string]$ToVersion,

    [string]$OutputPath
)

$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
. (Join-Path $PSScriptRoot 'common.ps1')
$ToVersion = Get-T1OSCurrentVersion -ProjectRoot $projectRoot -Version $ToVersion
if ($ToVersion -notmatch '^[0-9]+(?:\.[0-9]+)*(?:[a-z]+)?$') {
    throw "Invalid update target version '$ToVersion'."
}
$hardwareRoot = Join-Path $projectRoot 'environment\hardware'
$storageImage = Join-Path $projectRoot 'environment\software\storage.img'
$payloadBuilder = Join-Path $projectRoot 'scripts\build\build hardware usb update payload.py'
$kernelPath = Join-Path $hardwareRoot 'boot\vmlinuz-hardware'
$initramfsPath = Join-Path $hardwareRoot 'boot\initramfs-hardware'
$modulesPath = Join-Path $hardwareRoot 'modules.tar.zst'
$kernelReleasePath = Join-Path $hardwareRoot 'kernel-release.txt'
$baselineBundlePath = Join-Path $hardwareRoot "The One OS $FromVersion.t1os"
$driveLetter = $BaselineDrive.ToUpperInvariant()
$driveRoot = "$driveLetter`:GARBAGE".Replace('GARBAGE', '\')

if (-not $OutputPath) {
    $OutputPath = Join-Path $hardwareRoot (
        "The One OS $FromVersion to $ToVersion Update.t1os"
    )
}
$OutputPath = [IO.Path]::GetFullPath($OutputPath)
if ([IO.Path]::GetExtension($OutputPath).ToLowerInvariant() -ne '.t1os') {
    throw 'The T1OS USB update bundle must end in .t1os.'
}

foreach ($required in @(
    $storageImage,
    $payloadBuilder,
    $kernelPath,
    $initramfsPath,
    $modulesPath,
    $kernelReleasePath,
    $baselineBundlePath
)) {
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) {
        throw "Required update input is missing: $required"
    }
}

$versionPath = Join-Path $driveRoot 'the one\settings\t1osversion.txt'
if (-not (Test-Path -LiteralPath $versionPath -PathType Leaf)) {
    throw "The baseline USB has no T1OS version marker: $versionPath"
}
$actualVersion = (Get-Content -Raw -LiteralPath $versionPath).Trim()
if ($actualVersion -cne $FromVersion) {
    throw "The baseline USB is version '$actualVersion'; expected '$FromVersion'."
}

$volume = Get-Volume -DriveLetter $driveLetter -ErrorAction Stop
$rootPartition = Get-Partition -DriveLetter $driveLetter -ErrorAction Stop
$disk = $rootPartition | Get-Disk -ErrorAction Stop
if (
    $disk.BusType -cne 'USB' -or
    $disk.IsBoot -or
    $disk.IsSystem -or
    $disk.IsReadOnly -or
    [string]$volume.FileSystemType -cne 'NTFS' -or
    [string]$volume.HealthStatus -cne 'Healthy'
) {
    throw 'The baseline must be a healthy, writable NTFS T1OS USB on a non-system USB disk.'
}
foreach ($relative in @(
    'boot',
    'the one\build',
    'the one\drivers\modules',
    'the one\settings\runtime paths.json',
    'autorun.inf'
)) {
    if (-not (Test-Path -LiteralPath (Join-Path $driveRoot $relative))) {
        throw "The selected baseline is missing the T1OS layout path: $relative"
    }
}

$efiPartition = @(
    Get-Partition -DiskNumber $disk.Number -ErrorAction Stop |
        Where-Object {
            $_.GptType -eq '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'
        }
)
if ($efiPartition.Count -ne 1) {
    throw 'The baseline T1OS USB must contain exactly one EFI system partition.'
}
$efiVolumePath = @($efiPartition[0].AccessPaths | Where-Object {
    $_ -like '\\?\Volume{*}\'
}) | Select-Object -First 1
if (-not $efiVolumePath) {
    throw 'The baseline EFI partition has no stable volume access path.'
}

function Get-LowerFileHash {
    param([Parameter(Mandatory)][string]$LiteralPath)
    (Get-FileHash -Algorithm SHA256 -LiteralPath $LiteralPath).Hash.ToLowerInvariant()
}

function Get-UpdateFileRecord {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Entry,
        [Parameter(Mandatory)][string]$Source,
        [Parameter(Mandatory)][string]$Baseline
    )
    if (-not (Test-Path -LiteralPath $Baseline -PathType Leaf)) {
        throw "The baseline boot payload is missing: $Baseline"
    }
    [ordered]@{
        path = $Path.Replace('\', '/')
        entry = $Entry
        bytes = (Get-Item -LiteralPath $Source).Length
        sha256 = Get-LowerFileHash -LiteralPath $Source
        old = [ordered]@{
            state = 'present'
            type = 'file'
            bytes = (Get-Item -LiteralPath $Baseline).Length
            sha256 = Get-LowerFileHash -LiteralPath $Baseline
        }
    }
}

$baselineKernel = Join-Path $efiVolumePath 'boot\vmlinuz-hardware'
$baselineInitramfs = Join-Path $efiVolumePath 'boot\initramfs-hardware'
$efiRecords = @(
    Get-UpdateFileRecord -Path 'boot/vmlinuz-hardware' `
        -Entry 'efi/vmlinuz-hardware' -Source $kernelPath `
        -Baseline $baselineKernel
    Get-UpdateFileRecord -Path 'boot/initramfs-hardware' `
        -Entry 'efi/initramfs-hardware' -Source $initramfsPath `
        -Baseline $baselineInitramfs
)

$kernelRelease = (Get-Content -Raw -LiteralPath $kernelReleasePath).Trim()
if ($kernelRelease -notmatch '^[0-9A-Za-z][0-9A-Za-z._+-]{0,127}$') {
    throw 'The rebuilt kernel release is malformed.'
}
$baselineModuleManifest = Join-Path $driveRoot (
    'the one\drivers\modules\module-manifest.sha256'
)
if (-not (Test-Path -LiteralPath $baselineModuleManifest -PathType Leaf)) {
    throw 'The baseline USB module tree has no content manifest.'
}

$token = [guid]::NewGuid().ToString('N')
$stage = Join-Path $hardwareRoot ".update-build-$token"
$stageRoot = [IO.Path]::GetFullPath($stage)
$expectedStagePrefix = [IO.Path]::GetFullPath($hardwareRoot).TrimEnd('\') + '\.update-build-'
if (-not $stageRoot.StartsWith($expectedStagePrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Refusing an update staging path outside environment\hardware.'
}

function ConvertTo-WslPath {
    param([Parameter(Mandatory)][string]$WindowsPath)
    $translated = & wsl.exe -d Ubuntu --exec wslpath -a $WindowsPath
    if ($LASTEXITCODE -ne 0 -or -not $translated) {
        throw "Could not translate a path through WSL: $WindowsPath"
    }
    ([string]($translated | Select-Object -First 1)).Trim()
}

try {
    $wslImage = ConvertTo-WslPath -WindowsPath $storageImage
    $wslBuilder = ConvertTo-WslPath -WindowsPath $payloadBuilder
    $wslStage = ConvertTo-WslPath -WindowsPath $stage
    $mountToken = "t1os-update-$token"
    $mountScript = @'
set -euo pipefail
image=$1
drive=$2
builder=$3
stage=$4
from_version=$5
to_version=$6
token=$7
latest="/mnt/$token-latest"
baseline="/mnt/$token-baseline"
mkdir -p -- "$latest" "$baseline"
cleanup() {
    mountpoint -q "$baseline" && umount "$baseline" || true
    mountpoint -q "$latest" && umount "$latest" || true
    rmdir -- "$baseline" "$latest" 2>/dev/null || true
}
trap cleanup EXIT
mount -o loop,ro -- "$image" "$latest"
mount -t drvfs "$drive" "$baseline" -o ro,metadata,uid=0,gid=0,umask=022
python3 -B "$builder" \
    --latest-root "$latest" \
    --baseline-root "$baseline" \
    --stage "$stage" \
    --from-version "$from_version" \
    --to-version "$to_version"
'@
    & wsl.exe -d Ubuntu -u root --exec bash -c $mountScript -- `
        $wslImage "$driveLetter`:" $wslBuilder $wslStage `
        $FromVersion $ToVersion $mountToken
    if ($LASTEXITCODE -ne 0) {
        throw "The managed root comparison failed (exit code $LASTEXITCODE)."
    }

    $rootPlanPath = Join-Path $stage 'root-plan.json'
    $rootPayloadPath = Join-Path $stage 'root-payload.tar'
    $modulesTarPath = Join-Path $stage 'modules.tar'
    $wslModulesArchive = ConvertTo-WslPath -WindowsPath $modulesPath
    $wslModulesTar = ConvertTo-WslPath -WindowsPath $modulesTarPath
    & wsl.exe -d Ubuntu -u root --exec zstd -d -f `
        $wslModulesArchive -o $wslModulesTar
    if ($LASTEXITCODE -ne 0) {
        throw 'The rebuilt module archive could not be converted to the portable update tar format.'
    }
    if (
        -not (Test-Path -LiteralPath $rootPlanPath -PathType Leaf) -or
        -not (Test-Path -LiteralPath $rootPayloadPath -PathType Leaf) -or
        -not (Test-Path -LiteralPath $modulesTarPath -PathType Leaf)
    ) {
        throw 'The root delta builder did not emit both required artifacts.'
    }
    $rootPlan = Get-Content -Raw -LiteralPath $rootPlanPath |
        ConvertFrom-Json -ErrorAction Stop
    if (
        [string]$rootPlan.format -cne 't1os-usb-update-root-plan' -or
        [int]$rootPlan.format_version -ne 1 -or
        [string]$rootPlan.from_version -cne $FromVersion -or
        [string]$rootPlan.to_version -cne $ToVersion -or
        [string]$rootPlan.payload.sha256 -cne (
            Get-LowerFileHash -LiteralPath $rootPayloadPath
        )
    ) {
        throw 'The emitted root delta plan failed its identity check.'
    }

    $gitCommit = (& git -C $projectRoot rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or $gitCommit -notmatch '^[0-9a-f]{40}$') {
        throw 'The source Git revision could not be recorded.'
    }
    $manifest = [ordered]@{
        format = 't1os-usb-update'
        format_version = 1
        state = 'validated'
        from_version = $FromVersion
        to_version = $ToVersion
        volume_label = "T1OS $ToVersion"
        version_path = 'the one/settings/t1osversion.txt'
        created_utc = [DateTime]::UtcNow.ToString('o')
        source_commit = $gitCommit
        baseline = [ordered]@{
            bundle = "The One OS $FromVersion.t1os"
            bundle_sha256 = Get-LowerFileHash -LiteralPath $baselineBundlePath
        }
        safety = [ordered]@{
            user_account_required = $false
            preserve_user_accounts = $true
            preserve_user_data = $true
            exact_version_required = $true
            system_disk_allowed = $false
        }
        root = [ordered]@{
            payload = $rootPlan.payload
            files = @($rootPlan.files)
            deletions = @($rootPlan.deletions)
        }
        modules = [ordered]@{
            entry = 'modules.tar'
            bytes = (Get-Item -LiteralPath $modulesTarPath).Length
            sha256 = Get-LowerFileHash -LiteralPath $modulesTarPath
            kernel_release = $kernelRelease
            destination = 'the one/drivers/modules'
            case_sensitive_destination = $true
            old_manifest_sha256 = Get-LowerFileHash `
                -LiteralPath $baselineModuleManifest
        }
        efi = @($efiRecords)
    }
    $manifestPath = Join-Path $stage 'manifest.json'
    [IO.File]::WriteAllText(
        $manifestPath,
        (($manifest | ConvertTo-Json -Depth 12) + "`n"),
        [Text.UTF8Encoding]::new($false)
    )

    $outputDirectory = Split-Path -Path $OutputPath -Parent
    if (-not (Test-Path -LiteralPath $outputDirectory -PathType Container)) {
        New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null
    }
    $temporaryOutput = Join-Path $outputDirectory ".$(Split-Path -Leaf $OutputPath).$token.tmp"
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::Open(
        $temporaryOutput,
        [IO.Compression.ZipArchiveMode]::Create
    )
    try {
        $entries = @(
            [pscustomobject]@{ Source = $manifestPath; Entry = 'manifest.json'; Level = [IO.Compression.CompressionLevel]::Optimal }
            [pscustomobject]@{ Source = $rootPayloadPath; Entry = 'root-payload.tar'; Level = [IO.Compression.CompressionLevel]::NoCompression }
            [pscustomobject]@{ Source = $modulesTarPath; Entry = 'modules.tar'; Level = [IO.Compression.CompressionLevel]::NoCompression }
            [pscustomobject]@{ Source = $kernelPath; Entry = 'efi/vmlinuz-hardware'; Level = [IO.Compression.CompressionLevel]::NoCompression }
            [pscustomobject]@{ Source = $initramfsPath; Entry = 'efi/initramfs-hardware'; Level = [IO.Compression.CompressionLevel]::NoCompression }
        )
        foreach ($definition in $entries) {
            $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $archive,
                [string]$definition.Source,
                [string]$definition.Entry,
                [IO.Compression.CompressionLevel]$definition.Level
            )
        }
    }
    finally {
        $archive.Dispose()
    }
    if (Test-Path -LiteralPath $OutputPath) {
        Remove-Item -LiteralPath $OutputPath -Force
    }
    Move-Item -LiteralPath $temporaryOutput -Destination $OutputPath
    Write-Host "Created version-gated T1OS update: $OutputPath"
    Write-Host "Root files changed: $(@($rootPlan.files).Count)"
    Write-Host "Root files deleted: $(@($rootPlan.deletions).Count)"
    Write-Host "Bundle bytes: $((Get-Item -LiteralPath $OutputPath).Length)"
    Write-Host "Bundle SHA-256: $(Get-LowerFileHash -LiteralPath $OutputPath)"
}
finally {
    if (Test-Path -LiteralPath $stageRoot) {
        $resolvedStage = [IO.Path]::GetFullPath($stageRoot)
        if (-not $resolvedStage.StartsWith(
            $expectedStagePrefix,
            [StringComparison]::OrdinalIgnoreCase
        )) {
            throw 'Refusing to clean an unexpected update staging path.'
        }
        Remove-Item -LiteralPath $resolvedStage -Recurse -Force
    }
}
