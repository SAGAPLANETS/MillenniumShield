"""Offline decimal compatibility, including original bytes and receipt-visible revisions."""
from contextlib import closing
from datetime import timedelta
from decimal import Decimal, localcontext
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import macro_collector as m
import causal_receipts
from test_macro_collector import Mock, NFP, NOW, actual

b=m.bus


class Tests(unittest.TestCase):
    def setUp(self):
        path=tempfile.TemporaryDirectory()
        self.addCleanup(path.cleanup)
        self.db=b.Bus(Path(path.name)/'decimal.sqlite')
        self.db.initialize()
        self.now=NOW

    def engine(self,*payloads):
        return m.Collector(self.db,Mock(payloads),clock=lambda:self.now,sleep=lambda _:None)

    def rows(self,sql):
        with self.db.read() as r:
            return r.execute(sql)

    def test_exact_fixed_point_and_canonical_forms(self):
        cases={
            '1000':'1000','159000':'159000','159000.0':'159000','159001':'159001',
            '0.000000000001':'0.000000000001','-0.000000000001':'-0.000000000001',
            '+001.2300':'1.23','-.01000':'-0.01','0':'0','-0.000':'0','+0':'0',
            '999999999999999999999999.999999999999999999':'999999999999999999999999.999999999999999999',
            '-999999999999999999999999.999999999999999999':'-999999999999999999999999.999999999999999999',
            '0.000000000000000001':'0.000000000000000001',
        }
        with localcontext() as ctx:
            ctx.prec=3  # Must not round, even with a low ambient Decimal precision.
            for wire,wanted in cases.items():
                with self.subTest(wire=wire):
                    fixed=m.number(wire)
                    self.assertEqual(fixed,wanted)
                    self.assertEqual(b.number(fixed),Decimal(wire))
                    self.assertEqual(m.number(fixed),fixed)

    def test_reject_invalid_and_out_of_bus_range_without_rounding(self):
        for value in (None,0,1.5,'','.', '+','1E+3','NaN','Inf',' 1','1\n','１２','1,000',
                      '1'*25,'0.'+'0'*18+'1','1.'+'0'*17+'11','0'*45):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError,'INVALID_NUMBER|DECIMAL_STRING_REQUIRED'):
                    m.number(value)

    def test_nfp_actual_parse_ingest_receipts_idempotence_and_asof(self):
        frames=[actual('CES0000000001',v) for v in ('159000','159000.0','159001')]
        run=self.engine(NFP,*frames)
        self.assertIsNone(run.once('nfp_calendar')['error'])
        self.now+=timedelta(seconds=1)
        at=m.stamp(self.now)
        first=run.once('nfp_actual')
        self.assertEqual((first['inserted'],first['error']),(1,None))
        self.now+=timedelta(seconds=1)
        self.assertEqual(run.once('nfp_actual')['inserted'],0)
        self.now+=timedelta(seconds=1)
        revised_at=m.stamp(self.now)
        self.assertEqual(run.once('nfp_actual')['inserted'],1)
        receipts=self.rows('SELECT body,sha256 FROM raw_payloads ORDER BY id')
        self.assertEqual([r['body'] for r in receipts],[NFP,*frames])
        self.assertTrue(all(hashlib.sha256(r['body']).hexdigest()==r['sha256'] for r in receipts))
        revisions=self.rows("SELECT value,revision,unit,first_published_at FROM macro_events WHERE kind='ACTUAL' ORDER BY revision")
        self.assertEqual([tuple(r) for r in revisions],
                         [('159000',1,'THOUSAND_JOBS_SA',None),('159001',2,'THOUSAND_JOBS_SA',None)])
        with self.db.read() as r:
            for cutoff,expected in ((m.stamp(NOW),[]),(at,['159000']),(revised_at,['159001'])):
                self.assertEqual([x['value'] for x in b.as_of(r,'macro_events',cutoff) if x['kind']=='ACTUAL'],expected)
        with closing(sqlite3.connect(self.db.path)) as sql:
            self.assertEqual(sql.execute('PRAGMA integrity_check').fetchone(),('ok',))
            self.assertEqual(sql.execute('PRAGMA foreign_key_check').fetchall(),[])
            self.assertEqual(sql.execute('PRAGMA user_version').fetchone(),(causal_receipts.bus.VERSION,))
            ev=os.environ.get('STEP03_DECIMAL_EVIDENCE')
            if ev:
                with closing(sqlite3.connect(Path(ev)/'decimal_mock.sqlite')) as dest, dest:
                    sql.backup(dest)
                summary=dict(source='SYNTHETIC_REPLAY',real_gets=0,schema_sha256=causal_receipts.bus.schema_hash(sql),
                    migrations={i:causal_receipts.bus.migration_hash(i) for i in causal_receipts.bus.MIGRATIONS},integrity='ok',foreign_key_errors=[],
                    inputs=[r['sha256'] for r in receipts],values=[list(r) for r in revisions],pit_valid=0)
                (Path(ev)/'decimal_summary.json').write_text(json.dumps(summary,indent=2)+'\n')

    def test_failed_derived_transaction_rolls_back_and_preserves_response(self):
        body=b'DATE,CLOSE\n11/10/2026,1000\n11/11/2026,0.000000000001\n'
        append=m.append_observation
        def fail_second(*args):
            if args[3].value=='0.000000000001':
                raise ValueError('offline forced second-write failure')
            return append(*args)
        run=self.engine(body,body)
        with patch.object(m,'append_observation',side_effect=fail_second):
            self.assertIn('offline forced second-write failure',run.once('vix')['error'])
        self.assertEqual(self.rows('SELECT value FROM external_macro'),[])
        self.assertEqual(self.rows('SELECT body FROM raw_payloads')[0]['body'],body)
        self.now+=timedelta(seconds=1)
        self.assertEqual(run.once('vix')['inserted'],2)
        self.assertEqual([x['value'] for x in self.rows('SELECT value FROM external_macro ORDER BY event_time')],
                         ['1000','0.000000000001'])

    def test_out_of_range_response_rejected_without_partial_quote(self):
        body=b'DATE,CLOSE\n11/10/2026,1000\n11/11/2026,0.0000000000000000001\n'
        result=self.engine(body).once('vix')
        self.assertEqual(result['error'],'DECIMAL_STRING_REQUIRED')
        self.assertEqual(self.rows('SELECT value FROM external_macro'),[])
        self.assertEqual(self.rows('SELECT body FROM raw_payloads')[0]['body'],body)

    def test_old_negative_zero_receipt_and_no_false_revision(self):
        from test_step03_causal import VIX,TransportFixture
        payload=VIX.replace(b'19.5',b'-0.0')
        instant=NOW
        # Simulate the exact stored v4 spelling produced by the former normalizer.
        with patch.object(m,'number',return_value='-0'):
            run=m.Collector(self.db,TransportFixture(payload),clock=lambda:self.now,sleep=lambda _:None)
            result=run.once('vix')
        self.assertIsNone(result['error'])
        row=self.rows('SELECT receipt_key,sha256 FROM raw_payloads')[0]
        pins={row['receipt_key']:row['sha256']}
        self.assertEqual(causal_receipts.as_known(self.db,'external_macro',m.stamp(instant-timedelta(microseconds=1)),pins),[])
        got=causal_receipts.as_known(self.db,'external_macro',m.stamp(instant),pins)
        self.assertEqual([(r['value'],r['revision'],r['PIT_VALID']) for r in got],[('-0',1,0)])
        self.now+=timedelta(seconds=1)
        run=m.Collector(self.db,TransportFixture(payload.replace(b'-0.0',b'0.0')),clock=lambda:self.now,sleep=lambda _:None)
        self.assertEqual(run.once('vix')['inserted'],0)
        self.assertEqual(len(self.rows('SELECT * FROM external_macro')),1)


if __name__=='__main__':
    unittest.main(verbosity=2)
