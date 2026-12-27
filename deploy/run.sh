#!/bin/bash
set -eu
export FORWARDED_ALLOW_IPS=''
case "$1" in
  web) exec .venv/bin/gunicorn --no-control-socket --bind 127.0.0.1:8780 --workers 2 --timeout 75 millenniumshield.wsgi:application ;;
  monitor|collector|telegram|research) exec .venv/bin/python manage.py worker "$1" ;;
  *) exit 64 ;;
esac
