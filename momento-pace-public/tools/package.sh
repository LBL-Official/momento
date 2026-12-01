#!/usr/bin/env bash
# Build the deploy tarball (read-only app only): dist/momento-pace-public.tar.gz
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p dist; rm -f dist/momento-pace-public.tar.gz
tar --exclude='__pycache__' -czf dist/momento-pace-public.tar.gz server.py guard.py app_public.py calc.py dists.py house.py hist web requirements.txt
echo "dist/momento-pace-public.tar.gz $(du -h dist/momento-pace-public.tar.gz | cut -f1)"
