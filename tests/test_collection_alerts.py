from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.utils.timezone import now

from millenniumshield.services.events import transition
from millenniumshield.web.models import Control, Event, Notice
from millenniumshield.workers import monitor, telegram

OLD_PAUSE = "暂停 · 主机校时记录不可用"


class UpgradeAlertsTests(TransactionTestCase):
    def test_retires_only_legacy_clock_incidents(self):
        old = [("web", "0001_initial")]
        new = [("web", "0002_retire_host_clock_alerts")]
        executor = MigrationExecutor(connection)
        executor.migrate(old)
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(new))
        apps = executor.loader.project_state(old).apps
        controls = apps.get_model("web", "Control").objects
        events = apps.get_model("web", "Event").objects
        notices = apps.get_model("web", "Notice").objects
        beat = now() - timedelta(minutes=10)
        controls.create(pk=1, enabled=True, state=OLD_PAUSE, heartbeat=beat, epoch=9)
        message = f"VPS · 采集预检异常 · {OLD_PAUSE}"
        incident = events.create(
            asset="VPS", code="SYSTEM", level="系统", message=message
        )
        notices.create(event=incident, key="old", status="待发送", text=message)
        notices.create(event=incident, key="sent", status="已发送", text=message)
        disk = events.create(asset="VPS", code="DISK", level="系统", message="磁盘检查")
        notices.create(event=disk, key="disk", status="待发送", text="磁盘检查")
        MigrationExecutor(connection).migrate(new)
        self.assertIsNotNone(Event.objects.get(pk=incident.pk).ended)
        self.assertIsNone(Event.objects.get(pk=disk.pk).ended)
        self.assertEqual(Notice.objects.get(key="old").status, "已过期")
        self.assertEqual(Notice.objects.get(key="sent").status, "已发送")
        self.assertEqual(Notice.objects.get(key="disk").status, "待发送")
        self.assertEqual(Notice.objects.count(), 3)
        control = Control.read()
        self.assertEqual(control.state, "等待预检")
        self.assertEqual(control.heartbeat, beat)
        self.assertTrue(control.enabled)
        self.assertEqual(control.epoch, 9)


class CollectionAlertTests(TestCase):
    def setUp(self):
        self.control = Control.read()
        self.control.enabled = True
        self.control.heartbeat = now()
        self.control.state = OLD_PAUSE
        self.control.save()
        transition("VPS", "SYSTEM", True, "系统", OLD_PAUSE, live=True)
        self.original = Event.objects.get()
        self.pending = Notice.objects.get()

    def test_old_worker_is_identified_and_stale_queue_is_not_sent(self):
        with patch.object(telegram, "api") as send:
            telegram.dispatch(self.pending, 123)
            send.assert_not_called()
            self.pending.refresh_from_db()
            self.assertEqual(self.pending.status, "已过期")
            monitor.once()
            monitor.once()
            self.assertIn("重建 collector", telegram.query("/status"))
            self.assertIn("重建 collector", telegram.query("/alert"))
            active = Event.objects.get(code="SYSTEM", ended=None)
            telegram.dispatch(Notice.objects.get(event=active), 123)
            send.assert_called_once()
            self.assertIn("重建 collector", send.call_args.kwargs["text"])

    def test_new_cause_replaces_old_then_recovers_once(self):
        self.control.state = "暂停 · 磁盘空间不足"
        self.control.save()
        monitor.once()
        monitor.once()
        self.original.refresh_from_db()
        self.assertIsNotNone(self.original.ended)
        self.assertIn("磁盘空间不足", telegram.query("/alert"))
        self.assertNotIn(OLD_PAUSE, telegram.query("/alert"))
        self.assertEqual(Notice.objects.filter(event__code="SYSTEM").count(), 2)
        self.control.state = "运行中"
        self.control.save()
        monitor.once()
        monitor.once()
        self.assertEqual(Notice.objects.filter(text__startswith="【恢复】").count(), 1)

    def test_stop_or_waiting_does_not_announce_recovery(self):
        for state in ("等待预检", "已停止"):
            self.control.enabled = state != "已停止"
            self.control.state = state
            self.control.save()
            transition("VPS", "SYSTEM", True, "系统", OLD_PAUSE, live=True)
            monitor.once()
            self.assertFalse(Event.objects.filter(code="SYSTEM", ended=None).exists())
            self.assertFalse(
                Notice.objects.filter(event__code="SYSTEM", status="待发送").exists()
            )

    def test_missing_heartbeat_is_not_a_recovery(self):
        self.control.state = "运行中"
        self.control.heartbeat = now() - timedelta(minutes=5)
        self.control.save()
        monitor.once()
        self.assertIn("未收到近期心跳", telegram.query("/alert"))
        self.assertFalse(Notice.objects.filter(text__startswith="【恢复】").exists())
