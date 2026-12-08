#!/usr/bin/env bash
# RUN ON hz-1 AS ROOT. Removes the checkpoint drop-in and restarts the runtime. Note: without the drop-in the code default is hook ON (NCAAB_CHECKPOINTS unset = on), so to stop the hook while
# keeping the new code run with --disable (writes an NCAAB_CHECKPOINTS=0 drop-in); to remove the code too use ../90_rollback_code.sh (previous release has no hook).
# The chain file ($DATA/runtime/checkpoints/chain.jsonl) is always KEPT: it is an immutable record.
source "$(dirname "$0")/../common.sh"; need_root
D=/etc/systemd/system/momento-ncaab-machine-runtime.service.d
rm -f $D/checkpoints.conf
if [ "${1:-}" = "--disable" ]; then install -d $D; printf '[Service]\nEnvironment=NCAAB_CHECKPOINTS=0\n' > $D/checkpoints.conf; say "hook disabled (NCAAB_CHECKPOINTS=0)"; fi
systemctl daemon-reload
systemctl is-active --quiet momento-ncaab-machine-runtime && { systemctl restart momento-ncaab-machine-runtime; say "restarted runtime"; }
say "done (chain kept). For a full code rollback: bash ../90_rollback_code.sh"
