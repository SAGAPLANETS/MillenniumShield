#!/bin/bash
# Switch the release pointer only, after stopping the services and checking schema.
set -euo pipefail
root=/opt/millenniumshield
release=$(realpath -e "${1:?release path required}")
[[ "$release" == "$root/releases/"* && -x "$release/.venv/bin/python" && -f "$release/manage.py" ]]
for role in web monitor research telegram collector; do
    if systemctl is-active --quiet "shield@$role.service"; then echo "Stop shield@$role first"; exit 1; fi
done
ln -s "$release" "$root/current.new"
mv -T "$root/current.new" "$root/current"
