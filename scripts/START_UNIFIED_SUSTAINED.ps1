<#
.SYNOPSIS
Unified controlled launcher for BTC/ETH 2-hour pilot or 24-hour sustained public REST collection.
Binds the Ed25519-signed release manifest, sets bundled IANA timezone path, and prints Step10/Step12 viewer commands.
#>
[CmdletBinding(DefaultParameterSetName='Start')]
param(
    [Parameter(Mandatory, ParameterSetName='Start')]
    [ValidatePattern('^[A-Za-z0-9_.-]{6,64}$')]
    [string]$ApprovalReference,

    [Parameter(ParameterSetName='Start')]
    [ValidateSet('Pilot2H', 'Sustained24H')]
    [string]$Mode = 'Pilot2H',

    [Parameter(ParameterSetName='Start')]
    [ValidateSet('HiddenProcess', 'Task')]
    [string]$LaunchMode = 'HiddenProcess',

    [Parameter(ParameterSetName='Start')]
    [string]$ManifestPath = '',

    [Parameter(Mandatory, ParameterSetName='Stop')]
    [ValidatePattern('^[0-9a-f]{32}$')]
    [string]$StopGrant
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repo = $PSScriptRoot
$workspace = Split-Path -Parent $repo
$runtime = Join-Path $workspace 'MS_REST_LIVE_RUNTIME'
$grants = Join-Path $runtime 'grants'
if ([string]::IsNullOrWhiteSpace($ManifestPath)) {
    $ManifestPath = Join-Path $workspace 'MS_UNIFIED_P0_20261205\RELEASE_MANIFEST_P1_READY.json'
}
$p0Exe = Join-Path $workspace 'MS_UNIFIED_P0_20261205\bin\MillenniumShieldCommandCenter.exe'

if ($PSCmdlet.ParameterSetName -eq 'Stop') {
    $grant = Get-Content -Raw -LiteralPath (Join-Path $grants "$StopGrant.json") | ConvertFrom-Json
    if ($grant.grant_id -ne $StopGrant -or $grant.run_scope -ne 'sustained') {
        throw 'SUSTAINED_GRANT_REQUIRED'
    }
    $run = Join-Path (Join-Path $runtime 'captures') $StopGrant
    if (Test-Path -LiteralPath $run -PathType Container) {
        $stop = [IO.File]::Open((Join-Path $run 'stop.requested'), [IO.FileMode]::OpenOrCreate)
        $stop.Dispose()
    }
    $cancel = [IO.File]::Open((Join-Path $grants "$StopGrant.cancelled"), [IO.FileMode]::OpenOrCreate)
    $cancel.Dispose()
    $task = Get-ScheduledTask -TaskName "MillenniumShield-Unified-$StopGrant" -ErrorAction SilentlyContinue
    if ($task) { $task | Disable-ScheduledTask | Out-Null }
    Write-Output "SUSTAINED_STOP_REQUESTED $StopGrant"
    return
}

foreach ($flag in 'CODEX_PRIMARY_RUNTIME_ROOT','CODEX_NETWORK_PROXY_ACTIVE','CODEX_SANDBOX_NETWORK_DISABLED',
    'HTTPS_PROXY','https_proxy','ALL_PROXY','all_proxy','HTTP_PROXY','http_proxy') {
    if ($null -ne [Environment]::GetEnvironmentVariable($flag, 'Process')) {
        throw "ORDINARY_WINDOWS_POWERSHELL_REQUIRED ($flag)"
    }
}

if (!(Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
    throw "RELEASE_MANIFEST_NOT_FOUND: $ManifestPath"
}

$python = Join-Path $env:USERPROFILE '.vfox\sdks\python\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    $python = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
}

$minutes = if ($Mode -eq 'Pilot2H') { 120 } else { 1440 }
$maxGets = if ($Mode -eq 'Pilot2H') { 1500 } else { 12500 }

$env:PYTHONTZPATH = Join-Path $repo 'development\collectors\rest_timezone'

if ($LaunchMode -eq 'Task') {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $principal = New-ScheduledTaskPrincipal -UserId $identity -LogonType Interactive -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
        -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
        -ExecutionTimeLimit (New-TimeSpan -Minutes ($minutes + 10)) `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
}

Push-Location -LiteralPath $repo
try {
    $reply = @(& $python -E -s -B -X utf8 -m development.assembly.integrated_rest_run `
        --authorize-live $ApprovalReference `
        --minutes $minutes --max-gets $maxGets `
        --scope sustained --probe-policy per-track `
        --release-manifest $ManifestPath)
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}

if ($code -ne 0 -or ($reply -join [Environment]::NewLine) -notmatch '^LIVE_GRANT_ISSUED ([0-9a-f]{32}) ') {
    throw ($reply -join [Environment]::NewLine)
}
$grantId = $Matches[1]
$name = "MillenniumShield-Unified-$grantId"
$arguments = "-E -s -B -X utf8 -m development.assembly.integrated_rest_run --background-live $grantId"

try {
    if ($LaunchMode -eq 'Task') {
        $action = New-ScheduledTaskAction -Execute $python -WorkingDirectory $repo -Argument $arguments
        Register-ScheduledTask -TaskName $name -Action $action -Principal $principal -Settings $settings | Out-Null
        Start-ScheduledTask -TaskName $name
    } else {
        $logs = Join-Path $runtime 'background-starts'
        [void][IO.Directory]::CreateDirectory($logs)
        Start-Process -FilePath $python -WorkingDirectory $repo -ArgumentList $arguments -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $logs "$grantId.stdout.log") `
            -RedirectStandardError (Join-Path $logs "$grantId.stderr.log")
    }
} catch {
    $cancel = [IO.File]::Open((Join-Path $grants "$grantId.cancelled"), [IO.FileMode]::OpenOrCreate)
    $cancel.Dispose()
    throw
}

$captureDir = Join-Path (Join-Path $runtime 'captures') $grantId
$feedDir = Join-Path (Join-Path $runtime 'feeds') $grantId

Write-Output "UNIFIED_SUSTAINED_SUBMITTED $Mode $LaunchMode $grantId"
Write-Output "Capture Dir : $captureDir"
Write-Output "Feed Dir    : $feedDir"
Write-Output ''
Write-Output '--- Optional Read-Only Step12 Command Center ---'
Write-Output "& `"$p0Exe`" --repo `"$repo`" --python `"$python`" --state `"$feedDir`" --live-rest"
Write-Output '--- Optional Read-Only Step10 Alert Monitor ---'
Write-Output "& `"$python`" -E -s -B -X utf8 -m development.step10.rest_alert_monitor --live-run `"$captureDir`""
Write-Output '--- Stop Command ---'
Write-Output "& `"$PSScriptRoot\START_UNIFIED_SUSTAINED.ps1`" -StopGrant $grantId"
