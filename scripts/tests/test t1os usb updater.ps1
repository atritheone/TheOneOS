[CmdletBinding()]
param(
    [string]$BundlePath,
    [string]$UpdateScript
)

$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
if (-not $BundlePath) {
    $BundlePath = Join-Path $projectRoot `
        'environment\hardware\The One OS 0.32 to 0.32a Update.t1os'
}
$BundlePath = (Resolve-Path -LiteralPath $BundlePath).Path
if (-not $UpdateScript) {
    $UpdateScript = Join-Path $projectRoot `
        'scripts\deployment\apply t1os usb update.ps1'
}
$updateScript = (Resolve-Path -LiteralPath $UpdateScript).Path

$inspection = @(& $updateScript -InspectBundle -BundlePath $BundlePath)
if ($LASTEXITCODE -ne 0) {
    throw 'The updater rejected the generated update bundle.'
}
$inspectionRecord = $inspection[-1] | ConvertFrom-Json -ErrorAction Stop
if (
    [string]$inspectionRecord.fromVersion -cne '0.32' -or
    [string]$inspectionRecord.toVersion -cne '0.32a' -or
    $inspectionRecord.userAccountRequired -ne $false
) {
    throw 'The update inspection result does not expose the version/account contract.'
}

$testInputParent = Join-Path ([IO.Path]::GetTempPath()) `
    'T1OS USB Updater Test Inputs'
$testInputRoot = Join-Path $testInputParent ([guid]::NewGuid().ToString('N'))
$testInputPrefix = [IO.Path]::GetFullPath($testInputParent).TrimEnd('\') + '\'
$testInputRoot = [IO.Path]::GetFullPath($testInputRoot)
if (-not $testInputRoot.StartsWith(
    $testInputPrefix,
    [StringComparison]::OrdinalIgnoreCase
)) {
    throw 'Refusing an unexpected updater test-input path.'
}
New-Item -ItemType Directory -Path $testInputRoot -Force | Out-Null

try {
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $expandedBundle = Join-Path $testInputRoot 'expanded'
    [IO.Compression.ZipFile]::ExtractToDirectory($BundlePath, $expandedBundle)
    $manifestPath = Join-Path $expandedBundle 'manifest.json'
    $manifest = Get-Content -Raw -LiteralPath $manifestPath |
        ConvertFrom-Json -ErrorAction Stop
    if ($manifest.modules.case_sensitive_destination -ne $true) {
        throw 'The production kernel-module payload does not require case-safe staging.'
    }

    # Exercise the complete transaction without elevation by substituting a
    # small module payload that has no case-colliding Linux filenames. The
    # production bundle itself remains case-safe and requires administrator
    # access so Windows can preserve names such as xt_DSCP and xt_dscp.
    $modulePayloadRoot = Join-Path $testInputRoot 'module-payload'
    $moduleRoot = Join-Path $modulePayloadRoot 'the one\drivers\modules'
    $kernelRelease = [string]$manifest.modules.kernel_release
    $releaseRoot = Join-Path $moduleRoot $kernelRelease
    New-Item -ItemType Directory -Path $releaseRoot -Force | Out-Null
    [IO.File]::WriteAllText(
        (Join-Path $releaseRoot 'mock.ko'),
        "transaction test module`n",
        [Text.UTF8Encoding]::new($false)
    )
    [IO.File]::WriteAllText(
        (Join-Path $releaseRoot 'modules.dep'),
        "mock.ko:`n",
        [Text.UTF8Encoding]::new($false)
    )
    $moduleManifestLines = @(Get-ChildItem -LiteralPath $releaseRoot `
        -File -Recurse | Sort-Object FullName | ForEach-Object {
            $relative = [IO.Path]::GetRelativePath($moduleRoot, $_.FullName).Replace('\', '/')
            $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash.ToLowerInvariant()
            "$hash  $relative"
        })
    [IO.File]::WriteAllText(
        (Join-Path $moduleRoot 'module-manifest.sha256'),
        (($moduleManifestLines -join "`n") + "`n"),
        [Text.UTF8Encoding]::new($false)
    )
    $modulesTar = Join-Path $expandedBundle 'modules.tar'
    Remove-Item -LiteralPath $modulesTar -Force
    & tar.exe -cf $modulesTar -C $modulePayloadRoot .
    if ($LASTEXITCODE -ne 0) {
        throw 'Could not create the Windows-native transaction test module archive.'
    }
    $manifest.modules.bytes = (Get-Item -LiteralPath $modulesTar).Length
    $manifest.modules.sha256 = (
        Get-FileHash -Algorithm SHA256 -LiteralPath $modulesTar
    ).Hash.ToLowerInvariant()
    $manifest.modules.case_sensitive_destination = $false
    [IO.File]::WriteAllText(
        $manifestPath,
        (($manifest | ConvertTo-Json -Depth 12) + "`n"),
        [Text.UTF8Encoding]::new($false)
    )
    $transactionBundlePath = Join-Path $testInputRoot 'transaction-test.t1os'
    $archive = [IO.Compression.ZipFile]::Open(
        $transactionBundlePath,
        [IO.Compression.ZipArchiveMode]::Create
    )
    try {
        foreach ($entryName in @(
            'manifest.json',
            'root-payload.tar',
            'modules.tar',
            'efi/vmlinuz-hardware',
            'efi/initramfs-hardware'
        )) {
            $source = Join-Path $expandedBundle $entryName.Replace('/', '\')
            $null = [IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
                $archive,
                $source,
                $entryName,
                [IO.Compression.CompressionLevel]::NoCompression
            )
        }
    }
    finally {
        $archive.Dispose()
    }

$temporaryParent = Join-Path ([IO.Path]::GetTempPath()) 'T1OS USB Updater Tests'
$temporaryRoot = Join-Path $temporaryParent ([guid]::NewGuid().ToString('N'))
$temporaryPrefix = [IO.Path]::GetFullPath($temporaryParent).TrimEnd('\') + '\'
$temporaryRoot = [IO.Path]::GetFullPath($temporaryRoot)
if (-not $temporaryRoot.StartsWith($temporaryPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Refusing an unexpected updater test path.'
}
New-Item -ItemType Directory -Path $temporaryRoot -Force | Out-Null

try {
    $settings = Join-Path $temporaryRoot 'the one\settings'
    $goddess = Join-Path $temporaryRoot 'the one\build\GODDESS'
    New-Item -ItemType Directory -Path $settings, $goddess -Force | Out-Null
    [IO.File]::WriteAllText(
        (Join-Path $settings 't1osversion.txt'),
        "0.32`n",
        [Text.UTF8Encoding]::new($false)
    )
    [IO.File]::WriteAllText(
        (Join-Path $goddess 'GODDESS.py'),
        "locally modified baseline`n",
        [Text.UTF8Encoding]::new($false)
    )
    $transaction = @(& $updateScript -TestTransaction `
        -BundlePath $transactionBundlePath -TestRoot $temporaryRoot)
    $transactionRecord = $transaction[-1] | ConvertFrom-Json -ErrorAction Stop
    if ([string]$transactionRecord.type -cne 'test-complete') {
        throw 'The Windows-native updater transaction test did not complete.'
    }
    if (
        (Get-Content -Raw -LiteralPath (
            Join-Path $settings 't1osversion.txt'
        )).Trim() -cne '0.32' -or
        (Get-Content -Raw -LiteralPath (
            Join-Path $goddess 'GODDESS.py'
        )).Trim() -cne 'locally modified baseline'
    ) {
        throw 'The Windows-native updater rollback did not restore modified 0.32 files.'
    }
    if (Get-ChildItem -LiteralPath $temporaryRoot -Force | Where-Object {
        $_.Name -like '.t1os-update-*'
    }) {
        throw 'The Windows-native updater left transaction files after rollback.'
    }
}
finally {
    if (Test-Path -LiteralPath $temporaryRoot) {
        $resolved = [IO.Path]::GetFullPath($temporaryRoot)
        if (-not $resolved.StartsWith($temporaryPrefix, [StringComparison]::OrdinalIgnoreCase)) {
            throw 'Refusing to clean an unexpected updater test path.'
        }
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
}
finally {
    if (Test-Path -LiteralPath $testInputRoot) {
        $resolvedInput = [IO.Path]::GetFullPath($testInputRoot)
        if (-not $resolvedInput.StartsWith(
            $testInputPrefix,
            [StringComparison]::OrdinalIgnoreCase
        )) {
            throw 'Refusing to clean an unexpected updater test-input path.'
        }
        Remove-Item -LiteralPath $resolvedInput -Recurse -Force
    }
}

Write-Host 'T1OS USB updater bundle, modified-system-file, transaction, verification, and rollback tests passed.'
