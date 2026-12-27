import re

from django.conf import settings
from django.test import Client, TestCase

from millenniumshield.web.models import LoginGuard


class StreamFormTests(TestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True, HTTP_HOST="127.0.0.1:8080")
        self.origin = "http://127.0.0.1:8080"

    def submit(self, token, origin=None):
        return self.client.post(
            "/login/",
            {"csrfmiddlewaretoken": token, "password": "unused", "otp": "000000"},
            HTTP_ORIGIN=origin or self.origin,
        )

    def test_refresh_after_cookie_loss_and_rotation(self):
        page = self.client.get("/login/")
        self.assertIn("no-store", page["Cache-Control"])
        self.assertContains(page, "/static/forms.js")
        old = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', page.content)[
            1
        ].decode()
        cookie = settings.CSRF_COOKIE_NAME
        self.client.cookies[cookie] = "x" * 32
        self.assertContains(self.submit(old), "CSRF / stale", status_code=403)
        del self.client.cookies[cookie]
        self.assertContains(self.submit(old), "CSRF / cookie", status_code=403)
        self.assertFalse(LoginGuard.objects.exists())
        fresh = self.client.get("/api/v1/csrf")
        self.assertIn("no-store", fresh["Cache-Control"])
        self.assertTrue(fresh.cookies[cookie]["httponly"])
        self.assertContains(self.submit(fresh.json()["token"]), "登录失败")
        self.assertEqual(LoginGuard.objects.get().count, 1)

    def test_refresh_does_not_authorize_cross_origin_or_missing_tokens(self):
        token = self.client.get("/api/v1/csrf").json()["token"]
        for origin in ("http://127.0.0.1:8780", "http://other.lan:8080", "null"):
            response = self.submit(token, origin)
            self.assertContains(response, "CSRF / origin", status_code=403)
            self.assertNotContains(response, token, status_code=403)
            self.assertNotContains(response, "DEBUG", status_code=403)
        self.assertContains(self.submit(""), "CSRF / missing", status_code=403)
        invalid = self.submit(token, "http://other.lan/path?secret=private-value")
        self.assertContains(invalid, "格式异常", status_code=403)
        self.assertNotContains(invalid, "private-value", status_code=403)
        self.assertFalse(LoginGuard.objects.exists())

    def test_unrelated_django_cookies_and_plain_html_form(self):
        self.client.cookies["csrftoken"] = "other-application"
        self.client.cookies["sessionid"] = "other-session"
        page = self.client.get("/login/")
        token = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', page.content)[
            1
        ]
        self.assertNotEqual(settings.SESSION_COOKIE_NAME, "sessionid")
        self.assertNotEqual(settings.CSRF_COOKIE_NAME, "csrftoken")
        self.assertContains(self.submit(token.decode()), "登录失败")
        self.assertEqual(self.client.cookies["csrftoken"].value, "other-application")

    def test_failed_actions_return_to_correct_page_without_resubmitting(self):
        for path, target in [
            ("/api/v1/collection/intent", "/system/"),
            ("/api/v1/research/jobs", "/research/"),
            ("/logout/", "/"),
        ]:
            response = self.client.post(path, HTTP_ORIGIN=self.origin)
            self.assertContains(response, f'href="{target}"', status_code=403)
            self.assertIn("no-store", response["Cache-Control"])
