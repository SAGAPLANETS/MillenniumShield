#!/bin/bash
# From the unpacked release directory, using an unprivileged build account.
set -euo pipefail
umask 022
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip check
export MS_DATA="$PWD/.build" MS_PRODUCTION=0 PGDATABASE='' MS_PUBLIC_OKX=0 MS_BOT_TOKEN='' MS_CHAT_ID=''
.venv/bin/python manage.py collectstatic --noinput
.venv/bin/python scripts/regression.py
