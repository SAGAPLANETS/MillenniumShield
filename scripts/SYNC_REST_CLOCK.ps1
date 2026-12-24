# Check the Windows clock, or explicitly resync using the existing Windows Time source.
[CmdletBinding()]
param([switch]$Measure, [switch]$Sync, [switch]$StepOnce, [switch]$CheckSources)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$w32tm = Join-Path $env:SystemRoot 'System32\w32tm.exe'

if (@($Measure.IsPresent, $Sync.IsPresent, $StepOnce.IsPresent, $CheckSources.IsPresent).Where({ $_ }).Count -gt 1) {
    throw 'Choose -Measure, -Sync, -StepOnce or -CheckSources.'
}
if (-not ($Measure -or $Sync -or $StepOnce -or $CheckSources)) {
    $service = Get-Service -Name W32Time
    $service | Format-Table Name, Status, StartType -AutoSize
    Get-WinEvent -FilterHashtable @{
        LogName = 'System'
        ProviderName = 'Microsoft-Windows-Time-Service'
        Id = 35, 37
    } -MaxEvents 2 | Format-List TimeCreated, Id, Message
    return
}

foreach ($name in 'CODEX_SANDBOX_NETWORK_DISABLED', 'CODEX_PRIMARY_RUNTIME_ROOT', 'CODEX_NETWORK_PROXY_ACTIVE') {
    if ([Environment]::GetEnvironmentVariable($name, 'Process') -ne $null) {
        throw 'Open ordinary Windows PowerShell for measurement. Administrator is needed for -Sync or -StepOnce.'
    }
}

$workspace = Split-Path -Parent $PSScriptRoot
$logRoot = Join-Path $workspace 'REST_CLOCK_CHECKS'
$logName = 'measurement-' + [Guid]::NewGuid().ToString('N') + '.log'
[void][IO.Directory]::CreateDirectory($logRoot)
$logPath = Join-Path $logRoot $logName

function Write-ClockLog {
    param([string]$Line)
    Add-Content -LiteralPath $logPath -Value $Line -Encoding UTF8
    Write-Host $Line
}

function Measure-Offset {
    param([string]$Label, [string]$reference)
    if (-not $reference) {
        $settings = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Services\W32Time\Parameters'
        if ($settings.Type -ne 'NTP') { throw 'This command requires the configured NTP reference.' }
        $peers = @($settings.NtpServer -split '\s+' | Where-Object { $_ })
        if ($peers.Count -ne 1) { throw 'A single configured NTP reference is required.' }
        $reference = ($peers[0] -split ',')[0]
    }
    if ($reference -notmatch '^[A-Za-z0-9][A-Za-z0-9.-]+$') { throw 'Invalid configured NTP reference.' }
    Write-ClockLog "$Label reference=$reference utc=$([DateTimeOffset]::UtcNow.ToString('o'))"
    $lines = @(& $w32tm /stripchart "/computer:$reference" /dataonly /samples:5 /period:1)
    $code = $LASTEXITCODE
    foreach ($line in $lines) { Write-ClockLog ([string]$line) }
    $samples = @(
        foreach ($line in $lines) {
            if ($line -match '([+-][0-9]+[.,][0-9]+)s\s*$') {
                [double]::Parse(($Matches[1] -replace ',', '.'), [Globalization.CultureInfo]::InvariantCulture)
            }
        }
    ) | Sort-Object
    $samples = @($samples | Where-Object { $null -ne $_ })
    if ($code -ne 0 -or ($lines -join "`n") -match '\b198\.(18|19)\.' -or $samples.Count -lt 3) {
        throw "CLOCK_REFERENCE_UNREACHABLE_OR_UNQUALIFIED | $logPath"
    }
    $middle = [int][Math]::Floor($samples.Count / 2)
    $median = if (($samples.Count % 2) -eq 1) { $samples[$middle] } else { ($samples[$middle-1] + $samples[$middle])/2 }
    $spread = $samples[-1] - $samples[0]
    Write-ClockLog "$Label samples=$($samples.Count) median_seconds=$median spread_seconds=$spread"
    if ($spread -gt .100) { throw "CLOCK_REFERENCE_SAMPLES_UNSTABLE | $logPath" }
    return [double]$median
}

function Invoke-TimeCommand {
    param([string[]]$Arguments)
    $lines = @(& $w32tm @Arguments)
    $code = $LASTEXITCODE
    foreach ($line in $lines) { Write-ClockLog ([string]$line) }
    Write-ClockLog "w32tm $($Arguments -join ' ') exit code: $code"
    if ($code -ne 0) { throw "W32TIME_COMMAND_FAILED | $($Arguments -join ' ') | $logPath" }
    return ($lines -join "`n")
}

function Confirm-PhasePolicy {
    param([int]$Expected)
    $config = Invoke-TimeCommand -Arguments @('/query','/configuration')
    if ($config -notmatch "(?m)^\s*MaxAllowedPhaseOffset\s*:\s*${Expected}(?=\s|\(|$)") {
        throw "W32TIME_PHASE_POLICY_UNVERIFIED | expected=$Expected | $logPath"
    }
}

if ($CheckSources) {
    # Read-only. If one reference is unreachable, require both other fixed
    # references to agree. This does not change the Windows configuration.
    $samplesByHost = [ordered]@{}
    foreach ($peer in 'time.windows.com','time.cloudflare.com','time.nist.gov') {
        try { $samplesByHost[$peer] = Measure-Offset 'PREFLIGHT' $peer }
        catch { Write-ClockLog "CLOCK_PEER_REJECTED reference=$peer $($_.Exception.Message)" }
    }
    $accepted = @($samplesByHost.Values | Sort-Object)
    if ($accepted.Count -lt 2) { throw "CLOCK_REFERENCE_QUORUM_UNAVAILABLE | $logPath" }
    if ($accepted[-1] - $accepted[0] -gt .050) { throw "CLOCK_REFERENCES_DISAGREE | $logPath" }
    if ($accepted[0] -lt -.250 -or $accepted[-1] -gt .250) {
        throw "CLOCK_OFFSET_EXCEEDS_250MS | $logPath"
    }
    Write-ClockLog "CLOCK_REFERENCE_QUORUM_OK sources=$($samplesByHost.Keys -join ',') | $logPath"
    # The market event <= received gate remains independent of NTP.
    return
}

$before = Measure-Offset 'BEFORE'
if ([Math]::Abs($before) -le .250) {
    Write-ClockLog "CLOCK_WITHIN_250MS | $logPath"
    return
}
if (-not ($Sync -or $StepOnce)) {
    Write-ClockLog "CLOCK_OFFSET_EXCEEDS_250MS | $logPath"
    return
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Administrator PowerShell is required to resynchronize the system clock. No adjustment performed. $logPath"
}

$configPath = 'HKLM:\SYSTEM\CurrentControlSet\Services\W32Time\Config'
$service = Get-Service -Name W32Time
$phaseName = 'MaxAllowedPhaseOffset'
$clockLease = $null
$restorePhasePolicy = $false
try {
    $leaseCreated = $false
    $clockLease = [Threading.Mutex]::new($false, 'Global\MillenniumShield.REST.AcceptanceV1', [ref]$leaseCreated)
    if (-not $leaseCreated) { throw "CLOSE_MILLENNIUMSHIELD_BEFORE_SYNC | $logPath" }

    if ($StepOnce) {
        $policy = Get-Item -LiteralPath 'HKLM:\SOFTWARE\Policies\Microsoft\W32Time\Config' -ErrorAction SilentlyContinue
        if ($policy -and $policy.GetValueNames() -contains $phaseName) {
            throw "W32TIME_PHASE_POLICY_MANAGED | $logPath"
        }
        $configKey = Get-Item -LiteralPath $configPath
        if (($configKey.GetValueNames() -notcontains $phaseName) -or
            ($configKey.GetValueKind($phaseName) -ne [Microsoft.Win32.RegistryValueKind]::DWord)) {
            throw "W32TIME_ORIGINAL_PHASE_POLICY_UNVERIFIED | $logPath"
        }
        $originalPhase = [int]$configKey.GetValue($phaseName)
    }

    Write-ClockLog "Before sync: $([DateTimeOffset]::Now.ToString('o'))"
    Write-ClockLog "Windows Time: $($service.Status), startup: $($service.StartType)"
    if ($service.Status -ne 'Running') {
        Start-Service -Name W32Time
        $service.WaitForStatus([System.ServiceProcess.ServiceControllerStatus]::Running,
                               [TimeSpan]::FromSeconds(10))
    }

    try {
        if ($StepOnce) {
            Confirm-PhasePolicy $originalPhase
            Write-ClockLog "TEMPORARY_W32TIME_PHASE_POLICY original=$originalPhase temporary=0"
            $restorePhasePolicy = $true
            Set-ItemProperty -LiteralPath $configPath -Name $phaseName -Value 0
            [void](Invoke-TimeCommand -Arguments @('/config','/update'))
            Confirm-PhasePolicy 0
        }
        # Windows computes the correction from its configured time source.
        [void](Invoke-TimeCommand -Arguments @('/resync','/rediscover'))
    } finally {
        if ($restorePhasePolicy) {
            Set-ItemProperty -LiteralPath $configPath -Name $phaseName -Value $originalPhase
            [void](Invoke-TimeCommand -Arguments @('/config','/update'))
            Confirm-PhasePolicy $originalPhase
            Write-ClockLog "W32TIME_PHASE_POLICY_RESTORED value=$originalPhase"
        }
    }

    Write-ClockLog "After sync: $([DateTimeOffset]::Now.ToString('o'))"
    [void](Invoke-TimeCommand -Arguments @('/query','/status','/verbose'))
    $after = Measure-Offset 'AFTER'
    if ([Math]::Abs($after) -gt .250) { throw "POST_RESYNC_OFFSET_EXCEEDS_250MS | $logPath" }
    if ($StepOnce) {
        $cross = $null
        foreach ($peer in 'time.cloudflare.com','time.nist.gov') {
            try {
                $cross = Measure-Offset 'AFTER_CROSSCHECK' $peer
                break
            } catch {
                Write-ClockLog "CLOCK_CROSSCHECK_UNAVAILABLE reference=$peer $($_.Exception.Message)"
            }
        }
        if ($null -eq $cross) { throw "POST_RESYNC_CROSSCHECK_UNAVAILABLE | $logPath" }
        if ([Math]::Abs($cross) -gt .250) { throw "POST_RESYNC_CROSSCHECK_EXCEEDS_250MS | $logPath" }
    }
    Write-ClockLog "CLOCK_RESYNC_MEASURED_WITHIN_250MS | $logPath"
} finally {
    if ($clockLease) { $clockLease.Dispose() }
}
