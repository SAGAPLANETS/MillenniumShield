"""AEGIS W6: local, read-only evidence status snapshot.

No network, credentials, trading, market requests, web server, browser scripting,
or writes to S1/W8 evidence. Only writes an HTML snapshot in data/exports.
Uses frozen S1/W8 output schemas without importing or executing their code.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import html
import json
import os
from pathlib import Path
import re
import sys
import tempfile

MAX_JSON_BYTES = 1_048_576
MAX_TEXT_BYTES = 100_000
MAX_SESSIONS = 400
VERSION_PATTERN = re.compile(r"^20\d{6}\.[1-9]\d{0,2}$")
SESSION_PATTERN = re.compile(r"^20\d{6}T\d{6}Z_[A-Za-z0-9]{4,40}$")


def escape(value: object) -> str:
    return html.escape(str(value), quote=True)


def safe_read(path: Path, limit: int):
    """Small regular files only; refuse symlinks and unexpected large evidence."""
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            return None
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeError):
        return None


def read_json(path: Path):
    raw = safe_read(path, MAX_JSON_BYTES)
    if raw is None:
        return None
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return obj if isinstance(obj, dict) else None


def read_s1_summary(path: Path):
    raw = safe_read(path, MAX_TEXT_BYTES)
    if raw is None:
        return None
    allowed = {
        "Session:", "Exit code:", "GET reserved:", "HTTP200 + decoded:",
        "POST reserved:", "Detector state:", "Result:", "Not proved:",
    }
    pairs = {}
    for line in raw.splitlines()[:100]:
        if len(line) > 800:
            continue
        head, sep, tail = line.partition(":")
        if sep and (head + ":") in allowed:
            pairs[head] = tail.strip()[:500]
    if not pairs.get("Session") or not pairs.get("Result"):
        return None
    return pairs


def workspaces(home: Path, app: str):
    base = home / "data" / "workspaces" / app
    if not base.is_dir() or base.is_symlink():
        return []
    try:
        versions = [p for p in base.iterdir()
                    if VERSION_PATTERN.fullmatch(p.name) and p.is_dir() and not p.is_symlink()]
    except OSError:
        return []
    return sorted(versions, key=lambda p: p.name, reverse=True)[:30]


def latest_w8(home: Path):
    candidates = []
    for wd in workspaces(home, "w8"):
        runs = wd / "LOCAL_RUNS"
        if not runs.is_dir() or runs.is_symlink():
            continue
        try:
            sessions = [p for p in runs.iterdir()
                        if SESSION_PATTERN.fullmatch(p.name) and p.is_dir() and not p.is_symlink()]
        except OSError:
            continue
        for sess in sorted(sessions, key=lambda p: p.name, reverse=True)[:MAX_SESSIONS]:
            candidates.append((sess.name, wd.name, sess / "ONECLICK_REPORT.json"))
    for session, version, file in sorted(candidates, reverse=True)[:MAX_SESSIONS]:
        record = read_json(file)
        if record is None:
            continue
        if record.get("session") != session:
            continue
        return {
            "version": version,
            "session": session,
            "status": record.get("status", "UNKNOWN"),
            "gets": record.get("get_count_verified", "UNKNOWN"),
            "issued": record.get("issued_vintages", "UNKNOWN"),
            "issue_status": record.get("w8_issue_status", "UNKNOWN"),
            "completed_at": record.get("completed_at_utc", "UNKNOWN"),
            "reason": record.get("reason") or record.get("issue_reason") or "",
            "market_rows": record.get("market_rows", []),
        }
    return None


def latest_s1(home: Path):
    candidates = []
    for wd in workspaces(home, "s1"):
        candidates.append((wd.name, wd / "SUMMARY_FOR_PHONE.txt", "固定工作台 S1"))
    # The original successful 8/8 Windows S1 pilot predates the fixed install.
    # Import nothing and leave it untouched; merely read a known optional path.
    pilot = home.parent / "AEGIS_S1_LOCAL_ONECLICK_20261113" / "S1_E2E_CANDIDATE" / "SUMMARY_FOR_PHONE.txt"
    candidates.append(("legacy", pilot, "独立 S1 本机试验目录"))
    entries = []
    for version, path, source in candidates:
        record = read_s1_summary(path)
        if record:
            entries.append((record.get("Session", ""), version, source, record))
    if not entries:
        return None
    session, version, source, record = max(entries, key=lambda x: x[0])
    return {"session": session, "version": version, "source": source, **record}


def active_version(home: Path):
    obj = read_json(home / "active.json")
    value = obj.get("active") if obj else None
    return value if isinstance(value, str) and VERSION_PATTERN.fullmatch(value) else "未核验"


def status_style(value: str):
    v = str(value).upper()
    if "ABSTAIN" in v or "STOP" in v or "FAILED" in v:
        return "warn"
    if "PASS" in v or "ISSUED" in v or "VERIFIED" in v or "NO_GLOBAL_BLIND" in v:
        return "ok"
    return "muted"


def card(label: str, value: object, note: str = "", css: str = ""):
    return (f'<section class="mini"><div class="key">{escape(label)}</div>'
            f'<div class="value {css}">{escape(value)}</div>'
            f'<div class="note">{escape(note)}</div></section>')


def market_rows(rows):
    if not isinstance(rows, list):
        return '<div class="empty">没有可供展示的真实 1H 行情记录。</div>'
    result = []
    for row in rows[:4]:
        if not isinstance(row, dict):
            continue
        symbol = row.get("instrument", "UNKNOWN")
        result.append('<tr>' + ''.join(f'<td>{escape(v)}</td>' for v in (
            symbol, row.get("http", "—"), row.get("closed_hourly_bars", "—"),
            row.get("newest_closed_hour", "—"), row.get("newest_close", "—"))) + '</tr>')
    if not result:
        return '<div class="empty">没有可供展示的真实 1H 行情记录。</div>'
    return ('<table><thead><tr><th>市场</th><th>HTTP</th><th>已闭合1H K线数</th>'
            '<th>最新收盘时点</th><th>最新收盘价格</th></tr></thead><tbody>' + ''.join(result) + '</tbody></table>')


def render(home: Path, now=None):
    now = now or datetime.now(timezone.utc)
    version = active_version(home)
    s1 = latest_s1(home)
    w8 = latest_w8(home)
    if s1:
        s1_status = str(s1.get("Result", "UNKNOWN"))
        s1_content = ('<div class="metrics">' +
                      card('本机采集结论', s1_status, '有限采集，不等于长期可靠', status_style(s1_status)) +
                      card('成功解析', s1.get('HTTP200 + decoded', '—'), 'HTTP 200 且解码通过') +
                      card('检测器状态', s1.get('Detector state', '—'), '不是交易安全保证') +
                      card('会话', s1.get('Session', '—'), s1.get('source', '')) + '</div>')
    else:
        s1_content = '<div class="empty">未在固定工作台或已知独立试验目录找到 S1 完整摘要。此前实测不在这里自动标记为失败。</div>'
    if w8:
        status = str(w8['status'])
        w8_content = ('<div class="metrics">' +
                      card('预测发行状态', status, '本机研究候选，不代表预测有效', status_style(status)) +
                      card('1H 采集验证', str(w8['gets']) + ' / max 2', '真实回执需独立复核') +
                      card('已写入预测版本', w8['issued'], '不等于自然到期评分') +
                      card('完成时间 UTC', w8['completed_at'], '记录取自本机运行报告') + '</div>' +
                      market_rows(w8['market_rows']))
        if w8['reason']:
            w8_content += f'<div class="warnbox">结束原因：{escape(str(w8["reason"])[:500])}</div>'
        w8_content += '<p class="fine">会话：' + escape(w8['session']) + ' · 版本：' + escape(w8['version']) + '</p>'
    else:
        w8_content = ('<div class="empty">尚未找到完成的 W8 ONECLICK_REPORT.json。'
                      '如果 W8 正在等待整点或采集，页面不会擅自显示预测已发行；稍后重新打开此看板即可。</div>')
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>千禧年之盾 | 本机证据工作台</title>
<style>
:root{{--bg:#0b1220;--panel:#141e30;--border:#25364f;--primary:#a9c4f5;--text:#edf2fc;--muted:#9daec6;--green:#86e0bc;--amber:#f4c783}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:15px/1.6 system-ui,'Microsoft YaHei',sans-serif}}
main{{max-width:1120px;margin:0 auto;padding:34px 22px 55px}}h1{{font-size:30px;letter-spacing:.4px;margin:0 0 5px}}
h2{{font-size:21px;margin:0 0 14px}}.subtitle{{color:var(--muted);margin-bottom:25px}}.band{{border:1px solid var(--border);background:#0f1a2e;border-radius:12px;padding:13px 17px;margin-bottom:18px;color:var(--primary)}}
.panel{{border:1px solid var(--border);background:var(--panel);border-radius:16px;padding:23px;margin:19px 0}}
.metrics{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}}
.mini{{background:#101a2b;border:1px solid var(--border);border-radius:11px;padding:16px;min-height:115px;overflow-wrap:anywhere}}
.key{{font-size:12px;color:var(--muted)}}.value{{font-weight:700;font-size:17px;margin:8px 0 5px;overflow-wrap:anywhere}}
.note{{font-size:12px;color:var(--muted)}}.ok{{color:var(--green)}}.warn{{color:var(--amber)}}.muted{{color:var(--primary)}}
.empty{{border:1px dashed #415371;background:#101a2b;color:var(--muted);border-radius:10px;padding:25px}}
.warnbox{{margin-top:15px;color:var(--amber);border:1px solid #6d5532;border-radius:8px;padding:12px;overflow-wrap:anywhere}}
table{{width:100%;border-collapse:collapse;margin-top:16px;display:block;overflow-x:auto}}
th,td{{padding:12px;text-align:left;border-bottom:1px solid var(--border);white-space:nowrap}}th{{color:var(--muted);font-size:12px;font-weight:500}}
.fine{{font-size:12px;color:var(--muted)}}.foot{{color:var(--muted);font-size:13px;margin-top:27px}}
</style></head><body><main>
<h1>千禧年之盾 <span style="color:var(--primary)">/ 本机证据工作台</span></h1>
<div class="subtitle">AEGIS W6 · 只读快照 · 生成时间 {escape(now.astimezone(timezone.utc).isoformat())}</div>
<div class="band">当前代码版本：<strong>{escape(version)}</strong>　|　只读取本机文件，无网络请求、无交易功能、无自动通知。</div>
<section class="panel"><h2>S1 · 真实行情监测证据</h2>{s1_content}<p class="fine">短测 PASS 不代表已具备持续自动监控，更不代表实际告警送达。</p></section>
<section class="panel"><h2>W8 · 真实前瞻预测发行</h2>{w8_content}<p class="fine">PIT_VALID=0 · PREDICTIVE_VALIDITY=INSUFFICIENT_EVIDENCE · 预测发行 ≠ 预测准确率或自然到期评分。</p></section>
<section class="panel"><h2>完整版尚未完成的功能</h2><div class="metrics">
{card('全球宏观/跨市场天气', '尚未接线', '没有实时事件源，不能显示虚构信号')}
{card('网格生命周期管理', '尚未接入 W6', '已有离线模块不等于实盘运行')}
{card('长期连续告警', '未验收', 'ntfy 手机送达当前不可用')}
{card('预测自然到期评分', '未验收', '需取得预测发行后的真实真值')}
</div></section>
<div class="foot">此页是生成时刻的本机只读快照，不会自动刷新行情；再运行入口可以重新生成。不要据此自动调整仓位。</div>
</main></body></html>'''


def write_snapshot(home: Path, output: Path | None = None, now=None):
    output = output or home / "data" / "exports" / "W6_STATUS.html"
    output.parent.mkdir(parents=True, exist_ok=True)
    body = render(home, now).encode('utf-8')
    fd, tmp = tempfile.mkstemp(prefix='.w6-',suffix='.html',dir=str(output.parent))
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, output)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description='Read-only AEGIS W6 evidence snapshot')
    parser.add_argument('--home', type=Path, required=True)
    parser.add_argument('--no-open', action='store_true')
    ns = parser.parse_args(argv)
    home = ns.home.resolve()
    if not (home/'active.json').is_file():
        print('W6_STOP: not a configured AEGIS home',file=sys.stderr)
        return 2
    report = write_snapshot(home)
    print('W6_READ_ONLY_SNAPSHOT_OK:', report)
    print('NO_NETWORK / NO_TRADING / NO_NOTIFICATION / NO_EVIDENCE_MODIFICATION')
    if not ns.no_open and os.name=='nt':
        try:
            os.startfile(str(report))
        except OSError as exc:
            print('BROWSER_OPEN_FAILED: ',exc, 'open the HTML file manually')
    return 0


if __name__ == '__main__':
    sys.exit(main())
