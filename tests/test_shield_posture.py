import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from millenniumshield.services.market import shield_posture
from millenniumshield.web.i18n import LANGUAGES, get_tr
from tests.test_cockpit_ui import _seed_bars


class PostureRules(SimpleTestCase):
    def classify(self, trend="偏强", code="R2", hours=(), **metrics):
        cockpit = {"pos_24h_pct": 50, "basis_bps": 0, "funding_bps": 0, "basis_warn": False}
        result = shield_posture(
            {"trend": trend, "code": code, "fresh": True},
            {**cockpit, **metrics},
            [{"hours": h} for h in hours],
        )
        self.assertIn(len(result["reasons"]), (2, 3))
        keys = [result[k] for k in ("stance", "trend_signal", "position_zone", "sentiment", "risk_flag")]
        for key in keys + result["reasons"]:
            for lang in LANGUAGES:
                self.assertTrue(get_tr(lang)["posture_" + key])
        return result

    def test_defensive_overrides_direction_and_conflicts(self):
        for args, reason in [
            ({"code": "R4"}, "shock"),
            ({"basis_warn": True}, "basis_alert"),
            ({"hours": (48, 24)}, "event_near"),
        ]:
            with self.subTest(args=args):
                result = self.classify(pos_24h_pct=95, **args)
                self.assertEqual(result["stance"], "DEFENSIVE")
                self.assertEqual(result["risk_flag"], "elevated")
                self.assertIn(reason, result["reasons"])
        result = self.classify(code="R4", basis_warn=True, hours=(1,))
        self.assertEqual(result["reasons"], ["shock", "basis_alert", "event_near"])

    def test_bullish_and_later_events(self):
        for hours in (24.01, 72):
            result = self.classify(pos_24h_pct=74.9, hours=(hours,))
            self.assertEqual(result["stance"], "BULLISH_ALIGN")
            self.assertEqual(result["trend_signal"], "bullish")
            self.assertEqual(result["position_zone"], "mid")
            self.assertEqual(result["risk_flag"], "elevated")
            self.assertIn("event_later", result["reasons"])

    def test_bearish(self):
        result = self.classify("偏弱", pos_24h_pct=25.1, funding_bps=1.5)
        self.assertEqual(result["stance"], "BEARISH_ALIGN")
        self.assertEqual(result["trend_signal"], "bearish")
        self.assertEqual(result["sentiment"], "long_crowded")
        self.assertEqual(result["risk_flag"], "normal")

    def test_position_conflicts_include_boundaries(self):
        for trend, pos, zone, reason in [
            ("偏弱", 25, "low", "at_bottom"),
            ("偏强", 75, "high", "at_top"),
            ("偏强", None, "unknown", "missing_range"),
        ]:
            with self.subTest(pos=pos):
                result = self.classify(trend, pos_24h_pct=pos)
                self.assertEqual(result["stance"], "CONFLICT_WAIT")
                self.assertEqual(result["position_zone"], zone)
                self.assertIn(reason, result["reasons"])

    def test_crowding_thresholds_and_opposing_extremes(self):
        for trend, funding, basis, sentiment in [
            ("偏弱", -0.2, None, "short_crowded"),
            ("偏弱", None, -10, "short_crowded"),
            ("偏强", 1.5, None, "long_crowded"),
            ("偏强", None, 12, "long_crowded"),
        ]:
            with self.subTest(funding=funding, basis=basis):
                result = self.classify(trend, funding_bps=funding, basis_bps=basis)
                self.assertEqual(result["stance"], "CONFLICT_WAIT")
                self.assertEqual(result["sentiment"], sentiment)
        for trend in ("偏强", "偏弱"):
            result = self.classify(trend, funding_bps=1.5, basis_bps=-10)
            self.assertEqual(result["stance"], "CONFLICT_WAIT")
            self.assertIn("opposing", result["reasons"])

    def test_neutral_and_missing_metrics(self):
        result = self.classify("中性", code="R1", funding_bps=-0.199, basis_bps=11.99)
        self.assertEqual(result["stance"], "RANGE_NEUTRAL")
        self.assertEqual(result["trend_signal"], "neutral")
        self.assertEqual(result["sentiment"], "balanced")
        result = self.classify(funding_bps=None, basis_bps=None)
        self.assertIn("missing_sentiment", result["reasons"])


class PostureOverview(TestCase):
    def setUp(self):
        self.client.defaults["HTTP_HOST"] = "127.0.0.1"
        self.enterContext(self.settings(DATA=Path(self.enterContext(TemporaryDirectory()))))
        self.enterContext(patch.dict(os.environ, MS_PREVIEW="1"))
        _seed_bars()

    def test_translated_panel_and_safety_gates(self):
        with patch("millenniumshield.web.views.upcoming_events", return_value=[{"hours": 12}]):
            for lang, title, stance, reason, abstain in [
                ("zh", "盾牌综合研判", "高危防守", "未来 24 小时内有宏观事件", "弃权"),
                ("zh-Hant", "盾牌綜合研判", "高危防守", "未來 24 小時內有總體經濟事件", "棄權"),
                ("en", "Shield Posture", "Defensive · high risk", "A macro event is due", "No forecast"),
                ("ja", "シールド総合判定", "高リスク・警戒優先", "24時間以内に", "予測見送り"),
            ]:
                with self.subTest(lang=lang):
                    response = self.client.get("/", {"asset": "ETH", "source": "history", "lang": lang})
                    self.assertContains(response, abstain)
                    panel = response.content.decode().split('<section class="posture"', 1)[1].split("</section>")[0]
                    self.assertEqual(panel.count("<dt>"), 4)
                    self.assertIn(panel.count("<li>"), (2, 3))
                    for text in (title, stance, reason, get_tr(lang)["posture_note"],
                                 get_tr(lang)["posture_snapshot"], "AUTO_TRADE=PROHIBITED"):
                        self.assertIn(text, panel)
                    if lang == "en":
                        self.assertNotRegex(panel, r"[\u3400-\u9fff]")
                    if lang != "zh":
                        for key, text in get_tr("zh").items():
                            if key.startswith("posture_") and text != get_tr(lang)[key]:
                                self.assertNotIn(text, panel)

    def test_no_panel_without_prices_or_on_market_page(self):
        self.assertNotContains(self.client.get("/?asset=BTC&source=history"), 'class="posture"')
        self.assertNotContains(self.client.get("/market/?asset=ETH&source=history"), 'class="posture"')
