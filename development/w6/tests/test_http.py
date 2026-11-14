"""真实 localhost HTTP 测试；原始演练证据通过 W6_DEMO 提供。"""
import hashlib,http.client,json,os,re,shutil,signal,sqlite3,subprocess,sys,tempfile,unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
DEMO=Path(os.environ['W6_DEMO']).resolve()
OUT=Path(os.environ['W6_HTTP_EVIDENCE']).resolve()
OUT.mkdir(exist_ok=True)
class Tags(HTMLParser):
    def __init__(self,body):
        super().__init__();self.sections=[];self.scripts=0;self.feed(body)
    def handle_starttag(self,t,a):
        if t=='section':self.sections.append(dict(a).get('id'))
        if t=='script':self.scripts+=1

class HTTP(unittest.TestCase):
    def start(self,root=None):
        args=[sys.executable,'-I','-B',str(ROOT/'workbench.py'),'--port','0']
        if root:args+=['--input',str(root)]
        self.proc=subprocess.Popen(args,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        self.addCleanup(self.stop)
        line=self.proc.stdout.readline()
        self.port=int(re.search(r'127\.0\.0\.1:(\d+)',line).group(1))
        (OUT/(self._testMethodName+'.listen')).write_text(line)
    def stop(self):
        if self.proc.poll() is None:self.proc.send_signal(signal.SIGINT)
        a,b=self.proc.communicate(timeout=5)
        (OUT/(self._testMethodName+'.process')).write_text(f'exit={self.proc.returncode}\n'+a+b)
        self.assertEqual(self.proc.returncode,0)
    def request(self,path='/api/status',method='GET',host=None,label=''):
        with_client=http.client.HTTPConnection('127.0.0.1',self.port,timeout=15)
        headers={'Host':host or f'127.0.0.1:{self.port}','Accept-Encoding':'identity'}
        with_client.request(method,path,headers=headers)
        res=with_client.getresponse()
        b=res.read().decode()
        with_client.close()
        (OUT/(self._testMethodName+label+'.http')).write_text(
            f'{method} {path} HTTP/1.1\n'+''.join(f'{k}: {v}\n' for k,v in headers.items())+
            f'\nHTTP/1.0 {res.status} {res.reason}\n'+''.join(f'{k}: {v}\n' for k,v in res.getheaders())+'\n'+b)
        return res.status,b
    def sources(self,*names):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        d=Path(tmp.name)
        for n in names:shutil.copyfile(DEMO/n,d/n)
        self.pin(d);return d
    @staticmethod
    def pin(d):
        (d/'pins.json').write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest()
           for p in d.iterdir() if p.name!='pins.json'}))
    def test_empty(self):
        self.start();code,b=self.request()
        self.assertEqual(code,200)
        d=json.loads(b)
        self.assertEqual([d[p]['status'] for p in ('w8','s1','a6')],['NO_DATA']*3)
        self.assertEqual(d['FORMAL_TRADE_PERMISSION'],'DENY')
    def test_all_dom_and_state(self):
        self.start(DEMO)
        _,b=self.request();d=json.loads(b)
        self.assertEqual([d[p]['status'] for p in ('w8','s1','a6')],['SYNTHETIC_REPLAY']*3)
        self.assertEqual([r['hours'] for r in d['w8']['horizons']],[1,3,6,12,24])
        self.assertTrue(all(r['direction']=='ABSTAIN' and 'probabilities' not in r for r in d['w8']['horizons']))
        self.assertEqual(d['s1']['delivery'],'DELIVERY_UNVERIFIED')
        self.assertEqual(d['s1']['running'],'NOT_VERIFIED')
        self.assertEqual(d['s1']['freshness'],'STALE')
        self.assertEqual(len(d['a6']['rows']),10)
        self.assertEqual(d['a6']['account'],'ACCOUNT_NOT_VALIDATED')
        _,html=self.request('/',label='.page');t=Tags(html)
        self.assertEqual(t.sections,['s1','w8','a6']);self.assertEqual(t.scripts,0)
        self.assertIn('EXIT_REARM',html)
        self.assertEqual(self.request('/style.css',label='.css')[0],200)
    def test_only_w8_and_corrupt_chain_with_repin(self):
        d=self.sources('w8.sqlite');self.start(d)
        _,b=self.request(label='.before');self.assertEqual(json.loads(b)['w8']['status'],'SYNTHETIC_REPLAY')
        db=sqlite3.connect(d/'w8.sqlite')
        ddl=db.execute("select sql from sqlite_master where name='immutable_update'").fetchone()[0]
        db.execute('DROP TRIGGER immutable_update')
        db.execute("UPDATE entries SET payload_hash=? WHERE seq=1",('f'*64,))
        db.execute(ddl);db.commit();db.close()
        self.pin(d)
        _,b=self.request(label='.mutated');self.assertEqual(json.loads(b)['w8']['reason'],'LEDGER_CHAIN')
    def test_hash_future_and_injection(self):
        d=self.sources('s1.json','s1-config.json');self.start(d)
        p=d/'s1.json';data=json.loads(p.read_text())
        data['actions'][0]['observed_at_ms']=4102444800000
        p.write_text(json.dumps(data))
        self.assertEqual(json.loads(self.request(label='.hash')[1])['s1']['reason'],'SHA256_MISMATCH')
        self.pin(d)
        self.assertEqual(json.loads(self.request(label='.future')[1])['s1']['reason'],'FUTURE_TIME')
        data=json.loads((DEMO/'s1.json').read_text())
        data['actions'][0]['current_price']='<script>alert(1)</script>'
        p.write_text(json.dumps(data));self.pin(d)
        self.assertEqual(json.loads(self.request(label='.injection-api')[1])['s1']['status'],'BLOCKED')
        self.assertNotIn('<script',self.request('/',label='.injection-html')[1])
    def test_bad_path_and_method(self):
        self.start(DEMO/'missing')
        status,b=self.request(label='.missing')
        self.assertEqual(json.loads(b)['s1']['reason'],'INPUT_PATH_INVALID')
        for method in ('POST','PUT','DELETE','PATCH'):
            self.assertEqual(self.request('/api/trade',method,label='.'+method)[0],405)
        self.assertEqual(self.request(host='not-local.invalid',label='.host')[0],403)
        self.assertEqual(self.request('/../pins.json',label='.path')[0],404)
    def test_historical_a6_and_unqualified_s1(self):
        d=self.sources('a6.json','s1.json','s1-config.json')
        raw=json.loads((d/'a6.json').read_text())
        raw.pop('result_sha256'); raw.pop('valuation_at')
        raw.update(evidence_class='HISTORICAL_IMPORT_UNVERIFIED',state='GENERIC_READONLY_NO_JOINT_STRESS')
        raw['result_sha256']=hashlib.sha256(json.dumps(raw,sort_keys=True,separators=(',',':'),
              ensure_ascii=False,allow_nan=False).encode()).hexdigest()
        (d/'a6.json').write_text(json.dumps(raw))
        s1=json.loads((d/'s1.json').read_text());s1.update(synthetic=False,device_delivery='VERIFIED')
        (d/'s1.json').write_text(json.dumps(s1));self.pin(d)
        self.start(d)
        x=json.loads(self.request()[1])
        self.assertEqual(x['a6']['status'],'RESEARCH_IMPORT_UNVERIFIED')
        self.assertEqual(x['a6']['rows'],[])
        self.assertEqual(x['s1']['status'],'BLOCKED')
        self.assertEqual(x['s1']['delivery'],'DELIVERY_UNVERIFIED')
    def test_non_loopback_rejected(self):
        p=subprocess.run([sys.executable,'-I','-B',str(ROOT/'workbench.py'),'--host','0.0.0.0'],capture_output=True,text=True)
        (OUT/'nonloopback.process').write_text(f'exit={p.returncode}\n'+p.stdout+p.stderr)
        self.assertEqual(p.returncode,2)

if __name__=='__main__':unittest.main(verbosity=2)
