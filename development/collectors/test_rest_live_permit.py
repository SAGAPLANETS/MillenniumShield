"""Target the new authorization, probe and quota paths without creating a live grant."""

from contextlib import ExitStack
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from development.assembly import rest_analysis_feed, verified_rest_view
from development.collectors import rest_live_permit as permit


class LivePermitTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.multiple(permit, GRANTS=root/'grants', RUNS=root/'runs', FEEDS=root/'feeds'))
        stack.enter_context(patch.object(permit,'ordinary_desktop'))
        self.id = permit.issue('TEST-ROY-01',10,18)['grant_id']
        self.ledger = permit.Ledger(self.id,create=True)
        self.ledger.register('supervisor',101)
        self.ledger.register('collector',102,parent=101)

    def pass_probe(self):
        for seq,(kind,asset) in enumerate(permit.PROBE,1):
            self.assertEqual(self.ledger.reserve(kind,asset,f'/test/{seq}',102),seq)
            self.ledger.claim(seq,f'/test/{seq}',102)
        self.ledger.qualify(102)

    def claimed_coverage_probe(self):
        self.ledger.close('TEST_SWITCH_POLICY')
        grant = permit.issue('TEST-COVERAGE-01',10,18,probe_policy='track-coverage')
        ledger = permit.Ledger(grant['grant_id'],create=True)
        ledger.register('supervisor',101)
        ledger.register('collector',102,parent=101)
        outcomes = []
        for seq,(kind,asset) in enumerate(permit.PROBE,1):
            self.assertEqual(ledger.reserve(kind,asset,f'/test/{seq}',102),seq)
            ledger.claim(seq,f'/test/{seq}',102)
            outcomes.append(dict(slot=seq,kind=kind,instrument=asset,raw_id=seq,accepted=True,reason=None))
        return ledger, outcomes

    def test_explicit_coverage_uses_later_eligible_receipt_instead_of_rejected_future(self):
        ledger, outcomes = self.claimed_coverage_probe()
        outcomes[2].update(accepted=False,reason='FUTURE_MARKET_EVENT')
        ledger.qualify(102,observations=outcomes)
        self.assertTrue(ledger.status()['qualified'])
        self.assertFalse(outcomes[2]['accepted'])
        self.assertEqual(ledger.status()['spent'],12)

    def test_coverage_requires_one_valid_receipt_on_every_track(self):
        ledger, outcomes = self.claimed_coverage_probe()
        for position in (2,8):
            outcomes[position].update(accepted=False,reason='FUTURE_MARKET_EVENT')
        with self.assertRaisesRegex(ValueError,'LIVE_FAST_PROBE_MISSING_TRACKS:ETH-USDT-SWAP\\|OI'):
            ledger.qualify(102,observations=outcomes)
        self.assertFalse(ledger.status()['qualified'])

    def test_coverage_does_not_accept_reused_evidence_or_other_failures(self):
        ledger, outcomes = self.claimed_coverage_probe()
        outcomes[2].update(accepted=False,reason='TimeoutError')
        with self.assertRaisesRegex(ValueError,'LIVE_FAST_PROBE_UNQUALIFIED_OBSERVATION'):
            ledger.qualify(102,observations=outcomes)
        outcomes[2].update(accepted=True,reason=None,raw_id=outcomes[1]['raw_id'])
        with self.assertRaisesRegex(ValueError,'LIVE_FAST_PROBE_OBSERVATION_MISMATCH'):
            ledger.qualify(102,observations=outcomes)
        self.assertFalse(ledger.status()['qualified'])

    def test_fixed_first_twelve_and_no_duplicate_claim(self):
        with self.assertRaisesRegex(ValueError,'LIVE_FAST_PROBE_BLOCKED'):
            self.ledger.reserve('BARS',permit.ASSETS[0],'/bar',102)
        with self.assertRaisesRegex(ValueError,'LIVE_FAST_PROBE_NOT_COMPLETE'):
            self.ledger.qualify(102)
        self.pass_probe()
        self.assertTrue(self.ledger.status()['qualified'])
        with self.assertRaisesRegex(ValueError,'NOT_CLAIMABLE'):
            self.ledger.claim(1,'/test/1',102)
        self.assertEqual(self.ledger.reserve('BARS',permit.ASSETS[1],'/bar',102),13)

    def test_new_process_cannot_reset_budget_or_reissue_slot(self):
        self.pass_probe()
        self.assertEqual(self.ledger.reserve('BARS',permit.ASSETS[0],'/unfinished',102),13)
        restarted = permit.Ledger(self.id,create=True)
        restarted.register('supervisor',104)
        restarted.register('collector',105,parent=104)
        with self.assertRaisesRegex(ValueError,'NOT_CLAIMABLE'):
            restarted.claim(13,'/unfinished',102)
        with self.assertRaisesRegex(ValueError,'NOT_CLAIMABLE'):
            restarted.claim(13,'/unfinished',105)
        for seq in range(14,19):
            self.assertEqual(restarted.reserve('TRADE',permit.ASSETS[0],'/ticker',105),seq)
        with self.assertRaisesRegex(ValueError,'REQUEST_LIMIT'):
            restarted.reserve('TRADE',permit.ASSETS[0],'/ticker',105)
        self.assertEqual(restarted.status()['spent'],18)

    def test_expired_wall_and_modified_grant_fail_closed(self):
        late = permit.rest_clock.capture()
        late['utc'] = (self.ledger.end+timedelta(seconds=1)).isoformat()
        with patch.object(permit.rest_clock,'capture',return_value=late), \
                self.assertRaisesRegex(ValueError,'LIVE_WINDOW_CLOSED'):
            self.ledger.reserve(*permit.PROBE[0],'/ticker',102)
        file = permit.GRANTS/(self.id+'.json')
        data = json.loads(file.read_bytes())
        data['max_gets'] = 19
        file.write_text(json.dumps(data),encoding='ascii')
        with self.assertRaisesRegex(ValueError,'LIVE_LEDGER_GRANT_MISMATCH'):
            permit.Ledger(self.id)

    def test_closed_grant_and_original_approval_are_unusable(self):
        self.ledger.close('TEST_STOP')
        with self.assertRaisesRegex(ValueError,'LIVE_GRANT_FINISHED:TEST_STOP'):
            self.ledger.register('supervisor',104)
        with self.assertRaisesRegex(ValueError,'NEW_LIVE_AUTHORIZATION_REQUIRED'):
            permit.select()
        with self.assertRaisesRegex(ValueError,'NEW_INDEPENDENT_APPROVAL_REFERENCE_REQUIRED'):
            permit.issue('STEP02-30M-198GET-20261201',10,18)

    def test_view_waits_in_live_mode_without_falling_back(self):
        target = permit.FEEDS/self.id
        view = verified_rest_view.current_view(target,live_mode=True)
        self.assertEqual(view['scope'],'LIVE_REST')
        self.assertEqual(view['audit']['run_id'],self.id)
        self.assertEqual(view['market']['status'],'BLOCKED')
        self.assertEqual(view['market']['fast_state'],'BLIND')
        self.assertEqual(view['market']['reason'],'FAST_TIME_QUALIFICATION')
        self.assertEqual(view['grid'],{'forecast':'ABSTAIN','route':'WAIT'})
        with self.assertRaisesRegex(ValueError,'RUN_HAS_NO_INDEPENDENT_REVIEW'):
            verified_rest_view.current_view(target)
        with self.assertRaisesRegex(ValueError,'REST_FEED_SOURCE_SCOPE_MISMATCH'):
            rest_analysis_feed.publish(self.ledger.run,Path('unused'),feed=target,source='SEALED_REPLAY')

    def candles_ledger(self):
        self.ledger.close('TEST_SWITCH_SCOPE')
        grant = permit.issue('TEST-CANDLE-01',10,20,run_scope='candles-only')
        ledger = permit.Ledger(grant['grant_id'],create=True)
        ledger.register('supervisor',101)
        ledger.register('collector',102,parent=101)
        return ledger

    def test_only_canonical_candle_requests_can_use_candle_grant(self):
        ledger = self.candles_ledger()
        target = '/api/v5/market/history-candles?instId=BTC-USDT-SWAP&bar=1H&limit=100'
        for kind,asset,path in (
            ('OI','BTC-USDT-SWAP','/api/v5/public/open-interest?instId=BTC-USDT-SWAP'),
            ('TRADE','BTC-USDT-SWAP','/api/v5/market/ticker?instId=BTC-USDT-SWAP'),
            ('BARS','SOL-USDT-SWAP',target.replace('BTC','SOL')),
            ('BARS','BTC-USDT-SWAP',target.replace('1H','1m')),
            ('BARS','BTC-USDT-SWAP','https://www.okx.com'+target),
        ):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError,'LIVE_CANDLES_SCOPE_ONLY'):
                ledger.reserve(kind,asset,path,102)
        self.assertEqual(ledger.reserve('BARS','BTC-USDT-SWAP',target,102),1)
        ledger.claim(1,target,102)
        with self.assertRaisesRegex(ValueError,'LIVE_CANDLES_CANNOT_QUALIFY_FAST_TRACKS'):
            ledger.qualify(102)
        self.assertFalse(ledger.status()['qualified'])

    def test_candle_view_waits_for_step04_and_preserves_blind_and_trade_gates(self):
        ledger = self.candles_ledger()
        path = permit.FEEDS/ledger.id
        view = verified_rest_view.current_view(path,live_mode=True)
        self.assertEqual(view['market']['reason'],'WAITING_STEP04')
        self.assertEqual(view['market']['fast_state'],'BLIND')
        self.assertIn('只读 K 线',view['audit']['source_label'])
        self.assertEqual(view['grid'],{'forecast':'ABSTAIN','route':'WAIT'})
        self.assertEqual(view['FORMAL_TRADE_PERMISSION'],'DENY')
        self.assertEqual(view['AUTO_TRADE'],'PROHIBITED')

        analysis_root = ledger.run/'step04-analysis'
        analysis_root.mkdir()
        report = analysis_root/'blocked.json'
        payload = dict(asof_time=permit.rest_clock.capture()['utc'],gate_status='BLOCKED',
                       state_id=None,features=None,reason='TEST_WAIT',PIT_VALID=0,
                       FORMAL_TRADE_PERMISSION='DENY',AUTO_TRADE='PROHIBITED')
        report.write_text(json.dumps(dict(run_id=ledger.id,trigger='test',step04=payload)),encoding='utf-8')
        self.assertTrue(rest_analysis_feed.publish(ledger.run,report,feed=path))
        published = verified_rest_view.current_view(path,live_mode=True)
        self.assertEqual(published['market']['reason'],'TEST_WAIT')
        self.assertEqual(published['market']['fast_state'],'BLIND')
        self.assertFalse(ledger.status()['qualified'])


if __name__=='__main__':
    unittest.main()
