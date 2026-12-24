"""Offline lineage fixtures. No external market data or PIT assertions."""
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import step05_evidence as e
from . import step05_offline as f

a = e.regime
c = a.crypto
AT = f.stamp('2026-11-17T00:00:00Z')


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.db = a.bus.Bus(self.root/'bus.sqlite')
        self.db.initialize()
        self.pins = {}
        net = patch('http.client.HTTPSConnection',side_effect=AssertionError('NETWORK_FORBIDDEN'))
        net.start()
        self.addCleanup(net.stop)

    def page(self, inst, period, starts, receive, *, normalized=False, grade=c.REAL, historical=False):
        data = [[str(c.millis(at)),'100','104','96','100','10','10','1000','1'] for at in starts]
        body = json.dumps(dict(code='0',data=data)).encode()
        key = 'fixture-'+str(len(self.pins))
        self.pins[key] = sha256(body).hexdigest()
        now = c.iso(receive)
        target = a.warmup.target if historical else c.request_path
        with self.db.submit() as w:
            rid = w.raw(receipt_key=key,source_type=grade,source='OKX',body=body,
                        sha256=self.pins[key],system_received_at=now,http_status=200,
                        request=dict(host=c.HOST,method='GET',kind='BARS',error=None,
                                     bounded_body_complete=True,started_at=now,
                                     ingest_role='HISTORICAL_IMPORT' if historical else 'DIRECT',
                                     path=target('BARS',inst,period,None)))
            if normalized:
                parsed,_ = c.decode(body,'BARS',inst,period,receive)
                for table,event,fields in parsed:
                    w.append(table,record_key='|'.join((inst,period,event)),revision=1,raw_id=rid,
                             event_time=event,first_published_at=None,system_received_at=now,**fields)
        return key

    def fixture(self, *, grade=c.REAL, historical=False):
        for inst in c.ASSETS:
            for period in a.PERIODS:
                width = c.WIDTH[period]
                end = c.boundary(AT,period)
                starts = [c.when(end-(a.WINDOW-i)*width) for i in range(a.WINDOW)]
                for offset in (0,76):
                    self.page(inst,period,starts[offset:offset+76],AT,normalized=True,
                              grade=grade,historical=historical)
        inst = c.ASSETS[0]
        sample = []
        for when in (AT-timedelta(days=6),AT-timedelta(days=2)):
            start = when+e.HOUR
            end = start+e.HOUR
            feature = self.page(inst,'1H',[when-e.HOUR],when)
            truth = self.page(inst,'1H',[start],end)
            sample.append(dict(issued_at=f.iso(when),start=f.iso(start),end=f.iso(end),
                               matured_at=f.iso(end),feature_receipt=feature,truth_receipts=[truth],
                               truth_sha256=f.digest([[f.iso(start),'100','104','96','100']])))
        actual = a.evaluate(self.db,f.iso(AT),self.pins)
        self.assertIn(actual['gate_status'],('READY','DEGRADED'),actual.get('reason'))
        self.spec = dict(instrument=inst,horizon='1H',model_version='fixture-v1',model_sha256='a'*64,
                         config_sha256='b'*64,reference_price_basis='TRADE',up_pct=.02,down_pct=.02,
                         reference_price=100,issued_at=f.iso(AT+timedelta(minutes=1)),
                         target_start=f.iso(AT+e.HOUR),target_end=f.iso(AT+2*e.HOUR),
                         feature_asof=f.iso(AT),source_received_at=f.iso(AT),
                         upstream_gate='READY',source_grade='DIRECT_REAL_UNVERIFIED',
                         calibration_status='CALIBRATED_EVIDENCE_PRESENT',
                         feature_sha256=actual['feature_sha256'],
                         source_receipt_sha256=actual['source_sha256'],probabilities={'up_first':.8})
        keys = ('instrument','horizon','model_version','model_sha256','config_sha256',
                'reference_price_basis','up_pct','down_pct')
        self.cal = dict(version=e.VERSION,scope={k:self.spec[k] for k in keys},
                        fit_at=f.iso(AT-timedelta(days=4)),training=[sample[0]],calibration=[sample[1]])
        self.review = dict(version=e.VERSION,reviewed_at=f.iso(AT),approved_receipts=dict(self.pins),
                           step04=dict({k:actual[k] for k in ('feature_sha256','input_bars_sha256',
                                      'source_sha256','adapter_sha256','model_sha256','config_sha256')},
                                      asof=f.iso(AT)))

    def proof(self):
        cal = f.encode(self.cal).encode()
        h = sha256(cal).hexdigest()
        self.review['calibration_sha256'] = self.spec['calibration_receipt_sha256'] = h
        review = f.encode(self.review).encode()
        return dict(review_bytes=review,trusted_review_sha256=sha256(review).hexdigest(),
                    calibration_bytes=cal)

    def rejected(self, reason, proof=None):
        result = e.verify(self.db,self.spec,**(self.proof() if proof is None else proof))
        self.assertEqual(result['status'],'ABSTAIN')
        self.assertEqual(result['reason'],reason)
        self.assertFalse(result['numeric_admitted'])

    def test_complete_review_binds_to_immutable_abstention_without_pit(self):
        self.fixture()
        proof = self.proof()
        self.db.checkpoint()
        before = self.db.path.read_bytes()
        with f.ForecastLedger(self.root/'forecast.sqlite',create=True) as ledger:
            ident = ledger.issue_with_evidence(self.spec,self.db,**proof)
            row = ledger.forecast(ident)
            self.assertEqual(row['evidence']['status'],'VERIFIED_RESEARCH_INPUTS_ONLY')
            self.assertEqual(row['evidence']['cohorts']['calibration_count'],1)
            self.assertEqual(row['evidence']['review_sha256'],proof['trusted_review_sha256'])
            self.assertEqual(row['status'],'ABSTAIN')
            self.assertIsNone(row['probabilities'])
            self.assertEqual(row['PIT_VALID'],0)
            self.assertEqual(ident,ledger.issue_with_evidence(self.spec,self.db,**proof))
            with self.assertRaisesRegex(Exception,'APPEND_ONLY|IMMUTABLE'):
                ledger.db.execute('UPDATE forecasts SET payload=payload')
        self.assertEqual(self.db.path.read_bytes(),before)

    def test_untrusted_approval_digest(self):
        self.fixture()
        proof = self.proof()
        proof['trusted_review_sha256'] = '0'*64
        self.rejected('REVIEW_BYTES_NOT_PINNED',proof)

    def test_caller_ready_does_not_replace_missing_approved_market_receipt(self):
        self.fixture()
        self.review['approved_receipts'].pop('fixture-0')
        self.rejected('STEP04_BLOCKED_OR_BLIND')

    def test_step04_features_cannot_be_swapped(self):
        self.fixture()
        self.spec['feature_sha256'] = '0'*64
        self.rejected('STEP04_EVIDENCE_BINDING_MISMATCH')

    def test_price_basis_and_value_must_match(self):
        self.fixture()
        self.spec['reference_price_basis'] = 'MARK'
        self.rejected('PRICE_BASIS_NOT_BOUND_TO_APPROVED_TRADE_BAR')

    def test_historical_import_never_qualifies_as_direct(self):
        self.fixture(historical=True)
        self.rejected('STEP04_HISTORY_NOT_DIRECT_SOURCE')

    def test_research_grade_does_not_become_real(self):
        self.fixture(grade=a.GRADE,historical=True)
        self.rejected('STEP04_RESEARCH_IMPORT_NOT_REAL_SOURCE')

    def test_training_truth_must_mature_before_fit(self):
        self.fixture()
        self.cal['training'][0]['matured_at'] = f.iso(AT-timedelta(days=3))
        self.rejected('CALIBRATION_SAMPLE_CLOCK')

    def test_calibration_cannot_be_in_sample(self):
        self.fixture()
        self.cal['fit_at'] = f.iso(AT-timedelta(days=1))
        self.rejected('CALIBRATION_IN_SAMPLE')

    def test_future_scoring_record_cannot_enter_calibration(self):
        self.fixture()
        self.cal['calibration'][0]['matured_at'] = f.iso(AT+timedelta(days=1))
        self.rejected('CALIBRATION_SAMPLE_CLOCK')

    def test_truth_requires_original_receipt_and_exact_digest(self):
        self.fixture()
        self.cal['calibration'][0]['truth_sha256'] = '0'*64
        self.rejected('CALIBRATION_TRUTH_DIGEST')

    def test_review_after_issue_is_not_admitted(self):
        self.fixture()
        self.review['reviewed_at'] = f.iso(AT+timedelta(hours=1))
        self.rejected('REVIEW_OR_FEATURE_AFTER_ISSUE')


if __name__ == '__main__':
    unittest.main()
