import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import Client, TestCase
from django.utils.html import strip_tags

from millenniumshield.services.market import summary
from millenniumshield.web.i18n import get_tr
from millenniumshield.web.models import Audit, Control, Dataset, Event, Job, Notice, Point
from millenniumshield.web.templatetags.ui import _EN, _JA, ui
from millenniumshield.workers.research import evaluate
from millenniumshield.workers.telegram import query
from tests.test_cockpit_ui import _seed_bars


class TerminalTests(TestCase):
    def setUp(self):
        self.client.defaults['HTTP_HOST'] = '127.0.0.1'
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(self.settings(DATA=self.data))
        self.enterContext(patch.dict(os.environ, MS_PREVIEW="1"))

    def test_languages(self):
        self.assertContains(self.client.get("/"), "总览仪表盘")
        for code, title in [("en", "Dashboard"), ("ja", "ダッシュボード"), ("zh", "总览仪表盘")]:
            self.assertContains(self.client.get("/", {"lang": code}), title)
            response = self.client.get(f"/lang/{code}/", {"next": "/?asset=ETH"})
            self.assertRedirects(response, "/?asset=ETH", fetch_redirect_response=False)
            self.assertEqual(response.cookies["ms_lang"].value, code)
            self.assertContains(self.client.get("/"), title)

    def test_external_redirects(self):
        for target in ("//evil.com", "https://evil.com", r"/\evil.com"):
            self.assertRedirects(self.client.get("/lang/en/", {"next": target}), "/",
                                 fetch_redirect_response=False)

    def test_missing_bark(self):
        self.assertContains(self.client.get("/"), "暂无 Bark 监控数据")

    def test_bark_snapshot(self):
        state = {"last_poll": "2026-12-01T12:34:56Z", "key": "secret-token",
                 "last_snapshots": [
                     {"inst": asset + "-USDT-SWAP", "move_1m_pct": move,
                      "quote_integrity": "<ok>&", "url": "secret-url"}
                     for asset, move in [("ETH", 1.23), ("BTC", -4.56)]]}
        (self.data / "bark_state.json").write_text(json.dumps(state))
        for path in ("/", "/alerts/"):
            response = self.client.get(path)
            for value in ("12:34:56", "1.23%", "-4.56%", "&lt;ok&gt;&amp;"):
                self.assertContains(response, value)
            self.assertNotContains(response, "secret-")
            self.assertNotContains(response, "<ok>")

    def test_calendar(self):
        now = datetime.now(UTC)
        events = [{"event_id": str(h), "event_type": f"Expiry-{h}",
                   "scheduled_at_utc": (now + timedelta(hours=h)).isoformat()}
                  for h in (48, 73)]
        (self.data / "calendar.json").write_text(json.dumps(events))
        response = self.client.get("/")
        self.assertContains(response, "macro-calendar")
        self.assertContains(response, "Expiry-48")
        self.assertNotContains(response, "Expiry-73")

    def test_controls(self):
        response = self.client.get("/")
        self.assertContains(response, 'id="theme-toggle"')
        self.assertContains(response, "top-ticker")
        self.assertContains(self.client.get("/risk/"), 'id="grid-sandbox"')

    def test_overview_asset_picker_and_collapsed_panel(self):
        for query, selected, label, symbols in [
            ({}, "BTC", "展开全部品种", ["BTC", "ETH", "SOL", "XAU", "XAG"]),
            ({"lang": "en", "asset": "XAG"}, "XAG", "All Assets", ["BTC", "ETH", "SOL", "XAU", "XAG"]),
            ({"lang": "ja", "asset": "ETH", "source": "live"}, "ETH", "全銘柄を表示", ["BTC", "ETH"]),
        ]:
            with self.subTest(query=query):
                response = self.client.get("/", query)
                self.assertEqual(response.status_code, 200)
                html = response.content.decode()
                filters = html.partition("data-filter>")[2].partition("</form>")[0]
                self.assertIn('<select name="asset"', filters)
                self.assertNotIn('type="hidden" name="asset"', filters)
                picker = filters.partition('<select name="asset"')[2].partition("</select>")[0]
                self.assertEqual(picker.count("<option"), len(symbols))
                self.assertIn(f'value="{selected}" selected>', picker)
                for symbol in symbols:
                    self.assertIn(f">{symbol} / USDT", picker)

                panel = html.partition('<details class="asset-panel"')[2].partition("</details>")[0]
                self.assertNotIn("open", panel.partition(">")[0])
                summary, _, cards = panel.partition("</summary>")
                self.assertIn(f"{label} ({len(symbols)})", summary)
                self.assertEqual(summary.count('class="coin '), 1)
                self.assertIn(f"<strong>{selected}</strong>", summary)
                self.assertEqual(cards.count('class="card quote'), len(symbols))

    def assert_english(self, response):
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('<html lang="en"', html)
        # Only the original chapter and native language names are intentionally non-English.
        html = re.sub(r'<div lang="zh">.*?</article>', '', html, flags=re.S)
        html = re.sub(r'<a lang="(?:ja|zh|zh-Hant)"[^>]*>.*?</a>', '', html)
        text = strip_tags(html)
        for attribute in re.findall(r'(?:aria-label|placeholder|title|alt)="([^"]*)"', html):
            text += "\n" + attribute
        self.assertNotRegex(text, r"[\u3040-\u30ff\u3400-\u9fff]")

    def test_english_pages_with_market_data(self):
        _seed_bars()
        self.client.get("/lang/en/")
        for path, heading, label in [
            ("/", "Market overview", "Open interest"),
            ("/market/", "Market charts", "Market snapshots and derivatives"),
            ("/probability/", "Target hit probability", "Which threshold is hit first?"),
            ("/risk/", "Grid stress test", "Run stress test"),
            ("/alerts/", "Alerts and delivery", "Telegram delivery history"),
            ("/research/", "Offline research", "Grid path backtest"),
            ("/knowledge/", "Finance library", "Comparative economic and financial crises"),
            ("/system/", "Collection and notifications", "Administration log"),
        ]:
            with self.subTest(path=path):
                response = self.client.get(path, {"asset": "ETH", "target": 1560, "alt_target": 1460})
                self.assert_english(response)
                self.assertContains(response, heading)
                self.assertContains(response, label)
                self.assertContains(response, "Auto-trading disabled")
                self.assertNotContains(response, "本机只读预览")
        self.client.get("/lang/zh/")
        self.assertContains(self.client.get("/"), "市场总览")

    def test_english_system_labels_keep_post_values(self):
        self.client.get("/lang/en/")
        with patch("millenniumshield.web.views.verified", return_value=True):
            response = self.client.get("/system/")
            self.assert_english(response)
            self.assertContains(response, "Save notification settings")
            self.assertContains(response, 'name="levels" value="紧急"')
            self.assertContains(response, ">Critical</label>")
            response = self.client.post("/api/v1/collection/intent", {
                "action": "save", "hour": "24", "token": response.context["token"],
            }, follow=True)
            self.assert_english(response)
            self.assertContains(response, "The report hour must be an integer from 0 to 23.")

    def test_english_research_and_alert_details(self):
        self.client.get("/lang/en/")
        job = Job.objects.create(
            token="english-result", kind="grid", status="完成",
            args={"asset": "ETH", "qty": "0.125"},
            result={"先高后低": {"状态": "模拟完成"}, "先低后高": {}},
        )
        response = self.client.get("/research/")
        for value in ("High first", "Simulation complete", "Ending equity", "View results as JSON"):
            self.assertContains(response, value)
        self.assert_english(response)
        job.refresh_from_db()
        self.assertEqual(job.result["先高后低"]["状态"], "模拟完成")
        Event.objects.create(asset="BTC", code="TARGET", level="提醒",
                             message="BTC · 价格触达 · <b>123</b>")
        response = self.client.get("/alerts/")
        self.assertContains(response, "Reminder · BTC · Target reached · &lt;b&gt;123&lt;/b&gt;")

    def test_english_login_and_empty_state(self):
        self.client.get("/lang/en/")
        self.assertContains(self.client.get("/"), "No usable market data")
        with patch.dict(os.environ, MS_PREVIEW="0"):
            login = self.client.get("/login/?lang=en")
            self.assert_english(login)
            self.assertContains(login, "Verify and sign in")
        response = self.client.get("/risk/")
        self.assertContains(response, "AUTO_TRADE=PROHIBITED")

    def test_english_research_output_from_workers(self):
        cutoff = _seed_bars(count=336)
        Point.objects.bulk_create([
            Point(source="history", asset="US10Y", kind="YIELD",
                  ts=cutoff - (day + 1) * 86400000, value=4 + day / 100)
            for day in range(75)
        ])
        for kind in ("grid", "score", "macro", "counter"):
            job = Job(kind=kind, token=f"en-{kind}", status="完成",
                      created=datetime.fromtimestamp(cutoff / 1000, UTC),
                      args={"asset": "ETH", "days": 14, "capital": "5000",
                            "leverage": "2", "qty": "0.125", "spacing": "1"})
            job.result = evaluate(job)
            job.save()
        Job.objects.create(token="en-error", kind="grid", status="失败",
                           args={"asset": "ETH"}, result={"原因": "标记价未完整对齐"})
        response = self.client.get("/research/?lang=en")
        self.assert_english(response)
        for label in ("Equity samples", "Valid windows", "Observation date", "Upside case",
                      "Mark prices are not fully aligned.", "0.125"):
            self.assertContains(response, label)
        self.assertContains(self.client.get("/research/?lang=zh"), "权益抽样")

    def test_english_delivery_log_and_audit(self):
        control = Control.read()
        control.state = "暂停 · 磁盘空间不足"
        control.save()
        Event.objects.create(asset="VPS", code="SYSTEM", level="系统",
                             message="VPS · 采集预检异常 · 暂停 · 主机校时记录不可用")
        original = "【提醒】ETH · 价格触达 · 2,500.00 USDT  #7"
        notice = Notice.objects.create(key="en-event", text=original, status="已发送")
        Notice.objects.create(key="en-report", text=query("/report"))
        Notice.objects.create(key="en-calendar", text="【提醒】美联储利率决议 将于 2030-01-01T12:00:00Z 公布")
        Notice.objects.create(key="en-injection", text="【系统】<b>123</b>")
        Dataset.objects.create(name="history", digest="0" * 64, evidence="清单已核验 · 无原子封条")
        Audit.objects.create(action="save", detail={"after": [True, {"levels": ["紧急", "报告"]}]})
        response = self.client.get("/alerts/?lang=en")
        self.assert_english(response)
        for text in ("[Reminder] ETH · Target reached · 2,500.00 USDT  #7", "Market summary",
                     "Beijing time", "Host clock synchronization record unavailable",
                     "Federal Reserve interest rate decision scheduled for 2030-01-01T12:00:00Z",
                     "[System] &lt;b&gt;123&lt;/b&gt;", "Sent"):
            self.assertContains(response, text)
        notice.refresh_from_db()
        self.assertEqual(notice.text, original)
        response = self.client.get("/system/")
        self.assert_english(response)
        for label in ("Paused · Low disk space", "Manifest verified", "Alert levels", "Critical"):
            self.assertContains(response, label)

    def test_english_catalog_and_compound_messages(self):
        self.assertEqual(_EN.keys(), _JA.keys())
        self.assertEqual(get_tr("en").keys(), get_tr("zh").keys())
        for key, text in get_tr("en").items():
            with self.subTest(label=key):
                self.assertTrue(text)
                self.assertNotRegex(text, r"[\u3400-\u9fff]")
        for key, text in _EN.items():
            with self.subTest(value=key):
                self.assertEqual(ui(key, "en"), text)
                self.assertNotRegex(text, r"[\u3400-\u9fff]")
        self.assertEqual(ui("暂停 · 采集进程缺少配置 MS_PUBLIC_OKX、MS_RELEASE_PUBLIC", "en"),
                         "Paused · Missing collector settings: MS_PUBLIC_OKX, MS_RELEASE_PUBLIC")
        self.assertEqual(ui("冲击过渡 · 中性", "en"), "Post-shock transition · Neutral")

    def assert_japanese(self, response, *labels):
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('<html lang="ja"', html)
        for label in labels:
            self.assertIn(label, html)
        for chinese in (
            "市场总览", "历史回放", "已停止", "永续基差", "资金费率", "持仓量",
            "区间分位", "美债 10Y 收益率", "市场状态", "冲击过渡", "中性", "弃权",
            "行情详情", "计算触达概率", "上下双边先触赛跑", "每格张数", "网格方向",
            "执行压力测试", "研究任务", "运行记录", "采集与通知", "收集状态", "告警与投递",
            "登录指挥中心", "管理员密码", "动态码或恢复码", "运行中", "暂无数据",
            "管理员登录", "网格路径回测", "模拟完成", "先高后低", "先低后高",
            "已发送", "采集预检异常", "通知设置未保存", "主机校时记录不可用",
        ):
            self.assertNotIn(chinese, html)

    def test_japanese_market_and_tools(self):
        cutoff = _seed_bars()
        Point.objects.create(asset="ETH-USDT-SWAP", kind="OI", source="history",
                             ts=cutoff - 60000, value=250000)
        params = {"lang": "ja", "asset": "ETH", "target": 1560, "alt_target": 1460}
        for path, labels in {
            "/": ("市場概況", "過去データの再生", "無期限先物のベーシス", "資金調達率",
                  "未決済建玉", "レンジ内の位置", "米国10年債利回り", "相場の詳細"),
            "/market/": ("相場チャート", "未決済建玉（枚）", "市場局面", "予測見送り", "到達確率を計算"),
            "/probability/": ("目標価格への到達確率", "期間別の到達確率", "上下どちらの価格に先に到達するか"),
            "/risk/": ("グリッドの耐久性シミュレーション", "ニュートラル", "ストレステストを実行",
                       "24時間で10%変動", "AUTO_TRADE=PROHIBITED"),
            "/alerts/": ("アラートと配信履歴", "配信履歴はありません"),
            "/research/": ("グリッドの価格経路別バックテスト", "実行履歴"),
            "/system/": ("データ収集と通知", "管理操作ログ", "日次レポートの配信時刻"),
        }.items():
            with self.subTest(path=path):
                self.assert_japanese(self.client.get(path, params), "収集 · 停止中", *labels)
        self.assert_japanese(self.client.get("/market/"), "相場チャート")
        with patch("millenniumshield.web.views.summary") as wrapped:
            wrapped.side_effect = lambda *args: dict(summary(*args), regime="冲击过渡", trend="中性")
            self.assert_japanese(self.client.get("/", params), "ショック後の移行局面", "方向感なし")

    def test_japanese_login_and_validation(self):
        with patch.dict(os.environ, MS_PREVIEW="0"):
            self.assert_japanese(self.client.get("/login/?lang=ja"), "管理センターにログイン",
                                 "管理者パスワード", "認証してログイン")
            client = Client(enforce_csrf_checks=True, HTTP_HOST="127.0.0.1")
            failure = client.post("/login/?lang=ja", HTTP_ORIGIN="https://example.org")
            self.assertContains(failure, "プロキシで TLS", status_code=403)
            self.assertNotContains(failure, "浏览器", status_code=403)
        self.assert_japanese(self.client.get("/"), "利用可能な相場データがありません")
        with patch("millenniumshield.web.views.verified", return_value=True):
            response = self.client.get("/system/?lang=ja")
            self.assert_japanese(response, "通知設定を保存", "継続収集を開始", "収集開始前のチェック")
            response = self.client.post("/api/v1/collection/intent", {
                "action": "save", "hour": "24", "token": response.context["token"],
            }, follow=True)
            self.assert_japanese(response, "配信時刻には0～23の整数を入力してください")

    def test_japanese_records_and_notices(self):
        job = Job.objects.create(
            token="ja-result", kind="grid", status="完成", args={"asset": "ETH", "qty": "0.125"},
            result={"先高后低": {"状态": "模拟完成", "期末权益": 5001}, "先低后高": {}},
        )
        self.assert_japanese(self.client.get("/research/?lang=ja"), "高値先行", "安値先行",
                             "期末純資産額", "シミュレーション完了", "結果をJSONで表示")
        job.refresh_from_db()
        self.assertEqual(job.result["先高后低"]["状态"], "模拟完成")
        Control.objects.update(state="暂停 · 磁盘空间不足")
        Event.objects.create(asset="VPS", code="SYSTEM", level="系统",
                             message="VPS · 采集预检异常 · 暂停 · 主机校时记录不可用")
        notice = Notice.objects.create(key="ja-event", status="已发送",
                                       text="【提醒】ETH · 价格触达 · <b>123</b>  #4")
        Notice.objects.create(key="ja-report", text="市场摘要 · 北京时间\n采集 · 已停止  最近心跳 暂无 北京时间")
        self.assert_japanese(self.client.get("/alerts/?lang=ja"), "一時停止 · ディスクの空き容量",
                             "送信済み", "市場サマリー · 北京時間", "最終ハートビート",
                             "【お知らせ】ETH · 目標価格に到達 · &lt;b&gt;123&lt;/b&gt;  #4")
        notice.refresh_from_db()
        self.assertTrue(notice.text.startswith("【提醒】"))
        Audit.objects.create(action="管理员登录", detail={"levels": ["紧急", "报告"]})
        self.assert_japanese(self.client.get("/system/"), "管理者のログイン", "通知レベル", "レポート")

    def test_japanese_catalog_and_library(self):
        for key, text in get_tr("zh").items():
            with self.subTest(key=key):
                self.assertTrue(get_tr("ja")[key])
                self.assertNotEqual(text, get_tr("ja")[key])
        for value in _EN:
            with self.subTest(value=value):
                self.assertIn(value, _JA)
                if value != "警告":  # Same spelling in Japanese.
                    self.assertNotEqual(ui(value, "ja"), value)
        response = self.client.get("/knowledge/?lang=ja")
        self.assertContains(response, "簡体字中国語の原文")
        for chapter in response.context["books"]:
            self.assertNotEqual(ui(chapter, "ja"), chapter)
