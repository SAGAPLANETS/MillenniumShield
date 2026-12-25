#!/bin/bash
# Run as shield with peer authentication, from the current release.
set -euo pipefail
umask 077
target=${1:?specify a new private directory}
mkdir -- "$target"
pg_dump --format=custom --no-owner --file="$target/db.dump" millenniumshield
pg_restore --list "$target/db.dump" > "$target/toc.txt"
tar -C /var/lib/millenniumshield -czf "$target/receipts.tar.gz" .
readlink -f /opt/millenniumshield/current > "$target/release.txt"
(cd "$target" && sha256sum db.dump receipts.tar.gz release.txt > SHA256SUMS)
