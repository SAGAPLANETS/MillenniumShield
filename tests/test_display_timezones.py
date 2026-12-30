import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from millenniumshield.services.market import human
from millenniumshield.web.i18n import LANGUAGES, get_tr
from millenniumshield.web.models import Audit, Control, Event, Job, Notice
from millenniumshield.web.templatetags.ui import instant
from tests.test_market_weather import END, seed_weather


class DisplayClockTests(SimpleTestCase):
    def test_utc_instant_tag_and_worker_format(self):
        for value in (END, datetime.fromisoformat("2025-07-01T09:00:00+09:00")):
            self.assertIn('data-utc="2025-07-01T00:00:00Z"', instant(value))
        self.assertEqual(instant(None), "—")
        self.assertEqual(instant(datetime(2025, 7, 1)), "—")
        self.assertEqual(human(END), "2025-07-01 08:00")

    @skipUnless(shutil.which("node"), "Optional JS runtime for offline Intl checks")
    def test_browser_formatter_and_dst(self):
        subprocess.run(
            [shutil.which("node"), "tests/timezone.test.js"],
            cwd=settings.ROOT, check=True, timeout=15,
        )


class DisplayPages(TestCase):
    def setUp(self):
        self.client.defaults["HTTP_HOST"] = "127.0.0.1"
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(self.settings(DATA=self.data))
        self.enterContext(patch.dict(os.environ, MS_PREVIEW="1"))
        self.clock = datetime(2026, 7, 1, 1, 2, 3, tzinfo=UTC)
        self.enterContext(patch("millenniumshield.web.views.now", return_value=self.clock))

    def test_page_and_picker_in_all_languages(self):
        choices = {
            "auto": "tz_auto", "Asia/Shanghai": "tz_shanghai", "Asia/Tokyo": "tz_tokyo",
            "America/New_York": "tz_eastern", "America/Los_Angeles": "tz_pacific",
            "Europe/London": "tz_london", "UTC": "tz_utc",
        }
        for lang in LANGUAGES:
            for path in ("/", "/market/", "/probability/", "/risk/", "/alerts/",
                         "/research/", "/knowledge/", "/system/", "/login/"):
                with self.subTest(path=path, lang=lang), patch.dict(
                    os.environ, MS_PREVIEW="0" if path == "/login/" else "1"
                ):
                    response = self.client.get(path, {"lang": lang})
                    self.assertEqual(response.status_code, 200)
                    html = response.content.decode()
                    self.assertLess(html.index("/static/timezone.js"), html.index("/static/app.js"))
                    self.assertIn('id="timezone"', html)
                    self.assertNotIn('action="/tz/"', html)
                    for zone, key in choices.items():
                        self.assertIn(f'value="{zone}">{get_tr(lang)[key]}</option>', html)
                    if path != "/login/":
                        self.assertIn('data-utc="2026-07-01T01:02:03Z" data-precision="clock"', html)
                        self.assertIn('data-zone-label', html)
                    if lang in ("en", "ja"):
                        self.assertNotRegex(html, "Beijing time|北京時間|北京时间")

    def test_candles_and_market_cutoffs_keep_utc(self):
        seed_weather("1H", 100)
        seed_weather("1D", 31)
        for path in ("/", "/market/", "/probability/", "/risk/"):
            with self.subTest(path=path):
                response = self.client.get(path, {"asset": "ETH", "source": "history", "lang": "en"})
                self.assertContains(response, 'data-utc="2025-07-01T00:00:00Z"')
                self.assertEqual(response.context["chart"][-1][0], END - 3600000)
                self.assertNotContains(response, "2025-07-01 08:00")
        self.assertContains(self.client.get("/risk/"), "AUTO_TRADE=PROHIBITED")

    def test_calendar_and_bark_use_absolute_instants(self):
        (self.data / "calendar.json").write_text(json.dumps([{
            "event_id": "1", "event_type": "CPI",
            "scheduled_at_utc": (self.clock + timedelta(hours=2)).isoformat(),
        }]))
        (self.data / "bark_state.json").write_text(json.dumps({
            "last_poll": "2026-07-01T09:00:07+08:00",
            "last_snapshots": [{"inst": "ETH-USDT-SWAP"}],
        }))
        response = self.client.get("/?lang=ja")
        self.assertContains(response, 'data-utc="2026-07-01T01:00:07Z"', count=2)
        self.assertContains(response, 'data-utc="2026-07-01T03:02:03Z"')
        self.assertEqual(response.context["upcoming"][0]["hours"], 2)

    def test_delivery_research_and_audit_are_display_only(self):
        moment = self.clock - timedelta(minutes=30)
        job = Job.objects.create(status="完成", kind="score", token="tz-test", created=moment,
                                 result={"截至": "2026-07-01 09:02"})
        note = Notice.objects.create(key="tz-report", created=moment,
                                     text="市场摘要 · 北京时间\nBTC · 2026-07-01 09:02 北京时间")
        Audit.objects.create(action="save", at=moment)
        for path in ("/research/", "/alerts/", "/system/"):
            response = self.client.get(path, {"lang": "en"})
            self.assertContains(response, 'data-utc="2026-07-01T00:32:03Z"')
            self.assertNotContains(response, "Beijing time")
        self.assertContains(self.client.get("/research/"), "data-research-cutoff")
        self.assertContains(self.client.get("/alerts/"), "data-delivery")
        job.refresh_from_db()
        note.refresh_from_db()
        self.assertEqual(job.result["截至"], "2026-07-01 09:02")
        self.assertIn("09:02 北京时间", note.text)

    def test_no_backend_timezone_or_api_side_effects(self):
        control = Control.read()
        control.heartbeat = self.clock
        control.save()
        Event.objects.create(asset="BTC", code="TARGET", started=self.clock,
                             ended=self.clock + timedelta(minutes=2), level="提醒", message="BTC")
        self.client.cookies["ms_tz"] = "America/New_York"
        response = self.client.get("/?lang=en&tz=Europe/London")
        self.assertNotIn("ms_tz", response.cookies)
        self.assertEqual(self.client.get("/tz/?tz=UTC").status_code, 404)
        status = self.client.get("/api/v1/status?lang=ja").json()
        self.assertEqual(status["heartbeat"], "2026-07-01T01:02:03Z")
        self.assertEqual(status["trade"], "DENY")
        alert = self.client.get("/api/v1/alerts?tz=Europe/London").json()["events"][0]
        self.assertEqual(alert["started"], "2026-07-01T01:02:03Z")
        self.assertEqual(alert["ended"], "2026-07-01T01:04:03Z")
        self.assertContains(self.client.get("/alerts/"), 'data-utc="2026-07-01T01:04:03Z"')
