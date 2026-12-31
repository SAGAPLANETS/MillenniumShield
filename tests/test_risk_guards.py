"""Tests for non-data calendar windows, spot-led squeeze guard, and post-event rebound risk."""

import json
import os
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.utils.html import strip_tags

from millenniumshield.services.market import (
    MS,
    grid_drafts,
    multi_horizon_forecast,
    shield_posture,
    stamp,
    structural_calendar_windows,
)
from millenniumshield.web.i18n import LANGUAGES, get_tr
from millenniumshield.web.models import Bar
from millenniumshield.web.views import recent_macro_events, upcoming_events
from tests.test_market_weather import END, seed_weather


class StructuralCalendarWindowTests(SimpleTestCase):
    def test_options_expiry_window_last_friday(self):
        # Nov 2026 last Friday is Nov 27 at 08:00 UTC.
        windows = structural_calendar_windows(datetime(2026, 11, 26, 0, 0, tzinfo=UTC))
        codes = {w["code"]: w for w in windows}
        self.assertIn("OPTIONS_EXPIRY", codes)
        self.assertAlmostEqual(codes["OPTIONS_EXPIRY"]["hours"], 32.0, places=2)
        self.assertFalse(codes["OPTIONS_EXPIRY"]["active"])
        # Active during settlement window (1h after 08:00 UTC)
        active_windows = structural_calendar_windows(datetime(2026, 11, 27, 9, 0, tzinfo=UTC))
        active_codes = {w["code"]: w for w in active_windows}
        self.assertIn("OPTIONS_EXPIRY", active_codes)
        self.assertTrue(active_codes["OPTIONS_EXPIRY"]["active"])

    def test_holiday_and_quarter_end_windows(self):
        # Dec 31 00:05 UTC: New Year thin-book active + Year-end close approaching within 24h.
        windows = structural_calendar_windows(datetime(2026, 12, 31, 0, 5, tzinfo=UTC))
        codes = {w["code"]: w for w in windows}
        self.assertIn("HOLIDAY_THIN_BOOK", codes)
        self.assertTrue(codes["HOLIDAY_THIN_BOOK"]["active"])
        self.assertIn("QUARTER_END_CLOSE", codes)
        self.assertFalse(codes["QUARTER_END_CLOSE"]["active"])
        # Dec 31 20:00 UTC: both active
        late = {w["code"]: w for w in structural_calendar_windows(datetime(2026, 12, 31, 20, 0, tzinfo=UTC))}
        self.assertTrue(late["QUARTER_END_CLOSE"]["active"])
        # Christmas Dec 25 active
        xmas = {w["code"]: w for w in structural_calendar_windows(datetime(2026, 12, 25, 12, 0, tzinfo=UTC))}
        self.assertIn("HOLIDAY_THIN_BOOK", xmas)
        self.assertTrue(xmas["HOLIDAY_THIN_BOOK"]["active"])
        # Calm mid-month Tuesday (May 12, 2026): zero structural anomaly windows
        self.assertEqual(structural_calendar_windows(datetime(2026, 5, 12, 12, 0, tzinfo=UTC)), [])


class SpotSqueezeAndDraftGuardTests(TestCase):
    def setUp(self):
        seed_weather("1H", 73, noise=0.003)
        seed_weather("1D", 31)

    def test_spot_squeeze_detection_in_posture(self):
        posture = shield_posture(
            {"trend": "偏强", "code": "R2", "change": 1.8, "fresh": True},
            {"pos_24h_pct": 60, "basis_bps": -4.4, "funding_bps": 0.2, "basis_warn": False},
            [],
        )
        self.assertTrue(posture["spot_squeeze"])
        self.assertEqual(posture["sentiment"], "spot_squeeze")
        self.assertIn("spot_squeeze_guard", posture["reasons"])

        # Negative trend with no positive 24h change must NOT trigger spot_squeeze
        bear = shield_posture(
            {"trend": "偏弱", "code": "R2", "change": -1.2, "fresh": True},
            {"pos_24h_pct": 40, "basis_bps": -5.0, "funding_bps": 0.1, "basis_warn": False},
            [],
        )
        self.assertFalse(bear["spot_squeeze"])
        self.assertEqual(bear["sentiment"], "balanced")

    def test_anomaly_window_widens_short_drafts_and_lowers_leverage(self):
        calm_posture = {"stance": "BULLISH_ALIGN", "spot_squeeze": False}
        calm_forecast = multi_horizon_forecast("ETH", "history", calm_posture, [])
        calm_drafts = grid_drafts("ETH", "history", calm_forecast)

        structural = [dict(code="HOLIDAY_THIN_BOOK", kind="欧美假期薄盘窗口", category="structural", active=True, hours=0.0)]
        anom_forecast = multi_horizon_forecast("ETH", "history", calm_posture, structural)
        self.assertTrue(anom_forecast["short"]["anomaly_window"])
        anom_drafts = grid_drafts("ETH", "history", anom_forecast)

        # Short drafts widened ~1.25x and leverage reduced 1 notch (3->2, 2->1)
        self.assertAlmostEqual(
            anom_drafts["short"][0]["width_pct"] / calm_drafts["short"][0]["width_pct"],
            1.25,
            delta=0.03,
        )
        self.assertEqual(
            [d["leverage"] for d in anom_drafts["short"]],
            [2, 1],
        )
        # Long drafts remain untouched
        self.assertEqual(anom_drafts["long"], calm_drafts["long"])

    def test_spot_squeeze_prevents_narrow_top_short_drafts(self):
        bear_squeeze = {"stance": "BEARISH_ALIGN", "spot_squeeze": True}
        forecast = multi_horizon_forecast("ETH", "history", bear_squeeze, [])
        drafts = grid_drafts("ETH", "history", forecast)
        # Downgraded from short to neutral, leverage capped <= 2, upper band widened above lower distance
        reg = drafts["short"][0]
        self.assertEqual(reg["direction"], "neutral")
        self.assertLessEqual(reg["leverage"], 2)
        price = forecast["price"]
        self.assertGreater(reg["upper"] - price, price - reg["lower"])


class PostEventReboundAndI18nTests(TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(self.settings(DATA=self.data))
        self.enterContext(patch.dict(os.environ, MS_PREVIEW="1"))
        self.client.defaults["HTTP_HOST"] = "127.0.0.1"

    def _seed_event_bars(self, event_dt, broke_low=False):
        Bar.objects.all().delete()
        start = event_dt - timedelta(hours=68)
        rows = []
        for i in range(71):
            ts = stamp(start + timedelta(hours=i))
            if i < 68:
                # Pre-event range 1550..1600 (midpoint 1575)
                close = Decimal("1570.00") if i % 2 == 0 else Decimal("1580.00")
                low = Decimal("1550.00")
                high = Decimal("1600.00")
            else:
                # Post-event 3 closed bars
                low = Decimal("1540.00") if broke_low else Decimal("1555.00")
                high = Decimal("1598.00")
                close = Decimal("1592.00")
            rows.append(Bar(
                asset="ETH-USDT-SWAP", interval="1H", source="history",
                ts=ts, volume=10, o=close, h=high, l=low, c=close,
            ))
        Bar.objects.bulk_create(rows)

    def test_post_event_rebound_detection(self):
        event_dt = datetime(2026, 5, 12, 18, 0, tzinfo=UTC)
        clock = event_dt + timedelta(hours=3)
        (self.data / "calendar.json").write_text(json.dumps([
            {"event_id": "fomc1", "event_type": "美联储利率决议", "scheduled_at_utc": event_dt.isoformat()},
        ]))
        recent = recent_macro_events(clock)
        self.assertEqual(len(recent), 1)

        # Case 1: did not break pre-event 12h low and reclaimed midpoint -> flagged
        self._seed_event_bars(event_dt, broke_low=False)
        forecast = multi_horizon_forecast(
            "ETH", "history", {"stance": "RANGE_NEUTRAL"}, [], at=clock, recent_events=recent,
        )
        self.assertIsNotNone(forecast["short"]["post_event_rebound"])
        self.assertEqual(forecast["short"]["post_event_rebound"]["kind"], "美联储利率决议")

        # Case 2: broke below pre-event 12h low -> NOT flagged
        self._seed_event_bars(event_dt, broke_low=True)
        forecast2 = multi_horizon_forecast(
            "ETH", "history", {"stance": "RANGE_NEUTRAL"}, [], at=clock, recent_events=recent,
        )
        self.assertIsNone(forecast2["short"]["post_event_rebound"])

    def test_all_four_languages_render_guards_cleanly(self):
        event_dt = datetime(2026, 12, 31, 0, 0, tzinfo=UTC) - timedelta(hours=2)
        clock = datetime(2026, 12, 31, 0, 30, tzinfo=UTC)
        (self.data / "calendar.json").write_text(json.dumps([
            {"event_id": "fomc-recent", "event_type": "FOMC", "scheduled_at_utc": event_dt.isoformat()},
            {"event_id": "cpi-soon", "event_type": "美国消费者价格指数",
             "scheduled_at_utc": (clock + timedelta(hours=30)).isoformat()},
        ]))
        self._seed_event_bars(event_dt, broke_low=False)
        # Also seed 1D bars before clock for long-term panel
        seed_weather("1D", 31)
        with patch("millenniumshield.web.views.now", return_value=clock), \
             patch("millenniumshield.services.market.cockpit_metrics", return_value={
                 "basis_bps": -4.5, "basis_warn": False, "funding_bps": 0.2,
                 "oi_value": "100,000", "range_24h_pct": 3.2, "pos_24h_pct": 62.0,
                 "pos_label": "中位区间", "us10y": None,
             }):
            for lang in LANGUAGES:
                tr = get_tr(lang)
                for path in ("/", "/risk/"):
                    with self.subTest(lang=lang, path=path):
                        resp = self.client.get(path, {"asset": "ETH", "source": "history", "lang": lang})
                        self.assertEqual(resp.status_code, 200)
                        html = resp.content.decode()
                        if path == "/":
                            self.assertIn(tr["cal_structural"], html)
                            self.assertIn(tr["cal_macro"], html)
                            self.assertIn(tr["guard_post_event_rebound"], html)
                            self.assertIn(tr["guard_anomaly_short"], html)
                        else:
                            self.assertIn(tr["draft_guard_anomaly"], html)
                        clean = re.sub(r'<a lang="[^"]+"[^>]*>.*?</a>', "", html)
                        text = strip_tags(clean)
                        if lang == "en":
                            self.assertNotRegex(text, r"[\u3040-\u30ff\u3400-\u9fff]")
                        if lang == "zh-Hant":
                            self.assertNotRegex(text, r"[总览权线动录启险态场费价间数势设盘资压验预测]")
