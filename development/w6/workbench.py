"""千禧年之盾：W6 统一只读工作台。仅绑定 127.0.0.1，无外部连接。"""
import argparse,importlib.util,json,sys
from http.server import HTTPServer,BaseHTTPRequestHandler
from pathlib import Path
HERE=Path(__file__).resolve().parent
def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
e=module('evidence_adapter',HERE/'evidence_adapter.py')
runtime=module('s1_runtime_adapter',HERE/'s1_runtime_adapter.py')
p=HERE/'vendor/w6_status.py'
if e.sha(p.read_bytes())!='14c86801496503faefb8741e2b66bb6f53c3d988242c243edf1ba66b78725b81':
    raise SystemExit('FROZEN_W6_SOURCE_MISMATCH')
frozen=module('w6_status',p)
esc=frozen.escape
def table(headers,rows):
    if not rows:return '<p>暂无合格证据。</p>'
    return '<div class="scroll"><table><thead><tr>'+''.join(f'<th scope="col">{esc(h)}</th>' for h in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join(f'<td>{esc(v)}</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table></div>'
def section(key,title,panel,content):
    return f'<section id="{key}"><h2>{title}</h2><p class="state">{esc(panel["status"])} · {esc(panel.get("freshness","UNKNOWN"))} · {esc(panel.get("reason",""))}</p>{content}</section>'
def grid_panel(g):
    body='<p>ACCOUNT_NOT_VALIDATED · 仅演练；追加保证金不改仓位，增加策略投资须以后续实际成交才改变风险。返航不保证解套。</p>'
    if g.get('cases'):
        body+='<p>锚点标记价 1000 → 950 → 1000（USDT），不是完整逐笔行情路径；额外成交可能在1020等锚点之外，路径可执行性未验证。单边逆行会加大未平仓损失；实际保证金和强平价不可用。五动作仍只参考上方冻结 A6 场景。</p>'
        body+=table(('情景','时间 UTC','配对净利','未配对','总收益','Funding','手续费','仓位前→后','投入前→后','场景名义前→后','预留缓冲前→后','名义/权益前→后'),
         [(r['case'],r['as_of'],r['after']['completed_grid_profit'],r['after']['unpaired_pnl'],r['after']['total_pnl'],
          r['after']['funding'],r['after']['fees'],*[r['before'][k]+' → '+r['after'][k] for k in ('open_position_qty','net_external_flows','scenario_notional','allocated_extra_buffer','scenario_notional_over_equity')]) for r in g['cases']])
    if g.get('observations'):
        body+='<p>上一轮 SHORT：用户口述、未核验。跌破下限后停止；停止原因、净盈亏与是否平仓未知。</p>'
        def reported(stage):
            q=stage['grid_profit_reported']
            return ((q.get('approximately') or (q['approx_low']+'–'+q['approx_high'])) if q else '未报告')
        body+=table(('投入 USDT','本次追加 USDT','口述单格收益'),[(x['investment'],x['increment'] or '—',reported(x)) for x in g['observations']['stages']])
    if g.get('new_observation'):
        n=g['new_observation'];o=g['optimization']
        body+=table(('独立新一轮','投入','价格区间','格数','等差间距（假设）','单次口述收益','来源'),
          [(n['run_id'],n['capital'],n['lower']+'–'+n['upper'],n['grids'],n['arithmetic_spacing'],n['reported_per_pair'],n['source'])])
        body+=f'<p>{esc(o["status"])} · 真实最优 NOT_IDENTIFIED。下表是假设基准20次、等量双边费率0.02%，并非成交预测。</p>'
        body+=table(('候选格数','条件间距','严格超越基准所需配对数'),[(x['grids'],format(float(x['spacing']),'.4f'),x['sensitivity']['pairs_to_beat']) for x in o['candidates']])
    return f'<article id="a6-grid"><h2>A6 · 网格收益归因</h2><p class="state">{esc(g["status"])}</p>{body}</article>'
def render(d):
    w,s,a=(d[k] for k in ('w8','s1','a6'))
    t1=table(('市场','Trade','Mark'),[(k,v['TRADE'] or '未验证',v['MARK'] or '未验证') for k,v in s['streams'].items()])
    t1+='<p>监测运行、盲态：未验证。通知设备送达：DELIVERY_UNVERIFIED。模拟告警仅用于展示。</p>'
    if 'configured_instrument' in s:t1+=f'<p>配置合约：{esc(s["configured_instrument"])}；行动阈值：{esc(s["action_threshold"])}（比例）；演练最新观察 UTC：{esc(s["as_of"])}。</p>'
    if 'runtime_status' in s:
        t1+=f'<p>本机回放运行态：{esc(s["runtime_status"])}；周期 {esc(s["cycle"])}；心跳 UTC {esc(s["as_of"])}；最近成功 {esc(s["last_success_at"] or "无")}；待发队列 {esc(s["notification_queue_count"])}。真实源未准入。</p>'
    t1+=table(('告警时间 UTC','价格类型','方向','演练价格','确认'),[(r['at'],r['stream'],r['side'],r['price'],r['confirmation']) for r in s['alerts']])
    t2='<p>下一整点开始的未来 1 / 3 / 6 / 12 / 24 小时。方向弃权 ABSTAIN；未校准；真实发行 0。</p><p>'+esc(w['admission'])+'</p>'
    if 'checkpoint' in w:t2+=f'<p>检查点 {w["checkpoint"]["seq"]} · <code>{esc(w["checkpoint"]["head"])}</code></p>'
    by={r['hours']:r for r in w['horizons']}
    def v(h,k):return by.get(h,{}).get(k,'无')
    t2+=table(('期限','发行 UTC','窗口 UTC','方向','训练标签','评估资格','版本'),[(str(h)+'H',v(h,'issued_at'),v(h,'start')+' → '+v(h,'end'),'ABSTAIN',v(h,'training_count'),v(h,'qualification'),v(h,'version')) for h in e.HOURS])
    t3='<p>ACCOUNT_NOT_VALIDATED · 实际强平价 UNAVAILABLE。仅展示 A6 已保存场景，不提供动作建议。</p>'
    if a['rows']:t3+=f'<p>情景估值 UTC：{esc(a["as_of"])}。风险锁定及缓冲只在该场景下成立。</p>'
    t3+=table(('窗口','动作','受管方向','场景权益','风险缓冲','可用保证金','场景仓位（张）','风险锁定'),[(r['window'],r['action'],r['direction'],r['equity'],r['margin_buffer'],r['available_margin'],', '.join(p['instrument']+' '+p['contracts'] for p in r['positions']), '是' if r['risk_locked'] else '否') for r in a['rows']])
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
      '<title>千禧年之盾 · 统一只读工作台</title><link rel="stylesheet" href="/style.css"></head><body><main>'
      '<header><p>AEGIS / W6 · 本机研究候选</p><h1>千禧年之盾</h1><p>统一只读工作台。演练与历史证据不能证明实时监控、可靠预测或交易资格。</p>'
      '<nav><a href="#s1">监测与告警</a><a href="#w8">五期限天气</a><a href="#a6">网格风险</a><a href="/api/status">状态 JSON</a></nav></header>'
      +section('s1','S1 · BTC / ETH 一分钟监测',s,t1)+section('w8','W8 · 五期限天气',w,t2)+section('a6','A6 · 网格生命周期风控',a,t3)
      +(grid_panel(d['a6_grid']) if d.get('a6_grid') else '')
      +'<footer>PIT_VALID=0 · PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE · FORMAL_TRADE_PERMISSION=DENY · AUTO_TRADE=PROHIBITED<br>全球宏观与真实账户未验证。刷新仅重读本机证据。若证据缺失或校验失败，请核对输入目录、哈希与来源，不以旧证据替代实时数据。</footer></main></body></html>')
def handler(root, runtime_root=None, grid_enabled=False):
    class Handler(BaseHTTPRequestHandler):
        server_version='W6-Readonly'
        def log_message(self,*args):pass
        def send(self,status,body,kind='text/plain; charset=utf-8'):
            self.send_response(status)
            self.send_header('Content-Type',kind)
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            if status==405:self.send_header('Allow','GET')
            self.end_headers()
            if self.command!='HEAD':self.wfile.write(body)
        def do_GET(self):
            if self.headers.get_all('Host')!=[f'127.0.0.1:{self.server.server_port}']:
                return self.send(403,b'INVALID_HOST')
            if self.path not in ('/','/api/status','/style.css'):return self.send(404,b'NOT_FOUND')
            if self.path=='/style.css':return self.send(200,(HERE/'style.css').read_bytes(),'text/css; charset=utf-8')
            d=e.snapshot(root)
            if runtime_root is not None:
                try:
                    e.root_check(runtime_root)
                    live=runtime.read(e,runtime_root,e.clock(d['as_of']))
                    if live is not None:d['s1']=live
                    else:d['s1']=e.snapshot(None)['s1']|dict(reason='RUNTIME_STATE_MISSING')
                except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):
                    d['s1']=e.snapshot(None)['s1']|dict(status='BLOCKED',reason='RUNTIME_EVIDENCE_INVALID')
            grid=dict(status='NO_DATA',account='ACCOUNT_NOT_VALIDATED',cases=[])
            if grid_enabled:
                try:
                    grid=module('grid_view',HERE.parent/'a6/view.py').load()
                except (OSError,ValueError,TypeError,KeyError,ArithmeticError):
                    grid.update(status='BLOCKED',reason='GRID_EVIDENCE_INVALID')
            d['a6_grid']=grid
            if self.path=='/api/status':return self.send(200,e.dump(d),'application/json; charset=utf-8')
            return self.send(200,render(d).encode(),'text/html; charset=utf-8')
        def reject(self):self.send(405,b'READ_ONLY')
        do_POST=do_PUT=do_DELETE=do_PATCH=do_OPTIONS=do_HEAD=do_TRACE=do_CONNECT=reject
    return Handler
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,help='证据目录；省略时显示 NO_DATA')
    p.add_argument('--s1-runtime',type=Path,help='独立 S1 运行证据目录（只读）')
    p.add_argument('--grid-demo',action='store_true',help='显式加载固定合成返航情景')
    p.add_argument('--host',choices=['127.0.0.1'],default='127.0.0.1')
    p.add_argument('--port',type=int,default=8766)
    a=p.parse_args()
    try:
        with HTTPServer((a.host,a.port),handler(a.input,a.s1_runtime.absolute() if a.s1_runtime else None,a.grid_demo)) as h:
            print(f'只读工作台 http://127.0.0.1:{h.server_port}',flush=True)
            h.serve_forever()
    except KeyboardInterrupt:return 0
    except (OSError,OverflowError):print('启动失败：本机端口不可用。',file=sys.stderr);return 2
if __name__=='__main__':sys.exit(main())
