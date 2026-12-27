"""Phase 1 Cockpit UI & Analytics tests (strip, overlays, multi-horizon, race, job visuals)."""

import json
import os
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from millenniumshield.services.market import (
    MS,
    cockpit_metrics,
    dual_barrier_race,
    multi_horizon_targets,
    stamp,
)
from millenniumshield.web.models import Bar, Control, Dataset, Job, Point


def _seed_bars(asset="ETH-USDT-SWAP", count=200, base=1500.0):
    Dataset.objects.get_or_create(
        name="history", defaults={"digest": "h" * 64, "evidence": "test"}
    )
    start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    bars = []
    for i in range(count):
        ts = stamp(start + timedelta(hours=i))
        # Deterministic oscillating wave around base so both up and down barriers get hit
        offset = ((i % 16) - 8) * 6.0
        o = Decimal(f"{base + offset:.2f}")
        h = o + Decimal("14.00")
        l = o - Decimal("14.00")
        c = o + (Decimal("5.00") if i % 2 == 0 else Decimal("-5.00"))
        bars.append(
            Bar(
                asset=asset,
                interval="1H",
                basis="TRADE",
                source="history",
                ts=ts,
                o=o,
                h=h,
                l=l,
                c=c,
                volume=Decimal("1200"),
            )
        )
        bars.append(
            Bar(
                asset=asset,
                interval="1H",
                basis="MARK",
                source="history",
                ts=ts,
                o=o,
                h=h,
                l=l,
                c=c - Decimal("2.50"),
                volume=Decimal("0"),
            )
        )
    Bar.objects.bulk_create(bars)
    return stamp(start + timedelta(hours=count))


class CockpitUITests(TestCase):
    def setUp(self):
        self.cutoff = _seed_bars("ETH-USDT-SWAP", count=220, base=1500.0)
        _seed_bars("BTC-USDT-SWAP", count=220, base=48000.0)
        self.env = patch.dict(os.environ, {"MS_PREVIEW": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_cockpit_metrics_full_and_fallback(self):
        # 1. With TRADE/MARK/FUNDING/OI/US10Y points
        Point.objects.create(
            asset="ETH-USDT-SWAP",
            kind="TRADE",
            source="history",
            ts=self.cutoff - 60000,
            value=Decimal("1520.0"),
        )
        Point.objects.create(
            asset="ETH-USDT-SWAP",
            kind="MARK",
            source="history",
            ts=self.cutoff - 60000,
            value=Decimal("1517.0"),
        )
        Point.objects.create(
            asset="ETH-USDT-SWAP",
            kind="SETTLED_FUNDING",
            source="history",
            ts=self.cutoff - 60000,
            value=Decimal("0.00012"),
        )
        Point.objects.create(
            asset="ETH-USDT-SWAP",
            kind="OI",
            source="history",
            ts=self.cutoff - 60000,
            value=Decimal("250000"),
        )
        Point.objects.create(
            asset="US10Y",
            kind="YIELD",
            source="history",
            ts=self.cutoff - 3600000,
            value=Decimal("5.02"),
        )
        m_low = {"high": 1600.0, "low": 1500.0, "price": 1510.0}
        res = cockpit_metrics("ETH", "history", m_low, self.cutoff)
        self.assertAlmostEqual(res["basis_bps"], 19.78, places=2)
        self.assertTrue(res["basis_warn"])
        self.assertAlmostEqual(res["funding_bps"], 1.2, places=3)
        self.assertEqual(res["oi_value"], "250,000")
        self.assertAlmostEqual(res["range_24h_pct"], 6.67, places=2)
        self.assertAlmostEqual(res["pos_24h_pct"], 10.0, places=1)
        self.assertEqual(res["pos_label"], "低位区间")
        self.assertEqual(res["us10y"]["value"], 5.02)

        # 2. High-zone label & bar-based MARK fallback when points absent
        Point.objects.all().delete()
        m_high = {"high": 1600.0, "low": 1500.0, "price": 1590.0}
        res2 = cockpit_metrics("ETH", "history", m_high, self.cutoff)
        self.assertIsNotNone(res2["basis_bps"])  # fallback to aligned 1H TRADE vs MARK bars
        self.assertIsNone(res2["funding_bps"])
        self.assertIsNone(res2["oi_value"])
        self.assertIsNone(res2["us10y"])
        self.assertEqual(res2["pos_label"], "高位区间")
        flat = cockpit_metrics("ETH", "history", dict(high=10, low=10, price=10), self.cutoff)
        self.assertEqual((flat["range_24h_pct"], flat["pos_24h_pct"]), (0, 50))

    def test_overview_and_market_render_strip_and_overlays(self):
        c = Control.read()
        c.options = {"target_ETH": "1620"}
        c.save(update_fields=["options"])
        for path in ("/?asset=ETH&source=history", "/market/?asset=ETH&source=history"):
            resp = self.client.get(path, REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
            self.assertEqual(resp.status_code, 200)
            html = resp.content.decode("utf-8")
            self.assertIn("cockpit-strip", html)
            self.assertIn('id="overlays"', html)
            m = re.search(r'<script id="overlays" type="application/json">(.*?)</script>', html)
            self.assertIsNotNone(m)
            ov = json.loads(m.group(1))
            self.assertEqual(ov["target_price"], 1620.0)
            self.assertGreater(ov["high_24h"], ov["low_24h"])

        # Only the last six closed 4H bars belong to the day.
        bars = Bar.objects.filter(asset="ETH-USDT-SWAP", basis="TRADE")
        times = [self.cutoff - i * MS["4H"] for i in range(1, 8)]
        bars.filter(ts__in=times).update(interval="4H", h=1600, l=1400)
        bars.filter(ts=times[-1]).update(h=1800, l=1200)
        url = "/market/?asset=ETH&source=history&interval=4H"
        resp = self.client.get(url, HTTP_HOST="127.0.0.1")
        self.assertEqual(resp.context["overlays"]["high_24h"], 1600)
        self.assertEqual(resp.context["cockpit"]["range_24h_pct"], 14.29)
        bars.filter(ts=times[2]).delete()
        resp = self.client.get(url, HTTP_HOST="127.0.0.1")
        self.assertIsNone(resp.context["overlays"]["low_24h"])
        self.assertIsNone(resp.context["cockpit"]["pos_24h_pct"])

    def test_multi_horizon_and_dual_barrier_race(self):
        # Straddling barriers around current price (~1520)
        hor = multi_horizon_targets("ETH", "history", 1560.0)
        self.assertEqual([x["label"] for x in hor], ["24H", "72H", "7D"])
        for item in hor:
            self.assertGreaterEqual(item["prob"], 0.0)
            self.assertLessEqual(item["prob"], 100.0)

        race = dual_barrier_race("ETH", "history", 1560.0, 1460.0, 24)
        self.assertNotIn("error", race)
        self.assertGreater(race["windows"], 100)
        total = (
            race["first_a_pct"]
            + race["first_b_pct"]
            + race["neither_pct"]
            + race["same_bar_pct"]
        )
        self.assertAlmostEqual(total, 100.0, delta=0.1)

        # Same-side barriers must return a clean validation message
        bad = dual_barrier_race("ETH", "history", 1600.0, 1650.0, 24)
        self.assertIn("error", bad)

        # Probability page renders both multi-horizon & race sections
        resp = self.client.get(
            "/probability/?asset=ETH&source=history&target=1560&alt_target=1460&hours=24",
            REMOTE_ADDR="127.0.0.1",
            HTTP_HOST="127.0.0.1",
        )
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertIn("多期限触达对照", html)
        self.assertIn("上下双边先触赛跑", html)
        self.assertIn("race-bar", html)

    def test_research_page_visual_cards_and_equity_chart(self):
        j_grid = Job.objects.create(
            token="test-cockpit-grid-1",
            kind="grid",
            status="完成",
            args={"asset": "ETH", "qty": "0.125"},
            result={
                "先高后低": {
                    "状态": "模拟完成",
                    "期末权益": 5120.5,
                    "已实现": 140.2,
                    "最大回撤百分比": 3.5,
                    "手续费": 4.2,
                    "资金费": -1.1,
                    "成交次数": 18,
                    "期末张数": 0.125,
                    "权益抽样": [5000.0, 5040.0, 5090.0, 5120.5],
                },
                "先低后高": {
                    "状态": "模拟完成",
                    "期末权益": 5088.0,
                    "已实现": 110.0,
                    "最大回撤百分比": 4.1,
                    "手续费": 3.8,
                    "资金费": -0.9,
                    "成交次数": 16,
                    "期末张数": 0.0,
                    "权益抽样": [5000.0, 4980.0, 5050.0, 5088.0],
                },
            },
        )
        Job.objects.create(
            token="test-cockpit-score-2",
            kind="score",
            status="完成",
            args={"asset": "BTC"},
            result={"有效窗口": 12, "Brier": 0.21, "相对基准技能": 0.16},
        )
        resp = self.client.get("/research/", REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode("utf-8")
        self.assertIn("job-paths", html)
        self.assertIn(f'id="job-chart-{j_grid.pk}"', html)
        self.assertIn("job-kpis", html)
        self.assertIn("查看原始 JSON", html)
        j_grid.result["先高后低"]["权益抽样"] = None
        j_grid.result["先低后高"]["状态"] = "</script><b>unsafe</b>"
        j_grid.save(update_fields=["result"])
        resp = self.client.get("/research/", HTTP_HOST="127.0.0.1")
        self.assertContains(resp, "&lt;b&gt;unsafe&lt;/b&gt;")
        self.assertNotContains(resp, "<b>unsafe</b>")
