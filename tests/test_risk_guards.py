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
    intraday_pulse,
    multi_horizon_forecast,
    plain_verdict,
    shield_posture,
    stamp,
    structural_calendar_windows,
)
from millenniumshield.web.i18n import LANGUAGES, get_tr
from millenniumshield.web.models import Bar, Point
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

        # Case 3: half-hour CPI/PCE release (:30) must NOT mix straddling bar into pre-event baseline
        half_hour_dt = datetime(2026, 5, 12, 18, 30, tzinfo=UTC)
        half_clock = half_hour_dt + timedelta(hours=2, minutes=30)
        self._seed_event_bars(datetime(2026, 5, 12, 18, 0, tzinfo=UTC), broke_low=False)
        # Drop the 18:00-19:00 straddling bar's low to 1530 (post-event dip) while keeping pre-18:00 low at 1550
        Bar.objects.filter(ts=stamp(datetime(2026, 5, 12, 18, 0, tzinfo=UTC))).update(l=Decimal("1530.00"))
        half_forecast = multi_horizon_forecast(
            "ETH", "history", {"stance": "RANGE_NEUTRAL"}, [], at=half_clock,
            recent_events=[dict(kind="美国消费者价格指数", at=half_hour_dt, hours_ago=2.5)],
        )
        # Because the 18:00-19:00 bar closed AFTER 18:30, its 1530 low is post-event (< 1550 pre-low) -> NOT rebound!
        self.assertIsNone(half_forecast["short"]["post_event_rebound"])

    def test_plain_verdict_surfaces_ma_and_redlines(self):
        seed_weather("1H", 73, noise=0.003)
        seed_weather("1D", 31, direction=1)
        posture = shield_posture(
            {"trend": "偏强", "code": "R2", "change": 2.1, "fresh": True},
            {"pos_24h_pct": 95.0, "basis_bps": -4.2, "funding_bps": 0.3, "basis_warn": False},
            [dict(code="HOLIDAY_THIN_BOOK", kind="欧美假期薄盘窗口", category="structural", active=True, hours=0.0)],
        )
        forecast = multi_horizon_forecast("ETH", "history", posture, [
            dict(code="HOLIDAY_THIN_BOOK", kind="欧美假期薄盘窗口", category="structural", active=True, hours=0.0),
        ])
        v = plain_verdict(
            {"trend": "偏强"},
            {"pos_24h_pct": 95.0, "basis_bps": -4.2, "funding_bps": 0.3},
            posture,
            forecast,
        )
        self.assertEqual(v["headline"], "verdict_squeeze_warn")
        self.assertEqual(v["tone"], "warn")
        bullet_keys = [k for k, _ in v["bullets"]]
        self.assertIn("vb_ma_up", bullet_keys)
        self.assertIn("vb_squeeze", bullet_keys)
        redline_keys = [k for k, _ in v["redlines"]]
        self.assertIn("vr_no_tight_short", redline_keys)

    def test_structure_pulse_volume_spike_and_downward_breakout(self):
        Bar.objects.all().delete()
        start = datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
        rows = []
        for i in range(60):
            ts = stamp(start + timedelta(hours=i))
            if i < 56:
                # Consolidation range 1582..1630 with volume 100
                o, h, l, c, vol = Decimal("1605"), Decimal("1630"), Decimal("1582"), Decimal("1610"), Decimal("100")
            elif i < 59:
                o, h, l, c, vol = Decimal("1605"), Decimal("1612"), Decimal("1570"), Decimal("1575"), Decimal("120")
            else:
                # 7x volume downward breakout to 1549
                o, h, l, c, vol = Decimal("1575"), Decimal("1578"), Decimal("1549"), Decimal("1554"), Decimal("840")
            rows.append(Bar(
                asset="ETH-USDT-SWAP", interval="1H", source="history",
                ts=ts, volume=vol, o=o, h=h, l=l, c=c,
            ))
        Bar.objects.bulk_create(rows)
        clock = start + timedelta(hours=60)
        forecast = multi_horizon_forecast("ETH", "history", {"stance": "CONFLICT_WAIT"}, [], at=clock)
        pulse = forecast["pulse"]
        self.assertIsNotNone(pulse)
        self.assertEqual(pulse["breakout"], "down")
        self.assertEqual(pulse["pace_1_4h"], "pace_dn_vol")
        self.assertIsNotNone(pulse["volume_spike"])
        self.assertGreaterEqual(pulse["volume_spike"]["ratio_prev"], 6.5)
        self.assertGreater(pulse["pos_4h_ago_pct"], pulse["pos_now_pct"])
        level_keys = [k for k, _ in pulse["levels"]]
        self.assertEqual(level_keys, ["lv_low_watch", "lv_box_low", "lv_box_high"])
        verdict = plain_verdict({"trend": "偏弱"}, {"pos_24h_pct": 6.0}, {"stance": "CONFLICT_WAIT"}, forecast)
        bullet_keys = [k for k, _ in verdict["bullets"]]
        self.assertIn("vb_vol_spike_down", bullet_keys)
        # 7x downward volume spike must trigger hard veto (ah_veto_shock) + explicit invalidation line!
        self.assertEqual(verdict["action_key"], "ah_veto_shock")
        self.assertIsNotNone(verdict["invalidation"])
        self.assertEqual(verdict["invalidation"][0], "inv_down")

    def test_five_gate_action_posture_strict_veto_and_allow(self):
        # 1. Bearish trend + low position / short crowding -> ah_no_chase_short
        v_low = plain_verdict(
            {"trend": "偏弱"},
            {"pos_24h_pct": 12.0, "funding_bps": -0.3},
            {"stance": "CONFLICT_WAIT", "trend_signal": "bearish", "position_zone": "low", "sentiment": "short_crowded"},
            {"short": {}, "long": {"weather": "overcast_down"}, "pulse": {"breakout": "down", "levels": [("lv_box_low", 1582.0)]}},
        )
        self.assertEqual(v_low["action_key"], "ah_no_chase_short")
        # 2. Bullish 5-gate all satisfied -> ah_follow_bull
        v_bull = plain_verdict(
            {"trend": "偏强"},
            {"pos_24h_pct": 48.0, "funding_bps": 0.4},
            {"stance": "BULLISH_ALIGN", "trend_signal": "bullish", "position_zone": "mid", "sentiment": "balanced"},
            {"short": {}, "long": {"weather": "sunny_up"}, "pulse": {"breakout": "range", "levels": [("lv_range_low", 1550.0), ("lv_range_high", 1630.0)]}},
        )
        self.assertEqual(v_bull["action_key"], "ah_follow_bull")
        self.assertEqual(v_bull["invalidation"][0], "inv_range_bull")
        # 3. Same bullish setup BUT anomaly thin-book window active -> vetoed to ah_thin_wait!
        v_veto = plain_verdict(
            {"trend": "偏强"},
            {"pos_24h_pct": 48.0, "funding_bps": 0.4},
            {"stance": "BULLISH_ALIGN", "trend_signal": "bullish", "position_zone": "mid", "sentiment": "balanced", "anomaly_window": True},
            {"short": {"anomaly_window": True}, "long": {"weather": "sunny_up"}, "pulse": {"breakout": "range", "levels": [("lv_range_low", 1550.0), ("lv_range_high", 1630.0)]}},
        )
        self.assertEqual(v_veto["action_key"], "ah_thin_wait")

    def test_intraday_15m_pulse_funding_delta_and_countdown(self):
        Bar.objects.filter(interval="15m").delete()
        Point.objects.all().delete()
        # 2027-01-01 23:53 UTC (= 2027-01-02 07:53 BJT): 7m to both 4H and 1D close!
        clock = datetime(2027, 1, 1, 23, 53, tzinfo=UTC)
        start = datetime(2027, 1, 1, 22, 45, tzinfo=UTC)
        # 4 closed 15m bars: bar 1 probes low 1541.8 on 3x volume, bar 3 rebounds to 1550.8 on low volume
        bars15 = [
            (Decimal("1562"), Decimal("1563"), Decimal("1550"), Decimal("1552"), Decimal("75")),
            (Decimal("1552"), Decimal("1558"), Decimal("1541.8"), Decimal("1545.2"), Decimal("180")),
            (Decimal("1545.2"), Decimal("1549.8"), Decimal("1542"), Decimal("1549.8"), Decimal("80")),
            (Decimal("1549.8"), Decimal("1551.6"), Decimal("1545.3"), Decimal("1550.8"), Decimal("35")),
        ]
        Bar.objects.bulk_create([
            Bar(
                asset="ETH-USDT-SWAP", interval="15m", source="history",
                ts=stamp(start + timedelta(minutes=15 * i)),
                o=o, h=h, l=l, c=c, volume=v,
            )
            for i, (o, h, l, c, v) in enumerate(bars15)
        ])
        # Funding point 1h ago was -0.25 bps (-0.000025), now -0.39 bps -> shorts piling!
        Point.objects.create(
            asset="ETH-USDT-SWAP", kind="PREDICTED_FUNDING", source="history",
            ts=stamp(clock - timedelta(minutes=65)), value=Decimal("-0.000025"),
        )
        ip = intraday_pulse("ETH", "history", clock, {"funding_bps": -0.39}, cutoff=stamp(clock))
        self.assertEqual(ip["mins_4h"], 7)
        self.assertEqual(ip["mins_1d"], 7)
        self.assertTrue(ip["countdown_urgent"])
        self.assertIsNotNone(ip["turn"])
        self.assertEqual(ip["turn"]["key"], "ip_probe_low")
        self.assertAlmostEqual(ip["funding_delta_bps"], -0.14, places=3)
        self.assertIsNotNone(ip["funding_shift"])
        self.assertEqual(ip["funding_shift"]["key"], "ip_fund_shorts")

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
                            self.assertIn("verdict-banner", html)
                            self.assertIn(tr["verdict_redline_title"], html)
                            self.assertIn(tr["ah_title"], html)
                            self.assertIn(tr["pulse_levels_title"], html)
                            self.assertIn("dot-prev", html)
                        else:
                            self.assertIn(tr["draft_guard_anomaly"], html)
                            self.assertIn("verdict-inline", html)
                        clean = re.sub(r'<a lang="[^"]+"[^>]*>.*?</a>', "", html)
                        text = strip_tags(clean)
                        if lang == "en":
                            self.assertNotRegex(text, r"[\u3040-\u30ff\u3400-\u9fff]")
                        if lang == "zh-Hant":
                            self.assertNotRegex(text, r"[总览权线动录启险态场费价间数势设盘资压验预测]")
