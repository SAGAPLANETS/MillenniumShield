import hashlib
import json
import os
import tempfile
import uuid
from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.utils.timezone import now
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from millenniumshield.adapters import storage
from millenniumshield.domain.grid import replay
from millenniumshield.services.events import transition
from millenniumshield.services.market import (
    candles,
    inst,
    price_target,
    stamp,
    stress,
    summary,
)
from millenniumshield.web.models import (
    Bar,
    Batch,
    Control,
    Event,
    Job,
    Notice,
    Point,
    Request,
)
from millenniumshield.workers import collector, monitor, research, telegram


class ShieldTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        ctx = override_settings(DATA=self.root)
        ctx.enable()
        self.addCleanup(ctx.disable)
        env = patch.dict(os.environ, MS_PREVIEW="0", MS_BOT_TOKEN="", MS_CHAT_ID="")
        env.start()
        self.addCleanup(env.stop)
        self.c = Control.read()
        self.t = now()
        self.start = stamp(self.t) // 3600000 * 3600000 - 3600000 * 360

    def seed(self, src="history"):
        data = []
        for i in range(360):
            x = D(100 + i % 6)
            data.append(
                Bar(
                    asset=inst("BTC"),
                    basis="TRADE",
                    source=src,
                    interval="1H",
                    ts=self.start + i * 3600000,
                    o=x,
                    h=x + 4,
                    l=x - 4,
                    c=x + 1,
                    volume=80,
                    received=self.t,
                    available=self.t,
                )
            )
        Bar.objects.bulk_create(data)
        return data

    def test_access(self):
        self.assertEqual(self.client.get("/").status_code, 302)
        self.assertEqual(self.client.get("/api/v1/status").status_code, 401)
        self.assertEqual(self.client.post("/api/v1/research/jobs").status_code, 403)
        self.assertEqual(self.client.post("/api/v1/collection/intent").status_code, 403)
        with override_settings(PROD=True), patch.dict(os.environ, MS_PREVIEW="1"):
            self.assertEqual(
                self.client.get("/", HTTP_HOST="localhost").status_code, 302
            )

    def test_auth_and_jobs(self):
        u = get_user_model().objects.create_superuser(
            "owner", password="demo-password-unique"
        )
        d = TOTPDevice.objects.create(user=u, name="test")
        code = f"{totp(d.bin_key):06d}"
        self.assertEqual(
            self.client.post(
                "/login/", {"password": "demo-password-unique", "otp": "invalid"}
            ).status_code,
            200,
        )
        TOTPDevice.objects.filter(pk=d.pk).update(throttling_failure_count=0)
        self.assertEqual(
            self.client.post(
                "/login/", {"password": "demo-password-unique", "otp": code}
            ).status_code,
            302,
        )
        self.assertEqual(self.client.get("/system/").status_code, 200)
        self.seed()
        args = dict(
            asset="BTC",
            kind="score",
            token=uuid.uuid4(),
            days=14,
            qty=2,
            capital=5000,
            leverage=2,
            spacing=1,
        )
        with patch.dict(os.environ, MS_PREVIEW="1"):
            for path in ("/login/", "/logout/", "/api/v1/collection/intent", "/api/v1/research/jobs"):
                self.assertEqual(self.client.post(path, args, HTTP_HOST="localhost").status_code, 403)
            self.assertFalse(Job.objects.exists())
        for _ in range(2):
            self.client.post("/api/v1/research/jobs", args)
        self.assertEqual(Job.objects.count(), 1)
        research.once()
        self.assertEqual(Job.objects.get().status, "完成")
        self.client.post("/logout/")
        self.assertEqual(
            self.client.post(
                "/login/", {"password": "demo-password-unique", "otp": code}
            ).status_code,
            200,
        )

    def test_csrf(self):
        self.assertEqual(
            Client(enforce_csrf_checks=True).post("/login/").status_code, 403
        )

    def test_preview(self):
        self.seed()
        with patch.dict(os.environ, MS_PREVIEW="1"):
            c = Client(HTTP_HOST="localhost")
            for url in (
                "/",
                "/market/",
                "/probability/",
                "/alerts/",
                "/risk/",
                "/system/",
                "/research/",
                "/knowledge/",
            ):
                self.assertEqual(c.get(url).status_code, 200)
            self.assertEqual(c.post("/api/v1/collection/intent").status_code, 403)
            self.assertContains(c.get("/probability/?target=NaN"), "无法计算")
            self.assertEqual(c.get("/?source=x").status_code, 404)

    def test_causal(self):
        self.seed("live-sample")
        Bar.objects.filter(ts=self.start + 359 * 3600000).update(
            available=self.t + timedelta(hours=1)
        )
        self.assertEqual(len(candles("BTC", src="live", n=400)), 359)
        self.assertFalse(summary("BTC", "live")["fresh"])
        with self.assertRaises(ValueError):
            price_target("BTC", "live", 109, 24)

    def test_prob(self):
        self.seed()
        r = price_target("BTC", "history", 110, 24)
        self.assertTrue(0 <= r["prob"] <= 100)
        self.assertFalse(r["adequate"])
        self.assertEqual(Notice.objects.count(), 0)

    def test_stress(self):
        r = stress(
            "BTC",
            dict(
                side="LONG_GRID",
                lower="40000",
                upper="50000",
                price="45000",
                grids=10,
                margin=1,
                lev=2,
                size=10,
            ),
        )
        self.assertTrue(r["summary"]["risk_blocked"])

    @patch("millenniumshield.web.views.verified", return_value=True)
    def test_fractional_grid_job(self, _verified):
        rows = self.seed()
        for row in rows:
            row.pk = None
            row.basis = "MARK"
        Bar.objects.bulk_create(rows)
        url = "/api/v1/research/jobs"
        fields = {
            "kind": "grid", "asset": "BTC", "days": 14,
            "capital": 5000, "leverage": 2, "spacing": 1,
        }
        page = self.client.get("/research/")
        self.assertContains(page, 'step="any"')
        for invalid in ("0", "-0.5", "NaN", "Infinity", "0.00000000001", "100001"):
            self.client.post(url, {**fields, "token": uuid.uuid4(), "qty": invalid})
        self.assertFalse(Job.objects.exists())
        self.client.post(url, {**fields, "token": uuid.uuid4(), "qty": "0.125"})
        self.assertEqual(Job.objects.get().args["qty"], "0.125")
        research.once()
        job = Job.objects.get()
        self.assertEqual(job.status, "完成", job.result)
        self.assertEqual(job.result["每格张数"], "0.125")
        for path in ("先高后低", "先低后高"):
            self.assertGreater(job.result[path]["成交次数"], 0)
            self.assertGreater(job.result[path]["手续费"], 0)

    def test_grid_half_fill_is_fractional(self):
        rows = [Bar(ts=0, o=D(100), h=D(100), l=D(99), c=D(99))]
        for asset in ("BTC", "ETH"):
            for qty in (D("0.0000000001"), D("0.01"), D("0.1"), D("0.5"), 1, 2):
                result = replay(inst(asset), rows, rows, {}, 5000, 2, qty, D(".01"), True)
                self.assertEqual(result["成交次数"], 1)
                self.assertEqual(result["期末张数"], float(D(qty) / 2))

    def test_grid_boundaries(self):
        rows = self.seed()
        with self.assertRaises(ValueError):
            replay(inst("BTC"), rows, rows[1:], {}, 5000, 2, 2, D(".02"), False)
        # Hold underwater inventory across at least one settlement.
        for r in rows[1:]:
            r.o = r.c = D(93)
            r.h = D(94)
            r.l = D(92)
        for high in (True, False):
            r = replay(inst("BTC"), rows, rows, {}, 5000, 2, 2, D(".02"), high)
            self.assertTrue(r["资金费缺失次数"] > 0)
            self.assertTrue(r["手续费"] > 0)
            self.assertEqual(
                replay(inst("BTC"), rows, rows, {}, 1, 1, 200, D(".02"), high)[
                    "成交次数"
                ],
                0,
            )

    def test_no_network(self):
        with patch.object(collector.httpx, "get") as get:
            collector.once()
            self.c.enabled = True
            self.c.save()
            with self.assertRaises(ValueError):
                collector.once()
            get.assert_not_called()

    def test_daily_budget_and_stop(self):
        day = self.t.date().isoformat()
        self.c.enabled = True
        self.c.save()
        with patch.object(collector, "CAP", 1):
            collector.reserve("BTC/TRADE", 0, day)
            with self.assertRaises(ValueError):
                collector.reserve("BTC/TRADE", 0, day)
        self.c.enabled = False
        self.c.epoch = 1
        self.c.save()
        for epoch in (0, 1):
            with self.assertRaises(ValueError):
                collector.reserve("BTC/TRADE", epoch, day)
        self.assertEqual(Request.objects.count(), 1)

    @override_settings(PROD=True)
    @patch.dict(os.environ, MS_PUBLIC_OKX="1")
    def test_ingestion(self):
        self.c.enabled = True
        self.c.save()
        day = self.t.date().isoformat()
        data = dict(
            code="0",
            data=[dict(instId=inst("BTC"), last="1234.56", ts=str(stamp(self.t)))],
        )
        response = Mock(content=json.dumps(data).encode())
        response.json.return_value = data
        with patch.object(collector.httpx, "get", return_value=response):
            collector.request_one("BTC", "TRADE", 0, day)
            self.assertEqual(Point.objects.get().value, D("1234.56"))
            data["data"][0]["ts"] = stamp(self.t) + 99999999
            with self.assertRaises(ValueError):
                collector.request_one("BTC", "TRADE", 0, day)
            self.assertEqual(Point.objects.count(), 1)
            self.assertEqual(Request.objects.count(), 2)

    def test_revisions(self):
        q = Request.objects.create(day=self.t.date().isoformat(), route="BTC/1H")
        row = [self.start, "100", "105", "98", "102", "1", "0", "0", "1"]
        for _ in range(2):
            collector.ingest(q, "BTC", "1H", [row], self.t)
        self.assertEqual(Bar.objects.count(), 1)
        row[4] = "104"
        collector.ingest(q, "BTC", "1H", [row], self.t)
        self.assertEqual(Bar.objects.count(), 2)
        self.assertEqual(candles("BTC", src="live")[0].c, 104)

    def test_archive(self):
        day = (self.t - timedelta(days=1)).date().isoformat()
        b = Batch.objects.create(day=day)
        req = Request.objects.create(day=day, route="BTC/TRADE")
        with self.assertRaises(ValueError):
            storage.seal(day)
        b.refresh_from_db()
        self.assertEqual(b.state, "待核验")
        folder = storage.raw(day)
        folder.mkdir(parents=True)
        (folder / f"{req.id}.json").write_bytes(b"abc")
        req.outcome = "ok"
        req.digest = hashlib.sha256(b"abc").hexdigest()
        req.save()
        storage.seal(day)
        storage.seal(day)
        b.refresh_from_db()
        self.assertEqual(b.state, "已封存")
        (self.root / "archives" / f"{day}.zip").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            storage.seal(day)

    def test_replay_and_recovery(self):
        def change(state, live=True):
            transition("BTC", "GAP", state, "系统", "测试", live=live)

        change(True, False)
        self.assertFalse(Notice.objects.exists())
        change(True)
        change(True)
        change(None)
        self.assertEqual(Notice.objects.count(), 1)
        change(False)
        change(False)
        self.assertEqual(Event.objects.count(), 1)
        self.assertEqual(Notice.objects.count(), 2)
        self.assertFalse(Event.objects.filter(ended=None).exists())

    def test_dispatch(self):
        item = Notice.objects.create(key="test", text="测试")
        with patch.object(telegram, "api", side_effect=RuntimeError) as api:
            telegram.dispatch(item, 123)
            telegram.dispatch(item, 123)
            api.assert_called_once()
        self.assertEqual(Notice.objects.get().status, "结果未知")

    def test_bot_privacy(self):
        for i, peer in enumerate(
            [("group", 123), ("private", 456), ("private", 123), ("private", 123)], 1
        ):
            u = {
                "update_id": min(3, i),
                "message": {
                    "chat": {"type": peer[0], "id": peer[1]},
                    "from": {"id": peer[1]},
                    "text": "/status",
                    "date": self.t.timestamp(),
                },
            }
            telegram.receive(u, 123)
        self.assertEqual(Notice.objects.count(), 1)
        self.assertIn("/price", telegram.query("/start_capture"))
        self.assertFalse(Control.read().enabled)

    def test_stopped_and_stale(self):
        self.seed()
        self.assertIn("暂停实时分析", telegram.query("/prob BTC 110 24h"))
        monitor.once()
        self.assertFalse(Event.objects.exists())
