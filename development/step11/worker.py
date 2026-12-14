"""Standard main-process entry point for the Win32 guardian."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
from multiprocessing.connection import Client
import os
import sqlite3
import sys
import time

from .engine import CycleEngine, dashboard
from .journal import Journal, PERIOD
from ..assembly.app import offline_guard
from ..forecast import step05_offline as v2
from ..regime.research_inputs import SCENARIOS


PIPE_PREFIX = r'\\.\pipe\MillenniumShield.Step11.'
HEARTBEAT_SECONDS = 10


def _now():
    return v2.iso(datetime.now(timezone.utc))


def serve(journal, engine, pipe_name, generation):
    if sys.platform!='win32' or not pipe_name.startswith(PIPE_PREFIX):
        raise ValueError('STEP11_LOCAL_PIPE_REQUIRED')
    last_sent = float('-inf')
    last_alert = None
    running = None
    paused = False
    with Client(pipe_name, family='AF_PIPE') as connection:
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix='step11-cycle') as executor:
            while True:
                clock = time.monotonic()
                if running is not None and running.done():
                    try:
                        logging.info('cycle complete evidence_hash=%s', running.result())
                    except (ValueError, OSError, ArithmeticError, sqlite3.Error) as exc:
                        logging.exception('cycle blocked: %s', exc)
                        paused = True
                    running = None
                if running is None and not paused:
                    slot = journal.next_slot()
                    if slot is not None:
                        running = executor.submit(engine.run,slot,on_commit=lambda n:
                                                  logging.info('slot=%s committed_step=%02d',slot,n))
                if clock-last_sent >= HEARTBEAT_SECONDS:
                    status = 'BLOCKED' if paused else 'RUNNING' if running is not None else 'IDLE'
                    journal.heartbeat(generation,_now(),status)
                    connection.send_bytes(b'H')
                    last_sent = clock
                if not connection.poll(0.5):
                    continue
                command = connection.recv_bytes(128).decode('ascii')
                if command=='STOP':
                    return
                if command=='SCAN':
                    if paused:
                        code = 'WORKER_CYCLE_BLOCKED'
                        event_key = f'{generation}:{journal.next_slot() or "paused"}'
                    else:
                        snapshot = dashboard(journal)
                        code = snapshot['risk']['alert'] or 'CLEAR'
                        ev_hash = str((snapshot.get('audit') or {}).get('evidence_hash') or '')[:16]
                        event_key = ev_hash if code != 'CLEAR' else ''
                    payload = f'{code} {event_key}'.strip() if event_key else code
                    if payload!=last_alert:
                        connection.send_bytes(('A '+payload[:124]).encode('ascii', errors='ignore'))
                        last_alert = payload
                elif command.startswith('RUN '):
                    slot = int(command[4:])
                    if slot % PERIOD or abs(slot-int(time.time()))>=2*PERIOD:
                        raise ValueError('STEP11_SLOT_OUTSIDE_SCHEDULER_WINDOW')
                    journal.request(slot,engine.contract)
                    connection.send_bytes(f'Q {slot}'.encode('ascii'))
                else:
                    raise ValueError('STEP11_COMMAND_INVALID')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', required=True)
    parser.add_argument('--scenario', choices=SCENARIOS, default='RANGE')
    parser.add_argument('--feature-study', action='store_true')
    parser.add_argument('--generation')
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--pipe')
    modes.add_argument('--read-step12', action='store_true')
    modes.add_argument('--cycle-once', type=int)
    args = parser.parse_args(argv)
    sys.addaudithook(offline_guard)
    journal = Journal(args.state)
    if args.read_step12:
        print(json.dumps(dashboard(journal),ensure_ascii=False,allow_nan=False))
        return 0
    journal.initialize()
    logging.basicConfig(filename=journal.root/'worker.log',encoding='utf-8',level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s')
    generation = args.generation or f'local-{os.getpid()}'
    journal.heartbeat(generation,_now(),'STARTING')
    try:
        engine = CycleEngine(journal,args.scenario,args.feature_study)
        if args.pipe:
            if not args.generation:
                parser.error('--pipe requires --generation')
            serve(journal,engine,args.pipe,generation)
        else:
            journal.request(args.cycle_once,engine.contract)
            prior = journal.next_slot()
            if prior is not None and prior < args.cycle_once:
                raise ValueError('STEP11_PRIOR_CYCLE_MUST_RESUME')
            print(engine.run(args.cycle_once,on_commit=lambda n:logging.info('slot=%s committed_step=%02d',
                                                                            args.cycle_once,n)),
                  flush=True)
        journal.heartbeat(generation,_now(),'STOPPED')
    except Exception:
        logging.exception('worker stopped')
        journal.heartbeat(generation,_now(),'ERROR')
        return 2
    return 0


if __name__=='__main__':
    raise SystemExit(main())
