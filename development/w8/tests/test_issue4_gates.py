import base64,hashlib,importlib.util,json,os,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path

w8=Path(__file__).resolve().parents[1]
entry=w8/'live/run_candidate.py'
spec=importlib.util.spec_from_file_location('entry',entry)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
archive=Path(os.environ['W8_ONECLICK_ZIP']).resolve()
fixtures=w8/'tests/fixtures/issue4'
current=w8/'evidence/work_20261114/synthetic/current_capture'
class Gates(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.capture=self.root/'capture'
        shutil.copytree(current,self.capture)
        shutil.copyfile(fixtures/'START.json',self.capture/'START.json')
        self.review=self.root/'review'
        self.signature=self.root/'sig'
        self.review.write_bytes((fixtures/'review.json').read_bytes())
        self.signature.write_bytes(base64.b64decode((fixtures/'review.sig.b64').read_text(),validate=True))
        self.scope=json.loads(self.review.read_bytes())['scope_sha256']
    def check(self,scope=None):
        return m.trust.verify_test(self.review,self.signature,self.capture,scope or self.scope,self.root/'seen')
    def test_fixed_key_and_replay(self):
        self.assertEqual(self.check(),'SYNTHETIC_SIGNATURE_PASS_NO_REAL_AUTHORITY')
        with self.assertRaisesRegex(ValueError,'TEST_REPLAY'):self.check()
    def test_scope_swap(self):
        with self.assertRaisesRegex(ValueError,'TEST_SCOPE_OR_PURPOSE'):self.check('0'*64)
    def test_changed_raw_bytes(self):
        p=self.capture/'1/response.bin';p.write_bytes(p.read_bytes()+b' ')
        with self.assertRaisesRegex(ValueError,'TEST_CAPTURE_BYTES_CHANGED'):self.check()
    def test_bad_signature(self):
        self.signature.write_bytes(bytes(64))
        with self.assertRaisesRegex(ValueError,'INVALID_TEST_SIGNATURE'):self.check()
    def issue(self):
        out=self.root/'out'
        p=subprocess.run([sys.executable,'-I','-B',str(entry),'issue','--archive',str(archive),'--out',str(out),
                 '--capture',str(self.capture),'--review',str(self.review),'--review-sha',m.sha(self.review)],
                 text=True,capture_output=True)
        self.assertEqual(p.returncode,2,p.stderr)
        self.assertIn('DENY_NO_PROVISIONED_EXTERNAL_TRUST_ROOT',p.stderr)
        self.assertFalse((out/'vintages.sqlite').exists())
        print('REAL_ENTRY_DENIED:',p.stderr.strip())
    def test_valid_synthetic_signature_cannot_authorize_real(self):
        self.check()
        self.issue()
    def test_self_authored_ids_and_hash_denied_at_real_cli(self):
        self.review.write_text(json.dumps(dict(review_record_id='UNVERIFIED_FAKE_REVIEW',
                                  external_approval_record_id='UNVERIFIED_FAKE_APPROVAL')))
        self.issue()
    def test_probe_does_not_claim_network_result(self):
        out=self.root/'probe'
        p=subprocess.run([sys.executable,'-I','-B',str(entry),'probe','--archive',str(archive),'--out',str(out)],capture_output=True)
        self.assertEqual(p.returncode,2)
        report=json.loads((out/'REPORT.json').read_bytes())
        self.assertEqual((report['network'],report['network_basis'],report['http_attempts'],report['public_endpoint_http_status']),
                         ('NETWORK_ACCESS_UNVERIFIED','NO_PROBE_PERFORMED',0,None))

if __name__=='__main__': unittest.main(verbosity=2)
