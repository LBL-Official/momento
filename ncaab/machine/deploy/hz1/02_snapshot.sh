#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT. Installs + runs the snapshot refresh: copies $LIVE_STORE to $SNAP/db/ atomically (never opened by the runtime while the build writes it).
source "$(dirname "$0")/common.sh"; need_root
install -d -o $USER_NAME -g $USER_NAME -m 0755 $SNAP $SNAP/db
install -m 0644 "$(dirname "$0")/units/momento-ncaab-snapshot.service" "$(dirname "$0")/units/momento-ncaab-snapshot.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl start momento-ncaab-snapshot.service && say "first snapshot done"
systemctl enable --now momento-ncaab-snapshot.timer
sudo -u $USER_NAME $BASE/venv/bin/python -c "import duckdb;c=duckdb.connect('$SNAP/db/ncaab_stryke.duckdb',read_only=True);print(c.execute(\"select count(*),max(date_et) from games where season='2026-27'\").fetchone())"
