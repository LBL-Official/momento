#!/usr/bin/env python3
"""Deploy guard: refuse to replace the NBA 001 binary while there is live exposure.

Exit 0 only when the running engine (or the exchange reconciliation, for a pre-guard binary)
proves FLAT with fresh evidence. Anything else prints DEPLOY_ABORT_LIVE_EXPOSURE[...] and exits 75.
Read-only: never writes, never touches the venue.
"""
import json
import os
import sys
import time

MAX_HEARTBEAT_S = 90
MAX_RECON_AGE_MS = 60_000
MAX_MIGRATION_AGE_S = 600


def verdict(state_dir, now=None):
    now = time.time() if now is None else now
    status_p = os.path.join(state_dir, "status.json")
    room_p = os.path.join(state_dir, "v1_control_room.json")
    if not os.path.exists(status_p):
        # No heartbeat ever written. Only a pristine state dir (no WAL) is safely "nothing running".
        if os.path.isdir(os.path.join(state_dir, "wal")) or os.path.exists(os.path.join(state_dir, "wal.jsonl")):
            return False, "DEPLOY_ABORT_LIVE_EXPOSURE_UNKNOWN: WAL exists but no status.json"
        return True, "FRESH_INSTALL_NO_STATE"
    try:
        status = json.load(open(status_p))
    except Exception as e:  # unreadable evidence is never "flat"
        return False, f"DEPLOY_ABORT_LIVE_EXPOSURE_UNKNOWN: status.json unreadable ({e})"
    age = now - int(status.get("heartbeat_at") or 0)
    # A WAL migration (`v1-migrate-wal`) only succeeds while the old engine's own status proves FLAT
    # with the single-writer lease held, then moves the old log aside. A fresh migration record with
    # no new log yet is therefore the proof, even though the stopped service's heartbeat has aged.
    mig_p = os.path.join(state_dir, "wal_migration.json")
    if os.path.exists(mig_p):
        try:
            mig = json.load(open(mig_p))
            fresh = now * 1000 - int(mig["migrated_at_ms"]) <= MAX_MIGRATION_AGE_S * 1000
            no_log = not os.path.exists(os.path.join(state_dir, "replay.jsonl")) or os.path.getsize(os.path.join(state_dir, "replay.jsonl")) == 0
            if fresh and no_log and mig.get("schema") == "first79_migration_v1":
                return True, "MIGRATED_FROM_PROVEN_FLAT_STATE"
        except Exception:
            pass
    if age > MAX_HEARTBEAT_S:
        return False, f"DEPLOY_ABORT_LIVE_EXPOSURE_UNKNOWN: heartbeat stale {age}s"
    guard = status.get("deploy_guard")
    if guard is not None:
        st = guard.get("state")
        if st == "FLAT":
            return True, "ENGINE_PROVES_FLAT"
        return False, "DEPLOY_ABORT_LIVE_EXPOSURE[%s]: %s" % (st, json.dumps(guard, sort_keys=True)[:600])
    # Pre-guard binary: only exchange-side evidence is available.
    try:
        room = json.load(open(room_p))
        rec = room["account"]["last_reconciliation"]
        age_ms = room["account"]["last_reconciliation_age_ms"]
        unknown = room["execution"]["outbox"]["unknown_in_outbox"]
        positions = rec["positions"]
        resting = rec["resting_orders"]
        ok = rec["ok"]
    except Exception as e:
        return False, f"DEPLOY_ABORT_LIVE_EXPOSURE_UNKNOWN: legacy evidence unreadable ({e})"
    if not ok or age_ms is None or age_ms > MAX_RECON_AGE_MS:
        return False, "DEPLOY_ABORT_LIVE_EXPOSURE_UNKNOWN: reconciliation stale or failed"
    if unknown or resting or positions:
        return False, f"DEPLOY_ABORT_LIVE_EXPOSURE: positions={positions} resting={resting} unknown_outbox={unknown}"
    return True, "LEGACY_EXCHANGE_FLAT_EVIDENCE"


def main():
    state_dir = sys.argv[1] if len(sys.argv) > 1 else "/var/lib/momento/nba-001"
    ok, why = verdict(state_dir)
    print(("DEPLOY_GUARD_OK " if ok else "") + why)
    return 0 if ok else 75


if __name__ == "__main__":
    sys.exit(main())
