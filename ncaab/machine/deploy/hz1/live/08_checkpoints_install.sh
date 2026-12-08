#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT, AFTER 01_install_code.sh installed the release that contains lcommon/live_checkpoints.py and AFTER the two outside-the-bundle inputs were copied to
# $DATA/checkpoint_inputs (see docs/live/LIVE_CHECKPOINTS_KIT.md). Installs the runtime drop-in and runs the artifact self-test as the runtime user. Starts / restarts NOTHING. Idempotent.
source "$(dirname "$0")/../common.sh"; need_root
HERE=$(dirname "$0")
CUR=$BASE/current/ncaab/machine
test -f $CUR/lcommon/live_checkpoints.py || { echo "current release has no lcommon/live_checkpoints.py: run 00_bundle_on_mac.sh + 01_install_code.sh first"; exit 1; }
grep -q _install_checkpoints $CUR/backend/ncaab_machine/supervisor.py || { echo "current release supervisor.py lacks the checkpoint install hook"; exit 1; }
grep -q "LC.api_block" $CUR/backend/ncaab_machine/api.py || { echo "current release api.py lacks the checkpoints block"; exit 1; }
IN=$DATA/checkpoint_inputs
for f in sim/params_dev.json sim/params_dev.npz prep/team_game.parquet prep/games.parquet; do test -f $IN/$f || { echo "missing $IN/$f (copy it from the Mac, see the kit)"; exit 1; }; done
chown -R $USER_NAME:$USER_NAME $IN
install -d -o $USER_NAME -g $USER_NAME -m 0755 $DATA/runtime/checkpoints
install -d /etc/systemd/system/momento-ncaab-machine-runtime.service.d
install -m 0644 $HERE/units/runtime.d/checkpoints.conf /etc/systemd/system/momento-ncaab-machine-runtime.service.d/checkpoints.conf
systemctl daemon-reload
sudo -u $USER_NAME env PYTHONPATH=$BASE/current:$BASE/current/ncaab/machine/backend:$BASE/current/ncaab/machine NCAAB_PREP=$IN/prep NCAAB_SIM_PARAMS=$IN/sim/params_dev \
  $BASE/venv/bin/python -m lcommon.live_checkpoints selftest
say "installed (runtime not restarted). Next: systemctl restart momento-ncaab-machine-runtime momento-ncaab-machine-api, then 09_checkpoints_verify.sh"
