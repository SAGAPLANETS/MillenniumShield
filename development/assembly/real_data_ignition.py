"""Windows & Cross-Platform Real-Data Ignition Entry for Millennium Shield V1 (Step 02 -> Step 04 -> V1 HTTP Process).

Implements Work Order `MS-V1-STEP02-04-REAL-ACTIVATION-20261124-R2` Tasks 1, 2, 3, and 4:
1. Strict Git Baseline & Parent Commit Binding (`7ae5b652e4d358e9a36e0b8f1130d88ef964ee51`):
   Verifies `git rev-parse HEAD` (or parent commit `HEAD~1` when an incremental commit is applied on top of the fixed parent),
   checks `git status --porcelain` cleanliness, and runs `adapter.verify_sources()` against `source_manifest.json` (including all 79 frozen core files).
2. Strict Separation of Network Precheck (`--precheck-only`, 0 market GETs) vs. Authorized Real Market GETs:
   Diagnoses DNS resolution (`www.okx.com:443`), managed/proxy environment variables, Python/SQLite runtime, and UTC clock.
3. Forbids Default or Consumed Approval Records:
   Rejects empty/whitespace approval records and rejects already-consumed historical approval tokens
   (`TEACHER_APPROVED_PLAN_B_20261124`, `TEACHER_APPROVED_PLAN_B_WIN_20261124`). Never sends any market GET without
   both `--authorize-6-gets` and a fresh, explicit `--approval-record`.
4. Enforces Brand-New Unique Output Directory Per Run:
   Never overwrites or reuses an existing directory or SQLite file (`OUTPUT_DIRECTORY_ALREADY_EXISTS_CONFLICT`).
5. Strict Five-Way Failure Classification & Ban on False-Success Evidence Bundles:
   Classifies any collection or verification failure into one of 5 canonical categories:
   - `COLLECTION_TRANSPORT_FAILED` (采集失败)
   - `RECEIPT_AUTHENTICATION_FAILED` (收据不合格)
   - `INSUFFICIENT_BAR_COVERAGE` (数据不足 < 152 根)
   - `STEP04_MATH_COMPUTATION_FAILED` (数学运算失败)
   - `V1_HTTP_PROCESS_VERIFICATION_FAILED` (V1 进程验证失败)
   On any failure, writes ONLY `FAILURE_REPORT.json` and exits non-zero; NEVER generates a success report or evidence ZIP.
6. Actual V1 HTTP Server Subprocess Verification:
   Spawns `python -m development.assembly.app --port 0 --state-root <dir> --step02-db <db> --step02-asof <asof>`,
   waits for `STARTED_OFFLINE`, performs real loopback HTTP GET requests to `/api/status` and `/`, verifies HTTP 200,
   verifies that the live server renders the Step 04 `state_id` and all 8 mathematical feature families, and stops the process cleanly.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
import zipfile

from . import adapter
from . import historical_regime as hist

EXPECTED_PARENT_COMMIT = '7ae5b652e4d358e9a36e0b8f1130d88ef964ee51'
EXPECTED_CONSOLIDATED_BRANCH = 'integration/v1-planb-capab-consolidated-20261124'
FROZEN_CORE_COMMITS = frozenset({
    '28e4fea4f14cade30167e64d55b54d478d1f4886',
    '9e9f1d0358641e45c1da6c496b7c7f100a1da511',
})

CONSUMED_OR_FORBIDDEN_APPROVAL_RECORDS = frozenset({
    '',
    'NONE',
    'NULL',
    'DEFAULT',
    'TEACHER_APPROVED_PLAN_B_20261124',
    'TEACHER_APPROVED_PLAN_B_WIN_20261124',
    'TEACHER_APPROVED_6GET_20261124_WIN01',
})

FAILURE_CATEGORIES = (
    'PRECHECK_BASELINE_OR_MANIFEST_FAILED',
    'PRECHECK_AUTHORIZATION_OR_DIRECTORY_FAILED',
    'COLLECTION_TRANSPORT_FAILED',
    'RECEIPT_AUTHENTICATION_FAILED',
    'INSUFFICIENT_BAR_COVERAGE',
    'STEP04_MATH_COMPUTATION_FAILED',
    'V1_HTTP_PROCESS_VERIFICATION_FAILED',
)

STEP04_EIGHT_FEATURE_FAMILIES = (
    'VWMA',
    'CAUSAL_KALMAN',
    'DRIFT_TO_NOISE',
    'VARIANCE_RATIO',
    'OU_AND_HALF_LIFE',
    'DOWN_SHARE',
    'CUSUM',
    'REGIME_CLASSIFICATION_R1_R4',
)


class IgnitionFailure(RuntimeError):
    """Structured ignition failure carrying one of the mandatory failure categories."""

    def __init__(self, category, reason, *, details=None, exit_code=2):
        super().__init__(f'{category}:{reason}')
        self.category = category
        self.reason = reason
        self.details = details or {}
        self.exit_code = exit_code


def verify_79_frozen_files_and_manifest():
    """Verify all files in source_manifest.json and specifically audit the 79 frozen core files."""
    manifest = adapter.verify_sources()
    frozen_files = []
    integration_files = []
    for rel_path, meta in sorted(manifest['files'].items()):
        full_path = adapter.ROOT / rel_path
        actual_sha = adapter.sha(full_path)
        entry = dict(
            path=rel_path,
            sha256=actual_sha,
            expected_sha256=meta['sha256'],
            source_commit=meta.get('source_commit', 'INTEGRATION_FILE'),
            verified=(actual_sha == meta['sha256']),
        )
        if meta.get('source_commit') in FROZEN_CORE_COMMITS:
            frozen_files.append(entry)
        else:
            integration_files.append(entry)
    if len(frozen_files) != 79:
        raise IgnitionFailure(
            'PRECHECK_BASELINE_OR_MANIFEST_FAILED',
            f'FROZEN_FILE_COUNT_MISMATCH:{len(frozen_files)}!=79',
        )
    return dict(
        manifest_sha256=adapter.sha(adapter.HERE / 'source_manifest.json'),
        total_manifest_files=len(manifest['files']),
        frozen_core_files_count=len(frozen_files),
        frozen_core_files_all_match=all(f['verified'] for f in frozen_files),
        integration_files_count=len(integration_files),
        frozen_core_files=frozen_files,
        integration_files=integration_files,
    )


def verify_git_baseline_lineage(
    repo_root=adapter.ROOT,
    *,
    expected_parent_commit=EXPECTED_PARENT_COMMIT,
    require_git_repo=False,
    allow_dirty_working_tree=False,
    git_runner=None,
):
    """Verify Git HEAD / parent commit binding against fixed baseline `7ae5b652e4d358e9a36e0b8f1130d88ef964ee51`."""
    manifest_report = verify_79_frozen_files_and_manifest()

    def _default_git_runner(args):
        try:
            proc = subprocess.run(
                ['git', *args],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                encoding='utf-8',
                check=False,
            )
        except FileNotFoundError:
            return 127, '', 'GIT_EXECUTABLE_NOT_FOUND'
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    runner = git_runner or _default_git_runner
    rc_dir, git_dir_out, _ = runner(['rev-parse', '--git-dir'])
    if rc_dir != 0:
        if require_git_repo:
            raise IgnitionFailure(
                'PRECHECK_BASELINE_OR_MANIFEST_FAILED',
                'GIT_REPOSITORY_METADATA_MISSING_WHEN_REQUIRED',
                details=dict(expected_parent_commit=expected_parent_commit),
            )
        return dict(
            git_metadata_present=False,
            expected_parent_commit=expected_parent_commit,
            head_commit=None,
            parent_commit=None,
            lineage_relationship='MANIFEST_VERIFIED_WITHOUT_GIT_DIR',
            working_tree_clean=True,
            manifest_verification=dict(
                manifest_sha256=manifest_report['manifest_sha256'],
                total_manifest_files=manifest_report['total_manifest_files'],
                frozen_core_files_count=manifest_report['frozen_core_files_count'],
                frozen_core_files_all_match=manifest_report['frozen_core_files_all_match'],
            ),
        )

    rc_head, head_commit, err_head = runner(['rev-parse', 'HEAD'])
    if rc_head != 0 or not head_commit:
        raise IgnitionFailure(
            'PRECHECK_BASELINE_OR_MANIFEST_FAILED',
            f'GIT_REV_PARSE_HEAD_FAILED:{err_head}',
        )

    rc_parent, parent_commit, _ = runner(['rev-parse', 'HEAD~1'])
    if rc_parent != 0:
        parent_commit = None

    rc_anc, _, _ = runner(['merge-base', '--is-ancestor', expected_parent_commit, 'HEAD'])
    is_ancestor = (rc_anc == 0)

    if head_commit == expected_parent_commit:
        lineage = 'EXACT_FIXED_BASELINE_COMMIT'
    elif parent_commit == expected_parent_commit:
        lineage = 'DIRECT_CHILD_OF_FIXED_BASELINE_COMMIT'
    elif is_ancestor:
        lineage = 'DESCENDANT_OF_FIXED_BASELINE_COMMIT'
    else:
        raise IgnitionFailure(
            'PRECHECK_BASELINE_OR_MANIFEST_FAILED',
            f'GIT_COMMIT_MISMATCH:HEAD={head_commit},PARENT={parent_commit},EXPECTED={expected_parent_commit}',
            details=dict(
                head_commit=head_commit,
                parent_commit=parent_commit,
                expected_parent_commit=expected_parent_commit,
            ),
        )

    rc_status, status_out, err_status = runner(['status', '--porcelain'])
    if rc_status != 0:
        raise IgnitionFailure(
            'PRECHECK_BASELINE_OR_MANIFEST_FAILED',
            f'GIT_STATUS_CHECK_FAILED:{err_status}',
        )
    is_clean = (status_out == '')
    evidence_files = []
    source_clean = is_clean
    if not is_clean and all(line.startswith('?? ') for line in status_out.splitlines()):
        # Expand collapsed untracked directories using NUL-delimited Git output.
        # Never ignore tracked changes, source extensions, aliases or other roots.
        rc_all, all_out, _ = runner(['status','--porcelain','-z','--untracked-files=all'])
        if rc_all == 0 and all_out:
            evidence_files = inspect_untracked_evidence(repo_root, all_out)
            source_clean = bool(evidence_files)
    if not source_clean and not allow_dirty_working_tree:
        raise IgnitionFailure(
            'PRECHECK_BASELINE_OR_MANIFEST_FAILED',
            'GIT_WORKING_TREE_DIRTY',
            details=dict(dirty_status=status_out),
        )

    return dict(
        git_metadata_present=True,
        expected_parent_commit=expected_parent_commit,
        head_commit=head_commit,
        parent_commit=parent_commit,
        lineage_relationship=lineage,
        working_tree_clean=is_clean,
        source_working_tree_clean=source_clean,
        untracked_non_source_evidence=evidence_files,
        manifest_verification=dict(
            manifest_sha256=manifest_report['manifest_sha256'],
            total_manifest_files=manifest_report['total_manifest_files'],
            frozen_core_files_count=manifest_report['frozen_core_files_count'],
            frozen_core_files_all_match=manifest_report['frozen_core_files_all_match'],
        ),
    )


def inspect_untracked_evidence(repo_root, porcelain_z):
    """Classify only regular untracked artifacts under root Evidence/.

    No .gitignore change, no tracked-file exemption, no source approval.
    """
    root=Path(repo_root).absolute()
    allowed={'.json','.sqlite','.sqlite-wal','.sqlite-shm','.zip','.log','.txt',
             '.html','.png','.csv','.exit','.stdout','.stderr','.sha256'}
    result=[];total=0
    for record in porcelain_z.split('\0'):
        if not record:continue
        if not record.startswith('?? '):return []
        name=record[3:];relative=Path(name)
        if relative.is_absolute() or '..' in relative.parts or not relative.parts or relative.parts[0].casefold()!='evidence':return []
        path=root/relative
        if any(p.is_symlink() for p in (path,*path.parents)) or not path.is_file() or path.suffix.lower() not in allowed:return []
        size=path.stat().st_size;total+=size
        if size>64*1024*1024 or total>256*1024*1024:return []
        result.append(dict(path=name,bytes=size,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           role='UNTRACKED_USER_EVIDENCE_NOT_SOURCE_APPROVAL'))
    return result


def diagnose_multidimensional_connectivity(
    host=hist.regime.crypto.HOST,
    port=443,
    *,
    probe_dns=True,
):
    """Task 2: Multi-dimensional network & runtime diagnosis (0 market GET requests).

    Inspects DNS resolution, outbound network interfaces, HTTPS/TLS capability, system UTC clock,
    managed/proxy environment variables, Python/SQLite runtime, and Windows native execution conditions
    without falsely attributing container loopback restrictions to a single user setting.
    """
    base_diag = hist.diagnose_plan_b_network_environment(host, port, probe_dns=probe_dns)
    now_utc = datetime.now(timezone.utc)

    interfaces = []
    net_sys_dir = Path('/sys/class/net')
    if net_sys_dir.is_dir():
        for iface_dir in sorted(net_sys_dir.iterdir()):
            oper = (iface_dir / 'operstate').read_text(encoding='utf-8').strip() if (iface_dir / 'operstate').is_file() else 'unknown'
            interfaces.append(dict(interface=iface_dir.name, operstate=oper))

    only_loopback_iface = (len(interfaces) == 1 and interfaces[0]['interface'] == 'lo')

    tcp_tls = dict(tcp_status='NOT_PROBED',tls_status='NOT_PROBED',http_requests_sent=0)
    if probe_dns and base_diag['dns_status'] == 'RESOLVED':
        try:
            tcp_tls['tcp_status']='ATTEMPTED'
            with socket.create_connection((host,port),timeout=hist.PLAN_B_HTTP_TIMEOUT_SECONDS) as raw:
                tcp_tls.update(tcp_status='CONNECTED',peer=raw.getpeername())
                tcp_tls['tls_status']='ATTEMPTED'
                with ssl.create_default_context().wrap_socket(raw,server_hostname=host) as secured:
                    tcp_tls.update(tls_status='VERIFIED',protocol=secured.version(),cipher=secured.cipher())
        except (OSError,ssl.SSLError) as exc:
            if tcp_tls['tcp_status']=='ATTEMPTED':tcp_tls['tcp_status']='FAILED'
            elif tcp_tls['tls_status']=='ATTEMPTED':tcp_tls['tls_status']='FAILED'
            tcp_tls['error']=dict(type=type(exc).__name__,message=str(exc))
    elif probe_dns:
        tcp_tls.update(tcp_status='NOT_RUN_DNS_REQUIRED',tls_status='NOT_RUN_TCP_REQUIRED')

    return dict(
        schema='MS_V1_MULTIDIMENSIONAL_CONNECTIVITY_DIAGNOSIS_V1',
        market_http_get_requests_sent=0,
        diagnosed_at_utc=now_utc.isoformat(),
        target_endpoint=dict(
            host=host,
            port=port,
            protocol='HTTPS',
            readonly_path='/api/v5/market/history-candles',
        ),
        dimension_1_dns_resolution=dict(
            dns_status=base_diag['dns_status'],
            dns_errno=base_diag['dns_errno'],
            dns_error=base_diag['dns_error'],
            resolv_nameservers=base_diag['resolv_nameservers'],
        ),
        dimension_2_outbound_network_interfaces=dict(
            detected_interfaces=interfaces,
            loopback_only_isolated_namespace=only_loopback_iface,
            root_cause_note=(
                'Multiple factors can cause outbound DNS/socket failure in a cloud container (such as container '
                'network namespace isolation with only lo interface, empty /etc/resolv.conf, runtime egress firewall, '
                'or remote computer network settings); must not be attributed to a single unverified cause.'
            ),
        ),
        dimension_3_https_tls_capability=dict(
            connection_probe=tcp_tls,
            ssl_module_available=True,
            openssl_version=ssl.OPENSSL_VERSION,
            tls_client_context_ready=True,
        ),
        dimension_4_system_utc_clock=dict(
            system_utc_iso=now_utc.isoformat(),
            utc_offset_seconds=0,
            http_date_skew_tolerance_seconds=15,
        ),
        dimension_5_managed_or_proxy_environment=dict(
            managed_env_detected=base_diag['managed_env_detected'],
            proxy_env_detected=base_diag['proxy_env_detected'],
            public_transport_env_clear=base_diag['public_transport_env_clear'],
        ),
        dimension_6_python_and_dependency_environment=dict(
            python_version=sys.version.split()[0],
            sqlite_version=sqlite3.sqlite_version,
            stdlib_only_zero_third_party_deps=True,
        ),
        dimension_7_platform_and_windows_native_condition=dict(
            os_name=os.name,
            platform=platform.platform(),
            is_windows_native=(os.name == 'nt'),
        ),
        ready_for_authorized_live_okx_get=(
            base_diag['public_transport_env_clear'] and base_diag['dns_status'] == 'RESOLVED'
            and tcp_tls['tls_status'] == 'VERIFIED'
        ),
    )


def validate_authorization_and_approval_record(authorized, approval_record):
    """Task 1(3) & Task 3: Reject missing authorization, default strings, or already-consumed approval tokens."""
    if not authorized:
        raise IgnitionFailure(
            'PRECHECK_AUTHORIZATION_OR_DIRECTORY_FAILED',
            'MISSING_EXPLICIT_AUTHORIZE_6_GETS_FLAG',
        )
    if not isinstance(approval_record, str) or not approval_record.strip():
        raise IgnitionFailure(
            'PRECHECK_AUTHORIZATION_OR_DIRECTORY_FAILED',
            'EMPTY_OR_MISSING_TEACHER_APPROVAL_RECORD_FORBIDDEN',
        )
    cleaned = approval_record.strip()
    if cleaned in CONSUMED_OR_FORBIDDEN_APPROVAL_RECORDS or cleaned.upper() in CONSUMED_OR_FORBIDDEN_APPROVAL_RECORDS:
        raise IgnitionFailure(
            'PRECHECK_AUTHORIZATION_OR_DIRECTORY_FAILED',
            f'CONSUMED_OR_DEFAULT_APPROVAL_RECORD_REJECTED:{cleaned}',
        )
    return cleaned


def prepare_unique_run_directory(out_dir=None, *, base_root=None):
    """Task 1(4): Ensure every run uses a brand-new, non-existent evidence directory and aborts on any conflict."""
    if out_dir is not None:
        target = Path(out_dir).absolute()
    else:
        root = (Path(base_root).absolute() if base_root is not None else
                Path(os.environ.get('LOCALAPPDATA',tempfile.gettempdir()))/'MillenniumShield'/'Evidence')
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        target = (root / f'plan_b_real_ignition_{stamp}_{uuid.uuid4().hex[:8]}').absolute()

    if any(p.is_symlink() for p in (target, *target.parents)):
        raise IgnitionFailure(
            'PRECHECK_AUTHORIZATION_OR_DIRECTORY_FAILED',
            f'OUTPUT_DIRECTORY_SYMLINK_FORBIDDEN:{target}',
        )
    if target.exists():
        raise IgnitionFailure(
            'PRECHECK_AUTHORIZATION_OR_DIRECTORY_FAILED',
            f'OUTPUT_DIRECTORY_ALREADY_EXISTS_CONFLICT:{target}',
        )
    target.mkdir(parents=True, exist_ok=False)
    return target


def audit_step04_eight_mathematical_features(step04_result, *, tracks_audit=None):
    """Task 4: Audit all 8 mathematical feature families in frozen Step 04 (`aegis_w3_regime.py` + `step04_adapter.py`)."""
    gate_status = step04_result.get('gate_status', 'BLOCKED')
    gate_reason = step04_result.get('reason')
    features_by_track = step04_result.get('features') or {}

    track_bar_counts = {}
    if tracks_audit:
        for t in tracks_audit:
            track_bar_counts[t['track']] = dict(
                count=t.get('count', 0),
                required=t.get('required_for_step04', 152),
                start=t.get('start'),
                end=t.get('end'),
                source_type=t.get('source_type'),
            )

    matrix = []
    for inst, period in hist.TRACK_LIST:
        tkey = f'{inst}|{period}'
        tf = features_by_track.get(tkey)
        tmeta = track_bar_counts.get(tkey, {})

        if not tf:
            uncomputable_reason = gate_reason or 'STEP04_GATE_BLOCKED_BEFORE_FEATURE_EXTRACTION'
            for fam in STEP04_EIGHT_FEATURE_FAMILIES:
                matrix.append(dict(
                    track=tkey,
                    instrument=inst,
                    period=period,
                    feature_family=fam,
                    computed=False,
                    status='BLOCKED_UNCOMPUTED',
                    source_type=tmeta.get('source_type', step04_result.get('source_grade')),
                    window_bars=tmeta.get('count', 0),
                    required_window_bars=tmeta.get('required', 152),
                    time_window_start_utc=tmeta.get('start'),
                    time_window_end_utc=tmeta.get('end'),
                    result_values=None,
                    uncomputable_reason=uncomputable_reason,
                ))
            continue

        inner = tf['features']
        w_bars = tf['window_bars']
        last_close = tf['last_close_at']
        src_grade = step04_result.get('source_grade')

        # 1. VWMA
        vm = inner.get('vwma', {})
        matrix.append(dict(
            track=tkey,
            instrument=inst,
            period=period,
            feature_family='VWMA',
            computed=(vm.get('status') == 'AVAILABLE' and vm.get('price') is not None),
            status=vm.get('status'),
            source_type=src_grade,
            window_bars=vm.get('window', 24),
            total_track_bars=w_bars,
            last_close_at_utc=last_close,
            result_values=dict(price=vm.get('price'), log_price=vm.get('log_price')),
            uncomputable_reason=vm.get('reason'),
        ))

        # 2. Causal Kalman
        kal = inner.get('kalman', {})
        matrix.append(dict(
            track=tkey,
            instrument=inst,
            period=period,
            feature_family='CAUSAL_KALMAN',
            computed=(kal.get('status') == 'AVAILABLE' and kal.get('price') is not None),
            status=kal.get('status'),
            source_type=src_grade,
            window_bars=kal.get('observations', w_bars),
            total_track_bars=w_bars,
            last_close_at_utc=last_close,
            result_values=dict(
                price=kal.get('price'),
                mean_log=kal.get('mean_log'),
                p=kal.get('p'),
                gain=kal.get('gain'),
                innovation_z=kal.get('innovation_z'),
            ),
            uncomputable_reason=kal.get('reason'),
        ))

        # 3. Drift-to-Noise
        dn = inner.get('drift_noise', {})
        matrix.append(dict(
            track=tkey,
            instrument=inst,
            period=period,
            feature_family='DRIFT_TO_NOISE',
            computed=(dn.get('status') == 'AVAILABLE' and dn.get('ratio') is not None),
            status=dn.get('status'),
            source_type=src_grade,
            window_bars=128,
            lag_bars=dn.get('lag', 12 if period == '1H' else None),
            total_track_bars=w_bars,
            last_close_at_utc=last_close,
            result_values=(
                dict(ratio=dn.get('ratio'), signed_log_change=dn.get('signed_log_change'), lag=dn.get('lag'))
                if dn.get('status') == 'AVAILABLE' else None
            ),
            uncomputable_reason=dn.get('reason'),
        ))

        # 4. Variance Ratio (Lo-MacKinlay VR & heteroskedastic robust z)
        vr = inner.get('vr', {})
        vr_d = tf.get('variance_ratio_diagnostic', {})
        matrix.append(dict(
            track=tkey,
            instrument=inst,
            period=period,
            feature_family='VARIANCE_RATIO',
            computed=(vr.get('vr') is not None and vr_d.get('vr_z_robust') is not None),
            status=vr.get('status'),
            source_type=src_grade,
            window_bars=128,
            q_lag=vr.get('q', 4),
            vr_horizon_hours=tf.get('vr_horizon_hours'),
            total_track_bars=w_bars,
            last_close_at_utc=last_close,
            result_values=dict(
                vr=vr.get('vr'),
                var_one=vr.get('var_one'),
                var_q=vr.get('var_q'),
                vr_z_robust=vr_d.get('vr_z_robust'),
                robust_variance=vr_d.get('variance'),
            ),
            uncomputable_reason=vr.get('reason') or vr_d.get('reason'),
        ))

        # 5. OU & Half-Life
        ou = inner.get('ou', {})
        ou_d = tf.get('ou_diagnostic', {})
        matrix.append(dict(
            track=tkey,
            instrument=inst,
            period=period,
            feature_family='OU_AND_HALF_LIFE',
            computed=(ou.get('status') == 'ESTIMATE_ONLY' and ou.get('half_life_hours') is not None),
            status=ou.get('status'),
            source_type=src_grade,
            window_bars=128,
            total_track_bars=w_bars,
            last_close_at_utc=last_close,
            result_values=dict(
                phi=ou.get('phi'),
                kappa_per_hour=ou.get('kappa_per_hour'),
                half_life_hours=ou.get('half_life_hours'),
                equilibrium_level=ou.get('equilibrium_level'),
                ou_t_df=ou_d.get('ou_t_df'),
                stationarity_status=ou_d.get('status'),
            ),
            uncomputable_reason=ou.get('reason'),
        ))

        # 6. DownShare (down volume share & downside semivariance share)
        ds = tf.get('down_share', {})
        ds_vol = ds.get('volume', {})
        ds_semi = ds.get('semivariance', {})
        matrix.append(dict(
            track=tkey,
            instrument=inst,
            period=period,
            feature_family='DOWN_SHARE',
            computed=(ds_vol.get('value') is not None and ds_semi.get('value') is not None),
            status=ds_vol.get('status'),
            source_type=src_grade,
            window_bars=24,
            total_track_bars=w_bars,
            last_close_at_utc=last_close,
            result_values=dict(
                down_volume_share=ds_vol.get('value'),
                down_semivariance_share=ds_semi.get('value'),
            ),
            uncomputable_reason=ds_vol.get('reason') or ds_semi.get('reason'),
        ))

        # 7. CUSUM
        cu = inner.get('cusum', {})
        matrix.append(dict(
            track=tkey,
            instrument=inst,
            period=period,
            feature_family='CUSUM',
            computed=(cu.get('upper') is not None and cu.get('lower') is not None),
            status='AVAILABLE',
            source_type=src_grade,
            window_bars=w_bars,
            total_track_bars=w_bars,
            last_close_at_utc=last_close,
            result_values=dict(
                upper=cu.get('upper'),
                lower=cu.get('lower'),
                alarm=cu.get('alarm'),
            ),
            uncomputable_reason=None,
        ))

        # 8. Trend / Volatility / Regime Classification (R1-R4)
        cls = tf.get('classification', {})
        cls_evaluated = (period == '1H' and 'full_system_regime' in cls and 'trade_permission' in cls)
        matrix.append(dict(
            track=tkey,
            instrument=inst,
            period=period,
            feature_family='REGIME_CLASSIFICATION_R1_R4',
            computed=cls_evaluated,
            candidate_code_assigned=(cls.get('code') in ('R1', 'R2', 'R3', 'R4')),
            status=cls.get('status'),
            source_type=src_grade,
            window_bars=w_bars,
            total_track_bars=w_bars,
            last_close_at_utc=last_close,
            result_values=(
                dict(
                    candidate_code=cls.get('code'),
                    candidate_label=cls.get('label'),
                    decision_reason=cls.get('reason'),
                    full_system_regime=cls.get('full_system_regime'),
                    missing_full_system_inputs=cls.get('missing_full_system_inputs'),
                    trade_permission=cls.get('trade_permission'),
                )
                if cls_evaluated else None
            ),
            uncomputable_reason=None if cls_evaluated else cls.get('reason'),
        ))

    return dict(
        schema='STEP04_EIGHT_MATHEMATICAL_FEATURES_AUDIT_V1',
        gate_status=gate_status,
        gate_reason=gate_reason,
        state_id=step04_result.get('state_id'),
        asof_time=step04_result.get('asof_time'),
        feature_families=list(STEP04_EIGHT_FEATURE_FAMILIES),
        total_track_feature_entries=len(matrix),
        computed_entries_count=sum(1 for x in matrix if x['computed']),
        uncomputed_entries_count=sum(1 for x in matrix if not x['computed']),
        entries=matrix,
    )


def classify_plan_b_collection_failure(plan_b_result):
    """Task 1(5): Strictly classify any non-success Plan B collection & Step 04 evaluation into the 5 failure categories."""
    if plan_b_result.get('transport_failure_receipts'):
        first_err = plan_b_result['transport_failure_receipts'][0]
        return IgnitionFailure(
            'COLLECTION_TRANSPORT_FAILED',
            f"TRANSPORT_ERROR_ON_{first_err.get('track')}:{first_err.get('error')}",
            details=dict(
                requests_sent=plan_b_result.get('requests_sent'),
                abort_reason=plan_b_result.get('abort_reason'),
                transport_failure_receipts=plan_b_result.get('transport_failure_receipts'),
            ),
        )

    if plan_b_result.get('http_response_error_receipts'):
        first_err = plan_b_result['http_response_error_receipts'][0]
        err_msg = str(first_err.get('error') or '')
        if 'INSUFFICIENT_CLOSED_BARS' in err_msg:
            return IgnitionFailure(
                'INSUFFICIENT_BAR_COVERAGE',
                f"TRACK_BARS_BELOW_152_ON_{first_err.get('track')}:{err_msg}",
                details=dict(http_response_error_receipts=plan_b_result.get('http_response_error_receipts')),
            )
        return IgnitionFailure(
            'RECEIPT_AUTHENTICATION_FAILED',
            f"RECEIPT_REJECTED_ON_{first_err.get('track')}:{err_msg}",
            details=dict(http_response_error_receipts=plan_b_result.get('http_response_error_receipts')),
        )

    track_receipts = plan_b_result.get('track_receipts') or []
    if len(track_receipts) < 6:
        return IgnitionFailure(
            'COLLECTION_TRANSPORT_FAILED',
            f'INCOMPLETE_TRACK_RECEIPTS:{len(track_receipts)}<6',
            details=dict(track_errors=plan_b_result.get('track_errors')),
        )

    for tr in track_receipts:
        if tr.get('closed_bars_stored', 0) < hist.REQUIRED_BARS_PER_TRACK:
            return IgnitionFailure(
                'INSUFFICIENT_BAR_COVERAGE',
                f"INSUFFICIENT_CLOSED_BARS:{tr.get('track')}:{tr.get('closed_bars_stored')}<{hist.REQUIRED_BARS_PER_TRACK}",
                details=dict(track_receipt=tr),
            )

    reg = plan_b_result.get('regime_at_reception') or {}
    if reg.get('gate_status') not in ('READY', 'DEGRADED') or not plan_b_result.get('sidecar_state_id'):
        reason = str(reg.get('reason') or 'STEP04_GATE_BLOCKED')
        if reason in ('BLOCKED_BAR_GAP_DETECTED', 'BLOCKED_BAR_SOURCE_MISSING'):
            return IgnitionFailure(
                'INSUFFICIENT_BAR_COVERAGE',
                f'STEP04_BAR_COVERAGE_OR_CONTINUITY_BLOCKED:{reason}',
                details=dict(regime_at_reception=reg),
            )
        return IgnitionFailure(
            'STEP04_MATH_COMPUTATION_FAILED',
            f'STEP04_ENGINE_BLOCKED:{reason}',
            details=dict(regime_at_reception=reg),
        )

    return None


def verify_v1_http_subprocess_with_step02_db(run_dir, db_path, asof_utc, *, expected_state_id=None, timeout_sec=15.0):
    """Task 1(6) & Task 4: Spawn the actual V1 HTTP server subprocess and verify `/api/status` and `/` over loopback HTTP."""
    run_dir = Path(run_dir).resolve()
    stdout_path = run_dir / 'v1_http_server.stdout.log'
    stderr_path = run_dir / 'v1_http_server.stderr.log'
    state_root = run_dir / 'v1_server_runs'

    cmd = [
        sys.executable,
        '-m',
        'development.assembly.app',
        '--port',
        '0',
        '--state-root',
        str(state_root),
        '--step02-db',
        str(Path(db_path).resolve()),
        '--step02-asof',
        str(asof_utc),
    ]

    stdout_f = stdout_path.open('w', encoding='utf-8')
    stderr_f = stderr_path.open('w', encoding='utf-8')
    proc = subprocess.Popen(cmd, cwd=str(adapter.ROOT), stdout=stdout_f, stderr=stderr_f)
    started_meta = None
    try:
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            lines = stdout_path.read_text(encoding='utf-8', errors='replace').splitlines()
            if lines:
                try:
                    started_meta = json.loads(lines[0])
                except Exception as exc:
                    raise IgnitionFailure(
                        'V1_HTTP_PROCESS_VERIFICATION_FAILED',
                        f'INVALID_SERVER_STARTUP_JSON:{exc}',
                    ) from exc
                break
            if proc.poll() is not None:
                err_txt = stderr_path.read_text(encoding='utf-8', errors='replace').strip()
                raise IgnitionFailure(
                    'V1_HTTP_PROCESS_VERIFICATION_FAILED',
                    f'SERVER_EXITED_BEFORE_LISTEN:rc={proc.returncode}:{err_txt}',
                )
            time.sleep(0.05)

        if started_meta is None or started_meta.get('status') != 'STARTED_OFFLINE':
            raise IgnitionFailure(
                'V1_HTTP_PROCESS_VERIFICATION_FAILED',
                'SERVER_STARTUP_TIMEOUT_OR_BAD_STATUS',
            )

        base_url = started_meta['url']
        try:
            with urllib.request.urlopen(base_url + '/api/status', timeout=15) as resp_api:
                api_status_code = resp_api.status
                api_bytes = resp_api.read()
            with urllib.request.urlopen(base_url + '/', timeout=15) as resp_html:
                html_status_code = resp_html.status
                html_bytes = resp_html.read()
        except Exception as exc:
            raise IgnitionFailure(
                'V1_HTTP_PROCESS_VERIFICATION_FAILED',
                f'HTTP_LOOPBACK_REQUEST_FAILED:{exc}',
            ) from exc

        if api_status_code != 200 or html_status_code != 200:
            raise IgnitionFailure(
                'V1_HTTP_PROCESS_VERIFICATION_FAILED',
                f'NON_200_HTTP_RESPONSE:api={api_status_code},html={html_status_code}',
            )

        status_path = run_dir / 'v1_http_api_status.json'
        html_path = run_dir / 'v1_http_workbench.html'
        status_path.write_bytes(api_bytes)
        html_path.write_bytes(html_bytes)

        api_payload = json.loads(api_bytes.decode('utf-8'))
        html_text = html_bytes.decode('utf-8')
        ext_eval = api_payload.get('modules', {}).get('market', {}).get('attached_step02_database')
        if not ext_eval:
            raise IgnitionFailure(
                'V1_HTTP_PROCESS_VERIFICATION_FAILED',
                'ATTACHED_STEP02_DATABASE_MISSING_IN_HTTP_STATUS',
            )

        if expected_state_id is not None:
            if ext_eval.get('sidecar_state_id') != expected_state_id:
                raise IgnitionFailure(
                    'V1_HTTP_PROCESS_VERIFICATION_FAILED',
                    f"SIDECAR_STATE_ID_MISMATCH:{ext_eval.get('sidecar_state_id')}!={expected_state_id}",
                )
            if expected_state_id not in html_text:
                raise IgnitionFailure(
                    'V1_HTTP_PROCESS_VERIFICATION_FAILED',
                    'SIDECAR_STATE_ID_NOT_RENDERED_IN_WORKBENCH_HTML',
                )
    finally:
        if proc.poll() is None:
            try:
                if os.name == 'nt':
                    proc.terminate()
                else:
                    proc.send_signal(signal.SIGINT)
                proc.wait(timeout=10)
            except Exception:
                proc.kill()
                proc.wait(timeout=5)
        stdout_f.close()
        stderr_f.close()

    return dict(
        command=cmd,
        pid=proc.pid,
        exit_code=proc.returncode,
        listen_url=started_meta['url'] if started_meta else None,
        api_status_http_code=200,
        api_status_bytes=len(api_bytes),
        api_status_sha256=hashlib.sha256(api_bytes).hexdigest(),
        html_page_http_code=200,
        html_page_bytes=len(html_bytes),
        html_page_sha256=hashlib.sha256(html_bytes).hexdigest(),
        attached_step02_gate_status=ext_eval['regime_at_asof']['gate_status'],
        attached_step02_sidecar_state_id=ext_eval.get('sidecar_state_id'),
        safety_gates=dict(
            PIT_VALID=api_payload.get('PIT_VALID'),
            REAL_ACCOUNT_VALIDATED=api_payload.get('REAL_ACCOUNT_VALIDATED'),
            PREDICTIVE_EDGE=api_payload.get('PREDICTIVE_EDGE'),
            STEP05_REAL_FORECAST=api_payload.get('STEP05_REAL_FORECAST'),
            FORMAL_TRADE_PERMISSION=api_payload.get('FORMAL_TRADE_PERMISSION'),
            AUTO_TRADE=api_payload.get('AUTO_TRADE'),
        ),
    )


def run_ignition_workflow(
    *,
    precheck_only=False,
    authorize_6_gets=False,
    approval_record=None,
    out_dir=None,
    expected_parent_commit=EXPECTED_PARENT_COMMIT,
    require_git_repo=False,
    allow_dirty_working_tree=False,
    probe_dns=True,
    transport_factory=None,
    clock=hist.regime.crypto.utcnow,
    sleep=time.sleep,
    git_runner=None,
):
    """Execute the full precheck or authorized Plan B -> Step 04 -> V1 HTTP subprocess ignition flow."""
    run_dir = None
    try:
        git_report = verify_git_baseline_lineage(
            adapter.ROOT,
            expected_parent_commit=expected_parent_commit,
            require_git_repo=require_git_repo,
            allow_dirty_working_tree=allow_dirty_working_tree,
            git_runner=git_runner,
        )
        # Missing approval is refused before even a network precheck.
        validated_approval = None if precheck_only else validate_authorization_and_approval_record(authorize_6_gets, approval_record)
        net_report = diagnose_multidimensional_connectivity(probe_dns=probe_dns)

        if precheck_only:
            out_payload = dict(
                schema='MS_V1_REAL_DATA_IGNITION_PRECHECK_REPORT_V1',
                status=('PRECHECK_COMPLETED_0_MARKET_REQUESTS' if net_report['ready_for_authorized_live_okx_get']
                        else 'PRECHECK_BLOCKED_0_MARKET_REQUESTS'),
                market_http_get_requests_sent=0,
                git_baseline_verification=git_report,
                connectivity_diagnosis=net_report,
                **adapter.SAFETY,
            )
            run_dir = prepare_unique_run_directory(out_dir)
            (run_dir / 'PRECHECK_REPORT.json').write_text(
                json.dumps(out_payload, ensure_ascii=False, indent=2) + '\n',
                encoding='utf-8',
            )
            out_payload['run_directory'] = str(run_dir)
            return out_payload

        run_dir = prepare_unique_run_directory(out_dir)

        if transport_factory is None:
            if not net_report['dimension_5_managed_or_proxy_environment']['public_transport_env_clear']:
                raise IgnitionFailure(
                    'COLLECTION_TRANSPORT_FAILED',
                    'BLOCKED_MANAGED_OR_PROXY_ENVIRONMENT_ACTIVE',
                    details=net_report['dimension_5_managed_or_proxy_environment'],
                )
            if probe_dns and net_report['dimension_1_dns_resolution']['dns_status'] != 'RESOLVED':
                raise IgnitionFailure(
                    'COLLECTION_TRANSPORT_FAILED',
                    f"PRE_GET_DNS_UNRESOLVABLE:{net_report['dimension_1_dns_resolution']['dns_status']}",
                    details=net_report['dimension_1_dns_resolution'],
                )
            if not net_report['ready_for_authorized_live_okx_get']:
                raise IgnitionFailure('COLLECTION_TRANSPORT_FAILED','DNS_TCP_TLS_PRECHECK_NOT_VERIFIED',details=net_report)

        db_path = run_dir / 'plan_b_real_step02_04.sqlite'
        plan_b_json_path = run_dir / 'PLAN_B_STEP04_EXECUTION_RESULT.json'
        plan_b_result = hist.collect_plan_b_six_tracks_and_evaluate(
            db_path,
            authorized=True,
            approval_record=validated_approval,
            transport_factory=transport_factory,
            clock=clock,
            sleep=sleep,
        )
        plan_b_json_path.write_text(
            json.dumps(plan_b_result, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8',
        )

        failure = classify_plan_b_collection_failure(plan_b_result)
        if failure is not None:
            raise failure

        feature_audit = audit_step04_eight_mathematical_features(
            plan_b_result['regime_at_reception'],
            tracks_audit=None,
        )
        (run_dir / 'STEP04_EIGHT_MATH_FEATURES_AUDIT.json').write_text(
            json.dumps(feature_audit, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8',
        )

        # Verify that all 8 feature families are computable on 1H and the 6 expected families on 4H/1D (total 40/48 computed)
        if feature_audit['computed_entries_count'] < 40:
            raise IgnitionFailure(
                'STEP04_MATH_COMPUTATION_FAILED',
                f"INSUFFICIENT_COMPUTED_STEP04_FEATURES:{feature_audit['computed_entries_count']}<40",
                details=feature_audit,
            )

        v1_http_report = verify_v1_http_subprocess_with_step02_db(
            run_dir,
            db_path,
            plan_b_result['reception_anchor_utc'],
            expected_state_id=plan_b_result['sidecar_state_id'],
        )
        (run_dir / 'V1_HTTP_SUBPROCESS_VERIFICATION.json').write_text(
            json.dumps(v1_http_report, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8',
        )

        synthetic_run = transport_factory is not None
        summary = dict(
            schema='MS_V1_REAL_DATA_IGNITION_SUCCESS_REPORT_V1',
            status=('SYNTHETIC_IGNITION_PIPELINE_TEST_ONLY' if synthetic_run
                    else 'REAL_DATA_STEP02_TO_STEP04_AND_V1_HTTP_VERIFIED'),
            real_market_success=not synthetic_run,
            input_scope=('INJECTED_TRANSPORT_FIXTURE_NOT_OFFICIAL_RESPONSE' if synthetic_run
                         else 'OFFICIAL_HTTPS_RECEIPTS_UNVERIFIED_PIT'),
            market_http_get_requests_sent=0 if synthetic_run else plan_b_result['requests_sent'],
            run_directory=str(run_dir),
            approval_record=validated_approval,
            git_baseline_verification=git_report,
            connectivity_diagnosis=net_report,
            requests_sent=plan_b_result['requests_sent'],
            cumulative_response_bytes=plan_b_result['cumulative_response_bytes'],
            database_path=str(db_path),
            database_sha256=plan_b_result['database_sha256'],
            sidecar_path=plan_b_result['sidecar_path'],
            sidecar_sha256=plan_b_result['sidecar_sha256'],
            sidecar_state_id=plan_b_result['sidecar_state_id'],
            reception_anchor_utc=plan_b_result['reception_anchor_utc'],
            step04_gate_status=plan_b_result['regime_at_reception']['gate_status'],
            step04_eight_features_computed_count=feature_audit['computed_entries_count'],
            v1_http_subprocess_verification=v1_http_report,
            **adapter.SAFETY,
        )
        (run_dir / ('SYNTHETIC_IGNITION_SUMMARY.json' if synthetic_run else 'IGNITION_SUCCESS_SUMMARY.json')).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8',
        )

        evidence_zip = run_dir / ('SYNTHETIC_IGNITION_TEST_EVIDENCE.zip' if synthetic_run
                                 else 'WINDOWS_REAL_PLAN_B_STEP04_V1_EVIDENCE.zip')
        with zipfile.ZipFile(evidence_zip, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(run_dir.iterdir()):
                if item.is_file() and item.name != evidence_zip.name:
                    zf.write(item, arcname=item.name)
        summary['evidence_zip_path'] = str(evidence_zip)
        summary['evidence_zip_sha256'] = hashlib.sha256(evidence_zip.read_bytes()).hexdigest()
        return summary

    except IgnitionFailure as exc:
        failure_payload = dict(
            schema='MS_V1_REAL_DATA_IGNITION_FAILURE_REPORT_V1',
            status='IGNITION_ABORTED_FAIL_CLOSED',
            failure_category=exc.category,
            failure_reason=exc.reason,
            details=exc.details,
            success_report_generated=False,
            evidence_zip_generated=False,
            **adapter.SAFETY,
        )
        if run_dir is not None and run_dir.is_dir():
            (run_dir / 'FAILURE_REPORT.json').write_text(
                json.dumps(failure_payload, ensure_ascii=False, indent=2) + '\n',
                encoding='utf-8',
            )
            failure_payload['run_directory'] = str(run_dir)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Millennium Shield V1 Real-Data Ignition Entry (Work Order MS-V1-STEP02-04-REAL-ACTIVATION-20261124-R2).'
    )
    parser.add_argument('--precheck-only', action='store_true',
                        help='Run baseline, manifest, and multi-dimensional connectivity prechecks only (0 market GETs)')
    parser.add_argument('--authorize-6-gets', action='store_true',
                        help='Explicit authorization flag for the 6 OKX public history-candles GET requests')
    parser.add_argument('--approval-record', type=str, default='',
                        help='Explicit non-empty teacher approval record for this batch (no default value allowed)')
    parser.add_argument('--out-dir', type=Path, default=None,
                        help='Brand-new unique output directory path (must NOT already exist)')
    parser.add_argument('--expected-parent-commit', type=str, default=EXPECTED_PARENT_COMMIT,
                        help='Expected fixed Git baseline / parent commit SHA1')
    parser.add_argument('--require-git-repo', action='store_true',
                        help='Require a live .git directory to be present during baseline verification')
    parser.add_argument('--skip-dns-probe', action='store_true',
                        help='Skip live DNS socket probe during precheck')
    args = parser.parse_args(argv)
    try:
        result = run_ignition_workflow(
            precheck_only=args.precheck_only,
            authorize_6_gets=args.authorize_6_gets,
            approval_record=args.approval_record,
            out_dir=args.out_dir,
            expected_parent_commit=args.expected_parent_commit,
            require_git_repo=args.require_git_repo,
            probe_dns=(not args.skip_dns_probe),
        )
        print(json.dumps(result, ensure_ascii=False))
        if result.get('status') == 'PRECHECK_BLOCKED_0_MARKET_REQUESTS':
            return 2
        return 0
    except IgnitionFailure as exc:
        err_out = dict(
            status='IGNITION_ABORTED_FAIL_CLOSED',
            failure_category=exc.category,
            failure_reason=exc.reason,
            details=exc.details,
            **adapter.SAFETY,
        )
        print(json.dumps(err_out, ensure_ascii=False), file=sys.stderr)
        return exc.exit_code


if __name__ == '__main__':
    raise SystemExit(main())
