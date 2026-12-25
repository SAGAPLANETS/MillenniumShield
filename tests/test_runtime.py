import hashlib
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.test import TestCase, override_settings
from django.utils.timezone import now

from millenniumshield.adapters.storage import bundle, raw, verify_release
from millenniumshield.services.market import stamp
from millenniumshield.services.quality import track
from millenniumshield.web.models import Audit, Control, Notice, Request
from millenniumshield.workers import collector, monitor, telegram


class Runtime(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        conf = override_settings(DATA=self.root)
        conf.enable()
        self.addCleanup(conf.disable)
        self.control = Control.read()

    def test_release_binding(self):
        with override_settings(ROOT=self.root):
            for name in ("manage.py", "requirements.lock"):
                (self.root / name).write_bytes(b"test")
            testkey = Ed25519PrivateKey.generate()
            with patch.dict(
                os.environ,
                MS_RELEASE_PUBLIC=testkey.public_key().public_bytes_raw().hex(),
            ):
                (self.root / "release.sig").write_text(testkey.sign(bundle()).hex())
                verify_release()
                (self.root / "manage.py").write_bytes(b"changed")
                with self.assertRaises(InvalidSignature):
                    verify_release()

    def test_real_preflight_offline(self):
        with (
            override_settings(PROD=True),
            patch.dict(os.environ, MS_PUBLIC_OKX="1"),
            patch.object(collector.sys, "platform", "linux"),
            patch.object(
                collector.subprocess,
                "check_output",
                side_effect=["yes", "ref,host,1,ts,1.0,Normal"],
            ),
            patch.object(
                collector.shutil, "disk_usage", return_value=Mock(free=10**11)
            ),
        ):
            with self.assertRaisesRegex(ValueError, "时钟偏差"):
                collector.preflight()

    def test_24h_budget(self):
        self.assertLessEqual(
            sum(2 * 86400 / sec for _, sec in collector.ROUTES.values()),
            collector.CAP * 0.75,
        )

    def test_six_track_validation(self):
        t = now()
        day = t.date().isoformat()
        q = Request.objects.create(day=day, route="BTC/1H", at=t)
        last = stamp(t) // 3600000 * 3600000
        rows = [
            [
                str(last - i * 3600000),
                "100",
                "106",
                "90",
                str(100 + i % 5),
                "23",
                "0",
                "0",
                "1",
            ]
            for i in range(1, 154)
        ]
        content = json.dumps(dict(code="0", data=rows)).encode()
        folder = raw(day)
        folder.mkdir(parents=True)
        path = folder / f"{q.pk}.json"
        path.write_bytes(content)
        q.digest = hashlib.sha256(content).hexdigest()
        collector.ingest(q, "BTC", "1H", rows, t)
        self.assertEqual(track("BTC", "1H", now())["latest"], last - 3600000)
        path.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "摘要"):
            track("BTC", "1H", now())

    def test_rollover_and_stop(self):
        c = self.control
        c.enabled = True
        c.save()
        with (
            patch.object(collector, "preflight", return_value="approved"),
            patch.object(collector, "request_one") as dispatch,
        ):
            collector.once()
            self.assertEqual(dispatch.call_count, 2 * len(collector.ROUTES))
            c.enabled = False
            c.save()
            collector.once()
            self.assertEqual(dispatch.call_count, 2 * len(collector.ROUTES))

    def test_missing_inputs(self):
        c = self.control
        c.enabled = True
        c.state = "运行中"
        c.heartbeat = now()
        c.save()
        monitor.once()
        monitor.once()
        self.assertEqual(Audit.objects.filter(action="Step04 BLOCKED").count(), 1)

    def test_retry(self):
        n = Notice.objects.create(key="reply:3", text="test")
        with patch.object(telegram, "api", side_effect=[ValueError, True]):
            telegram.dispatch(n, 1)
            self.assertEqual(n.status, "待发送")
            telegram.dispatch(n, 1)
            self.assertEqual(n.status, "已发送")

    def test_telegram_disabled(self):
        with (
            patch.dict(os.environ, MS_TELEGRAM_ENABLED="0"),
            patch.object(telegram, "api") as api,
        ):
            telegram.once()
            api.assert_not_called()
