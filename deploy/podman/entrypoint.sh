#!/bin/sh
set -eu
umask 077
case "${1:-}" in
  web)
    export FORWARDED_ALLOW_IPS=''
    python manage.py migrate --noinput
    exec gunicorn --no-control-socket --bind 0.0.0.0:8780 --workers 2 --timeout 75 millenniumshield.wsgi:application
    ;;
  monitor|collector|research|telegram|bark)
    exec python manage.py worker "$1"
    ;;
  manage)
    shift
    exec python manage.py "$@"
    ;;
  *) echo "Expected web, monitor, collector, research, telegram, bark or manage" >&2; exit 64 ;;
esac
