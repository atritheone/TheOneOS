[CmdletBinding(DefaultParameterSetName = 'List')]
param(
    [Parameter(ParameterSetName = 'List')]
    [switch]$ListTargets,

    [Parameter(Mandatory, ParameterSetName = 'Inspect')]
    [Parameter(Mandatory, ParameterSetName = 'Apply')]
    [Parameter(Mandatory, ParameterSetName = 'Test')]
    [string]$BundlePath,

    [Parameter(Mandatory, ParameterSetName = 'Inspect')]
    [switch]$InspectBundle,

    [Parameter(Mandatory, ParameterSetName = 'Apply')]
    [switch]$Apply,

    [Parameter(Mandatory, ParameterSetName = 'Apply')]
    [int]$DiskNumber,

    [Parameter(Mandatory, ParameterSetName = 'Apply')]
    [string]$SerialNumber,

    [Parameter(Mandatory, ParameterSetName = 'Test')]
    [switch]$TestTransaction,

    [Parameter(Mandatory, ParameterSetName = 'Test')]
    [string]$TestRoot
)

$ErrorActionPreference = 'Stop'
$productName = 'The One OS USB Updater'
$archiveTool = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\tools\7za.exe'))
if (-not (Test-Path -LiteralPath $archiveTool -PathType Leaf)) {
    $developmentRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
    $archiveTool = Join-Path $developmentRoot `
        'software\usb updater\node_modules\7zip-bin\win\x64\7za.exe'
}
$allowedRootPrefixes = @(
    'boot/',
    'the one/build/',
    'the one/drivers/settings/',
    'the one/drivers/tools/',
    'the one/catalogue/graphics/',
    'the one/catalogue/virtualbox/',
    'the one/catalogue/audio/',
    'the one/catalogue/network/',
    'the one/catalogue/image/',
    'the one/catalogue/python/',
    'the one/software/virtualbox/',
    'the one/software/audio/',
    'the one/software/network/',
    'the one/software/chromium/',
    'the one/software/python/',
    'the one/software/system/',
    'the one/settings/virtualbox/',
    'the one/resources/logos/',
    'the one/resources/cursors/'
)
$allowedRootFiles = @(
    'autorun.inf',
    'the one/settings/network/cacerts.pem',
    'the one/settings/media/video decode service.json',
    'the one/settings/runtime paths.json',
    'the one/settings/t1osversion.txt',
    'the one/resources/fonts/atkinsonhyperlegiblenext.ttf',
    'the one/resources/fonts/cambria.ttf',
    'the one/resources/fonts/firacode.ttf',
    'the one/resources/fonts/firacodebold.ttf',
    'the one/resources/fonts/firacodesemibold.ttf',
    'the one/resources/system/red_screen_of_death.png'
)

function Write-Json {
    param([Parameter(Mandatory)]$Value)
    Write-Output ($Value | ConvertTo-Json -Depth 12 -Compress)
}

function Write-ProgressEvent {
    param(
        [Parameter(Mandatory)][int]$Progress,
        [Parameter(Mandatory)][string]$Message
    )
    Write-Json ([ordered]@{
        type = 'progress'
        progress = $Progress
        message = $Message
    })
}

function Test-SafeRelativePath {
    param([Parameter(Mandatory)][string]$Path)
    if (
        [string]::IsNullOrWhiteSpace($Path) -or
        $Path.Contains('\') -or
        $Path.StartsWith('/') -or
        $Path.EndsWith('/') -or
        $Path -match '(^|/)\.\.?(?:/|$)' -or
        $Path -match '[\x00-\x1f]'
    ) {
        return $false
    }
    return $true
}

function Test-AllowedRootPath {
    param([Parameter(Mandatory)][string]$Path)
    if ($Path -cin $allowedRootFiles) {
        return $true
    }
    foreach ($prefix in $allowedRootPrefixes) {
        if ($Path.StartsWith($prefix, [StringComparison]::Ordinal)) {
            return $true
        }
    }
    return $false
}

function Get-StreamSha256 {
    param([Parameter(Mandatory)][IO.Stream]$Stream)
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try {
        ([Convert]::ToHexString($algorithm.ComputeHash($Stream))).ToLowerInvariant()
    }
    finally {
        $algorithm.Dispose()
    }
}

function Get-T1OSUpdateBundle {
    param([Parameter(Mandatory)][string]$Path)
    $resolved = (Resolve-Path -LiteralPath $Path -ErrorAction Stop).Path
    if ([IO.Path]::GetExtension($resolved).ToLowerInvariant() -ne '.t1os') {
        throw 'Select a T1OS update file ending in .t1os.'
    }
    Add-Type -AssemblyName System.IO.Compression
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($resolved)
    try {
        $entries = @($archive.Entries)
        $entryMap = @{}
        foreach ($entry in $entries) {
            if (
                [string]::IsNullOrWhiteSpace($entry.FullName) -or
                $entry.FullName.Contains('\') -or
                $entry.FullName.StartsWith('/') -or
                $entry.FullName -match '(^|/)\.\.?(?:/|$)' -or
                $entryMap.ContainsKey($entry.FullName)
            ) {
                throw "The update archive contains an unsafe or duplicate entry: $($entry.FullName)"
            }
            $entryMap[$entry.FullName] = $entry
        }
        if (-not $entryMap.ContainsKey('manifest.json')) {
            throw 'The update archive has no manifest.json.'
        }
        $manifestEntry = $entryMap['manifest.json']
        if ($manifestEntry.Length -gt 16MB) {
            throw 'The update manifest is unexpectedly large.'
        }
        $reader = [IO.StreamReader]::new(
            $manifestEntry.Open(),
            [Text.UTF8Encoding]::new($false),
            $true
        )
        try {
            $manifest = $reader.ReadToEnd() | ConvertFrom-Json -ErrorAction Stop
        }
        finally {
            $reader.Dispose()
        }
        if (
            [string]$manifest.format -cne 't1os-usb-update' -or
            [int]$manifest.format_version -ne 1 -or
            [string]$manifest.state -cne 'validated' -or
            [string]$manifest.from_version -notmatch '^[0-9]+(?:\.[0-9]+)*(?:[a-z]+)?$' -or
            [string]$manifest.to_version -notmatch '^[0-9]+(?:\.[0-9]+)*(?:[a-z]+)?$' -or
            [string]$manifest.from_version -ceq [string]$manifest.to_version -or
            [string]$manifest.version_path -cne 'the one/settings/t1osversion.txt' -or
            [string]$manifest.volume_label -cne "T1OS $($manifest.to_version)"
        ) {
            throw 'The selected file is not a supported validated T1OS USB update.'
        }
        if (
            $manifest.safety.user_account_required -ne $false -or
            $manifest.safety.preserve_user_accounts -ne $true -or
            $manifest.safety.preserve_user_data -ne $true -or
            $manifest.safety.exact_version_required -ne $true -or
            $manifest.safety.system_disk_allowed -ne $false
        ) {
            throw 'The update does not declare the required account and data preservation policy.'
        }

        $expectedEntries = [Collections.Generic.HashSet[string]]::new(
            [StringComparer]::Ordinal
        )
        $null = $expectedEntries.Add('manifest.json')
        $payloadEntryName = [string]$manifest.root.payload.entry
        if ($payloadEntryName -cne 'root-payload.tar') {
            throw 'The root payload entry is not canonical.'
        }
        $null = $expectedEntries.Add($payloadEntryName)
        if (
            [string]$manifest.modules.entry -cne 'modules.tar' -or
            [string]$manifest.modules.destination -cne 'the one/drivers/modules' -or
            $manifest.modules.case_sensitive_destination -isnot [bool] -or
            [string]$manifest.modules.kernel_release -notmatch '^[0-9A-Za-z][0-9A-Za-z._+-]{0,127}$'
        ) {
            throw 'The update module contract is malformed.'
        }
        $null = $expectedEntries.Add([string]$manifest.modules.entry)

        $seenRootPaths = [Collections.Generic.HashSet[string]]::new(
            [StringComparer]::Ordinal
        )
        $hasVersionMarker = $false
        foreach ($record in @($manifest.root.files)) {
            $relative = [string]$record.path
            if (
                -not (Test-SafeRelativePath -Path $relative) -or
                -not (Test-AllowedRootPath -Path $relative) -or
                -not $seenRootPaths.Add($relative) -or
                [string]$record.type -cnotin @('file', 'symlink') -or
                [string]$record.sha256 -notmatch '^[0-9a-f]{64}$'
            ) {
                throw "The root update record is unsafe or malformed: $relative"
            }
            if ([string]$record.type -ceq 'file' -and [long]$record.bytes -lt 0) {
                throw "The root update file length is invalid: $relative"
            }
            if (
                [string]$record.type -ceq 'symlink' -and
                ([string]::IsNullOrWhiteSpace([string]$record.target) -or
                 [IO.Path]::IsPathRooted([string]$record.target))
            ) {
                throw "The root update symlink is unsafe: $relative"
            }
            if ($relative -ceq [string]$manifest.version_path) {
                if ($record.commit_marker -ne $true) {
                    throw 'The T1OS version file is not marked as the transaction commit marker.'
                }
                $hasVersionMarker = $true
            }
        }
        foreach ($record in @($manifest.root.deletions)) {
            $relative = [string]$record.path
            if (
                -not (Test-SafeRelativePath -Path $relative) -or
                -not (Test-AllowedRootPath -Path $relative) -or
                -not $seenRootPaths.Add($relative)
            ) {
                throw "The root deletion record is unsafe or conflicts: $relative"
            }
        }
        if (-not $hasVersionMarker) {
            throw 'The update has no T1OS version commit marker.'
        }

        $efi = @($manifest.efi)
        if ($efi.Count -ne 2) {
            throw 'The update must contain one kernel and one initramfs EFI record.'
        }
        $expectedEfiPaths = @(
            'boot/vmlinuz-hardware',
            'boot/initramfs-hardware'
        )
        foreach ($record in $efi) {
            if (
                [string]$record.path -cnotin $expectedEfiPaths -or
                [string]$record.entry -cne "efi/$([IO.Path]::GetFileName([string]$record.path))" -or
                [string]$record.sha256 -notmatch '^[0-9a-f]{64}$' -or
                [long]$record.bytes -le 0
            ) {
                throw 'An EFI update record is malformed.'
            }
            $null = $expectedEntries.Add([string]$record.entry)
        }
        if (
            $entryMap.Count -ne $expectedEntries.Count -or
            @($entryMap.Keys | Where-Object { -not $expectedEntries.Contains($_) }).Count -ne 0
        ) {
            throw 'The update archive contains entries not declared by its manifest.'
        }
        $contentRecords = @(
            [pscustomobject]@{
                Entry = $payloadEntryName
                Bytes = [long]$manifest.root.payload.bytes
                Sha256 = [string]$manifest.root.payload.sha256
            }
            [pscustomobject]@{
                Entry = [string]$manifest.modules.entry
                Bytes = [long]$manifest.modules.bytes
                Sha256 = [string]$manifest.modules.sha256
            }
        ) + @($efi | ForEach-Object {
            [pscustomobject]@{
                Entry = [string]$_.entry
                Bytes = [long]$_.bytes
                Sha256 = [string]$_.sha256
            }
        })
        foreach ($record in $contentRecords) {
            if (
                -not $entryMap.ContainsKey($record.Entry) -or
                $entryMap[$record.Entry].Length -ne $record.Bytes -or
                $record.Sha256 -notmatch '^[0-9a-f]{64}$'
            ) {
                throw "The update payload metadata differs: $($record.Entry)"
            }
            $stream = $entryMap[$record.Entry].Open()
            try {
                $actualHash = Get-StreamSha256 -Stream $stream
            }
            finally {
                $stream.Dispose()
            }
            if ($actualHash -cne $record.Sha256) {
                throw "The update payload hash differs: $($record.Entry)"
            }
        }
        [pscustomobject]@{
            Path = $resolved
            Manifest = $manifest
            Bytes = (Get-Item -LiteralPath $resolved).Length
            Sha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $resolved).Hash.ToLowerInvariant()
        }
    }
    finally {
        $archive.Dispose()
    }
}

function Get-T1OSUsbTargets {
    $targets = @(
        Get-Volume -ErrorAction Stop |
            Where-Object { $_.DriveLetter -and $_.FileSystemType -eq 'NTFS' } |
            ForEach-Object {
                $candidateVolume = $_
                $letter = ([string]$candidateVolume.DriveLetter).ToUpperInvariant()
                $root = "$letter`:GARBAGE".Replace('GARBAGE', '\')
                $versionPath = Join-Path $root 'the one\settings\t1osversion.txt'
                if (-not (Test-Path -LiteralPath $versionPath -PathType Leaf)) {
                    return
                }
                try {
                    $partition = Get-Partition -DriveLetter $letter -ErrorAction Stop
                    $disk = $partition | Get-Disk -ErrorAction Stop
                    $version = (Get-Content -Raw -LiteralPath $versionPath).Trim()
                    if (
                        $disk.BusType -cne 'USB' -or
                        $disk.IsBoot -or
                        $disk.IsSystem -or
                        $disk.IsReadOnly -or
                        [string]$candidateVolume.HealthStatus -cne 'Healthy' -or
                        $version -notmatch '^[0-9]+(?:\.[0-9]+)*(?:[a-z]+)?$'
                    ) {
                        return
                    }
                    foreach ($required in @(
                        'boot',
                        'the one\build',
                        'the one\drivers\modules',
                        'the one\settings\runtime paths.json',
                        'autorun.inf'
                    )) {
                        if (-not (Test-Path -LiteralPath (Join-Path $root $required))) {
                            return
                        }
                    }
                    [pscustomobject]@{
                        diskNumber = [int]$disk.Number
                        serialNumber = ([string]$disk.SerialNumber).Trim()
                        model = ([string]$disk.FriendlyName).Trim()
                        driveLetter = $letter
                        label = ([string]$candidateVolume.FileSystemLabel).Trim()
                        version = $version
                        size = [long]$disk.Size
                        hasUser = Test-Path -LiteralPath (
                            Join-Path $root 'the one\settings\user.json'
                        ) -PathType Leaf
                    }
                }
                catch {
                    return
                }
            }
    )
    @($targets | Sort-Object diskNumber, driveLetter)
}

function Get-ExactTarget {
    param(
        [Parameter(Mandatory)][int]$Number,
        [Parameter(Mandatory)][string]$Serial,
        [Parameter(Mandatory)][string]$Version
    )
    $matches = @(Get-T1OSUsbTargets | Where-Object {
        $_.diskNumber -eq $Number -and
        $_.serialNumber -ceq $Serial -and
        $_.version -ceq $Version
    })
    if ($matches.Count -ne 1) {
        throw "The selected USB is no longer present with exact T1OS version $Version."
    }
    $matches[0]
}

function Get-ExistingUpdateItem {
    param([Parameter(Mandatory)][string]$LiteralPath)
    Get-Item -LiteralPath $LiteralPath -Force -ErrorAction SilentlyContinue
}

function Remove-UpdateItem {
    param([Parameter(Mandatory)][string]$LiteralPath)
    $item = Get-ExistingUpdateItem -LiteralPath $LiteralPath
    if (-not $item) {
        return
    }
    if ($item.Attributes -band [IO.FileAttributes]::ReadOnly) {
        $item.Attributes = $item.Attributes -band (-bnot [IO.FileAttributes]::ReadOnly)
    }
    Remove-Item -LiteralPath $LiteralPath -Recurse:$item.PSIsContainer -Force
}

function Get-TransactionPaths {
    param(
        [Parameter(Mandatory)][string]$Root,
        [Parameter(Mandatory)][string]$Token
    )
    if ($Token -notmatch '^[0-9a-f]{32}$') {
        throw 'The update transaction token is malformed.'
    }
    [pscustomobject]@{
        Stage = Join-Path $Root ".t1os-update-$Token.stage"
        Backup = Join-Path $Root ".t1os-update-$Token.backup"
        Journal = Join-Path $Root ".t1os-update-$Token.json"
    }
}

function Get-ManagedWindowsPath {
    param(
        [Parameter(Mandatory)][string]$Root,
        [Parameter(Mandatory)][string]$Relative
    )
    if (-not (Test-SafeRelativePath -Path $Relative)) {
        throw "The transaction received an unsafe path: $Relative"
    }
    Join-Path $Root $Relative.Replace('/', '\')
}

function Assert-SafeManagedParent {
    param(
        [Parameter(Mandatory)][string]$Root,
        [Parameter(Mandatory)][string]$Relative
    )
    $current = $Root
    $parts = $Relative.Split('/')
    for ($index = 0; $index -lt $parts.Count - 1; $index++) {
        $current = Join-Path $current $parts[$index]
        $item = Get-ExistingUpdateItem -LiteralPath $current
        if (-not $item) {
            continue
        }
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw "A managed path parent is a link and cannot be updated safely: $Relative"
        }
        if (-not $item.PSIsContainer) {
            throw "A managed path parent is not a directory: $Relative"
        }
    }
}

function Get-TextSha256 {
    param([Parameter(Mandatory)][string]$Value)
    [Convert]::ToHexString(
        [Security.Cryptography.SHA256]::HashData(
            [Text.Encoding]::UTF8.GetBytes($Value)
        )
    ).ToLowerInvariant()
}

function Assert-UpdateRecord {
    param(
        [Parameter(Mandatory)][string]$Root,
        [Parameter(Mandatory)]$Record
    )
    $relative = [string]$Record.path
    Assert-SafeManagedParent -Root $Root -Relative $relative
    $path = Get-ManagedWindowsPath -Root $Root -Relative $relative
    $item = Get-ExistingUpdateItem -LiteralPath $path
    if ([string]$Record.type -ceq 'file') {
        if (-not $item -or $item.PSIsContainer -or $item.LinkType) {
            throw "An updated file is absent or has the wrong type: $relative"
        }
        if ($item.Length -ne [long]$Record.bytes) {
            throw "An updated file has the wrong length: $relative"
        }
        $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLowerInvariant()
    }
    else {
        if (-not $item -or -not $item.LinkType) {
            throw "An updated link is absent: $relative"
        }
        $target = [string](@($item.Target) | Select-Object -First 1)
        if ($target -cne [string]$Record.target) {
            throw "An updated link target differs: $relative"
        }
        $actual = Get-TextSha256 -Value $target
    }
    if ($actual -cne [string]$Record.sha256) {
        throw "An updated system path has the wrong hash: $relative"
    }
}

function Save-TransactionJournal {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)]$Journal
    )
    [IO.File]::WriteAllText(
        $Path,
        (($Journal | ConvertTo-Json -Depth 8) + "`n"),
        [Text.UTF8Encoding]::new($false)
    )
}

function Move-ManagedPathToBackup {
    param(
        [Parameter(Mandatory)][string]$Root,
        [Parameter(Mandatory)][string]$Backup,
        [Parameter(Mandatory)][string]$Relative
    )
    Assert-SafeManagedParent -Root $Root -Relative $Relative
    $source = Get-ManagedWindowsPath -Root $Root -Relative $Relative
    $item = Get-ExistingUpdateItem -LiteralPath $source
    if (-not $item) {
        return $false
    }
    if ($item.Attributes -band [IO.FileAttributes]::ReadOnly) {
        $item.Attributes = $item.Attributes -band (-bnot [IO.FileAttributes]::ReadOnly)
    }
    $destination = Get-ManagedWindowsPath -Root $Backup -Relative $Relative
    $destinationParent = Split-Path -Path $destination -Parent
    New-Item -ItemType Directory -Path $destinationParent -Force | Out-Null
    if (Get-ExistingUpdateItem -LiteralPath $destination) {
        throw "A transaction backup already exists: $Relative"
    }
    Move-Item -LiteralPath $source -Destination $destination
    return $true
}

function Expand-T1OSPayload {
    param(
        [Parameter(Mandatory)][string]$Archive,
        [Parameter(Mandatory)][string]$Destination,
        [string[]]$AllowedFiles,
        [string]$AllowedTree
    )
    $listing = @(& tar.exe -tf $Archive 2>&1)
    if ($LASTEXITCODE -ne 0) {
        throw "The update tar inventory could not be read: $($listing -join ' ')"
    }
    $allowedSet = [Collections.Generic.HashSet[string]]::new(
        [StringComparer]::Ordinal
    )
    foreach ($allowed in @($AllowedFiles)) {
        $null = $allowedSet.Add($allowed)
    }
    foreach ($rawMember in $listing) {
        $member = ([string]$rawMember).Replace('\', '/').Trim()
        if ($member.StartsWith('./')) {
            $member = $member.Substring(2)
        }
        $member = $member.TrimEnd('/')
        if (-not $member) {
            continue
        }
        if (-not (Test-SafeRelativePath -Path $member)) {
            throw "The update tar contains an unsafe path: $member"
        }
        $allowed = $false
        if ($AllowedTree) {
            $allowed = (
                $member -ceq $AllowedTree -or
                $member.StartsWith("$AllowedTree/", [StringComparison]::Ordinal) -or
                $AllowedTree.StartsWith("$member/", [StringComparison]::Ordinal)
            )
        }
        else {
            $allowed = $allowedSet.Contains($member)
            if (-not $allowed) {
                foreach ($candidate in $allowedSet) {
                    if ($candidate.StartsWith("$member/", [StringComparison]::Ordinal)) {
                        $allowed = $true
                        break
                    }
                }
            }
        }
        if (-not $allowed) {
            throw "The update tar contains an undeclared path: $member"
        }
    }
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    $secondPass = @(& $archiveTool x $Archive `
        "-o$Destination" -y -snl 2>&1)
    if ($LASTEXITCODE -ne 0) {
        throw "The bundled archive engine could not extract the update: $($secondPass -join ' ')"
    }
}

function Assert-ModuleTree {
    param(
        [Parameter(Mandatory)][string]$Modules,
        [Parameter(Mandatory)][string]$KernelRelease
    )
    $manifestPath = Join-Path $Modules 'module-manifest.sha256'
    if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
        throw 'The updated module tree has no module-manifest.sha256.'
    }
    $seen = [Collections.Generic.HashSet[string]]::new(
        [StringComparer]::Ordinal
    )
    foreach ($line in Get-Content -LiteralPath $manifestPath) {
        if ($line -notmatch '^([0-9a-f]{64})  (.+)$') {
            throw 'The updated module content manifest is malformed.'
        }
        $expected = $Matches[1]
        $relative = $Matches[2].Replace('\', '/')
        if (-not (Test-SafeRelativePath -Path $relative) -or -not $seen.Add($relative)) {
            throw "The updated module manifest contains an unsafe or duplicate path: $relative"
        }
        $path = Get-ManagedWindowsPath -Root $Modules -Relative $relative
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
            throw "An updated kernel module file is missing: $relative"
        }
        $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLowerInvariant()
        if ($actual -cne $expected) {
            throw "An updated kernel module hash differs: $relative"
        }
    }
    if (-not (Test-Path -LiteralPath (
        Join-Path $Modules "$KernelRelease\modules.dep"
    ) -PathType Leaf)) {
        throw 'The matching kernel module dependency map is missing.'
    }
}

function Enable-CaseSensitiveDirectory {
    param([Parameter(Mandatory)][string]$Path)
    $result = @(& fsutil.exe file SetCaseSensitiveInfo $Path enable 2>&1)
    if ($LASTEXITCODE -ne 0) {
        throw (
            'Windows could not enable Linux filename semantics for the kernel ' +
            "module staging directory. Run USB Updater as administrator. $($result -join ' ')"
        )
    }
}

function Invoke-RootTransaction {
    param(
        [Parameter(Mandatory)]
        [ValidateSet('apply', 'commit', 'verify', 'rollback', 'cleanup')]
        [string]$Action,
        [Parameter(Mandatory)][string]$Root,
        [Parameter(Mandatory)][string]$BundleDirectory,
        [Parameter(Mandatory)][string]$Token,
        [Parameter(Mandatory)]$Manifest
    )
    $root = [IO.Path]::GetFullPath($Root)
    $paths = Get-TransactionPaths -Root $root -Token $Token
    $versionPath = [string]$Manifest.version_path
    $modulePath = [string]$Manifest.modules.destination

    if ($Action -ceq 'apply') {
        foreach ($reserved in @($paths.Stage, $paths.Backup, $paths.Journal)) {
            if (Get-ExistingUpdateItem -LiteralPath $reserved) {
                throw "An update transaction path already exists: $reserved"
            }
        }
        New-Item -ItemType Directory -Path $paths.Stage | Out-Null
        New-Item -ItemType Directory -Path $paths.Backup | Out-Null
        if ($Manifest.modules.case_sensitive_destination -eq $true) {
            Enable-CaseSensitiveDirectory -Path $paths.Stage
        }
        $rootFiles = @($Manifest.root.files | ForEach-Object { [string]$_.path })
        Expand-T1OSPayload `
            -Archive (Join-Path $BundleDirectory ([string]$Manifest.root.payload.entry)) `
            -Destination $paths.Stage `
            -AllowedFiles $rootFiles
        foreach ($record in @($Manifest.root.files)) {
            Assert-UpdateRecord -Root $paths.Stage -Record $record
        }
        Expand-T1OSPayload `
            -Archive (Join-Path $BundleDirectory ([string]$Manifest.modules.entry)) `
            -Destination $paths.Stage `
            -AllowedTree $modulePath
        $stagedModules = Get-ManagedWindowsPath -Root $paths.Stage -Relative $modulePath
        Assert-ModuleTree -Modules $stagedModules `
            -KernelRelease ([string]$Manifest.modules.kernel_release)

        $journal = [ordered]@{
            format = 't1os-usb-update-transaction'
            format_version = 1
            token = $Token
            files = [Collections.Generic.List[object]]::new()
            deletions = [Collections.Generic.List[object]]::new()
            modules = $null
            version = $null
            version_committed = $false
        }
        Save-TransactionJournal -Path $paths.Journal -Journal $journal
        foreach ($record in @($Manifest.root.files)) {
            $relative = [string]$record.path
            if ($relative -ceq $versionPath) {
                continue
            }
            $hadOld = Move-ManagedPathToBackup -Root $root `
                -Backup $paths.Backup -Relative $relative
            $operation = [pscustomobject]@{ path = $relative; had_old = $hadOld }
            $journal.files.Add($operation)
            Save-TransactionJournal -Path $paths.Journal -Journal $journal
            $source = Get-ManagedWindowsPath -Root $paths.Stage -Relative $relative
            $destination = Get-ManagedWindowsPath -Root $root -Relative $relative
            New-Item -ItemType Directory -Path (Split-Path $destination -Parent) `
                -Force | Out-Null
            Move-Item -LiteralPath $source -Destination $destination
        }
        foreach ($record in @($Manifest.root.deletions)) {
            $relative = [string]$record.path
            $hadOld = Move-ManagedPathToBackup -Root $root `
                -Backup $paths.Backup -Relative $relative
            $journal.deletions.Add([pscustomobject]@{
                path = $relative
                had_old = $hadOld
            })
            Save-TransactionJournal -Path $paths.Journal -Journal $journal
        }
        $hadOldModules = Move-ManagedPathToBackup -Root $root `
            -Backup $paths.Backup -Relative $modulePath
        $journal.modules = [pscustomobject]@{
            path = $modulePath
            had_old = $hadOldModules
        }
        Save-TransactionJournal -Path $paths.Journal -Journal $journal
        $installedModules = Get-ManagedWindowsPath -Root $root -Relative $modulePath
        New-Item -ItemType Directory -Path (Split-Path $installedModules -Parent) `
            -Force | Out-Null
        Move-Item -LiteralPath $stagedModules -Destination $installedModules
        return
    }

    if ($Action -ceq 'verify') {
        foreach ($record in @($Manifest.root.files)) {
            Assert-UpdateRecord -Root $root -Record $record
        }
        foreach ($record in @($Manifest.root.deletions)) {
            $relative = [string]$record.path
            $path = Get-ManagedWindowsPath -Root $root -Relative $relative
            if (Get-ExistingUpdateItem -LiteralPath $path) {
                throw "A removed system path remains after the update: $relative"
            }
        }
        Assert-ModuleTree `
            -Modules (Get-ManagedWindowsPath -Root $root -Relative $modulePath) `
            -KernelRelease ([string]$Manifest.modules.kernel_release)
        return
    }

    if ($Action -ceq 'cleanup') {
        foreach ($reserved in @($paths.Stage, $paths.Backup, $paths.Journal)) {
            Remove-UpdateItem -LiteralPath $reserved
        }
        return
    }

    if (-not (Test-Path -LiteralPath $paths.Journal -PathType Leaf)) {
        if ($Action -ceq 'rollback') {
            return
        }
        throw 'The root update transaction journal is missing.'
    }
    $journal = Get-Content -Raw -LiteralPath $paths.Journal |
        ConvertFrom-Json -ErrorAction Stop
    if (
        [string]$journal.format -cne 't1os-usb-update-transaction' -or
        [string]$journal.token -cne $Token
    ) {
        throw 'The root update transaction journal is malformed.'
    }

    if ($Action -ceq 'commit') {
        $record = @($Manifest.root.files | Where-Object {
            [string]$_.path -ceq $versionPath
        })
        if ($record.Count -ne 1) {
            throw 'The staged update has no unique version commit marker.'
        }
        $hadOld = Move-ManagedPathToBackup -Root $root `
            -Backup $paths.Backup -Relative $versionPath
        $journal.version = [pscustomobject]@{
            path = $versionPath
            had_old = $hadOld
        }
        $journal.version_committed = $true
        Save-TransactionJournal -Path $paths.Journal -Journal $journal
        $source = Get-ManagedWindowsPath -Root $paths.Stage -Relative $versionPath
        $destination = Get-ManagedWindowsPath -Root $root -Relative $versionPath
        New-Item -ItemType Directory -Path (Split-Path $destination -Parent) `
            -Force | Out-Null
        Move-Item -LiteralPath $source -Destination $destination
        Assert-UpdateRecord -Root $root -Record $record[0]
        return
    }

    $operations = [Collections.Generic.List[object]]::new()
    if ($journal.version_committed -and $journal.version) {
        $operations.Add($journal.version)
    }
    if ($journal.modules) {
        $operations.Add($journal.modules)
    }
    $deletionOperations = @($journal.deletions)
    for ($index = $deletionOperations.Count - 1; $index -ge 0; $index--) {
        $operations.Add($deletionOperations[$index])
    }
    $fileOperations = @($journal.files)
    for ($index = $fileOperations.Count - 1; $index -ge 0; $index--) {
        $operations.Add($fileOperations[$index])
    }
    foreach ($operation in $operations) {
        $relative = [string]$operation.path
        $destination = Get-ManagedWindowsPath -Root $root -Relative $relative
        Remove-UpdateItem -LiteralPath $destination
        if ($operation.had_old) {
            $source = Get-ManagedWindowsPath -Root $paths.Backup -Relative $relative
            if (-not (Get-ExistingUpdateItem -LiteralPath $source)) {
                throw "A required rollback backup is missing: $relative"
            }
            New-Item -ItemType Directory -Path (Split-Path $destination -Parent) `
                -Force | Out-Null
            Move-Item -LiteralPath $source -Destination $destination
        }
    }
}

function Expand-VerifiedBundle {
    param(
        [Parameter(Mandatory)]$Bundle,
        [Parameter(Mandatory)][string]$Destination
    )
    [IO.Compression.ZipFile]::ExtractToDirectory($Bundle.Path, $Destination)
    $manifestCopy = Join-Path $Destination 'manifest.json'
    $copy = Get-Content -Raw -LiteralPath $manifestCopy | ConvertFrom-Json -ErrorAction Stop
    if (
        [string]$copy.format -cne 't1os-usb-update' -or
        [string]$copy.from_version -cne [string]$Bundle.Manifest.from_version -or
        [string]$copy.to_version -cne [string]$Bundle.Manifest.to_version
    ) {
        throw 'The extracted update manifest differs from the validated manifest.'
    }
}

function Get-EfiPartition {
    param([Parameter(Mandatory)][int]$Number)
    $efi = @(Get-Partition -DiskNumber $Number -ErrorAction Stop | Where-Object {
        $_.GptType -eq '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'
    })
    if ($efi.Count -ne 1) {
        throw 'The selected T1OS USB does not have exactly one EFI system partition.'
    }
    $efi[0]
}

if ($PSCmdlet.ParameterSetName -eq 'List') {
    Write-Json ([ordered]@{
        product = $productName
        targets = @(Get-T1OSUsbTargets)
    })
    exit 0
}

$bundle = Get-T1OSUpdateBundle -Path $BundlePath
if ($PSCmdlet.ParameterSetName -eq 'Inspect') {
    Write-Json ([ordered]@{
        path = $bundle.Path
        bytes = $bundle.Bytes
        sha256 = $bundle.Sha256
        fromVersion = [string]$bundle.Manifest.from_version
        toVersion = [string]$bundle.Manifest.to_version
        changedFiles = @($bundle.Manifest.root.files).Count
        deletedFiles = @($bundle.Manifest.root.deletions).Count
        kernelRelease = [string]$bundle.Manifest.modules.kernel_release
        userAccountRequired = $false
    })
    exit 0
}

if (-not (Test-Path -LiteralPath $archiveTool -PathType Leaf)) {
    throw "The bundled USB update archive engine is missing: $archiveTool"
}

if ($PSCmdlet.ParameterSetName -eq 'Test') {
    $resolvedTestRoot = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $TestRoot).Path)
    $allowedTestPrefix = [IO.Path]::GetFullPath((
        Join-Path ([IO.Path]::GetTempPath()) 'T1OS USB Updater Tests'
    )).TrimEnd('\') + '\'
    if (-not $resolvedTestRoot.StartsWith(
        $allowedTestPrefix,
        [StringComparison]::OrdinalIgnoreCase
    )) {
        throw 'The internal transaction test root must be inside the updater test directory.'
    }
    $testToken = [guid]::NewGuid().ToString('N')
    $testBundleDirectory = Join-Path (
        [IO.Path]::GetTempPath()
    ) "T1OS USB Updater Test Bundle\$testToken"
    New-Item -ItemType Directory -Path $testBundleDirectory -Force | Out-Null
    try {
        Expand-VerifiedBundle -Bundle $bundle -Destination $testBundleDirectory
        Invoke-RootTransaction -Action apply -Root $resolvedTestRoot `
            -BundleDirectory $testBundleDirectory -Token $testToken `
            -Manifest $bundle.Manifest
        Invoke-RootTransaction -Action commit -Root $resolvedTestRoot `
            -BundleDirectory $testBundleDirectory -Token $testToken `
            -Manifest $bundle.Manifest
        Invoke-RootTransaction -Action verify -Root $resolvedTestRoot `
            -BundleDirectory $testBundleDirectory -Token $testToken `
            -Manifest $bundle.Manifest
        Invoke-RootTransaction -Action rollback -Root $resolvedTestRoot `
            -BundleDirectory $testBundleDirectory -Token $testToken `
            -Manifest $bundle.Manifest
        Invoke-RootTransaction -Action cleanup -Root $resolvedTestRoot `
            -BundleDirectory $testBundleDirectory -Token $testToken `
            -Manifest $bundle.Manifest
        Write-Json ([ordered]@{
            type = 'test-complete'
            transaction = 'apply-commit-verify-rollback'
            root = $resolvedTestRoot
        })
    }
    catch {
        try {
            Invoke-RootTransaction -Action rollback -Root $resolvedTestRoot `
                -BundleDirectory $testBundleDirectory -Token $testToken `
                -Manifest $bundle.Manifest
        }
        catch {}
        throw
    }
    finally {
        $resolvedBundleDirectory = [IO.Path]::GetFullPath($testBundleDirectory)
        $allowedBundlePrefix = [IO.Path]::GetFullPath((
            Join-Path ([IO.Path]::GetTempPath()) 'T1OS USB Updater Test Bundle'
        )).TrimEnd('\') + '\'
        if (
            $resolvedBundleDirectory.StartsWith(
                $allowedBundlePrefix,
                [StringComparison]::OrdinalIgnoreCase
            ) -and
            (Test-Path -LiteralPath $resolvedBundleDirectory)
        ) {
            Remove-Item -LiteralPath $resolvedBundleDirectory -Recurse -Force
        }
    }
    exit 0
}

$target = Get-ExactTarget -Number $DiskNumber -Serial $SerialNumber `
    -Version ([string]$bundle.Manifest.from_version)
$driveLetter = [string]$target.driveLetter
$oldLabel = [string]$target.label
$token = [guid]::NewGuid().ToString('N')
$temporaryParent = Join-Path ([IO.Path]::GetTempPath()) 'T1OS USB Updater'
$temporaryRoot = Join-Path $temporaryParent $token
$expectedTemporaryPrefix = [IO.Path]::GetFullPath($temporaryParent).TrimEnd('\') + '\'
$temporaryRoot = [IO.Path]::GetFullPath($temporaryRoot)
if (-not $temporaryRoot.StartsWith($expectedTemporaryPrefix, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Refusing an unexpected updater temporary path.'
}
New-Item -ItemType Directory -Path $temporaryRoot -Force | Out-Null

$efiAccessPath = $null
$efiBackups = [Collections.Generic.List[object]]::new()
$rootApplied = $false
$versionCommitted = $false
$labelChanged = $false
try {
    Write-ProgressEvent 5 'validated the update file and exact USB version'
    Expand-VerifiedBundle -Bundle $bundle -Destination $temporaryRoot
    Write-ProgressEvent 12 'verified and unpacked the content-hashed update payload'

    # Revalidate physical identity and version immediately before the first write.
    $target = Get-ExactTarget -Number $DiskNumber -Serial $SerialNumber `
        -Version ([string]$bundle.Manifest.from_version)
    $rootApplied = $true
    Invoke-RootTransaction -Action apply -Root "$driveLetter`:\" `
        -BundleDirectory $temporaryRoot -Token $token `
        -Manifest $bundle.Manifest
    Write-ProgressEvent 64 'installed changed system files and matching kernel modules'

    $efiPartition = Get-EfiPartition -Number $DiskNumber
    $availableLetter = @('Z', 'Y', 'X', 'W', 'V', 'U') | Where-Object {
        -not (Test-Path -LiteralPath "$_`:\")
    } | Select-Object -First 1
    if (-not $availableLetter) {
        throw 'No temporary drive letter is available for the T1OS EFI partition.'
    }
    $efiAccessPath = "$availableLetter`:GARBAGE".Replace('GARBAGE', '\')
    Add-PartitionAccessPath -DiskNumber $DiskNumber `
        -PartitionNumber $efiPartition.PartitionNumber `
        -AccessPath $efiAccessPath -ErrorAction Stop
    $efiBoot = Join-Path $efiAccessPath 'boot'
    if (-not (Test-Path -LiteralPath $efiBoot -PathType Container)) {
        throw 'The mounted T1OS EFI partition has no boot directory.'
    }
    foreach ($record in @($bundle.Manifest.efi)) {
        $name = [IO.Path]::GetFileName([string]$record.path)
        $source = Join-Path $temporaryRoot ([string]$record.entry).Replace('/', '\')
        $destination = Join-Path $efiBoot $name
        $temporary = Join-Path $efiBoot ".$name.t1os-$token.stage"
        $backupPath = Join-Path $efiBoot ".$name.t1os-$token.backup"
        Copy-Item -LiteralPath $source -Destination $temporary
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $temporary).Hash.ToLowerInvariant() -cne [string]$record.sha256) {
            throw "The staged EFI file hash differs: $name"
        }
        $hadOld = Test-Path -LiteralPath $destination -PathType Leaf
        if ($hadOld) {
            Move-Item -LiteralPath $destination -Destination $backupPath
        }
        Move-Item -LiteralPath $temporary -Destination $destination
        $efiBackups.Add([pscustomobject]@{
            Destination = $destination
            Backup = $backupPath
            HadOld = $hadOld
        })
    }
    foreach ($record in @($bundle.Manifest.efi)) {
        $destination = Join-Path $efiBoot ([IO.Path]::GetFileName([string]$record.path))
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $destination).Hash.ToLowerInvariant() -cne [string]$record.sha256) {
            throw "The installed EFI file hash differs: $($record.path)"
        }
    }
    Write-ProgressEvent 82 'installed the rebuilt kernel and initramfs on EFI'

    Set-Volume -DriveLetter $driveLetter `
        -NewFileSystemLabel ([string]$bundle.Manifest.volume_label) -ErrorAction Stop
    $labelChanged = $true
    Invoke-RootTransaction -Action commit -Root "$driveLetter`:\" `
        -BundleDirectory $temporaryRoot -Token $token `
        -Manifest $bundle.Manifest
    $versionCommitted = $true
    Write-ProgressEvent 92 "committed T1OS version $($bundle.Manifest.to_version)"

    Invoke-RootTransaction -Action verify -Root "$driveLetter`:\" `
        -BundleDirectory $temporaryRoot -Token $token `
        -Manifest $bundle.Manifest
    foreach ($record in @($bundle.Manifest.efi)) {
        $destination = Join-Path $efiBoot ([IO.Path]::GetFileName([string]$record.path))
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $destination).Hash.ToLowerInvariant() -cne [string]$record.sha256) {
            throw "Final EFI verification failed: $($record.path)"
        }
    }
    $finalVersion = (Get-Content -Raw -LiteralPath (
        "$driveLetter`:\the one\settings\t1osversion.txt"
    )).Trim()
    if ($finalVersion -cne [string]$bundle.Manifest.to_version) {
        throw 'The final USB version marker differs from the update version.'
    }
    $finalLabel = [string](
        Get-Volume -DriveLetter $driveLetter -ErrorAction Stop
    ).FileSystemLabel
    if ($finalLabel -cne [string]$bundle.Manifest.volume_label) {
        throw 'The final Windows USB volume name differs from the update version.'
    }
    # Cleanup happens only after every committed byte has passed final
    # verification.  A stale rollback file is not grounds to undo an otherwise
    # complete update, so cleanup failures are reported as non-fatal warnings.
    $cleanupWarnings = [Collections.Generic.List[string]]::new()
    try {
        Invoke-RootTransaction -Action cleanup -Root "$driveLetter`:\" `
            -BundleDirectory $temporaryRoot -Token $token `
            -Manifest $bundle.Manifest
    }
    catch {
        $cleanupWarnings.Add('root rollback files could not all be removed')
    }
    foreach ($entry in $efiBackups) {
        try {
            if (Test-Path -LiteralPath $entry.Backup) {
                Remove-Item -LiteralPath $entry.Backup -Force
            }
        }
        catch {
            $cleanupWarnings.Add("EFI rollback file remains: $($entry.Backup)")
        }
    }
    Write-ProgressEvent 100 'the USB update is complete and verified'
    Write-Json ([ordered]@{
        type = 'complete'
        diskNumber = $DiskNumber
        driveLetter = $driveLetter
        fromVersion = [string]$bundle.Manifest.from_version
        toVersion = [string]$bundle.Manifest.to_version
        bundleSha256 = $bundle.Sha256
        warnings = @($cleanupWarnings)
    })
}
catch {
    $failure = $_
    for ($index = $efiBackups.Count - 1; $index -ge 0; $index--) {
        $entry = $efiBackups[$index]
        try {
            if (Test-Path -LiteralPath $entry.Destination) {
                Remove-Item -LiteralPath $entry.Destination -Force
            }
            if ($entry.HadOld -and (Test-Path -LiteralPath $entry.Backup)) {
                Move-Item -LiteralPath $entry.Backup -Destination $entry.Destination
            }
        }
        catch {}
    }
    if ($rootApplied -or $versionCommitted) {
        try {
            Invoke-RootTransaction -Action rollback -Root "$driveLetter`:\" `
                -BundleDirectory $temporaryRoot -Token $token `
                -Manifest $bundle.Manifest
            Invoke-RootTransaction -Action cleanup -Root "$driveLetter`:\" `
                -BundleDirectory $temporaryRoot -Token $token `
                -Manifest $bundle.Manifest
        }
        catch {}
    }
    if ($labelChanged) {
        try {
            Set-Volume -DriveLetter $driveLetter -NewFileSystemLabel $oldLabel `
                -ErrorAction Stop
        }
        catch {}
    }
    throw $failure
}
finally {
    if ($efiAccessPath) {
        Remove-PartitionAccessPath -DiskNumber $DiskNumber `
            -PartitionNumber $efiPartition.PartitionNumber `
            -AccessPath $efiAccessPath -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $temporaryRoot) {
        $resolvedTemporary = [IO.Path]::GetFullPath($temporaryRoot)
        if ($resolvedTemporary.StartsWith($expectedTemporaryPrefix, [StringComparison]::OrdinalIgnoreCase)) {
            Remove-Item -LiteralPath $resolvedTemporary -Recurse -Force
        }
    }
}
