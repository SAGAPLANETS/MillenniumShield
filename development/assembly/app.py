"""Start the existing W6 renderer plus read-only offline assembly panels."""
import argparse
import json
import signal
import socket
import sqlite3
import sys
from http.server import HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import adapter
from ..w6 import workbench as w6


def offline_guard(event,args):
    if event=='socket.connect':
        address=args[1]
        if not isinstance(address,tuple) or address[0] not in ('127.0.0.1','::1'):
            raise PermissionError('OFFLINE_ASSEMBLY_EXTERNAL_NETWORK_DENIED')
    if event=='socket.getaddrinfo' and args[0] not in ('127.0.0.1','::1','localhost',None):
        raise PermissionError('OFFLINE_ASSEMBLY_EXTERNAL_DNS_DENIED')


def cell(value):
    if value is None:return 'UNAVAILABLE'
    return w6.esc(str(value))


def curves(tracks):
    result=[]
    for t in tracks:
        if t['period']!='1H':continue
        prices=[float(p) for p in t['closes']]
        lo,hi=min(prices),max(prices)
        points=' '.join(f'{i*680/max(len(prices)-1,1):.1f},{150-(p-lo)*135/max(hi-lo,1e-9):.1f}' for i,p in enumerate(prices))
        result.append('<figure><figcaption>'+cell(t['instrument'])+' · 99根历史1H Trade（非实时）</figcaption>'
          +'<svg viewBox="0 0 690 165" role="img" aria-label="归档收盘价路径"><polyline fill="none" stroke="#76d1d0" stroke-width="2" points="'+points+'"/></svg></figure>')
    return ''.join(result)


def render(data):
    # Existing W6 is actually rendered, not replaced by a second dashboard.
    base=w6.e.snapshot(None)
    base['s1'].update(status='BLIND',reason='OFFLINE_NO_REAL_TRANSPORT',freshness='NO_LIVE_INPUT')
    base['w8'].update(status='ABSTAIN',reason='INSUFFICIENT_DATA_AND_CALIBRATION',freshness='STALE_ARCHIVE')
    base['a6'].update(status='SCENARIO_ONLY',reason='FIVE_ACTION_DETAILS_IN_ASSEMBLY_PANEL',freshness='NOT_A_REAL_ACCOUNT')
    page=w6.render(base)
    mods=data['modules']
    html='<section id="assembly"><h2>工程总装 · 离线可运行候选</h2><p>RESEARCH_ONLY · 真实账户 NONE · 所有联网采集与推送关闭。真实历史与合成账户严格分栏。</p>'
    html+='<p>生成 UTC '+cell(data['as_of'])+' · Windows 原生 NOT_RUN</p>'
    market=mods.get('market',{})
    html+='<h3>真实归档与市场状态</h3>'
    html+='<p>'+cell(market.get('status','BLOCKED'))+' · 不是当前市场安全判断</p>'
    if market.get('tracks'):
        html+=w6.table(('品种','周期','闭合根数','首根UTC','末根收盘UTC','真实接收UTC','历史末价','来源'),[
            [t['instrument'],t['period'],t['count'],t['start'],t['end'],t['received_at'],t['last_close'],t['source_role']] for t in market['tracks']])
        html+=curves(market['tracks'])
        html+='<p>冻结 Step04 在归档时点：'+cell(market['archive_regime']['reason'])+'；当前时点：'+cell(market['current_regime']['reason'])+'</p>'
        html+='<p>每轨99 / 要求152根。W3 VWMA24仅为历史描述统计，不能绕过上述门禁。</p>'
        html+=w6.table(('历史轨道','VWMA24（非信号）'),[[t['instrument']+' '+t['period'],t['descriptive_vwma24'].get('price','UNAVAILABLE')] for t in market['tracks']])
        html+='<details><summary>原始收据与SHA256</summary><pre>'+cell(json.dumps([dict(instrument=t['instrument'],period=t['period'],receipts=t['receipts']) for t in market['tracks']],ensure_ascii=False,indent=2))+'</pre></details>'
    else:html+='<p>'+cell(market.get('reason','SOURCE_INTEGRITY_BLOCKED'))+'</p>'
    f=mods.get('forecast',{})
    html+='<h3>预测研究与真实方向</h3><p>真实预测 ABSTAIN · 路由 WAIT · 真正发行数0。以下是冻结发行门的拒绝结果，未保存为前瞻预报。</p>'
    html+=w6.table(('标的','期限','状态','数值概率','拒绝原因'),[[r['instrument'],r['horizon'],r['status'],'UNAVAILABLE',', '.join(r['abstain_reasons'])] for r in f.get('rows',[])])
    demo=mods.get('scenario',{})
    html+='<h3>SYNTHETIC_TEST_ONLY · 网格研究与五动作沙盘</h3><p>以下输入复用既有测试夹具，绝非老师账户或真实行情。与上方真实归档没有预测依赖关系。</p>'
    html+='<form method="get" action="/"><label>已冻结合成方向 <select name="case">'+''.join('<option'+(' selected' if demo.get('case')==x else '')+'>'+x+'</option>' for x in ('LONG','SHORT','NEUTRAL'))+'</select></label> <label>假设终点Mark <input name="target" type="number" step="0.01" min="0.01" max="100000" value="'+cell(demo.get('target_mark','1880'))+'"></label> <button type="submit">运行只读情景比较</button></form>'
    if demo.get('status')=='SYNTHETIC_TEST_ONLY':
        candidate=demo['range'].get('candidate') or {}
        html+=w6.table(('接口','实际调用结果'),[['Step05 → Step06（合成）',demo['direction']['decision']],['Step07（候选范围）',json.dumps(candidate,ensure_ascii=False)],['Step08净权益',demo['equity'].get('marked_equity')],['A6原始输入SHA256',demo['input_sha256']],['冻结配对与费用账本',demo['a6_last_row'].get('scenario_equity')]])
        html+=w6.table(('动作','状态','终点净权益','假设退出后权益','残余合约','假设退出成本','真实可执行'),[
            [name,row['status'],row.get('marked_equity'),row.get('exit_adjusted_equity'),row.get('open_contracts'),row.get('estimated_future_exit_cost',row.get('incurred_close_cost')),'NO'] for name,row in demo['five_actions']['actions'].items()])
        html+='<p>CONTINUE没有新增成交证据时与STOP_ADD可能相同。EXIT_REARM保持阻断；未来Funding未知。合成成交假设不是交易所成交保证。</p>'
        html+='<details><summary>九期限合成Vintage及结果引用</summary><pre>'+cell(json.dumps(dict(ids=demo['vintage_ids'],source=demo['status'],range=demo['range']),ensure_ascii=False,indent=2))+'</pre></details>'
    else:html+='<p>UNAVAILABLE · '+cell(demo.get('reason','INTEGRITY_GATE_BLOCKED'))+'</p>'
    sentinel=mods.get('sentinel',{})
    html+='<h3>S1 / Step10预警状态</h3><p>真实采集 NOT_RUNNING · BLIND_NO_LIVE_INPUT · 通知未发送。冻结Step10-A仅接受SYNTHETIC_REPLAY。</p>'
    html+='<p>已执行本地合成哨兵接口；演练事件数 '+str(len(sentinel.get('alerts',[])))+'，不构成手机送达。</p>'
    html+='<h3>数据与系统健康</h3><pre>'+cell(json.dumps({k:v for k,v in data.items() if k!='modules'},ensure_ascii=False,indent=2))+'</pre>'
    html+='<p>只绑定127.0.0.1；只读GET；无交易按钮；SOURCE_SHA验证失败时阻断计算。历史发布时间未知保持NULL。</p></section>'
    page=page.replace('</header>','</header>'+html,1)
    return page


def handler(state):
    parent=w6.handler(None)
    class Handler(parent):
        def do_GET(self):
            if self.headers.get_all('Host')!=[f'127.0.0.1:{self.server.server_port}']:
                return self.send(403,b'INVALID_HOST')
            if len(self.path)>2048:return self.send(400,b'INPUT_TOO_LONG')
            parsed=urlsplit(self.path)
            if parsed.path=='/style.css':
                return self.send(200,(w6.HERE/'style.css').read_bytes()+b'\nform{padding:1rem}input,select,button{padding:.6rem;margin:.3rem}pre{white-space:pre-wrap;overflow-wrap:anywhere}figure{margin:1rem 0}svg{width:100%;max-height:220px}section{scroll-margin-top:1rem}','text/css; charset=utf-8')
            if parsed.path not in ('/','/api/status'):return self.send(404,b'NOT_FOUND')
            try:
                q=parse_qs(parsed.query,strict_parsing=True) if parsed.query else {}
                if set(q)-{'case','target'} or any(len(v)!=1 for v in q.values()):raise ValueError('INVALID_QUERY')
                case=q.get('case',['SHORT'])[0];target=q.get('target',['1880'])[0]
                if case not in ('LONG','SHORT','NEUTRAL'):raise ValueError('UNKNOWN_CASE')
                price=adapter.optimizer.dec(target,positive=True)
                if price>100000:raise ValueError('TARGET_RANGE')
            except (ValueError,ArithmeticError):return self.send(400,b'INVALID_RESEARCH_INPUT')
            d=adapter.snapshot(state,case,target)
            if parsed.path=='/api/status':return self.send(200,json.dumps(d,ensure_ascii=False,allow_nan=False).encode(),'application/json; charset=utf-8')
            return self.send(200,render(d).encode(),'text/html; charset=utf-8')
        def send(self,status,body,kind='text/plain; charset=utf-8'):
            self.send_response(status)
            for k,v in [('Content-Type',kind),('Content-Length',str(len(body))),('Cache-Control','no-store'),('X-Content-Type-Options','nosniff'),('Content-Security-Policy',"default-src 'none'; style-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")]:self.send_header(k,v)
            self.end_headers();self.wfile.write(body)
    return Handler


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8766)
    parser.add_argument('--state-root',type=Path,default=Path('offline-runs'))
    args=parser.parse_args()
    if not 0<=args.port<=65535:parser.error('port outside range')
    sys.addaudithook(offline_guard)
    try:
        adapter.verify_sources()
        # Every start creates an independent run, never overwrites old state.
        args.state_root.mkdir(parents=True,exist_ok=True)
        import uuid
        state=adapter.prepare(args.state_root/uuid.uuid4().hex)
        with HTTPServer(('127.0.0.1',args.port),handler(state)) as server:
            print(json.dumps(dict(status='STARTED_OFFLINE',url=f'http://127.0.0.1:{server.server_port}',state=str(state.resolve()),**adapter.SAFETY)),flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        print('STOPPED_OFFLINE',flush=True);return 0
    except (OSError,ValueError,sqlite3.Error) as exc:
        print('START_FAILED: '+str(exc),file=sys.stderr);return 2
    return 0


if __name__=='__main__':
    raise SystemExit(main())
