#!/usr/bin/env bash
# Build the deploy tarball (read-only desks + engine): dist/momento-itm-pace-trade.tar.gz
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p dist; rm -f dist/momento-itm-pace-trade.tar.gz
COPYFILE_DISABLE=1 tar --no-xattrs --exclude='__pycache__' -czf dist/momento-itm-pace-trade.tar.gz desk engine portal requirements.txt 2>/dev/null || COPYFILE_DISABLE=1 tar --exclude='__pycache__' -czf dist/momento-itm-pace-trade.tar.gz desk engine portal requirements.txt
echo "dist/momento-itm-pace-trade.tar.gz $(du -h dist/momento-itm-pace-trade.tar.gz | cut -f1)"
