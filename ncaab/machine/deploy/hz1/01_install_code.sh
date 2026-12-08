#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT:  01_install_code.sh /root/ncaab-machine-bundles/ncaab-machine-<ts>.tar.gz
# Extracts the bundle to $BASE/releases/<sha12>/ (new dir), points $BASE/current at it, creates $BASE/venv once. Idempotent. Rollback: 90_rollback_code.sh.
source "$(dirname "$0")/common.sh"; need_root
TAR=${1:?bundle path}; sha=$(sha256sum "$TAR" | cut -c1-12)
[ -f "$TAR.sha256" ] && { want=$(cut -d' ' -f1 "$TAR.sha256"); have=$(sha256sum "$TAR" | cut -d' ' -f1); [ "$want" = "$have" ] || { echo "sha256 mismatch"; exit 1; }; }
id -u $USER_NAME >/dev/null
install -d -o $USER_NAME -g $USER_NAME -m 0755 $BASE $BASE/releases $DATA $DATA/runtime $DATA/export $DATA/logs
REL=$BASE/releases/$sha
if [ ! -d "$REL" ]; then mkdir -p "$REL.tmp"; tar -C "$REL.tmp" -xzf "$TAR"; mv "$REL.tmp" "$REL"; chown -R $USER_NAME:$USER_NAME "$REL"; say "extracted $REL"; else say "release $sha already present"; fi
prev=$(readlink $BASE/current 2>/dev/null || true); [ -n "$prev" ] && echo "$prev" > $BASE/previous
ln -sfn "$REL" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"; say "current -> $REL (previous: ${prev:-none})"
if [ ! -x $BASE/venv/bin/python ]; then
  PY=$(command -v python3.12 || command -v python3.13 || command -v python3)
  say "creating venv with $PY"; sudo -u $USER_NAME $PY -m venv $BASE/venv
  sudo -u $USER_NAME $BASE/venv/bin/pip install --quiet --upgrade pip
  sudo -u $USER_NAME $BASE/venv/bin/pip install --quiet numpy pandas pyarrow scikit-learn duckdb pyyaml fastapi httpx uvicorn
fi
sudo -u $USER_NAME env PYTHONPATH=$BASE/current:$BASE/current/ncaab/machine/backend:$BASE/current/ncaab/machine $BASE/venv/bin/python -c \
  "import numpy,pandas,pyarrow,sklearn,duckdb,yaml,fastapi,httpx; from ncaab_machine import registry as R; r=R.get(True); d=r.describe(); print('models',sorted(d['models']),'live',sorted(d['live']),'load_errors',list(d['load_errors']))"
say "code installed. (ncaab-src and ncaab-venv untouched)"
