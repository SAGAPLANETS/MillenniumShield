"""Offline fixed-archive tests; hypothetical timing grids are never real samples."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from . import step05_phase5_bridge as b


class Phase5Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive=Path(os.environ['STEP02_ARCHIVE']).resolve()
        cls.original=hashlib.sha256(cls.archive.read_bytes()).hexdigest()
        cls.manifest=Path(b.__file__).with_name('model_spec_manifest.json')
        cls.manifest_hash=hashlib.sha256(cls.manifest.read_bytes()).hexdigest()

    def setUp(self):
        self.t=tempfile.TemporaryDirectory(dir=self.archive.parent);self.addCleanup(self.t.cleanup)
        self.root=Path(self.t.name)
        self.net=patch('http.client.HTTPSConnection',side_effect=AssertionError('NO_NETWORK'))
        self.mock=self.net.start();self.addCleanup(self.net.stop)

    def tearDown(self):
        self.mock.assert_not_called()
        self.assertEqual(hashlib.sha256(self.archive.read_bytes()).hexdigest(),self.original)

    def test_594_records_mapping_and_exclusion_and_frozen_reader(self):
        dest=self.root/'research.sqlite'
        report=b.materialize(self.archive,dest)
        self.assertEqual(report['total_bars'],594)
        self.assertEqual(report['excluded_unclosed'],6)
        self.assertEqual(report['preserved_stored_rows'],18)
        self.assertEqual(report['schema_version'],4)
        self.assertEqual(report['application_id'],0x4D534255)
        self.assertEqual(report['regime']['reason'],'BLOCKED_BAR_GAP_DETECTED')
        self.assertIsNone(report['regime']['features'])
        with ZipFile(self.archive) as z:
            original=z.read('live.sqlite')
        p=self.root/'original.sqlite';p.write_bytes(original)
        with sqlite3.connect(p.as_uri()+'?mode=ro&immutable=1',uri=True) as src, b.bus.Bus(dest).read() as rd:
            self.assertEqual(rd.execute('PRAGMA journal_mode')[0][0],'wal')
            self.assertEqual(rd.execute('PRAGMA integrity_check')[0][0],'ok')
            self.assertEqual(rd.execute('PRAGMA foreign_key_check'),[])
            stored=rd.execute('SELECT b.*,r.body,r.sha256,r.receipt_key FROM market_bars b JOIN raw_payloads r ON b.raw_id=r.id')
            for row in stored:
                raw=json.loads(row['body'])['data']
                matches=[x for x in raw if int(x[0])==b.archive.ms(row['open_at'])]
                self.assertEqual(len(matches),1);v=matches[0]
                self.assertEqual(v[8],'1')
                for k,index in zip(('open','high','low','close','volume'),(1,2,3,4,5)):
                    self.assertEqual(row[k],v[index])
                self.assertEqual(row['closed'],1)
                self.assertIsNone(row['first_published_at'])
                self.assertEqual(row['source_type'],'REAL_OBSERVED_UNVERIFIED')
                self.assertEqual(hashlib.sha256(row['body']).hexdigest(),row['sha256'])
                prior=src.execute('SELECT system_received_at,sha256,body FROM raw_payloads WHERE receipt_key=?',
                                  (row['receipt_key'],)).fetchone()
                self.assertEqual(tuple(prior),(row['system_received_at'],row['sha256'],row['body']))
            cols=('record_key','revision','source_type','event_time','first_published_at','system_received_at',
                  'exchange','instrument','interval','price_basis','open_at','close_at','open','high','low','close','volume','closed')
            old=src.execute('SELECT '+','.join(cols)+' FROM market_bars WHERE interval IN (\'1H\',\'4H\',\'1D\')').fetchall()
            self.assertEqual(len(old),18)
            for row in old:
                now=rd.execute('SELECT '+','.join(cols)+' FROM market_bars WHERE record_key=?',(row[0],))
                self.assertEqual([tuple(x) for x in now],[row])
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),b.archive.DB_SHA)

    def test_body_one_byte_changed_is_rejected(self):
        path=self.root/'tamper.zip'
        with ZipFile(self.archive) as z,ZipFile(path,'w') as dest:
            for n in z.namelist():
                data=z.read(n)
                if n=='live.sqlite':data=data[:-1]+bytes([data[-1]^1])
                dest.writestr(n,data)
        with self.assertRaisesRegex(ValueError,'ARCHIVE_SHA_MISMATCH'):
            b.materialize(path,self.root/'out.sqlite')
        self.assertFalse((self.root/'out.sqlite').exists())

    def test_existing_and_wrong_schema_and_input_paths_refused(self):
        for tag in ('empty','wrong-schema'):
            p=self.root/(tag+'.sqlite')
            with sqlite3.connect(p) as c:
                if tag=='wrong-schema':c.execute('create table sentinel (x text)')
            before=p.read_bytes()
            with self.assertRaisesRegex(ValueError,'RESEARCH_DESTINATION_EXISTS'):
                b.materialize(self.archive,p)
            self.assertEqual(before,p.read_bytes())
        with self.assertRaisesRegex(ValueError,'RESEARCH_DESTINATION_EXISTS'):
            b.materialize(self.archive,self.archive)

    def test_symbolic_and_hardlink_aliases_rejected(self):
        for hard in (False,True):
            p=self.root/('hard' if hard else 'symlink')
            if hard:os.link(self.archive,p)
            else:p.symlink_to(self.archive)
            with self.assertRaises(ValueError):b.materialize(self.archive,p)

    def test_manifest_identity_and_frozen_sources(self):
        self.assertEqual(len(b.load_manifest(self.manifest,self.manifest_hash)['horizons_hours']),9)
        with self.assertRaisesRegex(ValueError,'MANIFEST_DIGEST_MISMATCH'):
            b.load_manifest(self.manifest,'0'*64)

    def test_manifest_is_not_approval_root(self):
        with self.assertRaisesRegex(ValueError,'MANIFEST_IS_NOT_REVIEW_ROOT'):
            b.check_review_separation(self.manifest_hash,self.manifest_hash)
        self.assertEqual(b.check_review_separation(self.manifest_hash,'1'*64),
                         'INDEPENDENT_APPROVAL_STILL_REQUIRED')

    def test_witness_chain_changed_history_detected(self):
        v={'issued_at':'2026-11-19T00:00:00Z','probabilities':None,'status':'ABSTAIN'}
        first=b.compute_witness_chain_digest(self.manifest_hash,None,'2'*64,v)
        second=b.compute_witness_chain_digest(self.manifest_hash,first,'3'*64,v)
        changed=b.compute_witness_chain_digest(self.manifest_hash,None,'2'*64,dict(v,status='FORGED'))
        self.assertNotEqual(first,changed)
        self.assertNotEqual(second,b.compute_witness_chain_digest(self.manifest_hash,changed,'3'*64,v))

    def test_99_and_199_structure_not_real_calibration(self):
        a=b.evaluate_cohort_feasibility(b.scenario_records(99))
        d=b.evaluate_cohort_feasibility(b.scenario_records(199))
        self.assertEqual(a['common_structural_count'],0)
        self.assertEqual(d['common_structural_count'],48)
        self.assertEqual(d['tracks']['ETH-USDT-SWAP|1H']['individual_warm_windows'],48)
        for report in (a,d):
            self.assertEqual(report['qualified_historical_pit_samples'],0)
            for h in report['horizons'].values():
                self.assertEqual(h['qualified_calibration'],0)
                self.assertEqual(h['qualified_future_scoring'],0)
        self.assertEqual(d['horizons']['20D']['structural_truth_windows'],0)
        self.assertEqual(d['horizons']['1H']['structural_truth_windows'],46)

    def test_receive_after_decision_cannot_be_visible(self):
        rows=b.scenario_records(199)
        out=b.evaluate_cohort_feasibility(rows)
        self.assertEqual(out['receipt_visible_decision_count'],0)
        for r in rows:r['system_received_at']='2027-01-01T00:00:00Z'
        out=b.evaluate_cohort_feasibility(rows)
        self.assertEqual(out['receipt_visible_decision_count'],0)
        self.assertEqual(out['qualified_historical_pit_samples'],0)

    def test_gap_and_day_boundary_refused(self):
        rows=b.scenario_records(199)
        rows.pop(30)
        with self.assertRaisesRegex(ValueError,'FEASIBILITY_GAP_OR_DUPLICATE'):
            b.evaluate_cohort_feasibility(rows)
        rows=b.scenario_records(99)
        rows[-1]['interval']='1Dutc'
        with self.assertRaisesRegex(ValueError,'INVALID_FEASIBILITY_TRACK'):
            b.evaluate_cohort_feasibility(rows)


if __name__=='__main__':unittest.main()
