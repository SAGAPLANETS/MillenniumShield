"""Reproducible actual offline server start/HTTP/stop/restart evidence."""
import argparse
import hashlib
import json
import os
import platform
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from . import adapter


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args();out=args.out.absolute();out.mkdir(parents=True,exist_ok=False)
    (out/'environment.json').write_text(json.dumps(dict(python=sys.version,sqlite=sqlite3.sqlite_version,
       platform=platform.platform(),windows_native='NOT_RUN' if os.name!='nt' else 'LOCAL_EXECUTION',
       market_requests=0,notification_posts=0,**adapter.SAFETY),indent=2)+'\n')
    results=[]
    for cycle in (1,2):
        stdout=(out/f'cycle{cycle}.stdout').open('w');stderr=(out/f'cycle{cycle}.stderr').open('w')
        command=[sys.executable,'-m','development.assembly.app','--port','0','--state-root',str(out/'runs')]
        proc=subprocess.Popen(command,cwd=adapter.ROOT,stdout=stdout,stderr=stderr)
        try:
            first=None
            for _ in range(150):
                lines=(out/f'cycle{cycle}.stdout').read_text().splitlines()
                if lines:first=json.loads(lines[0]);break
                if proc.poll() is not None:raise RuntimeError('SERVER_EXIT_BEFORE_LISTEN')
                time.sleep(.1)
            if first is None:raise RuntimeError('START_TIMEOUT')
            url=first['url']
            for label,path in [('status','/api/status'),('page','/'),('long','/api/status?case=LONG&target=1880'),('short','/api/status?case=SHORT&target=1880'),('neutral','/api/status?case=NEUTRAL&target=1750')]:
                with urllib.request.urlopen(url+path,timeout=15) as response:
                    raw=response.read();(out/f'cycle{cycle}.{label}').write_bytes(raw)
                    results.append(dict(cycle=cycle,label=label,http_status=response.status,bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest()))
                    assert response.status==200
            data=json.loads((out/f'cycle{cycle}.status').read_bytes())
            assert data['modules']['market']['total_bars']==594
            assert data['FORMAL_TRADE_PERMISSION']=='DENY'
            assert data['modules']['forecast']['real_vintage_count']==0
        finally:
            proc.send_signal(signal.SIGINT)
            exitcode=proc.wait(timeout=10)
            stdout.close();stderr.close()
            (out/f'cycle{cycle}.exit').write_text(str(exitcode)+'\n')
            results.append(dict(cycle=cycle,command=command,exitcode=exitcode))
        if exitcode!=0:raise RuntimeError('NONZERO_EXIT')
    (out/'http-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(dict(status='ACTUAL_LOCALHOST_START_HTTP_STOP_RESTART_PASS',cycles=2,http_requests=10,market_requests=0,**adapter.SAFETY)))


if __name__=='__main__':main()
