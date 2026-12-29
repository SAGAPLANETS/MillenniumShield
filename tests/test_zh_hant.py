import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import TestCase
from django.utils.html import strip_tags

from millenniumshield.web import zh_hant
from millenniumshield.web.i18n import HANT, get_tr
from millenniumshield.web.models import Job, Notice
from millenniumshield.web.templatetags.ui import _EN, _NOTICE, audit_detail, ui
from tests.test_cockpit_ui import _seed_bars


class TraditionalChineseTests(TestCase):
    def setUp(self):
        self.client.defaults["HTTP_HOST"] = "127.0.0.1"
        self.enterContext(self.settings(DATA=Path(self.enterContext(TemporaryDirectory()))))
        self.enterContext(patch.dict(os.environ, MS_PREVIEW="1"))

    def test_catalogs_and_composite_status(self):
        self.assertEqual(zh_hant.LABELS.keys(), get_tr("zh").keys())
        self.assertEqual(zh_hant.VALUES.keys(), _EN.keys())
        self.assertLessEqual(_NOTICE["en"].keys(), _NOTICE[HANT].keys())
        for catalog in (zh_hant.LABELS, zh_hant.VALUES, zh_hant.NOTICE):
            self.assertTrue(all(catalog.values()))
        self.assertEqual(ui("暂停 · 采集进程缺少配置 MS_PUBLIC_OKX", HANT),
                         "暫停 · 採集程序缺少設定 MS_PUBLIC_OKX")
        self.assertEqual(ui("冲击过渡 · 偏强", HANT), "衝擊過渡 · 偏強")
        self.assertIn("警示等級", audit_detail({"levels": ["紧急"]}, HANT))

    def test_switch_and_login(self):
        self.assertContains(self.client.get("/"), "总览仪表盘")
        response = self.client.get("/lang/zh-Hant/?next=/market/")
        self.assertRedirects(response, "/market/", fetch_redirect_response=False)
        self.assertEqual(response.cookies["ms_lang"].value, HANT)
        self.assertContains(self.client.get("/"), "總覽儀表板")
        with patch.dict(os.environ, MS_PREVIEW="0"):
            self.assertContains(self.client.get("/login/"), "登入指揮中心")
        self.client.get("/lang/zh/")
        self.assertContains(self.client.get("/"), "总览仪表盘")
        self.assertContains(self.client.get("/?lang=zh-TW"), '<html lang="zh-Hant"')

    def test_pages_and_original_form_values(self):
        _seed_bars()
        self.client.get("/lang/zh-Hant/")
        for path, text in [
            ("/", "永續基差"), ("/market/", "行情圖表"), ("/probability/", "目標價觸及機率"),
            ("/risk/", "網格方向"), ("/alerts/", "警示與傳送"), ("/research/", "網格路徑回測"),
            ("/system/", "採集與通知"), ("/knowledge/", "經濟與金融危機比較案例庫"),
        ]:
            with self.subTest(path=path):
                response = self.client.get(path, {"asset": "ETH", "target": 1560, "alt_target": 1460})
                self.assertContains(response, text)
                html = re.sub(r'<div lang="zh">.*?</article>', '', response.content.decode(), flags=re.S)
                self.assertNotRegex(strip_tags(html), r"[总览权线动录启险态场费价间数势设盘资压验预测]")
        with patch("millenniumshield.web.views.verified", return_value=True):
            response = self.client.get("/system/")
            self.assertContains(response, 'name="levels" value="紧急"')
            self.assertContains(response, ">緊急</label>")

    def test_results_and_notices_are_display_only(self):
        result = {"先高后低": {"状态": "模拟完成"}, "先低后高": {}}
        job = Job.objects.create(token="hant-grid", kind="grid", status="完成",
                                 args={"asset": "ETH", "qty": "0.1"}, result=result)
        original = "【系统】VPS · 采集预检异常 · 暂停 · 磁盘空间不足  #7"
        notice = Notice.objects.create(key="hant-event", status="已发送", text=original)
        self.client.get("/lang/zh-Hant/")
        response = self.client.get("/research/")
        for text in ("先高後低", "模擬完成", "期末權益"):
            self.assertContains(response, text)
        self.assertContains(self.client.get("/alerts/"), "【系統】VPS · 採集預檢異常 · 暫停 · 磁碟空間不足  #7")
        job.refresh_from_db()
        notice.refresh_from_db()
        self.assertEqual(job.result, result)
        self.assertEqual(notice.text, original)
