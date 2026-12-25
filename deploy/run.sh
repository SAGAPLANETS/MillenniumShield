#!/bin/bash
set -eu
case "$1" in
  web) exec .venv/bin/gunicorn --bind 127.0.0.1:8780 --workers 2 --timeout 75 millenniumshield.wsgi:application ;;
  monitor|collector|telegram|research) exec .venv/bin/python manage.py worker "$1" ;;
  *) exit 64 ;;
esac
