"""A local-only launcher. Never starts market collection or Telegram."""

import argparse
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.chdir(root)
if sys.prefix == sys.base_prefix:
    raise SystemExit("Use the project venv")
p = argparse.ArgumentParser()
p.add_argument("--admin", action="store_true")
p.add_argument("--port", type=int, default=8797)
opts = p.parse_args()
env = dict(
    os.environ,
    MS_DATA=str(root / "data"),
    MS_PRODUCTION="0",
    MS_PUBLIC_OKX="0",
    MS_TELEGRAM_ENABLED="0",
    MS_BOT_TOKEN="",
    MS_CHAT_ID="",
    PGDATABASE="",
    PYTHONUTF8="1",
    PYTHONPATH=str(root / "src"),
    MS_PREVIEW="0" if opts.admin else "1",
)


def run(*args):
    subprocess.run([sys.executable, *args], env=env, check=True)


if any(
    importlib.util.find_spec(x) is None
    for x in [
        "django",
        "django_otp",
        "whitenoise",
        "nh3",
        "qrcode",
        "markdown",
        "psycopg",
        "httpx",
        "cryptography",
    ]
):
    run("-m", "pip", "install", "-r", "requirements.lock")
run("manage.py", "migrate", "--noinput")
if (root / "data/source/history.sqlite").exists():
    run("manage.py", "import_v1")
elif (root / "dist/market-history.jsonl.gz").exists():
    print(
        "For the first history import, use history_pack restore as described in README.md."
    )
job = None
if opts.admin:
    result = subprocess.check_output(
        [
            sys.executable,
            "manage.py",
            "shell",
            "-c",
            "from django.contrib.auth import get_user_model; print(int(get_user_model().objects.exists()))",
        ],
        env=env,
    )
    if result.strip().endswith(b"0"):
        run("manage.py", "owner")
    job = subprocess.Popen([sys.executable, "manage.py", "worker", "research"], env=env)
try:
    print(f"http://127.0.0.1:{opts.port}/", flush=True)
    run("manage.py", "runserver", f"127.0.0.1:{opts.port}", "--noreload")
except KeyboardInterrupt:
    pass
finally:
    if job is not None and job.poll() is None:
        job.terminate()
        job.wait(timeout=8)
