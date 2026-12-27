import os
import uuid
from io import StringIO
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase, override_settings
from django_otp.plugins.otp_static.models import StaticDevice

from millenniumshield.services.events import LEVELS
from millenniumshield.web.models import Audit, Control, Request
from millenniumshield.workers import collector


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class CollectionSettingsTests(TestCase):
    def setUp(self):
        env = patch.dict(
            os.environ, MS_PREVIEW="0", MS_PUBLIC_OKX="0", MS_RELEASE_PUBLIC=""
        )
        env.start()
        self.addCleanup(env.stop)
        self.client = Client(enforce_csrf_checks=True)
        self.password = "test-owner-only"
        owner = get_user_model().objects.create_superuser(
            "owner", password=self.password
        )
        self.device = StaticDevice.objects.create(user=owner, name="offline")
        self.device.token_set.create(token="first-login")
        self.device.token_set.create(token="change-one")
        self.device.token_set.create(token="change-two")
        self.client.post(
            "/login/",
            {
                "password": self.password,
                "otp": "first-login",
                "csrfmiddlewaretoken": self.csrf(),
            },
        )
        self.control = Control.read()

    def csrf(self):
        return self.client.get("/api/v1/csrf").json()["token"]

    def submit(self, action, **changes):
        fields = {
            "action": action,
            "password": self.password,
            "otp": "change-one",
            "token": str(uuid.uuid4()),
            "csrfmiddlewaretoken": self.csrf(),
            "BTC": "50000",
            "ETH": "17000",
            "hour": "8",
            "levels": LEVELS,
        }
        return self.client.post(
            "/api/v1/collection/intent", fields | changes, follow=True
        )

    @override_settings(PROD=False)
    def test_blocked_start_does_not_consume_otp_or_prevent_saving(self):
        page = self.client.get("/system/")
        self.assertContains(page, 'value="start" formnovalidate disabled')
        self.assertContains(page, "MS_PRODUCTION=1")
        self.assertContains(page, "MS_PUBLIC_OKX=1")
        self.assertContains(self.submit("start"), "未启动采集")
        self.assertFalse(Audit.objects.filter(action="start").exists())
        self.assertContains(self.submit("save"), "通知设置已保存")
        self.control.refresh_from_db()
        self.assertFalse(self.control.enabled)
        self.assertEqual(
            self.control.options,
            {
                "target_BTC": "50000",
                "target_ETH": "17000",
                "report_hour": 8,
                "levels": LEVELS,
            },
        )

    @override_settings(PROD=True)
    def test_start_requires_permission_and_otp_but_stop_always_available(self):
        self.assertContains(self.submit("start"), "Web 缺少配置 MS_PUBLIC_OKX=1")
        with patch.dict(os.environ, MS_PUBLIC_OKX="1"):
            self.assertContains(
                self.submit("start", otp=""), "请填写管理员密码和新的动态码"
            )
            self.assertFalse(Control.read().enabled)
            response = self.submit("start", BTC="ignored")
            self.assertContains(response, "已提交启动请求")
            self.assertContains(response, "等待预检")
            self.assertTrue(Control.read().enabled)
            self.assertFalse(Control.read().options)
        self.assertContains(self.submit("stop", otp="change-two"), "已停止采集")
        self.assertFalse(Control.read().enabled)
        self.assertEqual(Control.read().epoch, 2)
        self.assertFalse(Request.objects.exists())

    def test_invalid_form_and_values_show_specific_reasons(self):
        for data, reason in [
            ({"BTC": "NaN"}, "BTC 目标价须"),
            ({"ETH": "-1"}, "ETH 目标价须"),
            ({"hour": "24"}, "日报时间须"),
            ({"token": "missing"}, "表单编号无效"),
        ]:
            self.assertContains(self.submit("save", **data), reason)
        self.assertContains(self.submit(""), "未识别操作")
        self.assertTrue(self.device.token_set.filter(token="change-one").exists())
        self.assertFalse(Control.read().options)

    @override_settings(PROD=True)
    def test_local_preflight_never_starts_collector(self):
        with self.assertRaisesRegex(CommandError, "MS_PUBLIC_OKX=1"):
            call_command("check_collection")
        with (
            patch.dict(os.environ, MS_PUBLIC_OKX="1"),
            patch.object(collector.sys, "platform", "linux"),
            patch.object(collector, "verify_release") as verify,
            patch.object(collector.shutil, "disk_usage") as disk,
            patch.object(collector, "request_one") as dispatch,
        ):
            disk.return_value.free = 2**31
            verify.side_effect = InvalidSignature()
            with self.assertRaisesRegex(CommandError, "发布签名"):
                call_command("check_collection")
            verify.side_effect = None
            output = StringIO()
            call_command("check_collection", stdout=output)
            self.assertIn("预检通过", output.getvalue())
            dispatch.assert_not_called()
        self.assertFalse(Control.read().enabled)
        self.assertFalse(Request.objects.exists())
