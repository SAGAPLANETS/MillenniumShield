<#
.SYNOPSIS
    MillenniumShield Unified — V19-style Native Windows One-Command Launcher (RUN.ps1).
.DESCRIPTION
    Single unified entry point for all MillenniumShield operations:
    - Run `.\RUN.ps1` with no arguments for the interactive Chinese command menu.
    - Or pass `-Action Check | Start24H | Dashboard | Status | Stress | PaperLoop | Test | Stop`
      for non-interactive one-liner execution.

    Safety invariants remain locked: PIT_VALID=0, STEP05_REAL_FORECAST=ABSTAIN,
    STEP06_REAL_ROUTE=WAIT, FORMAL_TRADE_PERMISSION=DENY, AUTO_TRADE=PROHIBITED.
#>
[CmdletBinding()]
param(
    [ValidateSet('Menu', 'Check', 'Start24H', 'Dashboard', 'Status', 'BackfillLedger', 'Stress', 'PaperLoop', 'Test', 'Stop')]
    [string]$Action = 'Menu',
    [string]$PythonExe = '',
    [string]$GrantId = '',
    [switch]$SkipNtp
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if ($env:OS -ne 'Windows_NT' -or $env:WSL_DISTRO_NAME) {
    Write-Error 'BLOCKED: real native Windows PowerShell + Windows Python required. WSL/Linux/Wine are not accepted.'
    exit 3
}

$RepoRoot = $PSScriptRoot
$UnifiedRoot = Split-Path -Parent $RepoRoot
$RuntimeRoot = Join-Path $UnifiedRoot 'MS_REST_LIVE_RUNTIME'
$CapturesRoot = Join-Path $RuntimeRoot 'captures'
$FeedsRoot = Join-Path $RuntimeRoot 'feeds'
$P0Root = Join-Path $UnifiedRoot 'MS_UNIFIED_P0_20261205'
$DashboardExe = Join-Path $P0Root 'bin\MillenniumShieldCommandCenter.exe'
$RollingLedger = Join-Path $P0Root 'p3_status\shadow_forward_7d_rolling.sqlite'
$PaperOutDir = Join-Path $P0Root 'p3_paper_closed_loop_latest'

# Resolve Windows native Python (prefer vfox SDK used by signed runtime)
if (-not $PythonExe) {
    $preferred = 'C:\Users\admin\.vfox\sdks\python\python.exe'
    if (Test-Path -LiteralPath $preferred) {
        $PythonExe = $preferred
    } else {
        $py = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($py) { $PythonExe = $py.Source }
    }
}
if (-not $PythonExe -or -not (Test-Path -LiteralPath $PythonExe)) {
    Write-Host 'Python not found. Re-run: .\RUN.ps1 -PythonExe "C:\path\python.exe"' -ForegroundColor Yellow
    exit 3
}

$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONTZPATH = Join-Path $RepoRoot 'development\collectors\rest_timezone'

function Get-AllCaptureDirs {
    if (-not (Test-Path -LiteralPath $CapturesRoot)) { return @() }
    return @(Get-ChildItem -LiteralPath $CapturesRoot -Directory | Sort-Object LastWriteTime | ForEach-Object { $_.FullName })
}

function Get-SealedSustainedCaptures {
    if (-not (Test-Path -LiteralPath $CapturesRoot)) { return @() }
    $list = New-Object System.Collections.Generic.List[string]
    $legacyPreMarkerSha = @{
        'd247935dd971430b9a9ba145ce035718' = 'e11ca0f2f9fcaacb372bce02e5ab92f0ca8ac9f47c51dfddcf4f15747d6521ef'
        'b96c6f0f800d4025b69f09b0a9c150cc' = 'af8351acd2505af458845534badccf095980961ea8ba3ebceb6ea35075e6edfc'
        '58f57f20e8ed4bdaa43bdf417aedb8e1' = '54b07b6e3287b29cbc9e46e486a660e16024bd617e3bc61336d088239f027208'
    }
    Get-ChildItem -LiteralPath $CapturesRoot -Directory | Sort-Object LastWriteTime | ForEach-Object {
        $resPath = Join-Path $_.FullName 'result.json'
        $sumsPath = Join-Path $_.FullName 'SHA256SUMS.txt'
        $sealPath = Join-Path $_.FullName 'SEALED.json'
        $hasTmp = (Test-Path -LiteralPath (Join-Path $_.FullName 'result.json.tmp')) -or
                  (Test-Path -LiteralPath (Join-Path $_.FullName 'SHA256SUMS.txt.tmp')) -or
                  (Test-Path -LiteralPath (Join-Path $_.FullName 'SEALED.json.tmp'))
        $markerOk = Test-Path -LiteralPath $sealPath
        if ((-not $markerOk) -and (Test-Path -LiteralPath $sumsPath) -and $legacyPreMarkerSha.ContainsKey($_.Name)) {
            $actualSumsSha = (Get-FileHash -LiteralPath $sumsPath -Algorithm SHA256).Hash.ToLowerInvariant()
            $markerOk = ($actualSumsSha -eq $legacyPreMarkerSha[$_.Name])
        }
        if ((-not $hasTmp) -and $markerOk -and (Test-Path -LiteralPath $resPath) -and (Test-Path -LiteralPath $sumsPath)) {
            try {
                $doc = Get-Content -LiteralPath $resPath -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($doc.run_scope -eq 'sustained' -and $doc.stop_reason -eq 'DURATION_LIMIT' -and [double]$doc.polling_elapsed_seconds -ge 82800.0) {
                    $list.Add($_.FullName)
                }
            } catch { }
        }
    }
    return $list.ToArray()
}

function Get-LatestFeedGrantId {
    if ($GrantId) { return $GrantId }
    if (-not (Test-Path -LiteralPath $FeedsRoot)) { return '' }
    $latest = Get-ChildItem -LiteralPath $FeedsRoot -Directory | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($latest) { return $latest.Name }
    return ''
}

function Invoke-HostCheck {
    Write-Host "`n=== [1] 主机开跑前体检 (CHECK_HOST_READY.ps1) ===" -ForegroundColor Cyan
    if ($SkipNtp) {
        & (Join-Path $RepoRoot 'CHECK_HOST_READY.ps1') -SkipNtp | Out-Host
    } else {
        & (Join-Path $RepoRoot 'CHECK_HOST_READY.ps1') | Out-Host
    }
    return $LASTEXITCODE
}

function Invoke-Start24H {
    Write-Host "`n=== [2] 启动新一轮 24 小时持续采集 ===" -ForegroundColor Cyan
    $chk = Invoke-HostCheck
    if ($chk -ne 0) {
        Write-Host 'HOST_READY 未通过，已取消启动（请先处理上述阻断项）。' -ForegroundColor Red
        return $chk
    }
    $sealed = @(Get-SealedSustainedCaptures)
    $dayNum = $sealed.Count + 1
    $stamp = (Get-Date).ToString('yyyyMMdd')
    $grantsDir = Join-Path $RuntimeRoot 'grants'
    $ref = "P1-SUSTAINED24H-DAY$dayNum-$stamp"
    $attempt = 1
    while (Test-Path -LiteralPath (Join-Path $grantsDir "$ref.issued")) {
        $attempt += 1
        $ref = "P1-SUSTAINED24H-DAY$dayNum-$stamp-A$attempt"
    }
    Write-Host "审批编号: $ref (预计后台持续运行 24 小时；可关闭窗口/锁屏，不可关机或休眠)" -ForegroundColor Green
    & (Join-Path $RepoRoot 'START_UNIFIED_SUSTAINED.ps1') -ApprovalReference $ref -Mode Sustained24H -LaunchMode HiddenProcess | Out-Host
    return $LASTEXITCODE
}

function Invoke-Dashboard {
    Write-Host "`n=== [3] 打开原生 C++ Step 12 只读指挥台 ===" -ForegroundColor Cyan
    $gid = Get-LatestFeedGrantId
    if (-not $gid) {
        Write-Host "未找到任何 feeds 目录: $FeedsRoot" -ForegroundColor Yellow
        return 2
    }
    if (-not (Test-Path -LiteralPath $DashboardExe)) {
        Write-Host "未找到 Step 12 可执行文件: $DashboardExe" -ForegroundColor Red
        return 2
    }
    # Wave 3 L1-P1-5: verify Ed25519 signed release manifest + native binary SHA-256 before launching Dashboard EXE
    $manifestPath = Join-Path $P0Root 'RELEASE_MANIFEST_P1_READY.json'
    Push-Location -LiteralPath $RepoRoot
    try {
        $verifyPy = @'
import hashlib, json, sys
from pathlib import Path
from development.collectors import release_binding
repo = Path(sys.argv[1]).resolve()
mpath = Path(sys.argv[2]).resolve()
exe_path = Path(sys.argv[3]).resolve()
pins = repo.parent / 'MS_P0_PUBLIC_REST_20261130' / 'source-integrity.json'
doc = json.loads(mpath.read_bytes())
sha = hashlib.sha256(mpath.read_bytes()).hexdigest()
verified = release_binding.verify_manifest(
    repo, mpath, sha, frozen_pins_path=pins,
    expected_release_id=doc.get('release_id'),
    expected_commit_sha=doc.get('commit_sha'),
    check_git_head=True, check_binary=True, require_signature=True,
)
assert Path(verified['native_binary']['path']).resolve() == exe_path, 'DASHBOARD_EXE_PATH_MISMATCH'
'@
        & $PythonExe -B -X utf8 -c $verifyPy $RepoRoot $manifestPath $DashboardExe
        if ($LASTEXITCODE -ne 0) {
            Write-Host 'Dashboard 二进制签名或清单校验失败，已拒绝启动！' -ForegroundColor Red
            return 2
        }
    } finally {
        Pop-Location
    }
    $stateDir = Join-Path $FeedsRoot $gid
    Write-Host "目标 Grant: $gid" -ForegroundColor Green
    Start-Process -FilePath $DashboardExe -ArgumentList @(
        '--repo', $RepoRoot,
        '--python', $PythonExe,
        '--state', $stateDir,
        '--live-rest'
    )
    Write-Host '已启动原生 C++ Step 12 指挥台窗口。' -ForegroundColor Green
    return 0
}

function Invoke-StatusRollup {
    Write-Host "`n=== [4] 7 天 SLO + 影子账本 + Step 06 解锁门控总状态 (纯只读) ===" -ForegroundColor Cyan
    $allCaps = @(Get-AllCaptureDirs)
    if ($allCaps.Count -eq 0) {
        Write-Host '暂无采集目录记录。' -ForegroundColor Yellow
        return 0
    }
    Push-Location -LiteralPath $RepoRoot
    try {
        $pyCode = @'
import json, sys
from pathlib import Path
from development.collectors import p3_slo_aggregator as slo_agg
from development.forecast import shadow_forward_ledger as sfl, slim_step05_flow_v3 as s5v3, slim_step05_v2 as s5v2
from development.step06 import p3_conditional_unlock_gate as unlock

ledger_path = Path(sys.argv[1])
caps = sys.argv[2:]
# Evaluate ALL capture directories transparently (both rolling 7-day window and full history!)
slo_7d = slo_agg.evaluate_7d_slo(caps, require_checksums=True, require_seal_marker=True, rolling_days=7)
slo_all = slo_agg.evaluate_7d_slo(caps, require_checksums=True, require_seal_marker=True)

# Only feed live ledgers from captures that PASSED sealed+checksum verification inside the 7-day rolling window
verified_7d_dirs = [Path(r['capture_dir']) for r in slo_7d['runs'] if r.get('sealed') and not r.get('operator_stopped')]
live_ledgers = [d / 'shadow_forward_live.sqlite' for d in verified_7d_dirs if (d / 'shadow_forward_live.sqlite').is_file()]
live_btc_v3 = s5v2.evaluate_live_ledgers_vs_random_walk(live_ledgers, instrument='BTC-USDT-SWAP', horizon_seconds=14400, candidate_model=s5v3.MODEL_ID)
live_eth_v3 = s5v2.evaluate_live_ledgers_vs_random_walk(live_ledgers, instrument='ETH-USDT-SWAP', horizon_seconds=14400, candidate_model=s5v3.MODEL_ID)
gate_btc_live = unlock.evaluate_step06_conditional_unlock(slo_report=slo_7d, slim_eval_report=live_btc_v3)
gate_eth_live = unlock.evaluate_step06_conditional_unlock(slo_report=slo_7d, slim_eval_report=live_eth_v3)

out = {
    'mode': 'STRICT_READ_ONLY_STATUS',
    'slo_7d_rolling_status': slo_7d['slo_status'],
    'slo_7d_completed_runs': f"{slo_7d['summary']['completed_24h_runs']}/7",
    'slo_7d_step04_ready_ratio': slo_7d['summary']['aggregate_step04_ready_ratio'],
    'slo_7d_failing_checks': slo_7d['failing_checks'],
    'slo_all_history_status': slo_all['slo_status'],
    'completed_24h_runs': f"{slo_all['summary']['completed_24h_runs']}/7",
    'total_runs_inspected': slo_all['summary']['total_runs_inspected'],
    'unsealed_or_interrupted_runs': slo_all['summary']['unsealed_or_interrupted_runs'],
    'operator_stopped_runs_excluded': slo_all['summary']['operator_stopped_runs_excluded'],
    'step04_ready_ratio': slo_all['summary']['aggregate_step04_ready_ratio'],
    'min_budget_headroom_ratio': slo_all['summary']['min_budget_headroom_ratio'],
    'total_preflight_refreshes': slo_all['summary']['total_preflight_refreshes'],
    'clock_discontinuity_exits': slo_all['summary']['clock_discontinuity_exits'],
    'crash_runs': slo_all['summary']['crash_runs'],
    'live_pre_registered_ledgers_found': len(live_ledgers),
    'live_btc_4h_settled': live_btc_v3['evaluation']['count'],
    'live_eth_4h_settled': live_eth_v3['evaluation']['count'],
    'live_btc_provenance_verified': live_btc_v3['live_pre_registration_verified'],
    'live_eth_provenance_verified': live_eth_v3['live_pre_registration_verified'],
    'btc_step06_gate': gate_btc_live['unlock_decision'],
    'eth_step06_gate': gate_eth_live['unlock_decision'],
    'btc_blocking_gates': gate_btc_live['blocking_gates'],
}

if ledger_path.is_file():
    ledger = sfl.ShadowForwardLedger(ledger_path)
    eval_btc_v2 = s5v2.evaluate_slim_vs_random_walk(ledger, instrument='BTC-USDT-SWAP', horizon_seconds=14400)
    eval_btc_v3 = s5v2.evaluate_slim_vs_random_walk(ledger, instrument='BTC-USDT-SWAP', horizon_seconds=14400, candidate_model=s5v3.MODEL_ID)
    eval_eth_v2 = s5v2.evaluate_slim_vs_random_walk(ledger, instrument='ETH-USDT-SWAP', horizon_seconds=14400)
    eval_eth_v3 = s5v2.evaluate_slim_vs_random_walk(ledger, instrument='ETH-USDT-SWAP', horizon_seconds=14400, candidate_model=s5v3.MODEL_ID)
    out['backfill_research_ledger'] = {
        'path': str(ledger_path),
        'issuance_modes': eval_btc_v3.get('issuance_modes_observed'),
        'btc_4h_settled': eval_btc_v3['evaluation']['count'],
        'eth_4h_settled': eval_eth_v3['evaluation']['count'],
        'btc_v2_crps_skill': eval_btc_v2['evaluation'].get('skill_scores', {}).get('crps_skill'),
        'btc_v2_brier_skill': eval_btc_v2['evaluation'].get('skill_scores', {}).get('brier_skill'),
        'btc_v3_crps_skill': eval_btc_v3['evaluation'].get('skill_scores', {}).get('crps_skill'),
        'btc_v3_brier_skill': eval_btc_v3['evaluation'].get('skill_scores', {}).get('brier_skill'),
        'eth_v2_crps_skill': eval_eth_v2['evaluation'].get('skill_scores', {}).get('crps_skill'),
        'eth_v2_brier_skill': eval_eth_v2['evaluation'].get('skill_scores', {}).get('brier_skill'),
        'eth_v3_crps_skill': eval_eth_v3['evaluation'].get('skill_scores', {}).get('crps_skill'),
        'eth_v3_brier_skill': eval_eth_v3['evaluation'].get('skill_scores', {}).get('brier_skill'),
    }
else:
    out['rolling_ledger_note'] = 'NO_ROLLING_LEDGER_ON_DISK (use -Action BackfillLedger for explicit replay backfill)'

out.update({
    'STEP06_REAL_ROUTE': 'WAIT',
    'FORMAL_TRADE_PERMISSION': 'DENY',
    'AUTO_TRADE': 'PROHIBITED',
})
print(json.dumps(out, indent=2, ensure_ascii=False))
'@
        $argsList = @('-B', '-X', 'utf8', '-c', $pyCode, $RollingLedger) + $allCaps
        & $PythonExe @argsList | Out-Host
        return $LASTEXITCODE
    } finally {
        Pop-Location
    }
}

function Invoke-BackfillLedger {
    Write-Host "`n=== [4B] 显式离线回填滚动影子账本 (POST_HOC_BACKFILL) ===" -ForegroundColor Cyan
    $sealed = @(Get-SealedSustainedCaptures)
    if ($sealed.Count -eq 0) {
        Write-Host '暂无已封存的完整 24h 采集记录可供回填。' -ForegroundColor Yellow
        return 0
    }
    Push-Location -LiteralPath $RepoRoot
    try {
        $pyCode = @'
import json, sys
from pathlib import Path
from development.collectors import p3_slo_aggregator as slo_agg
ledger_path = Path(sys.argv[1])
caps = sys.argv[2:]
rollups = [slo_agg.rollup_capture_into_shadow_ledger(c, ledger_path) for c in caps]
print(json.dumps({'mode': 'EXPLICIT_POST_HOC_BACKFILL', 'captures_processed': len(rollups), 'ledger': str(ledger_path)}, indent=2))
'@
        $argsList = @('-B', '-X', 'utf8', '-c', $pyCode, $RollingLedger) + $sealed
        & $PythonExe @argsList | Out-Host
        return $LASTEXITCODE
    } finally {
        Pop-Location
    }
}

function Invoke-StressSandbox {
    Write-Host "`n=== [5] Track C 真实 OKX 合约网格防强平压测 ===" -ForegroundColor Cyan
    $inst = Read-Host '合约 (直接回车默认 BTC-USDT-SWAP，可选 ETH-USDT-SWAP)'
    if (-not $inst) { $inst = 'BTC-USDT-SWAP' }
    $side = Read-Host '方向 (LONG_GRID / SHORT_GRID / NEUTRAL_GRID，回车默认 LONG_GRID)'
    if (-not $side) { $side = 'LONG_GRID' }
    $ref = Read-Host '参考入场价 (回车默认 47300)'
    if (-not $ref) { $ref = '47300' }
    $lo = Read-Host '网格下限 (回车默认 42000)'
    if (-not $lo) { $lo = '42000' }
    $hi = Read-Host '网格上限 (回车默认 53000)'
    if (-not $hi) { $hi = '53000' }
    $grids = Read-Host '格数 (回车默认 12)'
    if (-not $grids) { $grids = '12' }
    $margin = Read-Host '逐仓保证金 USDT (回车默认 10000)'
    if (-not $margin) { $margin = '10000' }
    $lev = Read-Host '杠杆倍数 (回车默认 2)'
    if (-not $lev) { $lev = '2' }
    $cpg = Read-Host '每格张数 (回车默认 3)'
    if (-not $cpg) { $cpg = '3' }

    Push-Location -LiteralPath $RepoRoot
    try {
        & $PythonExe -B -X utf8 -m development.step08.track_c_stress `
            --instrument $inst --side $side --lower $lo --upper $hi `
            --grids $grids --ref $ref --margin $margin --leverage $lev --contracts-per-grid $cpg | Out-Host
        return $LASTEXITCODE
    } finally {
        Pop-Location
    }
}

function Invoke-PaperLoop {
    Write-Host "`n=== [6] 12 步纸面全链路闭环复盘 (PAPER_SIMULATION_ONLY) ===" -ForegroundColor Cyan
    $sealed = @(Get-SealedSustainedCaptures)
    if ($sealed.Count -eq 0) {
        Write-Host '暂无已封存的完整 24h 采集目录可供复盘。' -ForegroundColor Yellow
        return 0
    }
    $targetCap = $sealed[-1]
    Write-Host "使用最新封存采集: $targetCap" -ForegroundColor Green
    Push-Location -LiteralPath $RepoRoot
    try {
        & $PythonExe -B -X utf8 -m development.assembly.paper_closed_loop_v2 `
            --capture $targetCap --out $PaperOutDir | Out-Host
        return $LASTEXITCODE
    } finally {
        Pop-Location
    }
}

function Invoke-RegressionTests {
    Write-Host "`n=== [7] 全量离线回归测试 ===" -ForegroundColor Cyan
    Push-Location -LiteralPath $RepoRoot
    try {
        & $PythonExe -B -m unittest `
            development.forecast.test_slim_step05_flow_v3 `
            development.assembly.test_paper_closed_loop_v2 `
            development.assembly.test_codex_audit_remediation `
            development.step06.test_p3_slo_expansion_and_unlock `
            development.forecast.test_p2_math_remediation `
            development.forecast.test_external_event_quantifier `
            development.forecast.test_shadow_forward_ledger `
            development.step08.test_track_c_stress `
            development.collectors.test_p1_budget_and_launcher `
            development.collectors.test_p0_fast_skew_and_closed_loop `
            development.collectors.test_sustained_publication_adversarial `
            development.collectors.test_rest_time_engine `
            development.collectors.test_rest_clock `
            development.collectors.test_rest_http_client `
            development.collectors.test_rest_live_permit `
            development.collectors.test_rest_sustained `
            development.macro_cycle.test_mcsre `
            development.step10.test_step10_step12_integration -v | Out-Host
        return $LASTEXITCODE
    } finally {
        Pop-Location
    }
}

function Invoke-StopGrant {
    Write-Host "`n=== [8] 停止运行中的采集任务 ===" -ForegroundColor Cyan
    $gid = Get-LatestFeedGrantId
    if (-not $gid) {
        $gid = Read-Host '请输入要停止的 32 位 Grant ID'
    }
    if (-not $gid) { return 2 }
    Write-Host "正在停止 Grant: $gid" -ForegroundColor Yellow
    & (Join-Path $RepoRoot 'START_UNIFIED_SUSTAINED.ps1') -StopGrant $gid | Out-Host
    return $LASTEXITCODE
}

Write-Host '============================================================' -ForegroundColor Cyan
Write-Host '  MillenniumShield Unified — Native Windows 总控入口 (RUN)' -ForegroundColor Cyan
Write-Host '============================================================' -ForegroundColor Cyan
Write-Host "Repo   : $RepoRoot"
Write-Host "Python : $PythonExe"
Write-Host 'Safety : PIT_VALID=0 | STEP05=ABSTAIN | STEP06=WAIT | AUTO_TRADE=PROHIBITED' -ForegroundColor Yellow

if ($Action -ne 'Menu') {
    $rc = switch ($Action) {
        'Check'     { Invoke-HostCheck }
        'Start24H'  { Invoke-Start24H }
        'Dashboard' { Invoke-Dashboard }
        'Status'         { Invoke-StatusRollup }
        'BackfillLedger' { Invoke-BackfillLedger }
        'Stress'         { Invoke-StressSandbox }
        'PaperLoop' { Invoke-PaperLoop }
        'Test'      { Invoke-RegressionTests }
        'Stop'      { Invoke-StopGrant }
    }
    exit $rc
}

while ($true) {
    $sealedNow = @(Get-SealedSustainedCaptures)
    $latestGid = Get-LatestFeedGrantId
    Write-Host ''
    Write-Host ("当前进度: 已完成 {0}/7 轮 24h 采集 | 最新 Grant: {1}" -f $sealedNow.Count, $(if ($latestGid) { $latestGid } else { '无' })) -ForegroundColor Green
    Write-Host '  [1] 主机开跑前体检 (CHECK_HOST_READY)'
    Write-Host '  [2] 一键启动新一轮 24 小时后台采集'
    Write-Host '  [3] 打开原生 C++ Step 12 只读指挥台'
    Write-Host '  [4] 查看 7 天 SLO + 影子账本 + Step 06 解锁门控总状态'
    Write-Host '  [5] Track C 真实 OKX 合约网格爆仓压测'
    Write-Host '  [6] 跑一遍 12 步纸面全链路复盘 (PAPER_SIMULATION_ONLY)'
    Write-Host '  [7] 跑全量离线回归测试'
    Write-Host '  [8] 停止最新采集任务'
    Write-Host '  [0] 退出'
    $choice = Read-Host '请选择操作 [0-8]'
    switch ($choice) {
        '1' { [void](Invoke-HostCheck) }
        '2' { [void](Invoke-Start24H) }
        '3' { [void](Invoke-Dashboard) }
        '4' { [void](Invoke-StatusRollup) }
        '5' { [void](Invoke-StressSandbox) }
        '6' { [void](Invoke-PaperLoop) }
        '7' { [void](Invoke-RegressionTests) }
        '8' { [void](Invoke-StopGrant) }
        '0' { exit 0 }
        default { Write-Host '无效选择，请输入 0-8。' -ForegroundColor Yellow }
    }
}
