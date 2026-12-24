import hashlib,http.client,json,os,re,signal,subprocess,sys,tempfile,time,unittest
from pathlib import Path
S=Path(__file__).resolve().parents[1]
W=S.parent/'w6'
PKG=Path(os.environ['S1_PACKAGE']).resolve()
E=Path(os.environ['S1_EVIDENCE']).resolve()
E.mkdir(exist_ok=True)
class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)/'runtime';self.root.mkdir()
        self.procs=[]
        self.addCleanup(self.cleanup)
    def spawn(self,name,entry,*args):
        out=(E/(self._testMethodName+'.'+name+'.stdout')).open('w+')
        err=(E/(self._testMethodName+'.'+name+'.stderr')).open('w+')
        p=subprocess.Popen([sys.executable,'-I','-B',str(entry),*map(str,args)],stdout=out,stderr=err)
        self.procs.append((p,out,err,name));return p,out
    def cleanup(self):
        for p,out,err,name in reversed(self.procs):
            if p.poll() is None:p.send_signal(signal.SIGINT)
            try:p.wait(timeout=6)
            except subprocess.TimeoutExpired:p.kill();p.wait()
            (E/(self._testMethodName+'.'+name+'.exit')).write_text(str(p.returncode)+'\n')
            out.close();err.close()
    def server(self):
        p,out=self.spawn('http',W/'workbench.py','--port',0,'--s1-runtime',self.root)
        self.port=int(re.search(r'127\.0\.0\.1:(\d+)',self.wait_for(lambda:out_path(out).read_text() or None)).group(1))
    def wait_for(self,f):
        deadline=time.monotonic()+6
        while time.monotonic()<deadline:
            if a:=f():return a
            time.sleep(.025)
        self.fail('timed out')
    def request(self,label,path='/api/status'):
        h=f'127.0.0.1:{self.port}'
        c=http.client.HTTPConnection('127.0.0.1',self.port,timeout=3)
        c.request('GET',path,headers={'Host':h,'Accept-Encoding':'identity'})
        r=c.getresponse();body=r.read().decode();c.close()
        (E/(self._testMethodName+'.'+label+'.http')).write_text(
            f'GET {path} HTTP/1.1\nHost: {h}\nAccept-Encoding: identity\n\nHTTP/1.0 {r.status} {r.reason}\n'
            +''.join(f'{k}: {v}\n' for k,v in r.getheaders())+'\n'+body)
        self.assertEqual(r.status,200)
        if path=='/api/status':
            d=json.loads(body)
            self.assertEqual(d['w8']['admission'],'DENY_NO_PROVISIONED_EXTERNAL_TRUST_ROOT')
            self.assertEqual(d['a6']['account'],'ACCOUNT_NOT_VALIDATED')
            return d['s1']
        return body
    def runner(self,name,cycles,interval=.12,mode='simulate'):
        return self.spawn(name,S/'runtime.py',mode,'--package',PKG,'--out',self.root,
                          '--cycles',cycles,'--interval',interval)[0]
    def packet(self):
        f=self.root/'state.json'
        return json.loads(f.read_bytes()) if f.exists() else None
    def states(self):
        return [json.loads(l)['body'] for l in (self.root/'cycles.jsonl').read_text().splitlines()]
    def test_cycles_restart_alert_blind_recovery(self):
        self.server()
        self.assertEqual(self.request('empty')['status'],'NO_DATA')
        p=self.runner('before-restart',3,.55)
        self.wait_for(lambda:(b:=self.packet()) and b['body']['cycle']==2)
        s=self.request('running')
        self.assertEqual((s['runtime_status'],s['running'],s['delivery']),('RUNNING','NOT_VERIFIED','DELIVERY_UNVERIFIED'))
        self.assertEqual(s['streams']['BTC-USDT-SWAP']['MARK'],'NOT_CONFIGURED')
        self.assertIn('本机回放运行态',self.request('page','/'))
        self.assertEqual(self.runner('concurrent',1).wait(5),2)
        self.assertEqual(p.wait(6),0)
        self.assertEqual(self.request('stopped')['runtime_status'],'STOPPED')
        p=self.runner('after-restart',6,.25)
        self.wait_for(lambda:(b:=self.packet()) and b['body']['status']=='BLIND')
        self.assertEqual(self.request('blind')['runtime_status'],'BLIND')
        self.wait_for(lambda:(b:=self.packet()) and b['body']['cycle']==7)
        self.assertEqual(self.request('recovered')['runtime_status'],'RUNNING')
        self.assertEqual(p.wait(6),0)
        records=[r for r in self.states() if r['cycle_receipts']]
        self.assertEqual([r['cycle'] for r in records],list(range(1,10)))
        self.assertEqual([r['status'] for r in records],['RUNNING','RUNNING','STALE','BLIND','BLIND','BLIND','RUNNING','STALE','RUNNING'])
        self.assertEqual(records[-1]['alert_count'],1)
        self.assertEqual(records[1]['last_success_at'],records[2]['last_success_at'])
        self.assertEqual(records[1]['trade_mark'],records[2]['trade_mark'])
        (E/'cycles.jsonl').write_bytes((self.root/'cycles.jsonl').read_bytes())
        import sqlite3
        with sqlite3.connect((self.root/'detector.sqlite').as_uri()+'?mode=ro',uri=True) as conn:
            journal=conn.execute('SELECT * FROM journal ORDER BY seq').fetchall()
        (E/'detector_journal.json').write_text(json.dumps(journal,indent=2)+'\n')
        self.assertEqual(sum(json.loads(r[1])['kind']=='DATA_RECOVERED' for r in journal),4)
    def test_process_stop_and_hard_crash(self):
        self.server()
        p=self.runner('crash',9,1)
        self.wait_for(lambda:(b:=self.packet()) and b['body']['cycle']==1)
        p.kill();self.assertEqual(p.wait(5),-9)
        self.assertEqual(self.request('crashed')['runtime_status'],'BLIND')
        p=self.runner('recover',9,.6)
        self.wait_for(lambda:(b:=self.packet()) and b['body']['cycle']>=3)
        p.send_signal(signal.SIGTERM);self.assertEqual(p.wait(5),0)
        self.assertEqual(self.request('stopped')['runtime_status'],'STOPPED')
    def test_alive_but_expired_heartbeat(self):
        self.server()
        p=self.runner('suspended',9,1)
        self.wait_for(lambda:(b:=self.packet()) and b['body']['cycle']==1)
        p.send_signal(signal.SIGSTOP)
        try:
            self.assertEqual(self.request('fresh')['runtime_status'],'RUNNING')
            time.sleep(5.15)
            stale=self.request('expired')
            self.assertTrue(stale['process_observed'])
            self.assertEqual((stale['freshness'],stale['runtime_status']),('STALE','BLIND'))
        finally:
            p.send_signal(signal.SIGCONT)
            p.send_signal(signal.SIGTERM)
        self.assertEqual(p.wait(5),0)
    def test_state_integrity_and_admission(self):
        self.server()
        self.assertEqual(self.runner('real-denied',1,mode='real').wait(5),2)
        self.assertIsNone(self.packet())
        self.assertEqual(self.runner('fixture',1).wait(5),0)
        p=self.packet();b=p['body'];path=self.root/'state.json'
        def fake(label,repin):
            raw=json.dumps(b,sort_keys=True,separators=(',',':')).encode()
            if repin:p['sha256']=hashlib.sha256(raw).hexdigest()
            path.write_text(json.dumps(p));return self.request(label)
        b['status']='LIVE_OK'
        self.assertEqual(fake('invalid-hash',False)['status'],'BLOCKED')
        self.assertEqual(fake('repin-fake-live',True)['status'],'BLOCKED')
        b.update(status='RUNNING',mode='REAL_OBSERVED_UNVERIFIED',heartbeat_at='2000-01-01T00:00:00Z',last_success_at=None)
        self.assertEqual(fake('stale',True)['runtime_status'],'BLIND')
        b['notification']['delivery']='DELIVERED_WITH_INDEPENDENT_RECEIPT'
        self.assertEqual(fake('repin-fake-delivery',True)['status'],'BLOCKED')
        path.write_bytes(b'{"body":')
        self.assertEqual(self.request('partial-read')['status'],'BLOCKED')
        path.unlink();path.symlink_to('/dev/null')
        self.assertEqual(self.request('symlink')['status'],'BLOCKED')
def out_path(f):return Path(f.name)
if __name__=='__main__':unittest.main(verbosity=2)
