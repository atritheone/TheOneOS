[CmdletBinding()]
param(
    [ValidateSet('All', 'VirtualBox', 'VMware')]
    [string]$Platform = 'All'
)

$incrementalTestBootstrap = Join-Path $PSScriptRoot '..\incremental test.ps1'
if (Test-Path -LiteralPath $incrementalTestBootstrap -PathType Leaf) {
    . $incrementalTestBootstrap
    if (Invoke-T1OSIncrementalTestGuard -ScriptPath $PSCommandPath -BoundParameters $PSBoundParameters -UnboundArguments $args) { return }
}
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$targets = if ($Platform -eq 'All') {
    @('VirtualBox', 'VMware')
}
else {
    @($Platform)
}

foreach ($target in $targets) {
    $runScript = if ($target -eq 'VirtualBox') {
        Join-Path $PSScriptRoot '..\vm\run vbox.ps1'
    }
    else {
        Join-Path $PSScriptRoot '..\vm\run vmware.ps1'
    }

    Write-Host "validating the $target VM setup..."
    & pwsh -NoLogo -NoProfile -NonInteractive -File $runScript -ValidateOnly
    if ($LASTEXITCODE -ne 0) {
        throw "$target VM setup validation failed with exit code $LASTEXITCODE."
    }

    if ($target -eq 'VirtualBox') {
        $builder = Get-Content -LiteralPath (
            Join-Path $projectRoot 'scripts\vm\build and run vbox.ps1'
        ) -Raw
        if ($builder -notmatch "(?s)'storagectl'.*?'--controller', 'IntelAhci'.*?'--portcount', '2'") {
            throw 'The VirtualBox SATA controller does not have an exact two-port contract.'
        }

        $kernelBuilder = Get-Content -LiteralPath (
            Join-Path $projectRoot 'scripts\build\build graphics kernel.ps1'
        ) -Raw
        foreach ($disabled in @('FB_UVESA', 'FB_VESA')) {
            if (-not $kernelBuilder.Contains("--disable $disabled")) {
                throw "The VirtualBox kernel still enables noisy unused $disabled support."
            }
        }

        $vmwgfxPatch = Get-Content -LiteralPath (
            Join-Path $projectRoot 'resource\patches\vmsvga video\kernel\apply_vmsvga_video.py'
        ) -Raw
        foreach ($contract in @(
            'vmwgfx supported VirtualBox hypervisor identity',
            'vmwgfx quiet VirtualBox message-channel rejection',
            'vmwgfx quiet VirtualBox host logging',
            'vmwgfx quiet VirtualBox GuestInfo probe',
            'pinctrl quiet disabled debugfs policy'
        )) {
            if (-not $vmwgfxPatch.Contains($contract)) {
                throw "The VirtualBox vmwgfx patch is missing $contract."
            }
        }

        $runtimeBuilder = Get-Content -LiteralPath (
            Join-Path $projectRoot 'scripts\vm\build virtualbox runtime.ps1'
        ) -Raw
        if (
            $runtimeBuilder -notmatch 'for \(i = 0; i < VMW_CONTROL_DEVICE_MINOR_START; i\+\+\)' -or
            $runtimeBuilder -notmatch 'drivers/nodes/dri/card%u' -or
            -not $runtimeBuilder.Contains('initial host display is pending; waiting for enabled monitor zero')
        ) {
            throw 'VBoxDRMClient is not bound to the primary KMS node for display-layout delivery.'
        }
    }
}

Write-Host 'all requested T1OS VM setups are ready.'
exit 0
