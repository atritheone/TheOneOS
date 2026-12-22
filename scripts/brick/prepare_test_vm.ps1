# Build a uniquely named test template with lower active polling latency.
# The original test agent, allowed actions, identity checks and launch paths are unchanged.
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^study-[a-f0-9]{10}$')]
    [string]$TemplateSuffix,
    [switch]$WithoutPythonIndex,
    [switch]$Burst
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$builder = Join-Path $root 'scripts\vm\prepare vm test vbox.ps1'
$worker = Join-Path $root 'source\software\virtualbox\guestadditions.py'
$code = [IO.File]::ReadAllText($builder)
$guest = [IO.File]::ReadAllText($worker)
$pathLine = '$guestAdditions = Join-Path $projectRoot ''source\software\virtualbox\guestadditions.py'''
$function = 'def testagentworker():'
$delay = '            time.sleep(0.05 if processed else 0.15)'
if ($code.Split([string[]]@($pathLine), [StringSplitOptions]::None).Count -ne 2 -or
    $guest.Split([string[]]@($delay), [StringSplitOptions]::None).Count -ne 2 -or
    $guest.Split([string[]]@($function), [StringSplitOptions]::None).Count -ne 2 -or
    $guest.IndexOf($delay) -lt $guest.IndexOf($function)) {
    throw 'Test agent or preparation script has changed. Review the experimental polling adapter.'
}
$updated = @'
            # Avoid waiting an entire idle interval between successive JSONL frames.
            if processed:
                active_until = time.monotonic() + 0.25
            time.sleep(0.004 if time.monotonic() < active_until else 0.15)
'@
if ($Burst) {
    $updated = @'
            # One immediate rescan, then a short window with a faster poll.
            # Back off twice so an idle guest never spins on shared storage.
            now = time.monotonic()
            if processed:
                active_until = now + 0.25
                continue
            left = active_until - now
            time.sleep(0.001 if left > 0.225 else 0.008 if left > 0 else 0.15)
'@
}
$guest = $guest.Replace($function, ($function + [char]10 + '    active_until = 0.0')).Replace($delay, $updated)
# Keep the checksum-bound input out of automatic Python formatters. The builder
# copies its bytes to the normal guestadditions.py name inside the test image.
$code = $code.Replace($pathLine, '$guestAdditions = Join-Path $PSScriptRoot (''.'' + $TemplateSuffix + ''.py.in'')')
# The two files sit at the same depth as scripts/vm so the original builder
# resolves the same project root, fixtures, registration and signing inputs.
$prepared = Join-Path $PSScriptRoot ('.' + $TemplateSuffix + '.ps1')
$variant = Join-Path $PSScriptRoot ('.' + $TemplateSuffix + '.py.in')
$owned = [Collections.Generic.List[string]]::new()
try {
    foreach ($pair in @(@($variant, $guest), @($prepared, $code))) {
        $stream = [IO.File]::Open($pair[0], [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
        $owned.Add($pair[0])
        try {
            $bytes = [Text.UTF8Encoding]::new($false).GetBytes($pair[1])
            $stream.Write($bytes, 0, $bytes.Length)
        } finally {
            $stream.Dispose()
        }
    }
    $options = @('-TemplateSuffix', $TemplateSuffix)
    if ($WithoutPythonIndex) { $options += '-WithoutPythonIndex' }
    & pwsh -NoLogo -NoProfile -NonInteractive -File $prepared @options
    if ($LASTEXITCODE -ne 0) { throw 'Test template preparation failed.' }
} finally {
    foreach ($file in $owned) { Remove-Item -LiteralPath $file -Force }
}
