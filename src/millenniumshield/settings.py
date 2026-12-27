import os
import secrets
from pathlib import Path

from millenniumshield.web.origins import browser_origin

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.getenv("MS_DATA", ROOT / "data")).resolve()
DATA.mkdir(exist_ok=True, parents=True)
PROD = os.getenv("MS_PRODUCTION") == "1"
SECRET_KEY = os.environ.get("MS_SECRET", "")
if PROD and (len(SECRET_KEY) < 50 or not os.getenv("PGDATABASE")):
    raise RuntimeError("Production requires MS_SECRET and PGDATABASE")
if not SECRET_KEY:
    key = DATA / ".django-key"
    if not key.exists():
        key.write_text(secrets.token_urlsafe(60))
    SECRET_KEY = key.read_text().strip()
DEBUG = False
# Nginx stream passes the original HTTP request through unchanged.
ALLOWED_HOSTS = ["*"]
# A stream listener can terminate TLS without sending HTTP proxy headers.
CSRF_TRUSTED_ORIGINS = []
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = False
entry = os.getenv("MS_CSRF_ORIGIN", "").strip()
if entry and (PROD or os.getenv("MS_PREVIEW") != "1"):
    origin = browser_origin(entry)
    if not origin:
        raise RuntimeError(
            "MS_CSRF_ORIGIN must be one HTTP or HTTPS origin, e.g. https://shield.example.com:18443"
        )
    CSRF_TRUSTED_ORIGINS = [origin]
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = origin.startswith("https://")
# Cookies for other apps on the same IP (including other forwarded ports)
# must not replace the credentials issued for this application.
SESSION_COOKIE_NAME = "millenniumshield_session"
CSRF_COOKIE_NAME = "millenniumshield_csrf"
CSRF_COOKIE_HTTPONLY = True
CSRF_FAILURE_VIEW = "millenniumshield.web.views.csrf_failure"
if not PROD and os.getenv("MS_PREVIEW") == "1":
    ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]", "testserver"]
    SESSION_COOKIE_NAME = "ms_preview_session"
    CSRF_COOKIE_NAME = "ms_preview_csrf"
SESSION_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_AGE = 8 * 3600
SECURE_REFERRER_POLICY = "same-origin"
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
    "millenniumshield.web",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "millenniumshield.web.urls"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA / "shield.sqlite3",
        "OPTIONS": {"timeout": 30, "transaction_mode": "IMMEDIATE"},
    }
}
if os.getenv("PGDATABASE"):
    DATABASES["default"] = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["PGDATABASE"],
        "USER": os.getenv("PGUSER", "ms"),
        "HOST": os.getenv("PGHOST", "127.0.0.1"),
        "PORT": os.getenv("PGPORT", "5432"),
        "PASSWORD": os.getenv("PGPASSWORD", ""),
    }
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation." + n}
    for n in [
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
        "UserAttributeSimilarityValidator",
    ]
]
TIME_ZONE = "Asia/Shanghai"
OTP_TOTP_ISSUER = "MillenniumShield"
USE_TZ = True
LANGUAGE_CODE = "zh-hans"
STATIC_URL = "/static/"
STATIC_ROOT = ROOT / "public"
STATICFILES_DIRS = [ROOT / "static"]
WHITENOISE_USE_FINDERS = not PROD
LOGIN_URL = "/login/"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "loggers": {
        "httpx": {"level": "WARNING"},
        "httpcore": {"level": "WARNING"},
    },
}
