import os
import re
from datetime import UTC, datetime
from decimal import Decimal
from math import log, sqrt
from pathlib import Path
from statistics import stdev
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import TestCase
from django.utils.html import strip_tags

from millenniumshield.services.market import MS, grid_drafts, multi_horizon_forecast, stamp
from millenniumshield.web.i18n import LANGUAGES, get_tr
from millenniumshield.web.models import Bar
from millenniumshield.web.templatetags.ui import ui


END = stamp(datetime(2025, 7, 1, tzinfo=UTC))


def seed_weather(interval, count, direction=1, noise=0.008, gap=None):
    rows = []
    for i in range(count):
        if i == gap:
            continue
        days = (i - count + 1) * MS[interval] / MS["1D"]
        close = Decimal(str(round(2000 * (1 + direction * days * 0.006 + (-1)**i * noise), 2)))
        rows.append(Bar(
            asset="ETH-USDT-SWAP", interval=interval, source="history",
            ts=END + (i - count) * MS[interval], volume=10,
            o=close, h=close + 12, l=close - 12, c=close,
        ))
    Bar.objects.bulk_create(rows)
    return rows


class WeatherTests(TestCase):
    def setUp(self):
        self.hourly = seed_weather("1H", 73, noise=0.003)

    def forecast(self, stance="BULLISH_ALIGN", events=(), **kwargs):
        return multi_horizon_forecast("ETH", "history", dict(stance=stance, **kwargs), events)

    def test_independent_horizons_and_boxes(self):
        rows = seed_weather("1D", 31)
        result = self.forecast()
        self.assertEqual(result["relation"], "aligned")
        self.assertEqual(result["short"]["weather"], "sunny_up")
        long = result["long"]
        self.assertEqual(long["weather"], "sunny_up")
        self.assertEqual(long["slow_days"], 25)
        for days in (7, 14, 30):
            box = long["boxes"][days]
            lo, hi = min(b.l for b in rows[-days:]), max(b.h for b in rows[-days:])
            self.assertEqual((box["low"], box["high"]), (float(lo), float(hi)))
            self.assertAlmostEqual(box["position_pct"], float(100 * (rows[-1].c - lo) / (hi - lo)), delta=.051)
        daily = [log(float(b.c / a.c)) for a, b in zip(rows[-15:], rows[-14:])]
        self.assertAlmostEqual(long["sigma_pct"], 100 * stdev(daily) * sqrt(14))
        self.assertEqual(self.forecast("BEARISH_ALIGN")["relation"], "divergent")
        self.assertEqual(self.forecast(events=[{"hours": 24}])["short"]["weather"], "storm_defensive")
        self.assertEqual(self.forecast(events=[{"hours": 72}])["short"]["weather"], "sunny_up")

    def test_four_hour_fallback_and_low_conflict(self):
        seed_weather("1D", 31, gap=27)
        seed_weather("4H", 85, direction=-1, noise=.002)
        result = self.forecast("CONFLICT_WAIT", position_zone="low")
        self.assertEqual(result["short"]["weather"], "wind_conflict")
        self.assertEqual(result["long"]["interval"], "4H")
        self.assertEqual(result["long"]["weather"], "overcast_down")
        self.assertEqual(result["relation"], "low_conflict")
        self.assertNotIn(30, result["long"]["boxes"])
        drafts = grid_drafts("ETH", "history", result)
        self.assertEqual(drafts["long"][0]["direction"], "short")
        self.assertEqual(drafts["short"][0]["direction"], "neutral")
        self.assertEqual(drafts["short"][0]["leverage"], 2)

    def test_short_and_long_drafts(self):
        seed_weather("1D", 31)
        result = self.forecast()
        drafts = grid_drafts("ETH", "history", result)
        a, b = drafts["short"]
        c, d = drafts["long"]
        self.assertEqual([item["leverage"] for item in (a, b, c, d)], [3, 2, 2, 1])
        self.assertLess(a["width_pct"], b["width_pct"])
        self.assertLess(b["width_pct"], c["width_pct"])
        self.assertLess(c["width_pct"], d["width_pct"])
        for item in (a, b, c, d):
            self.assertLess(item["lower"], result["price"])
            self.assertGreater(item["upper"], result["price"])
            self.assertGreater(item["upper"] + item["lower"], 2 * result["price"])
            self.assertAlmostEqual(item["spacing_pct"] * item["grids"], item["width_pct"])
        self.assertTrue(10 <= a["grids"] <= 40 and 12 <= c["grids"] <= 50)
        self.assertAlmostEqual(a["width_pct"], result["short"]["sigma_pct"] * 2.2, places=2)
        with self.assertRaises(ValueError):
            grid_drafts("BTC", "history", result)

    def test_gaps_and_out_of_date_daily_series(self):
        seed_weather("1D", 31, gap=20)
        seed_weather("4H", 85, gap=41)
        result = self.forecast()
        self.assertEqual(result["long"]["weather"], "unavailable")
        self.assertEqual(result["relation"], "insufficient")
        self.assertEqual(grid_drafts("ETH", "history", result)["long"], [])
        Bar.objects.filter(interval="1H", ts=self.hourly[-10].ts).delete()
        result = self.forecast()
        self.assertIsNone(result["short"]["sigma_pct"])
        self.assertEqual(grid_drafts("ETH", "history", result)["short"], [])

    def test_storm_and_no_future_daily_close(self):
        seed_weather("1D", 31, noise=.05)
        # A daily bar after the selected hourly endpoint may already exist in the archive.
        Bar.objects.create(asset="ETH-USDT-SWAP", interval="1D", source="history",
                           ts=END, o=10000, h=20000, l=1, c=10000, volume=1)
        result = self.forecast("RANGE_NEUTRAL")
        self.assertEqual(result["long"]["weather"], "storm_defensive")
        self.assertLess(result["long"]["boxes"][14]["high"], 3000)
        self.assertEqual(result["short"]["weather"], "cloudy_range")
        self.assertEqual(result["relation"], "risk_split")

    def test_flat_prices_and_no_data(self):
        Bar.objects.update(o=2000, h=2000, l=2000, c=2000)
        self.assertEqual(grid_drafts("ETH", "history", self.forecast())["short"], [])
        result = multi_horizon_forecast("BTC", "history", {}, [])
        self.assertEqual(result["relation"], "insufficient")
        self.assertEqual(grid_drafts("BTC", "history", result), {"short": [], "long": []})


class WeatherPages(TestCase):
    def setUp(self):
        self.client.defaults["HTTP_HOST"] = "127.0.0.1"
        self.enterContext(self.settings(DATA=Path(self.enterContext(TemporaryDirectory()))))
        self.enterContext(patch.dict(os.environ, MS_PREVIEW="1"))
        seed_weather("1H", 100, noise=.003)
        seed_weather("1D", 31)

    def test_weather_and_draft_pages_in_all_languages(self):
        for lang in LANGUAGES:
            tr = get_tr(lang)
            for path in ("/", "/risk/"):
                with self.subTest(lang=lang, path=path):
                    response = self.client.get(path, {"lang": lang, "asset": "ETH", "source": "history"})
                    self.assertContains(response, "AUTO_TRADE=PROHIBITED")
                    self.assertContains(response, tr["sigma_short"])
                    self.assertContains(response, tr["sigma_long"])
                    self.assertContains(response, tr["long_sunny_up"])
                    html = response.content.decode()
                    if path == "/risk/":
                        self.assertContains(response, "data-fill-sandbox", count=4)
                        self.assertContains(response, 'data-draft-panel="long" hidden')
                        self.assertContains(response, tr["draft_disclaimer"])
                        self.assertLess(html.index('id="grid-drafts"'), html.index('id="grid-sandbox"'))
                    else:
                        self.assertContains(response, tr["abstain"])
                        self.assertContains(response, tr["weather_title"])
                        self.assertContains(response, tr["weather_long"])
                        self.assertContains(response, tr["weather_short"])
                    text = strip_tags(re.sub(r'<a lang="[^"]+"[^>]*>.*?</a>', '', html))
                    if lang != "zh":
                        self.assertNotRegex(text, "市场天气|长周期|防守参考|填入沙盘|样本不足|折算波动率|区间总宽|网格数")
                    if lang == "en":
                        self.assertNotRegex(text, r"[\u3400-\u9fff]")

    def test_probability_window_translations(self):
        labels = {"zh": "窗口内含宏观事件", "zh-Hant": "窗口內含宏觀事件",
                  "en": "Macro event in horizon", "ja": "期間内に重要指標あり"}
        for lang, label in labels.items():
            with self.subTest(lang=lang), patch("millenniumshield.web.views.price_target",
                                               return_value={"macro": "HORIZON_EVENT"}):
                response = self.client.get("/probability/", {"asset": "ETH", "lang": lang})
                self.assertContains(response, label)
                self.assertNotContains(response, "HORIZON_EVENT")
                for code in ("CLEAR", "PRE_EVENT_CAUTION", "POST_EVENT_COOLDOWN", "LIVE_EVENT_WINDOW", "DISABLED"):
                    self.assertNotEqual(ui(code, lang), code)

    def test_missing_data_keeps_tabs_but_offers_no_values(self):
        response = self.client.get("/risk/", {"asset": "BTC", "source": "history"})
        self.assertContains(response, "data-draft-panel=", count=2)
        self.assertNotContains(response, "data-fill-sandbox")
        self.assertNotContains(response, 'id="stress-form"')

    def test_drafts_can_be_evaluated_by_existing_stress_model(self):
        page = self.client.get("/risk/?asset=ETH&source=history")
        for panel in page.context["weather"].values():
            self.assertEqual(len(panel["drafts"]), 2)
            for draft in panel["drafts"]:
                response = self.client.get("/risk/", {
                    "source": "history", "asset": "ETH", "price": page.context["m"]["price"],
                    "side": draft["direction"].upper() + "_GRID", "margin": 321, "size": 2,
                    "lower": draft["lower"], "upper": draft["upper"],
                    "lev": draft["leverage"], "grids": draft["grids"],
                })
                self.assertTrue(response.context["stress"]["scenarios"])
                self.assertContains(response, 'id="stress-results"><section')
