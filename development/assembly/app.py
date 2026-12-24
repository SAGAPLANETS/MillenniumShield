"""Start the existing W6 renderer plus read-only offline assembly panels."""
import argparse
import json
import signal
import socket
import sqlite3
import sys
import uuid
from http.server import HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import adapter, model_research, pipeline
from .architecture import RunConfig, scenario_mark
from ..w6 import workbench as w6


def offline_guard(event,args):
    if event in ('socket.connect', 'socket.sendto', 'socket.getnameinfo'):
        address=args[0] if event=='socket.getnameinfo' else args[1]
        if not isinstance(address,tuple) or address[0] not in ('127.0.0.1','::1'):
            raise PermissionError('OFFLINE_ASSEMBLY_EXTERNAL_NETWORK_DENIED')
    if event in ('socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyaddr') and args[0] not in ('127.0.0.1','::1','localhost',None):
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
        result.append('<figure><figcaption>'+cell(t['instrument'])+' · '+cell(t['count'])+'根历史1H Trade（非实时）</figcaption>'
          +'<svg viewBox="0 0 690 165" role="img" aria-label="归档收盘价路径"><polyline fill="none" stroke="#76d1d0" stroke-width="2" points="'+points+'"/></svg></figure>')
    return ''.join(result)


def render_market_observation(obs_mod):
    if not obs_mod or obs_mod.get('status')=='UNAVAILABLE':
        return ('<h3>Step 10-B 只读行情管道 · 市场观测接入层</h3>'
                '<p>UNAVAILABLE · '+cell(obs_mod.get('reason','OBSERVATION_LAYER_BLOCKED'))+'</p>')
    live=obs_mod['live_observation']
    arch=obs_mod['archived_observation']
    drill=obs_mod['synthetic_drill']
    html='<h3>Step 10-B 只读行情管道 · 市场观测接入层（实时 / 归档 / 合成三态隔离）</h3>'
    html+='<p>复用冻结网关 <code>'+cell(obs_mod['gateway_module'])+'</code>（SHA256: <code>'+cell(obs_mod['gateway_sha256'])+'</code>）· TTL '+cell(obs_mod['ttl_seconds'])+'s · 外部网络请求 '+cell(obs_mod['network_requests'])+'。不绕过 Step04/05 门禁。</p>'
    html+=w6.table(('观测类别','来源等级 (source_type)','连接/授权状态','当前健康态','接收时点健康态','说明'),[
        [live['provenance_category'],live['source_type'],live['status'],live['current_health_state'],'N/A（未授权离线阻断）',live.get('reason','OFFLINE_BLOCKED')],
        [arch['provenance_category'],arch['source_type'],arch['status'],arch['current_health_state'],arch.get('reception_time_health_state','FRESH'),arch.get('role','ARCHIVED_REAL_SAMPLE_REPLAY_NOT_LIVE')],
        [drill['provenance_category'],drill['source_type'],drill['status'],drill['database']['current_health_state'],'FRESH -> FRESH -> BLIND',drill['warning']],
    ])
    html+='<h4>1. 归档历史观测（ARCHIVED_HISTORY_OBSERVATION · Run '+cell(arch.get('source_run'))+' / Artifact '+cell(arch.get('source_artifact'))+'）</h4>'
    html+='<p>经 <code>ws_connector.Sink(mode=&quot;RESEARCH_IMPORT_UNVERIFIED&quot;)</code> 落盘至独立 Bus v4 数据库（SHA256: <code>'+cell(arch['database_sha256'])+'</code>）。接收时点四流齐全为 <strong>'+cell(arch.get('reception_time_health_state'))+'</strong>（<code>live_candidate=False</code>）；离线回放关闭及超过120秒TTL后当前状态为 <strong>'+cell(arch['current_health_state'])+'</strong>。</p>'
    html+=w6.table(('轨道 (Stream)','合约','基准','观测价格','事件时间 UTC','接收时间 UTC','首次发布','心跳健康/版本','当前新鲜度','原始收据键','收据 SHA256'),[
        [t['stream'],t['instrument'],t['price_basis'],t['price'],t['event_time'],t['system_received_at'],t.get('first_published_at'),
         f"{t['heartbeat_health']} (r{t['heartbeat_revision']})",t['current_freshness'],t['receipt_key'],t['receipt_sha256']]
        for t in arch['tracks']
    ])
    html+='<details><summary>Step 10-B 归档观测 SQLite 原始收据与心跳审计</summary><pre>'+cell(json.dumps(dict(
        database_sha256=arch['database_sha256'],
        integrity=arch['integrity'],
        foreign_keys=arch['foreign_keys'],
        heartbeats=arch['heartbeats'],
        receipts=arch['receipts'],
    ),ensure_ascii=False,indent=2))+'</pre></details>'
    html+='<h4>2. 合成演练接线（SYNTHETIC_DRILL · Step 10-B 状态流转离线验证）</h4>'
    html+='<p>在独立数据库（<code>SEPARATE_DATABASE_PER_SOURCE_MODE</code>，SHA256: <code>'+cell(drill['database']['database_sha256'])+'</code>）验证完整状态机：初始 <code>BLIND</code> → 四流订阅ACK与首轮Trade/Mark入库 <code>FRESH</code> → 价格更新入库 <code>FRESH</code> → 121秒TTL超时退化 <code>BLIND</code> → 断线 <code>BLIND</code>。</p>'
    html+=w6.table(('演练阶段','连接态','时钟 UTC','单调时钟(s)','总体健康态','四轨状态','快照抽样 (BTC Trade / ETH Mark)'),[
        [tr['action'],'CONNECTED' if tr['connected'] else 'DISCONNECTED',tr['at'],tr['monotonic'],tr['health_state'],
         json.dumps(tr['tracks'],ensure_ascii=False),
         ', '.join(f"{o['instrument']}:{o['channel']}={o['price']}" for o in tr.get('observations',[]) if (o['instrument'],o['channel']) in (('BTC-USDT-SWAP','TRADE'),('ETH-USDT-SWAP','MARK'))) or '—']
        for tr in drill.get('transitions',[])
    ])
    return html


def render_step02_to_step04(market):
    html='<h3>真实归档与市场状态（Step 02 → Step 04 历史覆盖核验与状态引擎）</h3>'
    if not market or not market.get('tracks'):
        html+='<p>'+cell(market.get('reason','SOURCE_INTEGRITY_BLOCKED'))+'</p>'
        return html
    html+='<p>模式：<strong>'+cell(market.get('status','BLOCKED'))+'</strong>（<code>'+cell(market.get('replay_marker','HISTORICAL_REPLAY_NOT_LIVE'))+'</code>）· 归档数据时间 UTC <code>'+cell(market.get('data_timestamp_utc'))+'</code> · 当前评估时间 UTC <code>'+cell(market.get('evaluation_wall_clock_utc'))+'</code> · 实时性：<strong>'+cell(market.get('realtime_status','STALE_ARCHIVE_NOT_LIVE'))+'</strong>（不是当前市场安全判断）。</p>'
    html+='<p>冻结 Step04 适配器 SHA256: <code>'+cell(market.get('step04_adapter_sha256'))+'</code> · 冻结 W3 引擎 SHA256: <code>'+cell(market.get('w3_regime_sha256'))+'</code> · 本轮新增外部行情请求：<code>'+cell(market.get('network_requests_executed',0))+'</code>。</p>'

    if market.get('saved_sources_inventory'):
        html+='<h4>1. 已保存历史数据源盘点与可信度核验</h4>'
        html+=w6.table(('数据源标识','路径','来源等级','是否准入 Step02->04 六轨 K 线','可提供闭合 K 线','审计说明 / 排除原因'),[
            [s['source_id'],s['path'],s['source_type'],'YES' if s['admitted_for_step02_04_bars'] else 'NO',
             f"{s['total_closed_bars_6_tracks']} ({s['closed_bars_per_track']}/轨)",
             s.get('recovery_action') or s.get('exclusion_reason','—')]
            for s in market['saved_sources_inventory']
        ])

    html+='<h4>2. Step 02 六轨真实历史数据覆盖、连续性、时间戳与原始收据</h4>'
    html+='<p>原 v2 <code>live.sqlite</code> 冷启动（<code>bootstrap=3</code>）仅写入每轨 3 根（共 '+cell(market.get('originally_stored_total_bars',18))+' 根）；冻结 <code>step05_phase5_bridge.materialize()</code> 从 6 条已验证原始 HTTP 收据原文恢复全部 <strong>每轨 99 根闭合 K 线（共 '+cell(market['total_bars'])+' 根）</strong>，剔除 6 根未闭合 K 线（<code>confirm=0</code>）。每轨 99 根内部连续无断档（<code>internal_gap_count=0</code>），但距 Step 04 准入要求（每轨 152 根）仍各缺 <strong>53 根</strong>（六轨共缺 '+cell(market.get('total_missing_bars_6_tracks',318))+' 根）。</p>'
    html+=w6.table(('品种','周期','原库入库','原文恢复闭合根数','Step04要求','缺口根数','内部连续无断档','首根 open UTC','末根 close UTC','真实接收 UTC','历史末价','来源角色'),[
        [t['instrument'],t['period'],t.get('originally_stored_in_v2_live_sqlite',3),t['count'],
         t.get('required_for_step04',152),t.get('missing_for_step04',53),
         'YES (0 gaps)' if t.get('continuity',{}).get('contiguous_within_saved_window') else 'NO',
         t['start'],t['end'],t['received_at'],t['last_close'],t['source_role']]
        for t in market['tracks']
    ])
    html+=curves(market['tracks'])

    html+='<h4>3. 冻结 Step 04 市场状态引擎实际计算结果与门禁状态</h4>'
    arch_reg=market['archive_regime']
    curr_reg=market['current_regime']
    html+=w6.table(('评估场景','评估时点 UTC','Step04 门禁状态','阻断轨道','阻断/放行原因','Sidecar 落盘 (state_id)','数值特征输出'),[
        ['归档接收锚点评估 (Archive Anchor)',arch_reg.get('asof_time'),arch_reg.get('gate_status'),
         arch_reg.get('blocked_track') or '—',arch_reg.get('reason') or 'PASS_DEGRADED_MACRO_OPTIONAL',
         arch_reg.get('state_id') or 'NOT_WRITTEN (Fail-Closed)',
         'AVAILABLE (6 tracks)' if arch_reg.get('features') else 'NONE (Fail-Closed)'],
        ['当前墙钟时点评估 (Current Wall-Clock)',curr_reg.get('asof_time'),curr_reg.get('gate_status'),
         curr_reg.get('blocked_track') or '—',curr_reg.get('reason') or 'PASS',
         'N/A (Read-Only Check)','AVAILABLE (6 tracks)' if curr_reg.get('features') else 'NONE (Fail-Closed)'],
    ])
    html+='<p>每轨 99 / 要求 152 根。W3 VWMA24 仅为历史描述统计，不能绕过上述 Step 04 门禁。</p>'
    html+=w6.table(('历史轨道','VWMA24（非信号描述统计）'),[
        [t['instrument']+' '+t['period'],t['descriptive_vwma24'].get('price','UNAVAILABLE')]
        for t in market['tracks']
    ])

    if market.get('unauthorized_backfill_requests'):
        html+='<h4>4. 补足 Step 04 152 根门槛所需的未获授权外部请求清单（UNAUTHORIZED_NOT_SENT）</h4>'
        html+='<p>未经单独授权，本程序绝不自行发起外部 OKX HTTP GET 请求。若需将现有 2026-11-15 归档向前补齐至每轨 152 根闭合 K 线，需对每轨各发起至少 1 次分页历史请求（共 6 次 GET）：</p>'
        html+=w6.table(('品种','周期','缺少闭合根数','需补齐历史起点 open UTC','需补齐历史终点 close UTC','分页游标 after (ms)','冻结 Warmup 请求路径 (limit=300)','当前状态'),[
            [r['instrument'],r['interval'],r['missing_closed_bars'],r['required_older_window_open_utc'],
             r['required_older_window_close_utc'],r['exclusive_after_cursor_ms'],r['warmup_endpoint_path'],r['status']]
            for r in market['unauthorized_backfill_requests']
        ])

    ext=market.get('attached_step02_database')
    if ext:
        html+='<h4>5. 外挂 Step 02 / Step 04 独立历史数据库（--step02-db · HISTORICAL_REPLAY_NOT_LIVE · 单次闭合K线批次非持续实时流）</h4>'
        html+='<p>数据库：<code>'+cell(ext['database_path'])+'</code>（SHA256: <code>'+cell(ext['database_sha256'])+'</code>）· 来源类型：<code>'+cell(', '.join(ext['source_types']))+'</code> · 溯源分类：<code>'+cell(ext.get('provenance_classification'))+'</code> · 回放标记：<strong>'+cell(ext['replay_mode'])+'</strong> · 采集性质：<code>ONE_SHOT_HISTORICAL_CLOSED_BARS_NOT_CONTINUOUS_REALTIME_STREAM</code> · 评估锚点 UTC：<code>'+cell(ext['evaluation_asof'])+'</code> · 实时性：<strong>'+cell(ext['realtime_status'])+'</strong> · 门禁状态：<strong>'+cell(ext['regime_at_asof']['gate_status'])+'</strong>（阻断轨道：<code>'+cell(ext['regime_at_asof'].get('blocked_track') or 'NONE')+'</code> · 原因：<code>'+cell(ext['regime_at_asof'].get('reason') or 'PASS')+'</code>）· Sidecar State ID：<code>'+cell(ext.get('sidecar_state_id') or 'NONE')+'</code>。</p>'
        if ext.get('raw_receipts'):
            html+=w6.table(('raw_id','品种','周期','请求路径','授权记录','HTTP状态','传输错误','接收时间 UTC','字节数','receipt_key','SHA256'),[
                [r['raw_id'],r.get('inst_id'),r.get('period'),r.get('request_path'),r.get('approval_record'),
                 r.get('http_status'),r.get('error') or 'NONE',r.get('system_received_at'),r.get('bytes'),
                 r.get('receipt_key'),r.get('sha256')]
                for r in ext['raw_receipts']
            ])
        if ext.get('regime_feature_summary'):
            html+=w6.table(('轨道','窗口根数','末根收盘 UTC','VWMA24','Kalman 均价','Kalman Z','Drift-to-Noise','CUSUM 告警','OU 状态 / 半衰期(h)','OU t_df','VR(q=4) / z_robust','下跌量占比 / 半方差占比','1H 候选状态 (R1-R4)'),[
                [r['track'],r['window_bars'],r['last_close_at'],r['vwma24_price'],r['kalman_price'],
                 r['kalman_innovation_z'],
                 f"{r.get('drift_to_noise_ratio') if r.get('drift_to_noise_ratio') is not None else '—'} ({r.get('drift_to_noise_status') or r.get('drift_to_noise_reason') or '—'})",
                 r['cusum_alarm'] or 'NONE',
                 f"{r['ou_status']} / {r['ou_half_life_hours'] if r['ou_half_life_hours'] is not None else '—'}",
                 r['ou_t_df'],f"{r['vr_q4']} / {r['vr_z_robust']}",
                 f"{r['down_volume_share']} / {r['down_semivariance_share']}",
                 f"{r['candidate_regime_code'] or '—'} ({r['candidate_regime_label'] or r['candidate_regime_status']}: {r['candidate_regime_reason']})"]
                for r in ext['regime_feature_summary']
            ])

    html+='<details><summary>Step 02 六轨原始收据与 SHA256</summary><pre>'+cell(json.dumps([
        dict(instrument=t['instrument'],period=t['period'],receipts=t['receipts']) for t in market['tracks']
    ],ensure_ascii=False,indent=2))+'</pre></details>'
    return html


def render_research_capabilities_a_and_b(mods):
    cf=mods.get('capital_flow_detector',{})
    ee=mods.get('external_event_quantifier',{})
    js=mods.get('joint_research_synthesis',{})
    syn=js.get('synthesis',{})
    mat=js.get('ownership_and_maturity_matrix',{})
    html='<h3>新增正式研究组件（功能 A 内部大资金行为侦测 · 功能 B 外部事件增量影响量化 · 综合研判节点 · RESEARCH_INTERFACE_ONLY_NOT_LIVE）</h3>'
    html+='<p>模式与回放标记：<strong>RESEARCH_ONLY_OFFLINE_CONTRACT_NOT_LIVE</strong> · <strong>HISTORICAL_REPLAY_NOT_LIVE / SYNTHETIC_STRICTLY_REJECTED_IN_REAL_MODE</strong> · 采集性质：<code>NO_LIVE_API_POLLING_OR_STREAMING</code>。架构拓扑：<code>01 系统基础 → 02 市场理解 → 03 内部市场与策略研判</code> + 下方独立输入 <code>外部因素模块</code> → <code>综合研判节点</code> → <code>04 方向、区间、LONG/SHORT/NEUTRAL/WAIT</code>（禁止将外部新闻影响直接加到 K 线预测上；当前正式门禁锁定 WAIT / ABSTAIN / DENY）。</p>'
    if mat.get('capabilities'):
        html+='<h4>1. 原始十二步归属、当前实现状态与真实数据验证成熟度边界</h4>'
        html+=w6.table(('组件标识','名称','十二步归属','当前代码状态','真实数据验证状态','后续真实数据需求'),[
            [c['capability_id'],c['name'],json.dumps(c['step_ownership'],ensure_ascii=False),
             c['implementation_state'],c['real_data_validation_state'],c['next_real_data_requirements']]
            for c in mat['capabilities']
        ])
    html+='<h4>2. 功能 A（Step 02→04→05/06）：BTC/ETH 内部大资金行为侦测（可独立关闭 · 研究接口）</h4>'
    html+=w6.table(('启用状态','当前状态','LEVERAGE_SQUEEZE_RISK','SPOT_CONFIRMATION','ORDER_BOOK_LIQUIDITY','PRICE_OI_DIVERGENCE','TREND_CONTINUATION_EVIDENCE','DATA_QUALITY','ABSTAIN_REASON'),[[
        'ENABLED' if cf.get('enabled') else 'DISABLED',
        cf.get('status'),
        cf.get('LEVERAGE_SQUEEZE_RISK',{}).get('risk_level'),
        cf.get('SPOT_CONFIRMATION',{}).get('state'),
        cf.get('ORDER_BOOK_LIQUIDITY',{}).get('regime'),
        cf.get('PRICE_OI_DIVERGENCE',{}).get('pattern'),
        cf.get('TREND_CONTINUATION_EVIDENCE',{}).get('classification'),
        cf.get('DATA_QUALITY',{}).get('status'),
        ', '.join(cf.get('ABSTAIN_REASON',[])) or 'NONE',
    ]])
    html+='<h4>3. 功能 B（Step 03→05→06）：外部事件增量影响量化与内外部综合研判节点</h4>'
    html+=w6.table(('启用状态','功能 B 状态','禁止直接叠加K线','禁止固定跨市场比例','综合研判主场景','识别场景列表','研究候选方向','正式输出方向','拒绝/弃权原因'),[[
        'ENABLED' if ee.get('enabled') else 'DISABLED',
        ee.get('status'),
        'YES' if ee.get('direct_kline_addition_forbidden') else 'NO',
        'YES' if ee.get('fixed_cross_market_beta_forbidden') else 'NO',
        syn.get('primary_scenario'),
        ', '.join(syn.get('detected_scenarios',[])) or 'NONE',
        syn.get('research_candidate_direction'),
        syn.get('formal_output_direction'),
        ', '.join(ee.get('abstain_reasons',[])) or 'NONE',
    ]])
    return html


def render(data):
    # Existing W6 is actually rendered, not replaced by a second dashboard.
    base=data.get('workbench_evidence') or w6.e.snapshot(None)
    mods=data['modules']
    obs_mod=mods.get('market_observation',{})
    s1_proj=obs_mod.get('w6_s1_projection')
    if s1_proj:
        base['s1'].update(
            status=s1_proj['status'],
            reason=s1_proj['reason'],
            freshness=s1_proj['freshness'],
            streams=s1_proj['streams'],
        )
    else:
        base['s1'].update(status='BLIND',reason='OFFLINE_NO_REAL_TRANSPORT',freshness='NO_LIVE_INPUT')
    base['w8'].update(status='ABSTAIN',reason='INSUFFICIENT_DATA_AND_CALIBRATION',freshness='STALE_ARCHIVE')
    base['a6'].update(status='SCENARIO_ONLY',reason='FIVE_ACTION_DETAILS_IN_ASSEMBLY_PANEL',freshness='NOT_A_REAL_ACCOUNT')
    page=w6.render(base)
    html='<section id="assembly"><h2>工程总装 · 离线可运行候选（含 Step 02→04 历史状态与 Step 10-B 市场观测）</h2><p>RESEARCH_ONLY · 真实账户 NONE · 所有联网采集与推送关闭。实时观测（阻断）、归档历史观测与合成演练严格分栏。</p>'
    html+='<p>生成 UTC '+cell(data['as_of'])+' · Windows 原生 NOT_RUN</p>'
    html+=render_market_observation(obs_mod)
    market=mods.get('market',{})
    html+=render_step02_to_step04(market)
    html+=render_research_capabilities_a_and_b(mods)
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
    if data.get('core_models'):
        rows = data['core_models']['scenarios']
        columns = ('scenario', 'state', 'route', 'lower', 'upper', 'grid_count', 'spacing',
                   'worst_net_equity', 'action', 'reason')
        html+='<h3>核心模型 · SYNTHETIC</h3><p><a href="/api/models">九周期预测与运行收据</a></p>'
        html+=w6.table(columns, [[row.get(key) for key in columns] for row in rows])
        if studies := [(row['scenario'], row['feature_study']) for row in rows if 'feature_study' in row]:
            study_keys = ('status', 'route', 'action', 'reason')
            html+='<h3>多特征离线研究 · SYNTHETIC</h3>'
            html+=w6.table(('scenario', *study_keys), [[scenario, *(study.get(k) for k in study_keys)]
                                                       for scenario, study in studies])
    html+='<h3>数据与系统健康</h3><pre>'+cell(json.dumps({k:v for k,v in data.items() if k!='modules'},ensure_ascii=False,indent=2))+'</pre>'
    html+='<p>只绑定127.0.0.1；只读GET；无交易按钮；SOURCE_SHA验证失败时阻断计算。历史发布时间未知保持NULL。</p></section>'
    page=page.replace('</header>','</header>'+html,1)
    return page


def handler(state, *, external_step10b_db=None, external_step02_db=None, external_step02_asof=None,
            session_provider=None, receipt=None, model_receipt=None, guardian_state=None):
    parent=w6.handler(None)
    class Handler(parent):
        def do_GET(self):
            if self.headers.get_all('Host')!=[f'127.0.0.1:{self.server.server_port}']:
                return self.send(403,b'INVALID_HOST')
            if len(self.path)>2048:return self.send(400,b'INPUT_TOO_LONG')
            parsed=urlsplit(self.path)
            if parsed.path=='/style.css':
                return self.send(200,(w6.HERE/'style.css').read_bytes()+b'\nform{padding:1rem}input,select,button{padding:.6rem;margin:.3rem}pre{white-space:pre-wrap;overflow-wrap:anywhere}figure{margin:1rem 0}svg{width:100%;max-height:220px}section{scroll-margin-top:1rem}','text/css; charset=utf-8')
            if parsed.path=='/api/receipt' and not parsed.query and receipt is not None:
                return self.send(200, json.dumps(receipt, ensure_ascii=False, allow_nan=False).encode(),
                                 'application/json; charset=utf-8')
            if parsed.path=='/api/models' and not parsed.query and model_receipt is not None:
                return self.send(200, json.dumps(model_receipt, ensure_ascii=False, allow_nan=False).encode(),
                                 'application/json; charset=utf-8')
            if parsed.path=='/api/step12' and not parsed.query and guardian_state is not None:
                from ..step11.engine import dashboard
                from ..step11.journal import Journal
                try:
                    payload = dashboard(Journal(guardian_state))
                except (sqlite3.Error, OSError, ValueError):
                    return self.send(503,b'GUARDIAN_JOURNAL_UNAVAILABLE')
                return self.send(200,json.dumps(payload,ensure_ascii=False,allow_nan=False).encode(),
                                 'application/json; charset=utf-8')
            if parsed.path not in ('/','/api/status'):return self.send(404,b'NOT_FOUND')
            try:
                q=parse_qs(parsed.query,strict_parsing=True) if parsed.query else {}
                if set(q)-{'case','target'} or any(len(v)!=1 for v in q.values()):raise ValueError('INVALID_QUERY')
                case=q.get('case',['SHORT'])[0];target=q.get('target',['1880'])[0]
                if case not in ('LONG','SHORT','NEUTRAL'):raise ValueError('UNKNOWN_CASE')
                scenario_mark(target)
            except (ValueError,ArithmeticError):return self.send(400,b'INVALID_RESEARCH_INPUT')
            ctx=session_provider() if session_provider is not None else {}
            d=adapter.snapshot(
                state,
                case,
                target,
                as_of=ctx.get('as_of'),
                active_session=ctx.get('active_session'),
                external_step10b_db=ctx.get('external_step10b_db',external_step10b_db),
                external_step02_db=ctx.get('external_step02_db',external_step02_db),
                external_step02_asof=ctx.get('external_step02_asof',external_step02_asof),
            )
            if receipt is not None and d['modules'].get('integrity', {}).get('status') != 'BLOCKED':
                d['workbench_evidence'] = receipt['workbench']
                d['run_receipt_sha256'] = receipt['receipt_body_sha256']
            if model_receipt is not None and d['modules'].get('integrity', {}).get('status') != 'BLOCKED':
                d['core_models'] = model_research.workbench_summary(model_receipt)
            if parsed.path=='/api/status':return self.send(200,json.dumps(d,ensure_ascii=False,allow_nan=False).encode(),'application/json; charset=utf-8')
            return self.send(200,render(d).encode(),'text/html; charset=utf-8')
        def send(self,status,body,kind='text/plain; charset=utf-8'):
            self.send_response(status)
            for k,v in [('Content-Type',kind),('Content-Length',str(len(body))),('Cache-Control','no-store'),('X-Content-Type-Options','nosniff'),('Content-Security-Policy',"default-src 'none'; style-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")]:self.send_header(k,v)
            self.end_headers();self.wfile.write(body)
    return Handler


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=8766)
    parser.add_argument('--state-root',type=Path,default=Path('offline-runs'))
    parser.add_argument('--step10b-db',type=Path,default=None,help='Optional existing Step 10-B SQLite database to inspect read-only')
    parser.add_argument('--step02-db',type=Path,default=None,help='Optional existing Step 02 / Step 04 Bus v4 SQLite database to inspect read-only')
    parser.add_argument('--step02-asof',type=str,default=None,help='Optional decision_asof UTC timestamp for --step02-db evaluation')
    parser.add_argument('--run-offline', action='store_true', help='Run once, write a receipt, and exit')
    parser.add_argument('--run-models', action='store_true', help='Run the offline core-model scenarios and exit')
    parser.add_argument('--feature-study', action='store_true', help='Include the synthetic multi-feature candidate')
    parser.add_argument('--model-receipt', type=Path, help='Serve a completed offline model receipt in W6')
    parser.add_argument('--guardian-state', type=Path, help='Expose the Step11 journal read-only at /api/step12')
    parser.add_argument('--as-of', default=RunConfig.as_of, help='Timezone-qualified replay cutoff')
    parser.add_argument('--case', choices=('SHORT', 'LONG', 'NEUTRAL'), default=RunConfig.case)
    parser.add_argument('--target', default=RunConfig.target, help='Synthetic stress mark')
    args=parser.parse_args(argv)
    if sum(bool(x) for x in (args.run_offline, args.run_models, args.model_receipt))>1:
        parser.error('select one offline mode')
    if args.feature_study and not args.run_models:
        parser.error('--feature-study requires --run-models')
    if args.guardian_state and (args.run_models or args.run_offline):
        parser.error('--guardian-state requires the W6 server mode')
    if not 0<=args.port<=65535:parser.error('port outside range')
    if args.run_offline and any((args.step10b_db, args.step02_db, args.step02_asof)):
        parser.error('offline receipts use the pinned bundled archives')
    if (args.run_models or args.model_receipt) and any((args.step10b_db, args.step02_db, args.step02_asof)):
        parser.error('model runs use exclusively the pinned bundled archives')
    if not args.run_offline and (args.as_of, args.case, args.target) != (RunConfig.as_of, RunConfig.case, RunConfig.target):
        parser.error('--as-of, --case and --target select a one-shot offline run')
    sys.addaudithook(offline_guard)
    try:
        config = RunConfig(as_of=args.as_of, case=args.case, target=args.target)
        state = args.state_root / uuid.uuid4().hex
        if args.run_models:
            model = model_research.run(state, include_feature_candidate=args.feature_study)
            print(json.dumps(dict(status=model['status'],
                                  receipt=str((state / model_research.RECEIPT_NAME).resolve()))), flush=True)
            return 2 if model['status']=='ERROR' else 0
        model = None
        if args.model_receipt:
            model = model_research.load(args.model_receipt)
            state = args.model_receipt.resolve().parent / 'archive'
            receipt = json.loads((state / pipeline.RECEIPT_NAME).read_bytes())
            digest = receipt.pop('receipt_body_sha256')
            if digest != model['archive_receipt_sha256'] or digest != adapter.forecast.digest(receipt):
                raise ValueError('MODEL_ARCHIVE_RECEIPT_MISMATCH')
            receipt['receipt_body_sha256'] = digest
        else:
            receipt = pipeline.run(state, config)
        if args.run_offline or receipt['status'] == 'ERROR':
            print(json.dumps(dict(status=receipt['status'],
                                  receipt=str((state / pipeline.RECEIPT_NAME).resolve()))), flush=True)
            return 2 if receipt['status'] == 'ERROR' else 0
        ext_10b=args.step10b_db.resolve() if args.step10b_db else None
        ext_02=args.step02_db.resolve() if args.step02_db else None
        with HTTPServer(('127.0.0.1',args.port),handler(
            state,
            external_step10b_db=ext_10b,
            external_step02_db=ext_02,
            external_step02_asof=args.step02_asof,
            receipt=receipt,
            model_receipt=model,
            guardian_state=args.guardian_state,
        )) as server:
            print(json.dumps(dict(status='STARTED_OFFLINE',url=f'http://127.0.0.1:{server.server_port}',state=str(state.resolve()),**adapter.SAFETY)),flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        print('STOPPED_OFFLINE',flush=True);return 0
    except (OSError,ValueError,sqlite3.Error) as exc:
        print('START_FAILED: '+str(exc),file=sys.stderr);return 2
    return 0


if __name__=='__main__':
    raise SystemExit(main())
