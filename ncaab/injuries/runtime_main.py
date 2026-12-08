"""Runtime entry that activates the listing overlay WITHOUT editing any other session's files:
    python -m ncaab.injuries.runtime_main run        (same arguments as `python -m ncaab_machine.supervisor`)
Monkey-patches four documented seams, all guarded by NCAAB_INJURY_DB (unset or store missing -> every seam is a pass-through):
  1. supervisor.StrykeDbProvider.availability  -> fingerprint/detail include the listings known at the cutoff (a status change = lineup_change rerun)
  2. mm.runtime.game_dict                       -> carries cutoff_ns
  3. mm.avail.AvailLayer.game_features/candidates -> listed candidates get p_play = calibrated P(plays | status) (M5, M6, M7 read this; M2 reads the fingerprint)
  4. mm.dataset.Store.avail                     -> per-game cache keyed by (gid, cutoff_ns) so a rerun at a later cutoff is not served a stale value
If a target is missing/renamed the overlay is NOT installed, the failure is logged loudly and recorded in injury_overlay.json (health check FAILs); the runtime still starts.
"""
from __future__ import annotations
import datetime as dt
import json
import os
import sys
import threading
import time
from pathlib import Path

from . import overlay as OV

_ASOF = threading.local()
STATE = {"installed": False, "error": None, "calls": 0, "listings_last": None, "db": None, "cycles": 0}


def _heartbeat(force=False):
    d = os.environ.get("NCAAB_MACHINE_DATA")
    if not d:
        return
    now = time.time()
    if not force and now - STATE.get("_hb", 0) < 30:
        return
    STATE["_hb"] = now
    try:
        p = Path(d) / "injury_overlay.json"
        p.write_text(json.dumps({"installed": STATE["installed"], "error": STATE["error"], "calls": STATE["calls"], "cycles": STATE.get("cycles", 0), "db": STATE["db"], "listings_last": STATE["listings_last"],
                                 "heartbeat_utc": dt.datetime.now(dt.timezone.utc).isoformat()}))
    except OSError:
        pass


def install() -> bool:
    db = OV.db_path()
    STATE["db"] = str(db) if db else None
    try:
        from ncaab_machine import supervisor as SUP
        from ncaab_machine.mm import avail as AV, dataset as DS, runtime as RT
        assert hasattr(SUP.StrykeDbProvider, "availability") and hasattr(AV.AvailLayer, "game_features") and hasattr(AV.AvailLayer, "candidates")
        assert hasattr(DS.Store, "avail") and hasattr(RT, "game_dict")
    except Exception as e:   # noqa: BLE001
        STATE["error"] = f"{type(e).__name__}: {e}"
        print("INJURY OVERLAY NOT INSTALLED:", STATE["error"], file=sys.stderr, flush=True)
        _heartbeat(True)
        return False

    o_avail = SUP.StrykeDbProvider.availability

    def availability(self, game, as_of):
        fp, detail = o_avail(self, game, as_of)
        con = OV.open_ro()
        if con is None:
            return fp, detail
        try:
            ns = int(as_of.timestamp() * 1e9)
            ls = OV.listings_at(con, (str(game.home), str(game.away)), ns)
            STATE["calls"] += 1
            STATE["listings_last"] = len(ls)
            _heartbeat()
            return OV.merge_availability(fp, detail, ls, ns)
        except Exception as e:   # noqa: BLE001  never break the base runtime for a listing problem
            print("injury overlay availability error:", repr(e), file=sys.stderr, flush=True)
            return fp, detail
        finally:
            con.close()
    SUP.StrykeDbProvider.availability = availability

    o_gd = RT.game_dict

    def game_dict(inputs):
        d = o_gd(inputs)
        c = getattr(inputs, "cutoff", None)
        if c is not None:
            d["cutoff_ns"] = int(c.timestamp() * 1e9)
        return d
    RT.game_dict = game_dict

    o_gf, o_c = AV.AvailLayer.game_features, AV.AvailLayer.candidates

    def game_features(self, g, date_et=None):
        _ASOF.v = g.get("cutoff_ns")
        try:
            return o_gf(self, g, date_et)
        finally:
            _ASOF.v = None

    def candidates(self, team, gid, date_et):
        out = o_c(self, team, gid, date_et)
        ns = getattr(_ASOF, "v", None)
        if ns is None or not out:
            return out
        con = OV.open_ro()
        if con is None:
            return out
        try:
            ls = [x for x in OV.listings_at(con, (str(team),), ns)]
            return OV.overlay_candidates(out, ls)
        except Exception as e:   # noqa: BLE001
            print("injury overlay candidates error:", repr(e), file=sys.stderr, flush=True)
            return out
        finally:
            con.close()
    AV.AvailLayer.game_features, AV.AvailLayer.candidates = game_features, candidates

    o_sa = DS.Store.avail

    def store_avail(self, g):
        cut = g.get("cutoff_ns")
        keys = self.__dict__.setdefault("_avail_cut", {})
        if g["gid"] in self._avail and keys.get(g["gid"]) != cut:
            del self._avail[g["gid"]]
        keys[g["gid"]] = cut
        return o_sa(self, g)
    DS.Store.avail = store_avail

    o_cycle = SUP.Supervisor.cycle           # 2026-12-07: the heartbeat used to be written only inside `availability` (42 calls, 40 h old with no game to watch): now every supervisor cycle

    def cycle(self, *a, **k):
        try:
            return o_cycle(self, *a, **k)
        finally:
            STATE["cycles"] = STATE.get("cycles", 0) + 1
            _heartbeat()
    SUP.Supervisor.cycle = cycle
    STATE["installed"] = True
    print(f"injury overlay installed (db={db}, statuses={sorted(OV.STATUS_TABLE)})", flush=True)
    _heartbeat(True)
    return True


def main(argv=None) -> int:
    install()
    from ncaab_machine import supervisor as SUP
    return SUP.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
