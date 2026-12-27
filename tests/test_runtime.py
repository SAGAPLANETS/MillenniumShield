import hashlib
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.core.management import call_command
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

    @override_settings(PROD=True)
    def test_signed_release_without_host_services(self):
        with override_settings(ROOT=self.root):
            for name in ("manage.py", "requirements.lock"):
                (self.root / name).write_bytes(b"test")
            testkey = Ed25519PrivateKey.generate()
            with (
                patch.dict(
                    os.environ,
                    MS_PUBLIC_OKX="1",
                    MS_RELEASE_PUBLIC=testkey.public_key().public_bytes_raw().hex(),
                ),
                patch.object(collector.sys, "platform", "linux"),
                patch.object(
                    collector.shutil, "disk_usage", return_value=Mock(free=10**11)
                ),
                patch.object(collector, "request_one") as dispatch,
            ):
                collector.apply_startup_intent()
                with self.assertRaisesRegex(
                    collector.CollectionConfigError, "release.sig"
                ):
                    collector.once()
                dispatch.assert_not_called()
                (self.root / "release.sig").write_text(testkey.sign(bundle()).hex())
                self.assertEqual(
                    collector.preflight(), hashlib.sha256(bundle()).hexdigest()
                )
                collector.once()
                self.assertEqual(Control.read().state, "运行中")
                self.assertEqual(dispatch.call_count, 2 * len(collector.ROUTES))

    @override_settings(PROD=True)
    def test_worker_applies_environment_only_on_continuous_startup(self):
        from millenniumshield.web.management.commands import worker

        with (
            patch.dict(os.environ, MS_PUBLIC_OKX="1"),
            patch.object(collector, "once") as cycle,
            patch.object(worker.time, "sleep", side_effect=KeyboardInterrupt),
        ):
            call_command("worker", "collector", once=True)
            self.assertFalse(Control.read().enabled)
            with self.assertRaises(KeyboardInterrupt):
                call_command("worker", "collector")
            self.assertTrue(Control.read().enabled)
            self.assertEqual(Control.read().state, "等待预检")
            self.assertEqual(cycle.call_count, 2)
        with patch.dict(os.environ, MS_PUBLIC_OKX="0"):
            collector.apply_startup_intent()
            self.assertFalse(Control.read().enabled)
            self.assertEqual(Control.read().state, "已停止")
            self.assertEqual(Control.read().epoch, 2)

    @override_settings(PROD=False)
    def test_no_autostart_in_development(self):
        with patch.dict(os.environ, MS_PUBLIC_OKX="1"):
            collector.apply_startup_intent()
        self.assertFalse(Control.read().enabled)
        self.assertFalse(Request.objects.exists())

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
        content = json.dumps({"code": "0", "data": rows}).encode()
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
