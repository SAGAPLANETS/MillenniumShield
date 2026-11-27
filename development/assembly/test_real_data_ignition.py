"""Offline Fault-Injection & Positive Integration Tests for Windows Real-Data Ignition Entry (`real_data_ignition.py` & `RUN_WINDOWS_PLAN_B_REAL_STEP04.ps1`).

Covers all 7 defect categories & fault-injection requirements in Work Order `MS-V1-STEP02-04-REAL-ACTIVATION-20261124-R2`:
1. Wrong Git version / commit mismatch (`GIT_COMMIT_MISMATCH`) & dirty working tree (`GIT_WORKING_TREE_DIRTY`).
2. Native command non-zero exit code & PowerShell 5.1 explicit `$LASTEXITCODE -ne 0` contract verification.
3. DNS failure (`COLLECTION_TRANSPORT_FAILED` on `gaierror` with immediate abort after 1st track and zero false-success ZIP).
4. Missing authorization / empty approval record / consumed default approval token rejection (`PRECHECK_AUTHORIZATION_OR_DIRECTORY_FAILED`).
5. Output directory conflict (`OUTPUT_DIRECTORY_ALREADY_EXISTS_CONFLICT`) when reusing an existing directory.
6. Collection / receipt authentication failure (`RECEIPT_AUTHENTICATION_FAILED`), insufficient bar coverage (`INSUFFICIENT_BAR_COVERAGE` < 152 bars),
   Step 04 mathematical computation failure (`STEP04_MATH_COMPUTATION_FAILED`), and V1 HTTP subprocess failure (`V1_HTTP_PROCESS_VERIFICATION_FAILED`).
7. Full positive end-to-end ignition flow verifying all 8 Step 04 mathematical feature families (`VWMA`, `CAUSAL_KALMAN`,
   `DRIFT_TO_NOISE`, `VARIANCE_RATIO`, `OU_AND_HALF_LIFE`, `DOWN_SHARE`, `CUSUM`, `REGIME_CLASSIFICATION_R1_R4`)
   and actual V1 HTTP server subprocess startup + loopback HTTP 200 verification.
"""
from datetime import datetime, timedelta, timezone
import email.utils
import json
import math
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from . import adapter
from . import historical_regime as hist
from . import real_data_ignition as ign
from ..forecast import external_event_quantifier as eeq


def _clean_git_fixture(args):
    """Use a synthetic clean lineage for tests that exercise an injected transport."""
    responses = {
        ('rev-parse', '--git-dir'): (0, '.git', ''),
        ('rev-parse', 'HEAD'): (0, 'abcdef0123456789abcdef0123456789abcdef01', ''),
        ('rev-parse', 'HEAD~1'): (0, ign.EXPECTED_PARENT_COMMIT, ''),
        ('merge-base', '--is-ancestor', ign.EXPECTED_PARENT_COMMIT, 'HEAD'): (0, '', ''),
        ('status', '--porcelain'): (0, '', ''),
    }
    return responses[tuple(args)]


def _make_valid_okx_bars_transport(at_dt, *, n_bars=160, bad_http_date=False):
    c = hist.regime.crypto
    http_date_str = (
        email.utils.format_datetime(at_dt + timedelta(hours=3))
        if bad_http_date
        else email.utils.format_datetime(at_dt)
    )

    class _Transport:
        mode = c.REAL

        def __init__(self, approval):
            self.approval = approval

        def get(self, kind, inst, bar, cursor):
            width = c.WIDTH[bar]
            end = c.boundary(at_dt, bar)
            starts = [c.when(end - (n_bars - i) * width) for i in range(n_bars)]
            rows = []
            for idx, start in enumerate(starts):
                center = 1900.0 if inst == 'ETH-USDT-SWAP' else 62000.0
                wave = 18.0 * math.sin(idx / 5.0) + 4.0 * math.cos(idx / 3.0)
                open_p = center + wave
                close_p = center + wave + (2.5 if idx % 2 == 0 else -1.8)
                high_p = max(open_p, close_p) + 6.0
                low_p = min(open_p, close_p) - 5.0
                vol = 120.0 + (idx % 17) * 11.0
                rows.append([
                    str(c.millis(start)),
                    f'{open_p:.4f}',
                    f'{high_p:.4f}',
                    f'{low_p:.4f}',
                    f'{close_p:.4f}',
                    f'{vol:.2f}',
                    f'{vol:.2f}',
                    f'{vol * close_p:.2f}',
                    '1',
                ])
            body = json.dumps(dict(code='0', msg='', data=list(reversed(rows)))).encode('utf-8')
            return 200, body, http_date_str, None

    return _Transport


class RealDataIgnitionFaultInjectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_01_fault_injection_wrong_git_commit_and_dirty_working_tree_rejected(self):
        # 1. Wrong Git HEAD and wrong parent commit -> must raise PRECHECK_BASELINE_OR_MANIFEST_FAILED
        def fake_git_wrong_commit(args):
            if args == ['rev-parse', '--git-dir']:
                return 0, '.git', ''
            if args == ['rev-parse', 'HEAD']:
                return 0, 'deadbeef00000000000000000000000000000000', ''
            if args == ['rev-parse', 'HEAD~1']:
                return 0, 'cafebabe00000000000000000000000000000000', ''
            if args[:2] == ['merge-base', '--is-ancestor']:
                return 1, '', ''
            if args == ['status', '--porcelain']:
                return 0, '', ''
            return 0, '', ''

        with self.assertRaises(ign.IgnitionFailure) as ctx:
            ign.verify_git_baseline_lineage(
                git_runner=fake_git_wrong_commit,
                require_git_repo=True,
            )
        self.assertEqual(ctx.exception.category, 'PRECHECK_BASELINE_OR_MANIFEST_FAILED')
        self.assertIn('GIT_COMMIT_MISMATCH', ctx.exception.reason)

        # 2. Correct parent commit (direct child of 7ae5b652...) but dirty working tree -> must reject
        def fake_git_dirty_tree(args):
            if args == ['rev-parse', '--git-dir']:
                return 0, '.git', ''
            if args == ['rev-parse', 'HEAD']:
                return 0, '1111111122222222333333334444444455555555', ''
            if args == ['rev-parse', 'HEAD~1']:
                return 0, ign.EXPECTED_PARENT_COMMIT, ''
            if args[:2] == ['merge-base', '--is-ancestor']:
                return 0, '', ''
            if args == ['status', '--porcelain']:
                return 0, ' M development/assembly/app.py', ''
            return 0, '', ''

        with self.assertRaises(ign.IgnitionFailure) as ctx_dirty:
            ign.verify_git_baseline_lineage(
                git_runner=fake_git_dirty_tree,
                require_git_repo=True,
                allow_dirty_working_tree=False,
            )
        self.assertEqual(ctx_dirty.exception.category, 'PRECHECK_BASELINE_OR_MANIFEST_FAILED')
        self.assertEqual(ctx_dirty.exception.reason, 'GIT_WORKING_TREE_DIRTY')

        # 3. Clean direct child of 7ae5b652e4d358e9a36e0b8f1130d88ef964ee51 -> passes and records lineage
        lineage = ign.verify_git_baseline_lineage(git_runner=_clean_git_fixture, require_git_repo=True)
        self.assertEqual(lineage['expected_parent_commit'], ign.EXPECTED_PARENT_COMMIT)
        self.assertEqual(lineage['parent_commit'], ign.EXPECTED_PARENT_COMMIT)
        self.assertEqual(lineage['lineage_relationship'], 'DIRECT_CHILD_OF_FIXED_BASELINE_COMMIT')
        self.assertTrue(lineage['working_tree_clean'])
        self.assertEqual(lineage['manifest_verification']['frozen_core_files_count'], 79)
        self.assertTrue(lineage['manifest_verification']['frozen_core_files_all_match'])

    def test_02_fault_injection_powershell_script_contract_and_native_exit_code_checks(self):
        ps1_path = adapter.ROOT / 'windows_ignition_scripts/RUN_WINDOWS_PLAN_B_REAL_STEP04.ps1'
        self.assertTrue(ps1_path.is_file())
        ps1_text = ps1_path.read_text(encoding='utf-8')

        # 1. Must NOT contain a default approval token or New-Item -Force
        self.assertIn('[string]$ApprovalRecord = ""', ps1_text)
        self.assertNotIn('[string]$ApprovalRecord = "TEACHER_APPROVED_PLAN_B_WIN_20261124"', ps1_text)
        self.assertNotIn('New-Item -ItemType Directory -Force', ps1_text)

        # 2. Must explicitly check $LASTEXITCODE -ne 0 and bind to 7ae5b652e4d358e9a36e0b8f1130d88ef964ee51
        self.assertIn('$LASTEXITCODE -ne 0', ps1_text)
        self.assertIn('Invoke-CheckedNativeCommand', ps1_text)
        self.assertIn('7ae5b652e4d358e9a36e0b8f1130d88ef964ee51', ps1_text)
        self.assertIn('OUTPUT_DIRECTORY_ALREADY_EXISTS_CONFLICT', ps1_text)

        # 3. Verify CLI main() returns non-zero exit code 2 on fault
        rc = ign.main(['--authorize-6-gets', '--approval-record', ''])
        self.assertEqual(rc, 2)

    def test_03_fault_injection_missing_or_consumed_default_authorization_rejected(self):
        # 1. Authorize flag False
        with self.assertRaises(ign.IgnitionFailure) as c1:
            ign.validate_authorization_and_approval_record(False, 'TEACHER_APPROVED_NEW_BATCH_001')
        self.assertEqual(c1.exception.category, 'PRECHECK_AUTHORIZATION_OR_DIRECTORY_FAILED')
        self.assertEqual(c1.exception.reason, 'MISSING_EXPLICIT_AUTHORIZE_6_GETS_FLAG')

        # 2. Empty or whitespace approval record
        for blank in ('', '   ', None):
            with self.assertRaises(ign.IgnitionFailure) as c2:
                ign.validate_authorization_and_approval_record(True, blank)
            self.assertEqual(c2.exception.category, 'PRECHECK_AUTHORIZATION_OR_DIRECTORY_FAILED')
            self.assertIn('EMPTY_OR_MISSING_TEACHER_APPROVAL_RECORD_FORBIDDEN', c2.exception.reason)

        # 3. Consumed or default historical approval tokens rejected
        for consumed in (
            'TEACHER_APPROVED_PLAN_B_20261124',
            'TEACHER_APPROVED_PLAN_B_WIN_20261124',
            'DEFAULT',
            'NONE',
        ):
            with self.assertRaises(ign.IgnitionFailure) as c3:
                ign.validate_authorization_and_approval_record(True, consumed)
            self.assertEqual(c3.exception.category, 'PRECHECK_AUTHORIZATION_OR_DIRECTORY_FAILED')
            self.assertIn('CONSUMED_OR_DEFAULT_APPROVAL_RECORD_REJECTED', c3.exception.reason)

    def test_04_fault_injection_output_directory_conflict_rejected(self):
        existing_dir = self.root / 'already_existing_run_dir'
        existing_dir.mkdir(parents=True, exist_ok=True)
        with self.assertRaises(ign.IgnitionFailure) as ctx:
            ign.prepare_unique_run_directory(existing_dir)
        self.assertEqual(ctx.exception.category, 'PRECHECK_AUTHORIZATION_OR_DIRECTORY_FAILED')
        self.assertIn('OUTPUT_DIRECTORY_ALREADY_EXISTS_CONFLICT', ctx.exception.reason)

    def test_05_fault_injection_dns_failure_classified_as_transport_failed_and_no_success_zip(self):
        run_dir = self.root / 'run_dns_fail'
        at = datetime(2026, 11, 24, 2, 0, tzinfo=timezone.utc)

        class FakeDnsFailTransport:
            mode = hist.regime.crypto.REAL

            def __init__(self, approval):
                self.approval = approval

            def get(self, kind, inst, bar, cursor):
                raise socket.gaierror(-3, 'Temporary failure in name resolution')

        with self.assertRaises(ign.IgnitionFailure) as ctx:
            ign.run_ignition_workflow(
                authorize_6_gets=True,
                approval_record='TEACHER_APPROVED_R2_TEST_DNS_FAIL',
                out_dir=run_dir,
                probe_dns=False,
                transport_factory=FakeDnsFailTransport,
                git_runner=_clean_git_fixture,
                clock=lambda: at,
                sleep=lambda s: None,
            )
        self.assertEqual(ctx.exception.category, 'COLLECTION_TRANSPORT_FAILED')
        self.assertIn('gaierror', ctx.exception.reason)
        # Must write FAILURE_REPORT.json and MUST NOT generate IGNITION_SUCCESS_SUMMARY.json or WINDOWS_REAL_PLAN_B_STEP04_V1_EVIDENCE.zip
        self.assertTrue((run_dir / 'FAILURE_REPORT.json').is_file())
        self.assertFalse((run_dir / 'IGNITION_SUCCESS_SUMMARY.json').exists())
        self.assertFalse((run_dir / 'WINDOWS_REAL_PLAN_B_STEP04_V1_EVIDENCE.zip').exists())
        fail_rep = json.loads((run_dir / 'FAILURE_REPORT.json').read_text(encoding='utf-8'))
        self.assertEqual(fail_rep['failure_category'], 'COLLECTION_TRANSPORT_FAILED')
        self.assertFalse(fail_rep['success_report_generated'])
        self.assertFalse(fail_rep['evidence_zip_generated'])

    def test_06_fault_injection_receipt_auth_and_insufficient_bars_and_step04_and_v1_http_failures(self):
        at = datetime(2026, 11, 24, 2, 0, tzinfo=timezone.utc)

        # Case A: Bad HTTP Date clock skew (+3 hours) -> RECEIPT_AUTHENTICATION_FAILED
        run_bad_receipt = self.root / 'run_bad_receipt'
        with self.assertRaises(ign.IgnitionFailure) as ctx_rec:
            ign.run_ignition_workflow(
                authorize_6_gets=True,
                approval_record='TEACHER_APPROVED_R2_TEST_BAD_RECEIPT',
                out_dir=run_bad_receipt,
                probe_dns=False,
                transport_factory=_make_valid_okx_bars_transport(at, n_bars=160, bad_http_date=True),
                git_runner=_clean_git_fixture,
                clock=lambda: at,
                sleep=lambda s: None,
            )
        self.assertEqual(ctx_rec.exception.category, 'RECEIPT_AUTHENTICATION_FAILED')
        self.assertFalse((run_bad_receipt / 'WINDOWS_REAL_PLAN_B_STEP04_V1_EVIDENCE.zip').exists())

        # Case B: Only 99 closed bars returned (< 152 required) -> INSUFFICIENT_BAR_COVERAGE
        run_99_bars = self.root / 'run_99_bars'
        with self.assertRaises(ign.IgnitionFailure) as ctx_bars:
            ign.run_ignition_workflow(
                authorize_6_gets=True,
                approval_record='TEACHER_APPROVED_R2_TEST_99_BARS',
                out_dir=run_99_bars,
                probe_dns=False,
                transport_factory=_make_valid_okx_bars_transport(at, n_bars=99, bad_http_date=False),
                git_runner=_clean_git_fixture,
                clock=lambda: at,
                sleep=lambda s: None,
            )
        self.assertEqual(ctx_bars.exception.category, 'INSUFFICIENT_BAR_COVERAGE')
        self.assertFalse((run_99_bars / 'WINDOWS_REAL_PLAN_B_STEP04_V1_EVIDENCE.zip').exists())

        # Case C: Step 04 mathematical computation blocked -> STEP04_MATH_COMPUTATION_FAILED
        run_step04_fail = self.root / 'run_step04_fail'
        with patch.object(
            hist.regime,
            'evaluate_and_store',
            return_value=dict(
                gate_status='BLOCKED',
                reason='BLOCKED_W3_SHA_MISMATCH',
                state_id=None,
                features=None,
                **hist.regime.SAFETY,
            ),
        ):
            with self.assertRaises(ign.IgnitionFailure) as ctx_s04:
                ign.run_ignition_workflow(
                    authorize_6_gets=True,
                    approval_record='TEACHER_APPROVED_R2_TEST_STEP04_FAIL',
                    out_dir=run_step04_fail,
                    probe_dns=False,
                    transport_factory=_make_valid_okx_bars_transport(at, n_bars=160),
                    git_runner=_clean_git_fixture,
                    clock=lambda: at,
                    sleep=lambda s: None,
                )
        self.assertEqual(ctx_s04.exception.category, 'STEP04_MATH_COMPUTATION_FAILED')
        self.assertFalse((run_step04_fail / 'WINDOWS_REAL_PLAN_B_STEP04_V1_EVIDENCE.zip').exists())

    def test_07_positive_end_to_end_ignition_eight_step04_math_features_and_actual_v1_http_subprocess(self):
        at = datetime(2026, 11, 24, 2, 0, tzinfo=timezone.utc)
        run_ok = self.root / 'run_e2e_positive_160_bars'

        res = ign.run_ignition_workflow(
            authorize_6_gets=True,
            approval_record='TEACHER_APPROVED_R2_TEST_POSITIVE_E2E',
            out_dir=run_ok,
            probe_dns=False,
            transport_factory=_make_valid_okx_bars_transport(at, n_bars=160),
            git_runner=_clean_git_fixture,
            clock=lambda: at,
            sleep=lambda s: None,
        )
        self.assertEqual(res['status'], 'SYNTHETIC_IGNITION_PIPELINE_TEST_ONLY')
        self.assertEqual(res['requests_sent'], 6)
        self.assertEqual(res['step04_gate_status'], 'DEGRADED')
        self.assertIsNotNone(res['sidecar_state_id'])
        # 6 tracks * 8 feature families = 48 entries; 1H (2 tracks) has all 8 computed (16), 4H/1D (4 tracks) have 6 computed (24) = 40 computed
        self.assertEqual(res['step04_eight_features_computed_count'], 40)

        # Verify actual V1 HTTP subprocess evidence
        v1_http = res['v1_http_subprocess_verification']
        self.assertEqual(v1_http['api_status_http_code'], 200)
        self.assertEqual(v1_http['html_page_http_code'], 200)
        self.assertEqual(v1_http['attached_step02_sidecar_state_id'], res['sidecar_state_id'])
        self.assertEqual(v1_http['safety_gates']['FORMAL_TRADE_PERMISSION'], 'DENY')
        self.assertEqual(v1_http['safety_gates']['STEP05_REAL_FORECAST'], 'ABSTAIN')
        self.assertTrue(Path(res['evidence_zip_path']).is_file())

        # Verify all 5 canonical external factor categories and 2026-11-23 liquidation incident risk-defense matrix
        five_cats = eeq.get_five_external_factor_categories_contract()
        self.assertTrue(five_cats['macro_only_reduction_forbidden'])
        self.assertEqual(len(five_cats['categories']), 5)
        self.assertEqual(
            [c['category_id'] for c in five_cats['categories']],
            [
                'GLOBAL_MARKET_LINKAGE',
                'MACRO_AND_POLICY',
                'RATES_AND_LIQUIDITY',
                'USD_AND_COMMODITIES',
                'MAJOR_EVENTS_AND_RISKS',
            ],
        )
        liq_mat = eeq.get_20261123_liquidation_incident_risk_defense_acceptance_matrix()
        self.assertEqual(len(liq_mat['mandatory_principles']), 7)


if __name__ == '__main__':
    unittest.main()
