#!/bin/bash
# Root loads systemd credentials without showing their values on the command line.
set -euo pipefail
cd /opt/millenniumshield/current
exec systemd-run --quiet --wait --collect --pty --uid=shield --gid=shield --working-directory="$PWD" --property=EnvironmentFile=/etc/millenniumshield/shield.env --setenv=PYTHONDONTWRITEBYTECODE=1 "$PWD/.venv/bin/python" manage.py "$@"
