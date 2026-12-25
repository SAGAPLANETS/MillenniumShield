#!/bin/bash
# Run after initial server provisioning. Does not start any service.
set -euo pipefail
test "$(id -u)" -eq 0
test -x /opt/millenniumshield/current/.venv/bin/python
install -d -m 0700 -o shield -g shield /var/lib/millenniumshield
install -d -m 0750 -o root -g shield /etc/millenniumshield
for name in shield telegram; do
    cfg=/etc/millenniumshield/$name.env
    if [[ ! -e "$cfg" ]]; then install -m 0600 "deploy/$name.env.example" "$cfg"; fi
done
install -m 0644 deploy/shield@.service /etc/systemd/system/shield@.service
for role in telegram research; do install -d /etc/systemd/system/shield@$role.service.d; done
printf '%s\n' '[Service]' 'EnvironmentFile=/etc/millenniumshield/telegram.env' > /etc/systemd/system/shield@telegram.service.d/override.conf
printf '%s\n' '[Service]' 'Nice=10' 'CPUQuota=75%' 'MemoryMax=768M' 'IPAddressDeny=any' > /etc/systemd/system/shield@research.service.d/override.conf
systemctl daemon-reload
