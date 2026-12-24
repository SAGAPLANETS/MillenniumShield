"""Offline tests for the isolated sustained REST scope."""

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from development.assembly import rest_shadow_export
from development.collectors import crypto_collector as crypto
from development.collectors import rest_candidate_tracks as tracks
from development.collectors import rest_clock_preflight as clock
from development.collectors import rest_live_permit as permits
from development.collectors import rest_trial


ETH, BTC = permits.ASSETS
NOW = datetime(2026,12,1,5,2,8,tzinfo=timezone.utc)


class SustainedTests(unittest.TestCase):
    def test_new_scope_does_not_inherit_or_extend_old_grants(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.multiple(permits, ROOT=root, GRANTS=root/'grants', RUNS=root/'captures'), patch.object(permits,'ordinary_desktop'):
                with self.assertRaisesRegex(ValueError,'LIVE_APPROVAL_LIMIT'):
                    permits.issue('TEST-OLD-QUOTA',1440,12500,run_scope='expanded')
                with self.assertRaisesRegex(ValueError,'LIVE_GRANT_PROBE_POLICY'):
                    permits.issue('TEST-NEW-PROBE',1440,12500,run_scope='sustained')
                grant = permits.issue('TEST-DAYS-01',1440,12500,probe_policy='per-track',run_scope='sustained')
                ledger = permits.Ledger(grant['grant_id'],create=True)
                self.assertEqual(ledger.cap,12500)
                self.assertEqual(ledger.end-ledger.start,timedelta(hours=24))
                ledger.register('supervisor',100)
                pf_root = root/'clock-preflights'
                pf_root.mkdir(parents=True, exist_ok=True)
                now_pf = datetime.now(timezone.utc)
                pf_bytes = json.dumps({
                    'grant_id': ledger.id, 'status': 'CLOCK_REFERENCE_QUORUM_OK',
                    'changed_system_clock': False, 'NEW_GETS': 0, 'clock_epoch': 1,
                    'at_utc': now_pf.isoformat(), 'expires_at_utc': (now_pf+timedelta(seconds=1800)).isoformat(),
                    'ttl_seconds': 1800,
                    'results': {
                        'time.cloudflare.com': {'exit_code': 0, 'stdout': '01:00:00, +0.0050000s\n01:00:01, +0.0060000s\n01:00:02, +0.0070000s\n', 'stderr': ''},
                        'time.nist.gov': {'exit_code': 0, 'stdout': '01:00:00, +0.0060000s\n01:00:01, +0.0070000s\n01:00:02, +0.0080000s\n', 'stderr': ''},
                    },
                }).encode('utf-8')
                pf_path = pf_root/f'{ledger.id}-pf.json'
                pf_path.write_bytes(pf_bytes)
                ledger.record_clock_preflight(100, path=pf_path, expected_sha=sha256(pf_bytes).hexdigest())
                ledger.register('collector',101,parent=100)
                target = tracks.minute_history_target(ETH)
                self.assertEqual(ledger.reserve('BARS',ETH,target,101),1)
                ledger.claim(1,target,101)
                for path in ('/api/v5/account/balance','/api/v5/trade/order',target.replace('100','101')):
                    with self.assertRaisesRegex(ValueError,'LIVE_EXPANDED_TARGET_OUT_OF_SCOPE'):
                        ledger.reserve('BARS',ETH,path,101)
                self.assertFalse(permits.expanded_target(target,'BARS',ETH))
                for pid in (200,300,400):
                    restarted = permits.Ledger(ledger.id)
                    restarted.register('supervisor',pid)
                    restarted.register('collector',pid+1,parent=pid)
                    self.assertEqual(restarted.status()['spent'],1)
                    with self.assertRaisesRegex(ValueError,'NOT_CLAIMABLE'):
                        restarted.claim(1,target,pid+1)
                with self.assertRaisesRegex(ValueError,'SUSTAINED_RESTART_LIMIT'):
                    restarted.register('supervisor',500)
                permits.safe_child(permits.GRANTS,ledger.id+'.cancelled').touch()
                with self.assertRaisesRegex(ValueError,'SUSTAINED_OPERATOR_CANCELLED'):
                    restarted.reserve('BARS',ETH,target,401)
                self.assertEqual(permits.active_grants(),[])

    def test_warmup_and_crash_receipts_survive_large_sequence_numbers(self):
        with TemporaryDirectory() as directory:
            run = Path(directory)
            for count in (1000,999):
                item = run/'requests'/str(count)
                item.mkdir(parents=True)
                payload = dict(run_id='offline',sequence=count,request_id=f'offline/{count}')
                rest_trial.save(item/('receipt.json' if count==999 else 'request.json'),payload)
                if count==1000:
                    rest_trial.save(item/'sent.json',dict(request_id=payload['request_id']))
            with patch.object(rest_trial,'RUN',run):
                transport = rest_trial.TrialTransport(Mock(),0,'offline',ledger=Mock(run_scope='sustained'))
            self.assertEqual([r['sequence'] for r in transport.requests],[999,1000])
            interrupted = transport.requests[1]
            self.assertTrue(interrupted['send_confirmed'])
            self.assertIsNone(interrupted['received_at'])
            self.assertEqual(interrupted['transport_error'],'INTERRUPTED_BEFORE_RECEIPT')

    def test_clock_requires_two_close_qualified_references(self):
        def samples(*values):
            return dict(exit_code=0,stdout='\n'.join(f'08:00:0{i}, {n}s' for i,n in enumerate(values)))
        cf, nist = clock.PEERS
        first = samples('+0.005','+0.006','+0.006')
        self.assertEqual(clock.assess({cf:first,nist:samples('+0,004','+0,005','+0,006')})[0],
                         'CLOCK_REFERENCE_QUORUM_OK')
        self.assertEqual(clock.assess({cf:first,nist:samples('+0.070','+0.080','+0.075')})[0],
                         'CLOCK_REFERENCES_DISAGREE')
        high = samples('+0.300','+0.300','+0.305')
        self.assertEqual(clock.assess({cf:high,nist:high})[0],'CLOCK_OFFSET_EXCEEDS_250MS')
        self.assertEqual(clock.assess({cf:first,nist:samples('+0.004')})[0],
                         'CLOCK_REFERENCE_QUORUM_UNAVAILABLE_OR_UNQUALIFIED')

    def test_failed_rail_cannot_cancel_another_or_swallow_global_stop(self):
        transport = Mock()
        rejected = Mock(side_effect=rest_trial.TrackUnavailable('UNQUALIFIED_WIRE_RECEIPT'))
        unblocked = Mock(return_value='BTC result')
        self.assertIsNone(rest_trial.watch_track(transport,ETH,'OI',rejected))
        self.assertEqual(rest_trial.watch_track(transport,BTC,'BARS',unblocked,period='1H'),'BTC result')
        self.assertEqual(transport.log.call_args.kwargs['instrument'],ETH)
        with self.assertRaisesRegex(rest_trial.TrialStop,'TIME_CHAIN_UNSAFE'):
            rest_trial.watch_track(transport,ETH,'OI',Mock(side_effect=rest_trial.TrialStop('TIME_CHAIN_UNSAFE')))

    def test_minute_repair_resolves_gap_without_new_freshness_or_duplicates(self):
        end = NOW.replace(second=0)

        def packet(*closes):
            dates = (close-timedelta(minutes=1) for close in closes)
            return json.dumps({'code':'0','data':[
                [str(crypto.millis(t)), '100','105','99','101','20','1','20','1'] for t in dates]}).encode()

        with TemporaryDirectory() as directory:
            db = crypto.bus.Bus(Path(directory)/'bus.sqlite')
            db.initialize()
            transport = Mock(mode=crypto.MOCK,approval='TEST',ingest_role='DIRECT')
            collector = crypto.Collector(db,transport,clock=lambda:NOW,sleep=lambda _:None,monotonic=lambda:0)
            when = format_datetime(NOW)
            transport.get.return_value = 200,packet(end,end-timedelta(minutes=4)),when,None
            tracks.minute_scan(collector,transport,crypto,ETH)
            gaps = tracks.minute_gaps(db,crypto,ETH,NOW)
            self.assertEqual([(x['missing'],x['repairable']) for x in gaps],[(3,True)])

            def backfill(*args):
                self.assertEqual(transport.ingest_role,tracks.MINUTE_HISTORY_ROLE)
                return 200,packet(*(end-timedelta(minutes=n) for n in range(5))),when,None

            transport.get.side_effect = backfill
            for _ in range(2):
                self.assertIsNone(tracks.minute_scan(collector,transport,crypto,ETH,backfill=True)['error'])
            self.assertEqual(transport.ingest_role,'DIRECT')
            self.assertEqual(tracks.minute_gaps(db,crypto,ETH,NOW),[])
            with db.read() as reader:
                self.assertEqual(reader.execute('select count(*) from market_bars')[0][0],5)
                self.assertEqual(reader.execute('select count(*) from track_heartbeats')[0][0],1)
                raw = reader.execute('select request_json from raw_payloads order by id desc limit 1')[0][0]
                self.assertEqual(json.loads(raw)['ingest_role'],tracks.MINUTE_HISTORY_ROLE)

    def test_truth_uses_its_own_mature_horizon_and_independent_pin(self):
        with TemporaryDirectory() as directory:
            target = Path(directory)/'vintage.json'
            rest_trial.save(target,dict(schema='COUNTERTREND_SHADOW_VINTAGE_V1',status='SHADOW_ISSUED',
                mode=rest_shadow_export.FORWARD,vintage_sha256='a'*64,decision=dict(instrument=ETH),
                window=dict(horizon='1H',truth_bar='1m',issued_at=NOW.isoformat(),
                            target_start=NOW.isoformat(),target_end=(NOW+timedelta(hours=1)).isoformat())))
            pin = rest_trial.digest(target)
            with self.assertRaisesRegex(ValueError,'SHADOW_HORIZON_NOT_NATURALLY_MATURE'):
                rest_shadow_export.vintage_scope(target,pin,NOW+timedelta(minutes=59),ETH,'1m')
            with self.assertRaisesRegex(ValueError,'INDEPENDENT_VINTAGE_PIN'):
                rest_shadow_export.vintage_scope(target,'b'*64,NOW+timedelta(hours=1),ETH,'1m')
            self.assertEqual(rest_shadow_export.vintage_scope(target,pin,NOW+timedelta(hours=1),ETH,'1m'),('a'*64,NOW))

    def test_shadow_truth_excludes_backfill_and_pre_issuance_receipt(self):
        run_rows = [(dict(instrument=ETH,period='1m',ingest_role=role,kind='BARS',received_at=at.isoformat()),{},descr)
                    for role,at,descr in (('DIRECT',NOW,{'item':1}),
                                          (tracks.MINUTE_HISTORY_ROLE,NOW+timedelta(minutes=1),{'item':2}),
                                          ('DIRECT',NOW+timedelta(minutes=1),{'item':3}))]
        with patch.object(rest_shadow_export,'_captures',return_value=iter(run_rows)):
            truth = rest_shadow_export.export(['unused'],ETH,'TRUTH',(NOW+timedelta(minutes=1)).isoformat(),
                                             bar='1m',vintage='a'*64,issued_after=NOW)
        self.assertEqual(truth['captures'],[{'item':3}])
