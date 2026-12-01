#!/bin/bash
# Copy the static app + data packs to the Hetzner host. NOT RUN by default: every create/change on the server needs the owner's approval
# (AGENTS.md cloud-ops principles). Static files only: ~120 MB, no new process, no new port, no extra monthly cost beyond disk.
# Usage: momento-replay/deploy/publish.sh root@<host>    (after: momento-replay export && momento-replay test)
set -euo pipefail
HOST="${1:?usage: publish.sh root@<host>}"; WEB="$(cd "$(dirname "${BASH_SOURCE[0]}")/../web" && pwd)"
[ -f "$WEB/data/index.json" ] || { echo "no web/data: run momento-replay export first" >&2; exit 2; }
rsync -az --delete -e "ssh -o StrictHostKeyChecking=accept-new" "$WEB/" "$HOST:/var/www/momento-replay/"
echo "published $(du -sh "$WEB" | cut -f1) to $HOST:/var/www/momento-replay (add deploy/Caddyfile.snippet and reload Caddy once, with approval)"
