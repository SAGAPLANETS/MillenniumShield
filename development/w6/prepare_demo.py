"""从已核验的原包提取演示证据；无网络，不修改原件。"""
import argparse,hashlib,json,os
from pathlib import Path
from zipfile import ZipFile

A6='a7a5d8e23a1f651cef6e616bf03ed897a9bc8e7f6c7321b1433d14b65bbbd503'
S1='a82dffe0ba42658685983f90f47082dde32a199caa17555ce01c1d657b8d5316'
W8='c83e9409eff819179cb5f789cd6739964e098a71b0e439667d913f40a650c4bf'
def digest(b):return hashlib.sha256(b).hexdigest()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('out','a6','s1','w8'):p.add_argument('--'+k,type=Path,required=k=='out')
    a=p.parse_args()
    entries={}
    for path,expected,members in [
      (a.a6,A6,{'a6.json':'evidence/UNIFIED_SYNTHETIC_RESULT.json'}),
      (a.s1,S1,{'s1.json':'S1_E2E_CANDIDATE/evidence/OFFLINE_DRILL.json',
                 's1-config.json':'S1_E2E_CANDIDATE/runtime/S1_CONFIG.json'})]:
        if path:
            if digest(path.read_bytes())!=expected:raise ValueError('ARCHIVE_IDENTITY')
            with ZipFile(path) as z:entries.update({name:z.read(member) for name,member in members.items()})
    if a.w8:
        raw=a.w8.read_bytes()
        if digest(raw)!=W8:raise ValueError('W8_AUDITED_LEDGER_IDENTITY')
        entries['w8.sqlite']=raw
    a.out.mkdir(mode=0o700)
    for name,raw in entries.items():
        with (a.out/name).open('xb') as f:f.write(raw)
    with (a.out/'pins.json').open('x',encoding='utf-8') as f:json.dump({n:digest(b) for n,b in entries.items()},f)
    print('已提取只读演示证据：', ', '.join(entries) or '无数据')

if __name__=='__main__':main()
