"""CT-07/08 and shadow protocol fixtures. No market or network access."""
from base64 import b64decode, b64encode
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import countertrend_shadow as shadow
from .test_countertrend import ETH, ISSUE, MODEL, PCT, sample
from ..forecast import countertrend as ct
from ..forecast import countertrend_windows as windows
from ..forecast import step05_offline as v2


class Resolution(unittest.TestCase):
    def test_CT07_terminated_without_recovery_stops_at_duration(self):
        _, _, measured = sample(-1, [.007]*2+[.002]*4+[.001]*42, '12H')
        event = measured['events']['PCT']
        self.assertEqual((event['duration'], event['censored'], event['resolution'], event['resolution_time']),
                         (5, False, 'ENDED_WITHOUT_RESUMPTION', 5))
        self.assertFalse(event['resolution_censored'])

    def test_CT07_cumulative_incidence_counts_three_causes_and_tied_censor(self):
        outcomes = [
            dict(resolution='ENDED_WITHOUT_RESUMPTION', resolution_time=2, duration=2, censored=False),
            dict(resolution='ONGOING', resolution_time=2, duration=2, censored=True),
            dict(resolution='RESUMPTION', resolution_time=5, duration=5, censored=False),
            dict(resolution='REVERSAL', resolution_time=7, duration=24, censored=True),
        ]
        fit = ct._resolution([(row, 1.) for row in outcomes])
        self.assertEqual([r['at_risk_weight'] for r in fit['curve']], [4, 2, 1])
        self.assertEqual([r['censor_weight'] for r in fit['curve']], [1, 0, 0])
        self.assertEqual((fit['ended_without_resumption'], fit['resumption'], fit['reversal'], fit['unresolved']),
                         (.25, .375, .375, 0.))
        with self.assertRaisesRegex(ValueError, 'COMPETING_RISK_EXPOSURE_INVALID'):
            ct._resolution([(dict(outcomes[0], resolution_time=25), 1.)])
        _, _, recovered = sample(-1, [.007]*2+[-.003]*46, '12H')
        label = recovered['events']['PCT']
        self.assertEqual((label['resolution'], label['resolution_time']), ('RESUMPTION', 5))
        _, _, still_open = sample(-1, [.007]*48, '12H')
        ongoing = still_open['events']['PCT']
        self.assertEqual((ongoing['resolution'], ongoing['resolution_censored']), ('ONGOING', True))

    def test_CT07_v2_archived_vintage_remains_readable_without_silent_rescore(self):
        source, state, measured = sample(-1, [.007]*4, '1H')
        vintage = ct.issue(state, '1H', 'M0', PCT, {}, {'status': 'ABSTAIN'}, MODEL)
        vintage.pop('resolution_definition')
        vintage.pop('vintage_sha256')
        vintage['vintage_sha256'] = v2.digest(vintage)
        self.assertEqual(ct.verify(vintage), vintage['vintage_sha256'])
        with self.assertRaisesRegex(ValueError, 'VINTAGE_RESOLUTION_VERSION_REQUIRES_ARCHIVED_SCORER'):
            ct.settle(vintage, source, measured['available_at'])


class Windows(unittest.TestCase):
    def test_CT08_preserves_895_seconds_and_never_rounds_immediate_issue(self):
        old = windows.plan(ISSUE, '1H', windows.ALIGNED, '15m')
        self.assertEqual(old['gap_seconds'], 895)
        for bar in ('15m', '1m'):
            immediate = windows.plan(ISSUE, '1H', windows.IMMEDIATE, bar)
            self.assertEqual((immediate['status'], immediate['target_start'], immediate['gap_seconds']),
                             ('BLOCKED', v2.iso(v2.stamp(ISSUE)), 0))
        exact = v2.iso(v2.stamp(ISSUE).replace(minute=1, second=0))
        self.assertIsNone(windows.plan(exact, '1H', windows.IMMEDIATE, '1m')['reason'])
        self.assertIsNotNone(windows.plan(exact, '1H', windows.IMMEDIATE, '15m')['reason'])


def _capture(start, closes, bar, received, ident, *, history=False):
    width = windows.CADENCES[bar]
    rows = [[str(int((start+width*i).timestamp()*1000)), str(price), str(price*1.0001),
             str(price*.9999), str(price), '1', '1', '1', '1']
            for i, price in enumerate(closes)]
    raw = v2.encode(dict(code='0', data=list(reversed(rows)))).encode()
    return dict(source=shadow.real.SOURCE, instrument=ETH, host='www.okx.com',
                path='/api/v5/market/history-candles' if history else '/api/v5/market/candles',
                ingest_role='HISTORICAL_IMPORT' if history else 'DIRECT',
                query=dict(instId=ETH, bar=bar), http_status=200, request_id=ident,
                sent_at=v2.iso(received-timedelta(seconds=1)), received_at=v2.iso(received),
                raw_body_b64=b64encode(raw).decode(), raw_body_sha256=sha256(raw).hexdigest())


def _decision(at, minute=False):
    close = at.replace(minute=0, second=0)
    raw = [_capture(close-timedelta(days=24), [100+(2303-i)*.003 for i in range(2303)],
                    '15m', at, 'WARMUP', history=True),
           _capture(close-timedelta(minutes=15), [100.], '15m', close+timedelta(seconds=1), 'FORWARD')]
    result = dict(schema=shadow.PACKET, role='DECISION', instrument=ETH, acquisition=shadow.FORWARD,
                  as_of=v2.iso(at), captures=raw)
    if minute:
        result['one_minute_captures'] = [_capture(at-timedelta(minutes=2), [100.], '1m',
                                                  at-timedelta(seconds=45), 'MINUTE')]
    return result


def _truth(at, positives, profile, bar):
    width = windows.CADENCES[bar]
    boundary = at.replace(minute=0, second=0) if profile == windows.ALIGNED else at
    count = timedelta(hours=1)//width + (profile == windows.ALIGNED)
    prices = [100. if profile == windows.ALIGNED and i == 0 else (100.8 if positives else 100.)
              for i in range(count)]
    captures = [_capture(boundary+width*i, [p], bar, boundary+width*(i+1)+timedelta(seconds=2), f'TRUTH-{i}')
                for i, p in enumerate(prices)]
    return dict(schema=shadow.PACKET, role='TRUTH', instrument=ETH, acquisition=shadow.FORWARD,
                as_of=captures[-1]['received_at'], captures=captures)


def _file(folder, name, payload):
    path = Path(folder)/name
    raw = v2.encode(payload).encode()
    path.write_bytes(raw)
    return path, sha256(raw).hexdigest()


class Shadow(unittest.TestCase):
    def test_issue_and_natural_score_only_the_requested_horizon(self):
        for profile, bar, at in ((windows.ALIGNED, '15m', v2.stamp(ISSUE)),
                                  (windows.IMMEDIATE, '1m', v2.stamp(ISSUE).replace(minute=1, second=0))):
            with self.subTest(profile=profile), TemporaryDirectory() as folder:
                primary = _decision(at, minute=bar=='1m')
                decision = _file(folder, 'decision.json', primary)
                dates = [at-timedelta(days=3*i) for i in range(1, 5)]
                bank = dict(schema=shadow.PACKET, role='TRAINING', instrument=ETH, acquisition=shadow.FORWARD,
                            horizon='1H', profile=profile, truth_bar=bar,
                            examples=[dict(decision=_decision(x, minute=bar=='1m'), truth=_truth(x, i%2==0, profile, bar))
                                      for i, x in enumerate(dates)])
                train = _file(folder, 'training.json', bank)
                vintage = shadow.issue(*decision, *train, '1H', profile, bar, now=at)
                self.assertEqual((vintage['status'], vintage['samples'], vintage['positives'], vintage['probability']),
                                 ('SHADOW_ISSUED', 4, 2, .5))
                vintage_file = _file(folder, 'vintage.json', vintage)
                future = dict(_truth(at, False, profile, bar), vintage_sha256=vintage['vintage_sha256'])
                truth = _file(folder, 'truth.json', future)
                with self.assertRaisesRegex(ValueError, 'SHADOW_HORIZON_NOT_NATURALLY_MATURE'):
                    shadow.score(*vintage_file, *decision, *truth, now=at+timedelta(minutes=35))
                end = v2.stamp(future['as_of'])
                result = shadow.score(*vintage_file, *decision, *truth, now=end)
                self.assertEqual((result['status'], result['horizon'], result['brier'], result['PIT_VALID']),
                                 ('SHADOW_SCORED', '1H', .25, 0))
                self.assertEqual(result['STEP05_REAL_FORECAST'], 'ABSTAIN')
                # Step02 can collect a fresh closure via history-candles.
                future['captures'][0]['path'] = '/api/v5/market/history-candles'
                near_closure = _file(folder, 'near-closure.json', future)
                self.assertEqual(shadow.score(*vintage_file, *decision, *near_closure, now=end)['status'],
                                 'SHADOW_SCORED')
                future['captures'][0]['ingest_role'] = 'HISTORICAL_IMPORT'
                altered = _file(folder, 'backfill.json', future)
                with self.assertRaisesRegex(ValueError, 'SHADOW_TRUTH_BACKFILL_OR_LATE'):
                    shadow.score(*vintage_file, *decision, *altered, now=end)
                if bar == '1m':
                    self.assertEqual(vintage['window']['gap_seconds'], 0)
                    self.assertEqual(vintage['event_definition'], 'PRICE_ANY_TOUCH_0.5PCT')
                    self.assertIsNone(result['outcome']['event'])

    def test_historical_packet_is_reviewable_but_cannot_issue(self):
        at = v2.stamp(ISSUE)
        with TemporaryDirectory() as folder:
            data = dict(_decision(at), acquisition=shadow.HISTORICAL)
            path, pin = _file(folder, 'history.json', data)
            report = shadow.qualify(path, pin)
            self.assertEqual((report['status'], report['PIT_VALID']), (shadow.HISTORICAL, 0))
            with self.assertRaisesRegex(ValueError, 'HISTORICAL_RESEARCH_CANNOT_ISSUE_FORWARD'):
                shadow.issue(path, pin, None, None, '1H', windows.ALIGNED, '15m', now=at)
            with self.assertRaisesRegex(ValueError, 'INDEPENDENT_PROVENANCE_PIN_REQUIRED'):
                shadow.qualify(path, None)

    def test_native_step02_receipt_binding_and_no_overwrite(self):
        close = v2.stamp(ISSUE).replace(second=0)
        capture = _capture(close-timedelta(minutes=15), [100.], '15m', close+timedelta(seconds=2), 'DIRECT')
        raw = b64decode(capture['raw_body_b64'])
        doc = {key: capture[key] for key in ('instrument', 'host', 'request_id', 'received_at')}
        doc.update(method='GET', kind='BARS', period='15m', send_confirmed=True, http_status=200, okx_code='0',
                   path='/api/v5/market/history-candles', ingest_role='DIRECT', started_at=capture['sent_at'],
                   query={'instId': [ETH], 'bar': ['15m']}, raw_sha256=sha256(raw).hexdigest(),
                   bytes_received=len(raw))
        with TemporaryDirectory() as folder:
            receipt, pin = _file(folder, 'receipt.json', doc)
            body = receipt.with_name('response.bin')
            body.write_bytes(raw)
            desc = dict(step02_receipt=str(receipt), receipt_sha256=pin)
            candle, = shadow.real._series([desc], ETH, v2.stamp(ISSUE))
            self.assertEqual((candle['close'], candle['ingest_role']), (100., 'DIRECT'))
            body.write_bytes(raw+b' ')
            with self.assertRaisesRegex(ValueError, 'REAL_EVIDENCE_HASH_MISMATCH'):
                shadow.real._series([desc], ETH, v2.stamp(ISSUE))
            dest = Path(folder)/'vintage.json'
            shadow._publish(dest, {'first': 1})
            with self.assertRaises(FileExistsError):
                shadow._publish(dest, {'unexpected': True})
            self.assertEqual(dest.read_bytes(), b'{"first":1}\n')
