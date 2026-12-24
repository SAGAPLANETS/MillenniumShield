"""Single RUN supervisor for the isolated REST acceptance candidate."""

import argparse
from contextlib import contextmanager
import ctypes as win
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
import time
from uuid import UUID, uuid4

from . import rest_analysis_feed as feed, verified_rest_view as view
from ..collectors import release_binding, rest_clock, rest_clock_preflight, rest_live_permit as permit
from ..collectors.rest_candidate_tracks import SUSTAINED
from ..collectors.rest_step04_handoff import ensure_market_timezone, replay_closed_trial


TRIALS = feed.LEGACY_RUN_ROOT
CONTINUITY = TRIALS/'step02-30m-198get-20261201-recovery'
BIN = feed.EVIDENCE_ROOT/'bin'/'MillenniumShieldCommandCenter.exe'
MODULE = 'development.assembly.integrated_rest_run'
MANIFESTS = {
    # The launcher pins the closed historical inputs and verifies all contents.
    CONTINUITY: '70deee5802b25d35959ef1f08ed567a5b98e95b8f7ce00ce1bdea07ad1c54431',
    view.RUN: view.MANIFEST_SHA,
}


def authorization_status():
    """The former one-use trial cannot authorize another process or a restart."""
    pinned_source(CONTINUITY)
    permit = feed.read(CONTINUITY/'permit.json')
    result = feed.read(CONTINUITY/'result.json')
    if (permit['run_id'] != result['run_id'] or permit['duration_seconds'] != 1800
            or permit['max_gets'] != 198 or result['max_public_gets'] != 198):
        raise ValueError('PUBLIC_AUTHORIZATION_LEDGER_MISMATCH')
    end = datetime.fromisoformat(permit['started_at'])+timedelta(seconds=permit['duration_seconds'])
    if result['stop_reason'] == 'DURATION_LIMIT' and datetime.now(timezone.utc) >= end:
        return 'PUBLIC_AUTHORIZATION_WINDOW_CLOSED'
    return 'PUBLIC_AUTHORIZATION_NOT_AVAILABLE_FOR_NEW_RUN'


class BasicLimits(win.Structure):
    _fields_ = [('process_time', win.c_longlong), ('job_time', win.c_longlong), ('flags', wintypes.DWORD),
                ('min_working_set', win.c_size_t), ('max_working_set', win.c_size_t),
                ('active_processes', wintypes.DWORD), ('affinity', win.c_size_t),
                ('priority', wintypes.DWORD), ('scheduling', wintypes.DWORD)]


class JobLimits(win.Structure):
    _fields_ = [('basic', BasicLimits), ('io_counters', win.c_ulonglong*6),
                ('process_memory', win.c_size_t), ('job_memory', win.c_size_t),
                ('peak_process_memory', win.c_size_t), ('peak_job_memory', win.c_size_t)]


def kernel_spec():
    kernel = win.WinDLL('kernel32', use_last_error=True)
    for name, result, arguments in (
        ('CreateMutexW', wintypes.HANDLE, (win.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)),
        ('CreateJobObjectW', wintypes.HANDLE, (win.c_void_p, wintypes.LPCWSTR)),
        ('SetInformationJobObject', wintypes.BOOL, (wintypes.HANDLE, win.c_int, win.c_void_p, wintypes.DWORD)),
        ('AssignProcessToJobObject', wintypes.BOOL, (wintypes.HANDLE, wintypes.HANDLE)),
        ('GetCurrentProcess', wintypes.HANDLE, ()),
        ('CloseHandle', wintypes.BOOL, (wintypes.HANDLE,)),
    ):
        method = getattr(kernel, name)
        method.restype, method.argtypes = result, arguments
    return kernel


@contextmanager
def windows_lease():
    kernel = kernel_spec()
    mutex = kernel.CreateMutexW(None, False, r'Global\MillenniumShield.REST.AcceptanceV1')
    if not mutex:
        raise win.WinError(win.get_last_error())
    try:
        if win.get_last_error() == 183:
            raise ValueError('REST_RUN_ALREADY_ACTIVE')
        job = kernel.CreateJobObjectW(None, None)
        if not job:
            raise win.WinError(win.get_last_error())
        limits = JobLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not (kernel.SetInformationJobObject(job, 9, win.byref(limits), win.sizeof(limits))
                and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
            error = win.get_last_error()
            kernel.CloseHandle(job)
            raise win.WinError(error)
        # The Job contains this supervisor, so keep its non-inherited handle
        # until process exit. The OS then reaps any remaining descendants.
        yield
    finally:
        kernel.CloseHandle(mutex)


def event(stream, action, **fields):
    row = dict(event=action, at=datetime.now(timezone.utc).isoformat(), mono_ns=time.monotonic_ns(),
               pid=os.getpid(), **fields)
    stream.write(json.dumps(row, ensure_ascii=False)+'\n')
    stream.flush()
    os.fsync(stream.fileno())


def pinned_source(source):
    manifest = source/'SHA256SUMS.txt'
    if view.digest(manifest)!=MANIFESTS[source]:
        raise ValueError('REPLAY_SOURCE_MANIFEST_CHANGED')
    for line in manifest.read_text(encoding='utf-8').splitlines():
        expected, rel = line.split('  ', 1)
        path = (source/rel).resolve()
        if not path.is_relative_to(source.resolve()) or view.digest(path)!=expected:
            raise ValueError('REPLAY_SOURCE_ARTIFACT_CHANGED:'+rel)


def publish_replay(source, directory, target_feed):
    pinned_source(source)
    if not directory.exists():
        staging = directory.with_name(directory.name+'-staging-'+uuid4().hex)
        analysis_root = staging/'step04-analysis'
        staging.mkdir()
        copyfile(source/'permit.json', staging/'permit.json')
        if replay_closed_trial(source, analysis_root) != 0:
            raise ValueError('SEALED_STEP04_REPLAY_BLOCKED')
        result = feed.read(analysis_root/'step04-result.json')
        report = dict(run_id=result['run_id'], trigger='sealed-replay', step04=result['step04'])
        with (analysis_root/'receipt.json').open('x', encoding='utf-8') as stream:
            json.dump(report, stream, ensure_ascii=False, allow_nan=False)
        staging.rename(directory)
    receipt = directory/'step04-analysis'/'receipt.json'
    published = feed.publish(directory, receipt, feed=target_feed, source='SEALED_REPLAY')
    return published, feed.read(receipt)['step04']['state_id']


def replay(session):
    sys.addaudithook(view.forbid_network)
    directory = feed.EVIDENCE_ROOT/'sessions'/session
    owner = feed.read(directory/'owner.json')
    if owner != {'session': session, 'supervisor': os.getppid()}:
        raise ValueError('REPLAY_WORKER_OUTSIDE_RUN_LIFECYCLE')
    with (directory/'worker-events.jsonl').open('a', encoding='utf-8') as log:
        target_feed = feed.FEED_ROOT/session
        for index, source in enumerate(MANIFESTS, 1):
            published, state = publish_replay(source, feed.RUN_ROOT/f'{session}-{index}', target_feed)
            event(log, 'SEALED_PUBLICATION', source=source.name, published=published, state_id=state)
            if index==1:
                time.sleep(13)  # Give the 10-second native timer time to show frame one.
    return 0


def run_replay():
    sys.addaudithook(view.forbid_network)
    with windows_lease():
        session = uuid4().hex
        directory = feed.EVIDENCE_ROOT/'sessions'/session
        directory.mkdir(parents=True)
        feed.RUN_ROOT.mkdir(exist_ok=True)
        with (directory/'owner.json').open('x', encoding='utf-8') as owner:
            json.dump(dict(session=session, supervisor=os.getpid()), owner)
        with (directory/'events.jsonl').open('a', encoding='utf-8') as log, (directory/'worker.log').open('ab') as output:
            event(log, 'RUN_STARTED', session=session, mode='SEALED_REPLAY_ONLY', new_gets=0,
                  live_reason=authorization_status())
            binary_hash = (feed.EVIDENCE_ROOT/'dashboard-exe.sha256').read_text(encoding='ascii').strip()
            if view.digest(BIN) != binary_hash:
                raise ValueError('DASHBOARD_EXE_HASH_MISMATCH')
            worker_args = [sys.executable, '-B', '-X', 'utf8', '-m', MODULE, '--replay-worker', session]
            arguments = [str(BIN), '--repo', str(view.REPO), '--python', sys.executable,
                         '--state', str(feed.FEED_ROOT/session), '--sealed-rest']
            worker = dashboard = None
            try:
                worker = subprocess.Popen(worker_args, cwd=view.REPO, creationflags=subprocess.CREATE_NO_WINDOW,
                                          stdout=output, stderr=subprocess.STDOUT)
                dashboard = subprocess.Popen(arguments, cwd=view.REPO)
                event(log, 'CHILDREN_STARTED', worker_pid=worker.pid, dashboard_pid=dashboard.pid)
                print('SEALED_REPLAY', session, directory/'events.jsonl', flush=True)
                restarted = False
                while dashboard.poll() is None:
                    if worker.poll() not in (None, 0):
                        event(log, 'SEALED_WORKER_EXITED', worker_pid=worker.pid, code=worker.returncode)
                        if restarted:
                            return 2
                        worker = subprocess.Popen(worker_args, cwd=view.REPO, creationflags=subprocess.CREATE_NO_WINDOW,
                                                  stdout=output, stderr=subprocess.STDOUT)
                        restarted = True
                        event(log, 'SEALED_WORKER_RESTARTED', worker_pid=worker.pid)
                    time.sleep(.2)
                return dashboard.returncode
            finally:
                for child in (worker, dashboard):
                    if child is not None and child.poll() is None:
                        child.terminate()
                        child.wait(timeout=5)
                event(log, 'RUN_FINISHED', worker_exit=worker.returncode if worker else None,
                      dashboard_exit=dashboard.returncode if dashboard else None)


def maybe_refresh_sustained_preflight(
    ledger,
    *,
    owner_pid,
    instance_id,
    clock_root,
    measure_fn=rest_clock_preflight.measure,
    now=None,
    lead_seconds=300,
    anchor_drift_threshold_ns=55_000_000,
):
    """Proactively refresh a sustained clock preflight before its TTL expires or anchor drift accumulates."""
    state = ledger.status()
    if state.get('closed_reason') is not None or state.get('epoch_quarantined'):
        return dict(action='SKIP', reason='NOT_ACTIVE')
    now_dt = now if now is not None else datetime.now(timezone.utc)
    cur_epoch = int(state.get('clock_epoch') or 1)
    exp_text = state.get('preflight_expires_at')
    gate = ledger.live_gate_status(now=now_dt)
    unc = gate.get('uncertainty_seconds')
    needs_unc_refresh = (not gate.get('ok') and gate.get('reason') == 'CLOCK_PREFLIGHT_UNCERTAINTY_EXCEEDED') or (
        unc is not None and float(unc) >= 0.235
    )
    needs_anchor_refresh = False
    if now is None and state.get('anchor') and anchor_drift_threshold_ns:
        try:
            anchor_sample = json.loads(state['anchor'])
            cur_sample = rest_clock.capture()
            qual = rest_clock.qualification({'anchor': anchor_sample, 'now': cur_sample})
            if not qual.get('error') and qual.get('residuals'):
                r = qual['residuals'][0]
                wall_ns = r['wall_elapsed_ns']
                mid_mono_ns = (r['monotonic_min_ns'] + r['monotonic_max_ns']) // 2
                if abs(wall_ns - mid_mono_ns) >= int(anchor_drift_threshold_ns):
                    needs_anchor_refresh = True
        except (ValueError, KeyError, TypeError):
            pass
    if exp_text and not needs_unc_refresh and not needs_anchor_refresh:
        remaining = (datetime.fromisoformat(exp_text) - now_dt).total_seconds()
        if remaining > lead_seconds:
            return dict(action='FRESH', remaining_seconds=remaining, clock_epoch=cur_epoch)
    status_c, path_c = measure_fn(clock_root, ledger.id, instance_id=instance_id, clock_epoch=cur_epoch)
    if status_c != 'CLOCK_REFERENCE_QUORUM_OK':
        return dict(action='FAILED', status=status_c, path=str(path_c), clock_epoch=cur_epoch)
    sha = view.digest(Path(path_c))
    ledger.record_clock_preflight(
        owner_pid,
        path=Path(path_c),
        expected_sha=sha,
        instance_id=instance_id,
        clock_epoch=cur_epoch,
        now=now_dt,
    )
    return dict(action='REFRESHED', path=str(path_c), sha256=sha, clock_epoch=cur_epoch)


def run_live(*, background_grant=None):
    permit.ordinary_desktop()
    grant_id = background_grant or permit.select()
    grant, _ = permit.read_grant(grant_id)
    sustained = grant.get('run_scope')==SUSTAINED
    permit.need(background_grant is None or sustained, 'BACKGROUND_REQUIRES_SUSTAINED_GRANT')
    binary = permit.ROOT/'bin'/'MillenniumShieldCommandCenter.exe'
    if background_grant is None:
        pin = (permit.ROOT/'dashboard-exe.sha256').read_text(encoding='ascii').strip()
        if view.digest(binary)!=pin:
            raise ValueError('LIVE_DASHBOARD_EXE_HASH_MISMATCH')
    with windows_lease():
        clock = None
        instance_id = uuid4().hex
        if sustained:
            now = datetime.now(timezone.utc)
            permit.need(not permit.cancelled(grant_id), 'SUSTAINED_OPERATOR_CANCELLED')
            permit.need(permit.utc(grant['valid_from'])<=now<permit.utc(grant['expires_at']), 'LIVE_WINDOW_CLOSED')
            run = permit.safe_child(permit.RUNS,grant_id)
            next_epoch = 1
            if run.exists():
                state = permit.Ledger(grant_id).status()
                permit.need(not (run/'stop.requested').exists() and state['closed_reason'] is None, 'LIVE_GRANT_FINISHED')
                permit.need(state['spent']<grant['max_gets'], 'REQUEST_LIMIT')
                if state.get('boot_session_id'):
                    permit.need(state['boot_session_id'] == permit.boot_session_id(), 'LIVE_SYSTEM_REBOOT_INVALIDATES_GRANT')
                next_epoch = int(state.get('clock_epoch') or 1)
            clock_root = permit.safe_child(permit.ROOT,'clock-preflights')
            status, path = rest_clock_preflight.measure(clock_root,grant_id,instance_id=instance_id,clock_epoch=next_epoch)
            permit.need(status=='CLOCK_REFERENCE_QUORUM_OK', f'{status} | {path}')
            clock = dict(path=str(path),sha256=view.digest(path),epoch=next_epoch)
        ledger = permit.Ledger(grant_id,create=True)
        ledger.register('supervisor',os.getpid(),instance_id=instance_id)
        if sustained and clock is not None:
            ledger.record_clock_preflight(os.getpid(), path=Path(clock['path']), expected_sha=clock['sha256'],
                                          instance_id=instance_id, clock_epoch=clock['epoch'])
        target = permit.FEEDS/grant_id
        arguments = [str(binary),'--repo',str(view.REPO),'--python',sys.executable,
                     '--state',str(target),'--live-rest']
        worker_args = [sys.executable,'-E','-s','-B','-X','utf8','-m','development.collectors.rest_trial',
                       '--live-collector',grant_id]
        with (ledger.run/'supervisor.jsonl').open('a',encoding='utf-8') as log, (ledger.run/'collector.log').open('ab') as output:
            def start_worker():
                child = subprocess.Popen(worker_args,cwd=view.REPO,creationflags=subprocess.CREATE_NO_WINDOW,
                                         stdout=output,stderr=subprocess.STDOUT)
                event(log,'LIVE_COLLECTOR_LAUNCHED',grant_id=grant_id,collector_pid=child.pid,spent=ledger.status()['spent'])
                return child

            worker = dashboard = None
            stopped = False
            try:
                if clock:
                    event(log,'LIVE_CLOCK_QUALIFIED',grant_id=grant_id,preflight=clock)
                if background_grant is None:
                    dashboard = subprocess.Popen(arguments,cwd=view.REPO)
                    event(log,'LIVE_WINDOW_STARTED',grant_id=grant_id,dashboard_pid=dashboard.pid)
                else:
                    event(log,'LIVE_BACKGROUND_STARTED',grant_id=grant_id)
                worker = start_worker()
                print('LIVE_RUN',grant_id,ledger.run,'GUI PID' if dashboard else 'BACKGROUND',
                      dashboard.pid if dashboard else os.getpid(),flush=True)
                restarted = False
                progress_log = ledger.run/'run.jsonl'
                previous_size = None
                progress_at = time.monotonic()
                last_preflight_check = time.monotonic()
                clock_root_live = permit.safe_child(permit.ROOT, 'clock-preflights')
                while dashboard is None or dashboard.poll() is None:
                    if sustained and not stopped and worker.poll() is None and (time.monotonic() - last_preflight_check) >= 30:
                        last_preflight_check = time.monotonic()
                        try:
                            refresh_res = maybe_refresh_sustained_preflight(
                                ledger,
                                owner_pid=os.getpid(),
                                instance_id=instance_id,
                                clock_root=clock_root_live,
                            )
                            refresh_fields = {k: v for k, v in refresh_res.items() if k != 'action'}
                            if refresh_res['action'] == 'REFRESHED':
                                event(log, 'LIVE_CLOCK_PREFLIGHT_REFRESHED', **refresh_fields)
                            elif refresh_res['action'] == 'FAILED':
                                event(log, 'LIVE_CLOCK_PREFLIGHT_REFRESH_FAILED', **refresh_fields)
                        except (ValueError, OSError) as exc:
                            event(log, 'LIVE_CLOCK_PREFLIGHT_REFRESH_FAILED', reason=str(exc))
                    if not stopped:
                        size = progress_log.stat().st_size if progress_log.is_file() else 0
                        if size!=previous_size:
                            previous_size, progress_at = size,time.monotonic()
                        if worker.poll() is None and time.monotonic()-progress_at>180:
                            event(log,'LIVE_COLLECTOR_PROGRESS_TIMEOUT',collector_pid=worker.pid)
                            worker.terminate()
                            worker.wait(timeout=5)
                        if worker.poll() is not None:
                            state = ledger.status()
                            event(log,'LIVE_COLLECTOR_EXIT',exit_code=worker.returncode,
                                  reason=state['closed_reason'],spent=state['spent'])
                            may_resume = sustained or ledger.run_scope=='candles-only' or state['qualified'] or state['spent']==0
                            if state['closed_reason'] is None and (sustained or not restarted) and may_resume:
                                try:
                                    ledger.register(
                                        'supervisor',
                                        os.getpid(),
                                        instance_id=instance_id,
                                        allow_quarantined_reanchor=sustained,
                                    )
                                    if sustained and not ledger.verify_clock_preflight():
                                        next_epoch = int(ledger.status().get('clock_epoch') or 1) + 1
                                        clock_root = permit.safe_child(permit.ROOT,'clock-preflights')
                                        status_c, path_c = rest_clock_preflight.measure(
                                            clock_root, grant_id, instance_id=instance_id, clock_epoch=next_epoch)
                                        permit.need(status_c=='CLOCK_REFERENCE_QUORUM_OK', f'{status_c} | {path_c}')
                                        ledger.reanchor_clock_epoch(
                                            os.getpid(), instance_id=instance_id, path=Path(path_c),
                                            expected_sha=view.digest(path_c),
                                            anchor_sample=permit.rest_clock.capture())
                                    elif sustained:
                                        # Re-verify strict active status if not reanchored
                                        ledger.require_sustained_send_gate()
                                except ValueError as error:
                                    ledger.close(str(error))
                                    stopped = True
                                else:
                                    restarted = True
                                    progress_at = time.monotonic()
                                    worker = start_worker()
                            else:
                                if state['closed_reason'] is None:
                                    ledger.close('LIVE_WORKER_EXITED_WITHOUT_COMPLETION')
                                stopped = True
                    if stopped and dashboard is None:
                        return 0 if worker.poll()==0 else 2
                    time.sleep(.25)
                return 2 if worker.poll() not in (None,0) else dashboard.returncode
            finally:
                if worker is not None and worker.poll() is None:
                    (ledger.run/'stop.requested').touch(exist_ok=True)
                    try:
                        worker.wait(timeout=18)
                    except subprocess.TimeoutExpired:
                        worker.terminate()
                        worker.wait(timeout=5)
                        ledger.close('OPERATOR_STOP_FORCED')
                if dashboard is not None and dashboard.poll() is None:
                    dashboard.terminate()
                    dashboard.wait(timeout=5)
                event(log,'LIVE_RUN_FINISHED',grant_id=grant_id,spent=ledger.status()['spent'])


def _load_verified_release_binding(manifest_path: Path) -> dict:
    resolved = manifest_path.resolve()
    manifest_sha = view.digest(resolved)
    doc = json.loads(resolved.read_bytes())
    frozen_pins = view.WORKSPACE / 'MS_P0_PUBLIC_REST_20261130' / 'source-integrity.json'
    verified = release_binding.verify_manifest(
        view.REPO,
        resolved,
        manifest_sha,
        frozen_pins_path=frozen_pins,
        expected_release_id=doc.get('release_id'),
        expected_commit_sha=doc.get('commit_sha'),
        check_git_head=True,
        check_binary=True,
        require_signature=True,
    )
    return dict(
        release_id=verified['release_id'],
        manifest_path=str(resolved),
        manifest_sha256=manifest_sha,
        commit_sha=verified['commit_sha'],
    )


def main():
    ensure_market_timezone()
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--sealed-replay', action='store_true')
    mode.add_argument('--replay-worker')
    mode.add_argument('--authorize-live')
    mode.add_argument('--background-live', metavar='GRANT_ID')
    parser.add_argument('--minutes',type=int)
    parser.add_argument('--max-gets',type=int)
    parser.add_argument('--probe-policy',choices=(*permit.PROBE_POLICIES,'per-track'))
    parser.add_argument('--scope',choices=permit.RUN_SCOPES)
    parser.add_argument('--release-manifest',type=Path)
    args = parser.parse_args()
    if args.authorize_live is not None:
        rb = _load_verified_release_binding(args.release_manifest) if args.release_manifest is not None else None
        grant = permit.issue(args.authorize_live,args.minutes,args.max_gets,probe_policy=args.probe_policy or 'strict',
                             run_scope=args.scope or 'full',release_binding=rb)
        print('LIVE_GRANT_ISSUED',grant['grant_id'],'expires',grant['expires_at'],'max GETs',grant['max_gets'],
              'scope',grant['run_scope'],'probe',grant['probe_policy'] if grant['run_scope']!='candles-only' else 'not-run',
              'release',rb['release_id'] if rb else 'UNBOUND')
        return 0
    if any(value is not None for value in (args.minutes,args.max_gets,args.probe_policy,args.scope,args.release_manifest)):
        parser.error('--minutes, --max-gets, --probe-policy, --scope and --release-manifest require --authorize-live')
    if args.replay_worker is not None:
        if UUID(args.replay_worker).hex != args.replay_worker:
            raise ValueError('REPLAY_SESSION_INVALID')
        return replay(args.replay_worker)
    if args.sealed_replay:
        return run_replay()
    return run_live(background_grant=args.background_live)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        print('BLOCKED', str(exc), file=sys.stderr, flush=True)
        raise SystemExit(2)
