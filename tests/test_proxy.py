import os
import runpy
import tempfile
from unittest.mock import patch

from django.conf import settings
from django.test import Client, SimpleTestCase, TestCase, override_settings

from scripts.render_nginx import render


class ProxyTests(SimpleTestCase):
    def test_optional_stream_origin_configuration(self):
        def read_config(value, preview="0"):
            with patch.dict(
                os.environ,
                MS_PRODUCTION="0",
                MS_PREVIEW=preview,
                MS_CSRF_ORIGIN=value,
            ):
                return runpy.run_path(
                    str(settings.ROOT / "src/millenniumshield/settings.py")
                )

        def read_origin(value, preview="0"):
            return read_config(value, preview)["CSRF_TRUSTED_ORIGINS"]

        self.assertEqual(read_origin(""), [])
        self.assertEqual(
            read_origin("http://SHIELD.lan:18780/"), ["http://shield.lan:18780"]
        )
        self.assertEqual(read_origin("http://shield.lan:80"), ["http://shield.lan"])
        self.assertEqual(read_origin("http://shield.lan:18780", preview="1"), [])
        self.assertEqual(read_origin("https://SHIELD.lan:443/"), ["https://shield.lan"])
        tls = read_config("https://shield.lan:18443")
        self.assertEqual(tls["CSRF_TRUSTED_ORIGINS"], ["https://shield.lan:18443"])
        for flag in ("SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE"):
            self.assertTrue(tls[flag])
            self.assertFalse(read_config("http://shield.lan")[flag])
            self.assertFalse(read_config("https://shield.lan", preview="1")[flag])
        for bad in (
            "null",
            "*",
            "http://*.lan",
            "http://shield.lan:65536",
            "http://shield.lan/login/",
            "http://user@shield.lan",
            "ftp://shield.lan",
            "https://*.lan",
            "http://shield.lan?key=value",
            "http://a.lan,http://b.lan",
        ):
            with (
                self.subTest(bad=bad),
                self.assertRaisesRegex(RuntimeError, "MS_CSRF_ORIGIN"),
            ):
                read_origin(bad)

    def test_stream_listener_is_independent_of_gunicorn_port(self):
        conf = render(
            settings.ROOT, "10.89.0.161:8780", listen_port=8080, allow=["192.0.2.5"]
        )
        self.assertIn("listen 8080;", conf)
        self.assertIn("proxy_pass 10.89.0.161:8780;", conf)
        self.assertIn("allow 192.0.2.5/32;\n    deny all;", conf)
        self.assertIn("proxy_protocol off;", conf)
        for invalid in (0, 65536):
            with self.assertRaises(ValueError):
                render(settings.ROOT, "web:8780", listen_port=invalid)
        for bad in ("0.0.0.0/0", "::/0", "192.0.2.5;deny all;"):
            with self.assertRaises(ValueError):
                render(settings.ROOT, "web:8780", allow=[bad])

    def test_stream_config(self):
        result = render(settings.ROOT, "internal:8780")
        self.assertIn("proxy_pass internal:8780;", result)
        self.assertNotIn("proxy_set_header", result)
        with self.assertRaises(ValueError):
            render(settings.ROOT, "web:8780;include other.conf")

    def test_production_http(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                MS_PRODUCTION="1",
                PGDATABASE="unused",
                MS_SECRET="k" * 64,
                MS_DATA=tmp,
                clear=True,
            ),
        ):
            conf = runpy.run_path(
                str(settings.ROOT / "src/millenniumshield/settings.py")
            )
        self.assertEqual(conf["ALLOWED_HOSTS"], ["*"])
        self.assertTrue(conf["PROD"])
        self.assertEqual(
            conf["DATABASES"]["default"]["ENGINE"], "django.db.backends.postgresql"
        )


@override_settings(PROD=True)
class StreamLoginTests(TestCase):
    @override_settings(CSRF_TRUSTED_ORIGINS=[])
    def test_stream_tls_termination_with_http_upstream(self):
        host = "shield.lan:18443"
        origin = f"https://{host}"
        client = Client(enforce_csrf_checks=True, HTTP_HOST=host, HTTP_ORIGIN=origin)
        token = client.get("/api/v1/csrf").json()["token"]
        response = client.post("/login/", HTTP_X_CSRFTOKEN=token)
        self.assertContains(response, "MS_CSRF_ORIGIN", status_code=403)
        self.assertContains(response, f"<code>http://{host}</code>", status_code=403)
        with self.settings(
            CSRF_TRUSTED_ORIGINS=[origin],
            CSRF_COOKIE_SECURE=True,
            SESSION_COOKIE_SECURE=True,
        ):
            browser = Client(
                enforce_csrf_checks=True, HTTP_HOST=host, HTTP_ORIGIN=origin
            )
            page = browser.get("/api/v1/csrf")
            self.assertFalse(page.wsgi_request.is_secure())
            self.assertTrue(page.cookies[settings.CSRF_COOKIE_NAME]["secure"])
            fresh = page.json()["token"]
            self.assertContains(
                browser.post("/login/", HTTP_X_CSRFTOKEN=fresh), "登录失败"
            )
            self.assertContains(
                browser.post("/login/"), "CSRF / missing", status_code=403
            )
            for other in ("https://shield.lan", "https://other.lan:18443"):
                denied = browser.post(
                    "/login/", HTTP_X_CSRFTOKEN=fresh, HTTP_ORIGIN=other
                )
                self.assertContains(denied, "CSRF / origin", status_code=403)

    def test_domain_and_custom_port_through_stream(self):
        host = "shield.lan:18780"
        origin = f"http://{host}"
        client = Client(enforce_csrf_checks=True, HTTP_HOST=host)
        token = client.get("/api/v1/csrf").json()["token"]
        response = client.post("/login/", HTTP_ORIGIN=origin, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)
        for upstream in ("shield.lan", "web:8780"):
            headers = {
                "HTTP_HOST": upstream,
                "HTTP_X_FORWARDED_HOST": host,
                "HTTP_ORIGIN": origin,
            }
            response = client.post("/login/", HTTP_X_CSRFTOKEN=token, **headers)
            self.assertContains(response, "CSRF / origin", status_code=403)
            self.assertContains(response, f"<code>{origin}</code>", status_code=403)
            self.assertContains(
                response, f"<code>http://{upstream}</code>", status_code=403
            )
            with self.settings(CSRF_TRUSTED_ORIGINS=[origin]):
                proxied = Client(enforce_csrf_checks=True, **headers)
                fresh = proxied.get("/api/v1/csrf").json()["token"]
                self.assertContains(
                    proxied.post("/login/"), "CSRF / missing", status_code=403
                )
                self.assertContains(
                    proxied.post("/login/", HTTP_X_CSRFTOKEN=fresh), "登录失败"
                )
                for other in (
                    "http://shield.lan:18781",
                    "http://other.lan:18780",
                    "null",
                ):
                    denied = proxied.post(
                        "/login/", HTTP_X_CSRFTOKEN=fresh, HTTP_ORIGIN=other
                    )
                    self.assertContains(denied, "CSRF / origin", status_code=403)
                    if other == "null":
                        self.assertContains(denied, "空来源", status_code=403)

    def test_stream_client_headers(self):
        from millenniumshield.web.models import LoginGuard

        client = Client(
            enforce_csrf_checks=True,
            HTTP_HOST="192.168.1.9:18780",
            REMOTE_ADDR="172.18.0.2",
        )
        for host in ("shield.lan:18780", "192.168.1.9:18780", "[fd00::9]:18780"):
            response = client.get("/login/", HTTP_HOST=host)
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.cookies[settings.CSRF_COOKIE_NAME]["secure"])
        token = client.cookies[settings.CSRF_COOKIE_NAME].value
        for ip in ("192.168.1.10", "192.168.1.11"):
            response = client.post(
                "/login/",
                HTTP_ORIGIN="http://192.168.1.9:18780",
                HTTP_X_CSRFTOKEN=token,
                HTTP_X_REAL_IP=ip,
            )
            self.assertEqual(response.status_code, 200)
        self.assertEqual(LoginGuard.objects.get().count, 2)
        response = client.post(
            "/login/", HTTP_ORIGIN="http://other.lan:18780", HTTP_X_CSRFTOKEN=token
        )
        self.assertEqual(response.status_code, 403)
