"""Offline verification of the real RUN candidate wiring."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from development.assembly import rest_cross_market_contract, rest_shadow_export
from development.collectors import crypto_collector as crypto
from development.collectors import rest_candidate_tracks as new
from development.collectors import rest_live_permit as permits
from development.collectors import rest_trial


ETH, BTC = permits.ASSETS
T = datetime(2026, 12, 1, 15, 0, 5, tzinfo=timezone.utc)
def candle(opened, flag='1'):
    row = [str(crypto.millis(opened)), '100','105','99','101','20','1','20',flag]
    return json.dumps({'code':'0','data':[row]}).encode()


class MinuteTests(unittest.TestCase):
    def test_1m_frozen_ingest_and_duplicate_receipts(self):
        start = T.replace(second=0)-timedelta(minutes=1)
        body = candle(start)
        with TemporaryDirectory() as folder:
            db = crypto.bus.Bus(Path(folder)/'bus.sqlite')
            db.initialize()
            transport = Mock(mode=crypto.MOCK, approval='OFFLINE_RESEARCH_TEST', ingest_role='DIRECT')
            transport.get.return_value = 200, body, format_datetime(T), None
            collector = crypto.Collector(db, transport, clock=lambda:T, sleep=lambda _:None, monotonic=lambda:0)
            for _ in range(2):
                self.assertIsNone(new.minute_scan(collector,transport,crypto,ETH)['error'])
            with db.read() as reader:
                rows = reader.execute('SELECT interval, closed, system_received_at, first_published_at FROM market_bars')
                self.assertEqual([tuple(row) for row in rows],[('1m',1,crypto.iso(T),None)])
                self.assertEqual(reader.execute('SELECT count(*) FROM raw_payloads')[0][0],2)
            self.assertNotIn('1m',crypto.WIDTH)

    def test_1m_open_and_future_rows_remain_unqualified(self):
        start = T.replace(second=0)
        self.assertEqual(new.decode_minute(crypto,candle(start,'0'),T,ETH),[])
        with self.assertRaisesRegex(ValueError,'CLOSED_FROM_FUTURE'):
            new.decode_minute(crypto,candle(start),T,ETH)
        raw = json.dumps({'data':[{'ts':str(crypto.millis(T+timedelta(milliseconds=21)))}]}).encode()
        info = dict(received_at=T.isoformat(),raw_sha256='a'*64,http_date=format_datetime(T))
        self.assertEqual(new.fast_clock_details(crypto,raw,info)['event_minus_receipt_ms'],21)


class ScopeTests(unittest.TestCase):
    def test_no_new_routes_with_legacy_scope(self):
        scope = Mock(crypto=crypto)
        for kind, bar in (('BARS','1m'),('BARS','15m'),('PREDICTED_FUNDING',None),('SETTLED_FUNDING',None)):
            with self.assertRaises(ValueError):
                rest_trial.request_path(scope,kind,ETH,bar,None,'DIRECT')
            path = rest_trial.request_path(scope,kind,ETH,bar,None,'DIRECT',expanded=True)
            self.assertTrue(permits.expanded_target(path,kind,ETH))
            self.assertFalse(permits.expanded_target(path,kind,BTC))
        for target in ('https://www.okx.com/api/v5/market/candles','/api/v5/account/balance','/api/v5/trade/order'):
            self.assertFalse(permits.expanded_target(target))

    def test_expanded_requires_all_six_qualified_fast_tracks(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            with patch.multiple(permits,GRANTS=root/'grants',RUNS=root/'runs'), patch.object(permits,'ordinary_desktop'):
                generated=permits.issue('TEST-RESEARCH-EXPANDED',30,250,probe_policy='track-coverage',run_scope='expanded')
                ledger=permits.Ledger(generated['grant_id'],create=True)
                ledger.register('supervisor',101)
                ledger.register('collector',102,parent=101)
                with self.assertRaisesRegex(ValueError,'FAST_PROBE_BLOCKED'):
                    ledger.reserve('BARS',ETH,new.minute_target(ETH),102)
                observations=[]
                for count,(kind,inst) in enumerate(permits.PROBE,1):
                    path=crypto.request_path(kind,inst)
                    self.assertEqual(ledger.reserve(kind,inst,path,102),count)
                    ledger.claim(count,path,102)
                    observations.append(dict(slot=count,kind=kind,instrument=inst,raw_id=count,
                                             accepted=kind!='OI',reason='FUTURE_MARKET_EVENT' if kind=='OI' else None))
                with self.assertRaisesRegex(ValueError,'FAST_PROBE_MISSING_TRACKS'):
                    ledger.qualify(102,observations=observations)
                self.assertFalse(ledger.status()['qualified'])
                for row in observations:
                    row.update(accepted=True,reason=None)
                ledger.qualify(102,observations=observations)
                self.assertEqual(ledger.reserve('BARS',ETH,new.minute_target(ETH),102),13)


class InterfaceTests(unittest.TestCase):
    def test_shadow_packets_keep_capture_roles_and_independent_review(self):
        descriptors = []
        for index, (instrument, period, mode) in enumerate(((ETH,'15m','DIRECT'), (ETH,'15m','HISTORICAL_IMPORT'),
                                 (ETH,'1m','DIRECT'), (BTC,'15m','DIRECT'))):
            descriptors.append((dict(instrument=instrument,period=period,ingest_role=mode,kind='BARS'),
                                {},dict(step02_receipt=f'/test/{index}/receipt.json',receipt_sha256='a'*64)))
        with patch.object(rest_shadow_export,'_captures',return_value=iter(descriptors)):
            decision=rest_shadow_export.export(['not-used'],ETH,'DECISION',T.isoformat())
        self.assertEqual((len(decision['captures']),len(decision['one_minute_captures']),
                          len(decision['peer_15m_captures'])),(2,1,1))
        with patch.object(rest_shadow_export,'_captures',return_value=iter(descriptors)):
            truth=rest_shadow_export.export(['not-used'],ETH,'TRUTH',T.isoformat(),vintage='b'*64)
        self.assertEqual(len(truth['captures']),1)
        with TemporaryDirectory() as folder:
            output=Path(folder)/'proposal.json'
            tag=rest_shadow_export.publish(output,decision)
            self.assertIsNone(tag['authority_sha256'])
            self.assertEqual(tag['PIT_VALID'],0)
            with self.assertRaises(FileExistsError):
                rest_shadow_export.publish(output,truth)

    def test_step03_contract_never_upsamples_daily_yield(self):
        with patch.object(rest_cross_market_contract.causal_receipts,'as_known',return_value=[]):
            result=rest_cross_market_contract.readiness(Mock(),T.isoformat(),{})
        self.assertEqual(result['compatibility']['TREASURY']['limitation'],'DAILY_ONLY')
        self.assertFalse(result['compatibility']['TREASURY']['intraday_lag_qualified'])
        self.assertFalse(result['model_enabled'])
