"""Independent synthetic adversaries; none prove real prediction validity."""
import copy
from datetime import timedelta
import sqlite3
import unittest
from . import test_router as fixture
from . import router
from ..forecast import step05_offline as s05

T, iso = fixture.T, fixture.iso


class IndependentAudit(unittest.TestCase):
    setUp = fixture.TestStep06.setUp
    build = fixture.TestStep06.build

    def call(self, ids, **kw):
        return router.route(self.ledger, ids, iso(T), allow_synthetic=True, **kw)

    def forge(self, ids, mutate):
        """Content-valid local copies, not source-authenticated claims."""
        fake = {}
        new = []
        for ident in ids:
            f = copy.deepcopy(self.ledger.forecast(ident))
            mutate(f)
            f.pop('vintage_id')
            f['vintage_id'] = 'S05_' + s05.digest(f)
            fake[f['vintage_id']] = f
            new.append(f['vintage_id'])
        self.ledger.forecast = lambda ident: copy.deepcopy(fake.get(ident))
        return new

    def test_p1_rehashed_blind_cannot_route(self):
        ids = self.forge(self.build(.8), lambda f: f.update(upstream_gate='BLIND'))
        self.assertEqual(self.call(ids)['decision'], 'WAIT')

    def test_p1_rehashed_invalid_hash_cannot_route(self):
        ids = self.forge(self.build(.8), lambda f: f.update(feature_sha256='not-a-sha'))
        self.assertEqual(self.call(ids)['decision'], 'WAIT')

    def test_p1_rehashed_crossing_quantiles_cannot_route(self):
        ids = self.forge(self.build(.8), lambda f: f.update(mae_quantiles={'0.5': .08, '0.9': .03}))
        self.assertEqual(self.call(ids)['decision'], 'WAIT')

    def test_p1_rehashed_missing_mode_is_abstention(self):
        ids = self.forge(self.build(.8), lambda f: f.pop('mode'))
        self.assertEqual(self.call(ids)['decision'], 'WAIT')

    def test_p1_old_features_cannot_be_refreshed_by_reissuance(self):
        ids = self.build(.8, mutate=lambda h,p:p.update(feature_asof=iso(T-timedelta(days=30))))
        self.assertEqual(self.call(ids)['decision'], 'WAIT')

    def test_p1_neutral_short_horizons_with_directional_confirmation_wait(self):
        ids = self.build(.5, mutate=lambda h,p:p['probabilities'].update(up_first=.9) if h=='12H' else None)
        self.assertEqual(self.call(ids)['decision'], 'WAIT')

    def test_boundary_and_tail_limits(self):
        for probability, expected in ((.65,'LONG_GRID'),(.35,'SHORT_GRID'),(.45,'NEUTRAL_GRID'),(.55,'NEUTRAL_GRID'),(.64,'WAIT'),(.36,'WAIT')):
            with self.subTest(probability=probability):
                ids = self.build(probability)
                r = self.call(ids)
                self.assertEqual(r['decision'],expected)
                self.assertEqual(r['FORMAL_TRADE_PERMISSION'],'DENY')
        ids = self.build(.8,mutate=lambda h,p:p['mae_quantiles'].update({'0.9':.10}))
        self.assertEqual(self.call(ids)['decision'],'LONG_GRID')
        self.assertEqual(self.call(ids,max_mae_p90=.099)['decision'],'WAIT')

    def test_each_cohort_identity_field_mixed_is_rejected(self):
        fields = dict(instrument='BTC-USDT-SWAP',model_version='OTHER',feature_sha256='b'*64,
                      config_sha256='b'*64,model_sha256='b'*64,source_receipt_sha256='b'*64,
                      calibration_receipt_sha256='b'*64,feature_asof=iso(T-timedelta(minutes=30)),
                      source_received_at=iso(T-timedelta(minutes=1)))
        for key,value in fields.items():
            with self.subTest(key=key):
                ids=self.build(.8,mutate=lambda h,p:p.update({key:value}) if h=='20D' else None)
                self.assertEqual(self.call(ids)['decision'],'WAIT')

    def test_same_clock_not_after_issue_and_target_elapsed(self):
        ids=self.build(.8)
        self.assertEqual(router.route(self.ledger,ids,iso(T-timedelta(microseconds=1)),allow_synthetic=True)['decision'],'WAIT')
        self.assertEqual(router.route(self.ledger,ids,iso(T+timedelta(hours=1,microseconds=1)),allow_synthetic=True)['decision'],'WAIT')

    def test_future_receipt_with_recomputed_digest_rejected(self):
        ids=self.forge(self.build(.8),lambda f:f.update(source_received_at=iso(T+timedelta(seconds=1))))
        self.assertEqual(self.call(ids)['decision'],'WAIT')

    def test_real_locally_forged_numeric_payload_still_waits(self):
        ids=self.forge(self.build(.8),lambda f:f.update(mode='RESEARCH_ONLY_RETROACTIVE',source_grade='DIRECT_REAL_UNVERIFIED',calibration_status='CALIBRATED_EVIDENCE_PRESENT'))
        r=self.call(ids)
        self.assertEqual(r['decision'],'WAIT')
        self.assertFalse(r['numeric_direction_admitted'])

    def test_future_truth_and_scores_do_not_change_route(self):
        ids=self.build(.8)
        before=self.call(ids)
        self.ledger.truth=lambda *_: (_ for _ in ()).throw(AssertionError('FUTURE_TRUTH_READ'))
        self.ledger.score=lambda *_: (_ for _ in ()).throw(AssertionError('FUTURE_SCORE_READ'))
        self.assertEqual(self.call(ids),before)

    def test_order_independent_valid_cohort_and_all_safety_flags(self):
        ids=self.build(.2)
        r=self.call(ids)
        self.assertEqual(self.call(list(reversed(ids))),r)
        for key,value in router.SAFETY.items():self.assertEqual(r[key],value)

    def test_nan_poison_is_not_a_direction(self):
        # Non-finite JSON cannot even acquire the content digest required to enter.
        with self.assertRaises(ValueError):
            self.forge(self.build(.8),lambda f:f['probabilities'].update(up_first=float('nan')))

    def test_no_pit_replay_never_reads_future_truth(self):
        ids=self.build(.8)
        r=router.retrospective_no_pit_replay(self.ledger,[{'decision_at':iso(T),'vintage_ids':ids}])
        self.assertEqual(r['decisions'][0]['decision'],'WAIT')
        self.assertEqual(r['real_admitted'],0)

    def test_closed_ledger_fails_closed(self):
        ids=self.build(.8)
        self.ledger.close()
        self.assertEqual(self.call(ids)['decision'],'WAIT')

    def test_real_safety_escalation_rejected_with_new_digest(self):
        ids=self.forge(self.build(.8),lambda f:f.update(REAL_ACCOUNT_VALIDATED='YES'))
        self.assertEqual(self.call(ids)['decision'],'WAIT')

    def test_rehashed_contradictory_probabilities_rejected(self):
        ids=self.forge(self.build(.8),lambda f:f['probabilities'].update(down_first=.8))
        self.assertEqual(self.call(ids)['decision'],'WAIT')

    def test_mark_basis_cannot_masquerade_as_trade(self):
        ids=self.build(.8,mutate=lambda h,p:p.update(reference_price_basis='MARK'))
        self.assertEqual(self.call(ids)['decision'],'WAIT')

    def test_rehashed_wrong_target_duration_is_rejected(self):
        ids=self.forge(self.build(.8),lambda f:f.update(target_end=iso(T+timedelta(days=99))))
        self.assertEqual(self.call(ids)['decision'],'WAIT')

    def test_freshness_boundary_and_old_receipt(self):
        ids=self.build(.8)
        self.assertEqual(self.call(ids)['decision'],'LONG_GRID')
        r=router.route(self.ledger,ids,iso(T+timedelta(microseconds=1)),allow_synthetic=True)
        self.assertEqual(r['decision'],'WAIT')
        old=self.build(.8,mutate=lambda h,p:p.update(source_received_at=iso(T-timedelta(days=1))))
        self.assertEqual(self.call(old)['decision'],'WAIT')


if __name__ == '__main__':unittest.main()
