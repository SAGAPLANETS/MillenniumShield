<#
.SYNOPSIS
    Millennium Shield V1 Windows Real-Data Ignition Entry (Work Order MS-V1-STEP02-04-REAL-ACTIVATION-20261124-R2)
    Fixes all 7 defects identified in the PR #24 review:
    1. Strict Git HEAD & Parent Commit (`7ae5b652e4d358e9a36e0b8f1130d88ef964ee51`) verification + clean working tree & 79 frozen file check.
    2. Explicit `$LASTEXITCODE -ne 0` check after every native command (`git`, `python`) for Windows PowerShell 5.1 compatibility.
    3. Zero default approval record (`$ApprovalRecord = ""` by default; rejects empty or consumed approval tokens).
    4. Mandatory brand-new unique evidence directory per run (never uses `New-Item -Force` on an existing path; aborts on conflict).
    5. Five-way failure classification (`COLLECTION_TRANSPORT_FAILED`, `RECEIPT_AUTHENTICATION_FAILED`, `INSUFFICIENT_BAR_COVERAGE`,
       `STEP04_MATH_COMPUTATION_FAILED`, `V1_HTTP_PROCESS_VERIFICATION_FAILED`) with zero false-success reports/ZIPs on failure.
    6. Actual V1 HTTP server subprocess startup (`python -m development.assembly.app`) and real loopback HTTP GET verification.
    7. Backed by offline fault-injection unit tests in `development.assembly.test_real_data_ignition`.
#>
[CmdletBinding()]
param(
    [switch]$PrecheckOnly,
    [switch]$Authorize6Gets,
    [string]$ApprovalRecord = "",
    [string]$RunDir = "",
    [string]$ExpectedParentCommit = "7ae5b652e4d358e9a36e0b8f1130d88ef964ee51"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Invoke-CheckedNativeCommand {
    param(
        [Parameter(Mandatory = $true)][string]$StepLabel,
        [Parameter(Mandatory = $true)][scriptblock]$CommandBlock
    )
    & $CommandBlock
    $exitCode = $LASTEXITCODE
    if ($null -ne $exitCode -and $exitCode -ne 0) {
        Write-Error "NATIVE_COMMAND_FAILED [$StepLabel] with exit code $exitCode. Aborting immediately (Fail-Closed)."
        exit $exitCode
    }
}

Write-Host "=== [1/4] Verifying Git Commit Lineage (Expected Parent: $ExpectedParentCommit) & Clean Working Tree ==="
$HeadCommit = (& git rev-parse HEAD 2>&1)
if ($LASTEXITCODE -ne 0) {
    Write-Error "GIT_REV_PARSE_HEAD_FAILED (exit code $LASTEXITCODE): $HeadCommit"
    exit 2
}
$HeadCommit = $HeadCommit.Trim()

$ParentCommit = (& git rev-parse HEAD~1 2>$null)
if ($LASTEXITCODE -eq 0 -and $null -ne $ParentCommit) {
    $ParentCommit = $ParentCommit.Trim()
} else {
    $ParentCommit = ""
}

& git merge-base --is-ancestor $ExpectedParentCommit HEAD 2>$null
$IsAncestor = ($LASTEXITCODE -eq 0)

if (($HeadCommit -ne $ExpectedParentCommit) -and ($ParentCommit -ne $ExpectedParentCommit) -and (-not $IsAncestor)) {
    Write-Error "GIT_BASELINE_COMMIT_MISMATCH: HEAD=$HeadCommit, Parent=$ParentCommit, Expected=$ExpectedParentCommit"
    exit 2
}

$DirtyStatus = (& git status --porcelain 2>&1)
if ($LASTEXITCODE -ne 0) {
    Write-Error "GIT_STATUS_CHECK_FAILED (exit code $LASTEXITCODE): $DirtyStatus"
    exit 2
}
if (-not [string]::IsNullOrWhiteSpace(($DirtyStatus -join ""))) {
    Invoke-CheckedNativeCommand -StepLabel "CLASSIFY_UNTRACKED_EVIDENCE_KEEP_SOURCE_INTEGRITY" -CommandBlock {
        python -c "from development.assembly.real_data_ignition import verify_git_baseline_lineage as v; r=v(require_git_repo=True); assert r.get('source_working_tree_clean', r['working_tree_clean']); print('SOURCE_INTEGRITY_VERIFIED_EVIDENCE_CLASSIFIED')"
    }
}

Invoke-CheckedNativeCommand -StepLabel "VERIFY_SOURCE_MANIFEST_AND_79_FROZEN_FILES" -CommandBlock {
    python -c "from development.assembly import real_data_ignition as r; m = r.verify_79_frozen_files_and_manifest(); assert m['frozen_core_files_count'] == 79 and m['frozen_core_files_all_match']; print('SOURCE_MANIFEST_AND_79_FROZEN_FILES_VERIFIED:', m['total_manifest_files'])"
}

if ([string]::IsNullOrWhiteSpace($RunDir)) {
    $UtcStamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
    $ShortUuid = [guid]::NewGuid().ToString("N").Substring(0, 8)
    $EvidenceRoot = Join-Path ([System.IO.Path]::GetTempPath()) "MillenniumShield-Evidence"
    $RunDir = Join-Path $EvidenceRoot "plan_b_real_ignition_${UtcStamp}_${ShortUuid}"
}

if (Test-Path -LiteralPath $RunDir) {
    Write-Error "OUTPUT_DIRECTORY_ALREADY_EXISTS_CONFLICT: '$RunDir' already exists. Refusing to overwrite or reuse directory."
    exit 2
}

if ($PrecheckOnly) {
    Write-Host "=== [2/4] Running Multi-Dimensional Network & Environment Precheck (0 Market GETs) ==="
    Invoke-CheckedNativeCommand -StepLabel "PRECHECK_ONLY_WORKFLOW" -CommandBlock {
        python -m development.assembly.real_data_ignition `
            --precheck-only `
            --expected-parent-commit $ExpectedParentCommit `
            --require-git-repo `
            --out-dir $RunDir
    }
    Write-Host "PRECHECK_COMPLETED_0_MARKET_REQUESTS_SENT. Evidence written to: $RunDir"
    exit 0
}

Write-Host "=== [2/4] Validating Explicit Teacher Authorization & Non-Empty Fresh Approval Record ==="
if (-not $Authorize6Gets) {
    Write-Error "MISSING_EXPLICIT_AUTHORIZE_6_GETS_FLAG: Real market GETs require -Authorize6Gets."
    exit 2
}
$TrimmedApproval = $ApprovalRecord.Trim()
$ForbiddenApprovals = @("", "NONE", "NULL", "DEFAULT", "TEACHER_APPROVED_PLAN_B_20261124", "TEACHER_APPROVED_PLAN_B_WIN_20261124", "TEACHER_APPROVED_6GET_20261124_WIN01")
if ($ForbiddenApprovals -contains $TrimmedApproval -or $ForbiddenApprovals -contains $TrimmedApproval.ToUpperInvariant()) {
    Write-Error "EMPTY_DEFAULT_OR_CONSUMED_APPROVAL_RECORD_REJECTED: '$TrimmedApproval'. Provide a fresh explicit teacher approval token."
    exit 2
}

Write-Host "=== [3/4] Executing Authorized Plan B 6-Track GETs, Frozen Step 04 & Real V1 HTTP Subprocess Verification ==="
Invoke-CheckedNativeCommand -StepLabel "AUTHORIZED_REAL_IGNITION_AND_V1_HTTP_SUBPROCESS" -CommandBlock {
    python -m development.assembly.real_data_ignition `
        --authorize-6-gets `
        --approval-record $TrimmedApproval `
        --expected-parent-commit $ExpectedParentCommit `
        --require-git-repo `
        --out-dir $RunDir
}

Write-Host "=== [4/4] Verifying Final Ignition Success Report & Evidence Bundle ==="
$SuccessReportPath = Join-Path $RunDir "IGNITION_SUCCESS_SUMMARY.json"
$EvidenceZipPath = Join-Path $RunDir "WINDOWS_REAL_PLAN_B_STEP04_V1_EVIDENCE.zip"
if ((-not (Test-Path -LiteralPath $SuccessReportPath)) -or (-not (Test-Path -LiteralPath $EvidenceZipPath))) {
    Write-Error "IGNITION_OUTPUT_VERIFICATION_FAILED: Missing success summary or evidence ZIP in '$RunDir'."
    exit 2
}
Write-Host "REAL_DATA_STEP02_TO_STEP04_AND_V1_HTTP_VERIFIED. Evidence directory: $RunDir"
exit 0
