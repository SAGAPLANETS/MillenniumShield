<#
.SYNOPSIS
Read-only Windows host readiness check before 2h pilot or 24h sustained BTC/ETH collection.
Does NOT modify system clock, power settings, or send any OKX market requests.
#>
[CmdletBinding()]
param(
    [string]$ManifestPath = '',
    [switch]$SkipNtp
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repo = $PSScriptRoot
$workspace = Split-Path -Parent $repo
if ([string]::IsNullOrWhiteSpace($ManifestPath)) {
    $ManifestPath = Join-Path $workspace 'MS_UNIFIED_P0_20261205\RELEASE_MANIFEST_P1_READY.json'
}

$python = Join-Path $env:USERPROFILE '.vfox\sdks\python\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    $python = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
}
$env:PYTHONTZPATH = Join-Path $repo 'development\collectors\rest_timezone'

$failures = New-Object System.Collections.Generic.List[string]

Write-Output '=== 1. Proxy & Managed Environment Check ==='
$blockedFlags = @('CODEX_PRIMARY_RUNTIME_ROOT','CODEX_NETWORK_PROXY_ACTIVE','CODEX_SANDBOX_NETWORK_DISABLED',
                  'HTTPS_PROXY','https_proxy','ALL_PROXY','all_proxy','HTTP_PROXY','http_proxy')
$foundFlags = @()
foreach ($flag in $blockedFlags) {
    if ($null -ne [Environment]::GetEnvironmentVariable($flag, 'Process')) {
        $foundFlags += $flag
    }
}
if ($foundFlags.Count -gt 0) {
    Write-Output ("FAIL: Blocked env vars present: " + ($foundFlags -join ', '))
    $failures.Add('PROXY_OR_MANAGED_ENV')
} else {
    Write-Output 'PASS: No blocking proxy or managed env vars.'
}

Write-Output ''
Write-Output '=== 2. Windows Time Service Status (w32tm /query /status) ==='
try {
    $w32Status = & "$env:SystemRoot\System32\w32tm.exe" /query /status 2>&1 | Out-String
    $w32Code = $LASTEXITCODE
    Write-Output $w32Status.Trim()
    if ($w32Code -ne 0) {
        Write-Output "FAIL: w32tm /query /status exited with code $w32Code."
        $failures.Add('W32TIME_NONZERO_EXIT')
    } elseif ($w32Status -match 'Local CMOS Clock|Free-running System Clock|本地 CMOS 时钟|自由运行的系统时钟') {
        Write-Output 'WARN/FAIL: Windows Time is running on Local CMOS Clock (not NTP synced!).'
        $failures.Add('W32TIME_NOT_NTP_SYNCED')
    } else {
        Write-Output 'PASS: W32Time reports an active external/NTP source.'
    }
} catch {
    Write-Output "FAIL: Unable to query w32tm status: $_"
    $failures.Add('W32TIME_QUERY_FAILED')
}

if (-not $SkipNtp) {
    Write-Output ''
    Write-Output '=== 3. Dual-Peer Read-Only NTP Stripchart (Cloudflare + NIST) ==='
    $peerMedians = @{}
    foreach ($peer in @('time.cloudflare.com', 'time.nist.gov')) {
        $out = & "$env:SystemRoot\System32\w32tm.exe" /stripchart "/computer:$peer" /dataonly /samples:5 /period:1 2>&1 | Out-String
        $scCode = $LASTEXITCODE
        $matches = [regex]::Matches($out, '([+-][0-9]+[.,][0-9]+)s')
        $vals = @()
        foreach ($m in $matches) {
            $vals += [double]($m.Groups[1].Value.Replace(',', '.'))
        }
        if ($scCode -ne 0 -or $vals.Count -lt 3) {
            Write-Output "FAIL: $peer returned exit=$scCode, samples=$($vals.Count) (< 3 required)."
            $failures.Add("NTP_UNQUALIFIED_$peer")
        } else {
            $sorted = $vals | Sort-Object
            $mid = [int]([math]::Floor($sorted.Count / 2))
            $med = if (($sorted.Count % 2) -eq 1) { $sorted[$mid] } else { ($sorted[$mid - 1] + $sorted[$mid]) / 2.0 }
            $spreadMs = [math]::Round(($sorted[-1] - $sorted[0]) * 1000.0, 2)
            $absMs = [math]::Round([math]::Abs($med) * 1000.0, 2)
            $peerMedians[$peer] = $med
            $label = if ($absMs -le 100.0 -and $spreadMs -le 100.0) { 'PASS (ideal <= 100ms)' } elseif ($absMs -le 250.0 -and $spreadMs -le 100.0) { 'WARN (within 250ms gate, recommend <= 100ms)' } else { 'FAIL (> 250ms offset or > 100ms spread)' }
            Write-Output ("$peer : samples=$($vals.Count), median=${med}s (|offset|=${absMs}ms, spread=${spreadMs}ms) -> $label")
            if ($absMs -gt 250.0) {
                $failures.Add("NTP_EXCEEDS_250MS_$peer")
            }
            if ($spreadMs -gt 100.0) {
                $failures.Add("NTP_SPREAD_EXCEEDS_100MS_$peer")
            }
        }
    }
    if ($peerMedians.Count -eq 2) {
        $diffMs = [math]::Round([math]::Abs($peerMedians['time.cloudflare.com'] - $peerMedians['time.nist.gov']) * 1000.0, 2)
        if ($diffMs -gt 50.0) {
            Write-Output "FAIL: Inter-peer median divergence ${diffMs}ms > 50ms hard gate."
            $failures.Add('NTP_PEERS_DISAGREE_GT_50MS')
        } else {
            Write-Output "PASS: Inter-peer median divergence ${diffMs}ms <= 50ms."
        }
    }
} else {
    Write-Output ''
    Write-Output '=== 3. Dual-Peer NTP Check SKIPPED (-SkipNtp) ==='
}

Write-Output ''
Write-Output '=== 4. AC Sleep Setting Check (powercfg) ==='
try {
    $pwr = & "$env:SystemRoot\System32\powercfg.exe" /q SCHEME_CURRENT SUB_SLEEP STANDBYIDLE 2>&1 | Out-String
    $acMatch = [regex]::Match($pwr, '0x([0-9a-fA-F]{8})')
    if ($acMatch.Success) {
        $acSec = [Convert]::ToInt32($acMatch.Groups[1].Value, 16)
        if ($acSec -eq 0) {
            Write-Output 'PASS: AC Standby/Sleep timeout is 0 (Never).'
        } else {
            Write-Output "WARN/FAIL: AC Standby/Sleep timeout is $acSec seconds (set to Never before 24h run!)."
            $failures.Add('AC_SLEEP_ENABLED')
        }
    } else {
        Write-Output 'INFO: Could not parse AC sleep value; verify manually that AC sleep is Never.'
    }
} catch {
    Write-Output "INFO: powercfg query failed: $_"
}

Write-Output ''
Write-Output '=== 5. Signed Release Manifest + Git HEAD + 24h Budget Check ==='
Push-Location -LiteralPath $repo
try {
    $pyCode = @'
import hashlib, json, sys
from pathlib import Path
from development.collectors import release_binding, rest_budget_sim

repo = Path(sys.argv[1]).resolve()
mpath = Path(sys.argv[2]).resolve()
pins = repo.parent / 'MS_P0_PUBLIC_REST_20261130' / 'source-integrity.json'
doc = json.loads(mpath.read_bytes())
sha = hashlib.sha256(mpath.read_bytes()).hexdigest()
verified = release_binding.verify_manifest(
    repo, mpath, sha,
    frozen_pins_path=pins,
    expected_release_id=doc.get('release_id'),
    expected_commit_sha=doc.get('commit_sha'),
    check_git_head=True,
    check_binary=True,
    require_signature=True,
)
budget = rest_budget_sim.default_sustained_budget_report()
assert budget['pass'], 'BUDGET_HEADROOM_CHECK_FAILED'
pct = round(budget['baseline']['headroom_ratio'] * 100.0, 2)
print('PASS: Manifest verified:', verified['release_id'], 'HEAD:', verified['commit_sha'])
print('PASS: 24h budget baseline:', budget['baseline']['total_gets'], '/', budget['baseline']['max_gets'],
      '(' + str(pct) + '% headroom), stressed:', budget['stressed']['total_gets'], '/', budget['stressed']['max_gets'])
'@
    & $python -B -X utf8 -c $pyCode $repo $ManifestPath
    if ($LASTEXITCODE -ne 0) {
        $failures.Add('MANIFEST_OR_BUDGET_VERIFY_FAILED')
    }
} finally {
    Pop-Location
}

Write-Output ''
if ($failures.Count -eq 0) {
    Write-Output 'HOST_READY_PASS (0 failures, 0 OKX GETs)'
    exit 0
} else {
    Write-Output ('HOST_READY_BLOCKED: ' + ($failures -join ', '))
    exit 2
}
