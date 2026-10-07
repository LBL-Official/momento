#!/bin/bash
# Host-side (root via SSM): install/upgrade the NBA RV Theory SHADOW service atomically.
# Usage: nbarv-install.sh <s3 prefix> <build_id> <sha256>
# Never touches momento-live / momento-nba-001 (they live on a different instance anyway).
set -euo pipefail
PREFIX="${1:?s3 prefix}"; BUILD_ID="${2:?build id}"; SHA="${3:?sha256}"
APP=/opt/momento-nba-rv-theory
WORK="$(mktemp -d /tmp/nbarv-install.XXXXXX)"
cd "$WORK"
aws s3 cp "$PREFIX/nbarv-$BUILD_ID.tgz" . --region us-east-1 --only-show-errors
echo "$SHA  nbarv-$BUILD_ID.tgz" | sha256sum -c -
tar -xzf "nbarv-$BUILD_ID.tgz"
# safety.py holds the forbidden-pattern list itself; every other file must be clean
if grep -R -l -E 'portfolio/orders|create_order|ENABLE_LIVE_TRADING|VITAL_AWS_CONTROL' app --exclude=safety.py | grep -q .; then echo "REFUSING: order symbols in bundle"; exit 78; fi
id momento >/dev/null 2>&1 || useradd --system --home-dir /var/lib/momento --create-home --shell /sbin/nologin momento
install -d -o momento -g momento -m 0750 /var/lib/momento/nba-rv-theory /var/lib/momento/nba-rv-theory/store
install -d -o root -g root -m 0755 "$APP" /usr/local/libexec /etc/momento
if [ ! -x "$APP/venv/bin/python" ]; then
  PY=$(command -v python3.11 || command -v python3.12 || true)
  if [ -z "$PY" ]; then dnf install -y python3.11 python3.11-pip >/dev/null; PY=$(command -v python3.11); fi
  "$PY" -m venv "$APP/venv"
  "$APP/venv/bin/pip" install --quiet --upgrade pip
fi
"$APP/venv/bin/pip" install --quiet "cryptography>=42,<47" "websockets>=13,<16"
rm -rf "$APP/app.new"; cp -r app "$APP/app.new"
cp GIT_SHA BUILD_ID "$APP/app.new/"
chown -R root:root "$APP/app.new"; chmod -R a+rX "$APP/app.new"
install -m 0640 -o root -g momento deploy/nba-rv-theory.json /etc/momento/nba-rv-theory.json
install -m 0755 -o root -g root deploy/nbarv-fetch-secret.sh /usr/local/libexec/nbarv-fetch-secret.sh
install -m 0755 -o root -g root deploy/nbarv-archive.sh /usr/local/libexec/nbarv-archive.sh
install -m 0644 deploy/momento-nba-rv-theory-archive.service /etc/systemd/system/momento-nba-rv-theory-archive.service
install -m 0644 deploy/momento-nba-rv-theory-archive.timer /etc/systemd/system/momento-nba-rv-theory-archive.timer
systemctl daemon-reload; systemctl enable --now momento-nba-rv-theory-archive.timer >/dev/null 2>&1 || true
UNIT=/etc/systemd/system/momento-nba-rv-theory.service
if ! cmp -s deploy/momento-nba-rv-theory.service "$UNIT"; then install -m 0644 deploy/momento-nba-rv-theory.service "$UNIT"; systemctl daemon-reload; fi
# atomic swap of the code tree
if [ -d "$APP/app" ]; then rm -rf "$APP/app.prev"; mv "$APP/app" "$APP/app.prev"; fi
mv "$APP/app.new" "$APP/app"
PYTHONPATH="$APP/app" NBA_RV_CONFIG=/etc/momento/nba-rv-theory.json "$APP/venv/bin/python" -m roller.nba_rv_theory selftest >/dev/null
systemctl enable momento-nba-rv-theory.service >/dev/null 2>&1 || true
systemctl restart momento-nba-rv-theory.service
ok=0
for _ in $(seq 1 30); do
  sleep 4
  if [ -f /var/lib/momento/nba-rv-theory/status.json ] && python3 - <<'PY'
import json,sys,datetime
st=json.load(open('/var/lib/momento/nba-rv-theory/status.json'))
hb=datetime.datetime.fromisoformat(st['heartbeat_at'])
age=(datetime.datetime.now(datetime.timezone.utc)-hb).total_seconds()
assert age < 60, age
assert st['mode']=='SHADOW' and st['live_execution'] is False and st['submits'] is False and st['armed'] is False
print(f"heartbeat_age_s={age:.0f} games={st['engine']['games_monitored']} ws_frames={st['feeds']['kalshi_ws'].get('frames')} store_recs={st['store']['records']}")
PY
  then ok=1; break; fi
done
systemctl show momento-nba-rv-theory.service -p ActiveState,SubState,NRestarts,MainPID
echo "install_result=$([ $ok = 1 ] && echo OK || echo UNVERIFIED) build=$BUILD_ID git=$(cat $APP/app/GIT_SHA)"
rm -rf "$WORK"
