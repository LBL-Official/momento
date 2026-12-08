"""Replay one game at its three checkpoints (spec §2/§8): snapshots + the models' pregame forecasts + the live methods' forecasts at halftime and at the
first observed second-half media timeout. The live session's forecasts and the site's Full Game page call `replay_game()` (same code path as the CLI).

  python -m ncaab_machine.replay_cli --gid 401927398 --store ~/MomentoArchive/ncaab/machine/v1 [--models M1,M5] [--live L1,L2,L3,L4,L5,L7,L8]
         [--basis event_time|receipt_time_reconstructed] [--n-sims 2000] [--save --data DIR] [--json]

Pregame forecasts use cutoff = tip - 12 h (PIT fit by each model). Live forecasts replay the stored plays as observations up to and including the trigger play
(the adapter never sees a later play) and keep the forecast the adapter publishes AT that play; none published -> reported as none, never filled.
--save appends to the immutable prediction store (first save of a key is the original; re-saves are new versions, the original stays readable)."""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import os
import sys
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

TRIGGER_SEQ = {"halftime": "halftime", "media_2h": "media_2h"}


def _jsonable(o):
    return json.loads(json.dumps(o, default=lambda x: x.isoformat() if hasattr(x, "isoformat") else (list(x) if isinstance(x, (set, tuple)) else str(x))))


def replay_game(store: Path, gid: str, models: list[str] | None = None, lives: list[str] | None = None, basis: str = "event_time", n_sims: int = 2000,
                cutoff_h: float = 12.0, save: bool = False, data_dir: Path | None = None, with_path: bool = False, registry=None, provider=None, live_models: list[str] | None = None) -> dict:
    from . import checkpoints as CP, multi, registry as REG, supervisor as SUP
    db = Path(store) / "db" / "ncaab_stryke.duckdb"
    os.environ.setdefault("NCAAB_STRYKE_DATA", str(store))
    prov = provider or SUP.StrykeDbProvider(db)
    game, plays = CP.load_game(db, gid)
    reg = registry or REG.get()
    models = models or ["M1"]
    lives = lives or []
    cutoff = game["tip"] - dt.timedelta(hours=cutoff_h)
    gm = SUP.Game(gid, game["home"], game["away"], game["tip"], game["neutral"], game["date_et"])
    fp, det = prov.availability(gm, cutoff)
    out = {"game": _jsonable({k: v for k, v in game.items()}), "basis": basis, "cutoff": cutoff.isoformat(), "forecasts": {}, "live": {}}
    pre: dict = {}
    for mid in models:
        inp = REG.GameInputs(gid=gid, home=game["home"], away=game["away"], tip=game["tip"], date_et=game["date_et"], neutral=game["neutral"], cutoff=cutoff, now=cutoff,
                             seed=multi.seed_for(gid, mid, cutoff.isoformat()), availability_fp=fp, availability=det, n_sims=n_sims, provider=prov)
        try:
            fc = reg.models[mid].predict(inp)
            pre[mid] = fc
            out["forecasts"][mid] = {"status": "ok", "model_version": fc.model_version, "p_home": fc.p_home, "margin": fc.margin, "total": fc.total, "p_ot": fc.p_ot,
                                     "provenance": {k: fc.provenance.get(k) for k in ("coefficients", "pace_estimate", "config_fingerprint") if fc.provenance}}
        except (REG.NotEligible, REG.Unavailable) as e:
            out["forecasts"][mid] = {"status": type(e).__name__, "reason": str(e)[:200]}
        except Exception as e:  # noqa: BLE001
            out["forecasts"][mid] = {"status": "error", "reason": f"{type(e).__name__}: {str(e)[:200]}"}
    tr = {m: out["forecasts"][m].get("provenance", {}).get("coefficients") or {} for m in pre}
    inputs_ts = {"availability_known_through_ns": det.get("known_through_ns"), "coefficient_train_through": {m: (v or {}).get("train_through") for m, v in tr.items()}}
    snaps = {c: CP.snapshot(game, plays, c, basis, cutoff_h, inputs_ts) for c in CP.CHECKPOINTS}
    out["snapshots"] = _jsonable(snaps)
    # live forecasts at each state checkpoint
    plays_d, _ = CP.dedup_order(plays)
    ident = CP.identify(plays_d)
    obs_all = prov.observations(gid, 0)
    trig_of = {c: (ident[c]["seq"] if snaps[c]["status"] == "ok" else None) for c in ("halftime", "media_2h")}
    for mid, fc in pre.items():
        for lid in (lives if (not live_models or mid in live_models) else []):
            if lid not in reg.live:
                out["live"][f"{mid}x{lid}"] = {"status": "NOT_REGISTERED"}
                continue
            res = {c: ({"status": "unavailable", "reason": snaps[c].get("reason")} if trig_of[c] is None else {"status": "none", "reason": "adapter published no forecast at this play"})
                   for c in ("halftime", "media_2h")}
            path = []
            try:
                ad = reg.live[lid]
                inp = REG.GameInputs(gid=gid, home=game["home"], away=game["away"], tip=game["tip"], date_et=game["date_et"], neutral=game["neutral"], cutoff=cutoff, now=game["tip"],
                                     seed=multi.seed_for(gid, mid + lid, cutoff.isoformat()), availability_fp=fp, availability=det, provider=prov)
                st = ad.start(inp, fc)
                for o in obs_all:                                      # ONE ordered pass: a forecast at play k only ever saw plays <= k
                    if o.kind not in ad.needs_kinds and o.kind != "final":
                        continue
                    st, lf = ad.update(st, o)
                    sq = (o.payload or {}).get("seq")
                    if lf is None:
                        continue
                    d = _jsonable(dataclasses.asdict(lf)) if dataclasses.is_dataclass(lf) else _jsonable(vars(lf))
                    for c in ("halftime", "media_2h"):
                        if trig_of[c] is not None and sq == trig_of[c]:
                            res[c] = {"status": "ok", "forecast": d}
                    path.append({"seq": sq, "period": o.period, "clock_s": o.clock_s, "home": o.home_score, "away": o.away_score, "event_ns": o.received_ns,
                                 "p_home": d.get("p_home"), "margin_mean": d.get("margin_mean"), "total_mean": d.get("total_mean")})
            except Exception as e:  # noqa: BLE001
                for c in res:
                    if res[c]["status"] != "ok":
                        res[c] = {"status": "error", "reason": f"{type(e).__name__}: {str(e)[:200]}"}
            if with_path:
                res["path"] = {"note": "every forecast the adapter published over the full replay; each uses only plays up to its own seq (event-time basis; receipt times reconstructed)", "points": path}
            out["live"][f"{mid}x{lid}"] = res
    if save:
        from .prediction_store import PredictionStore
        ps = PredictionStore(data_dir)
        saved = []
        for mid, f in out["forecasts"].items():
            if f["status"] == "ok":
                saved.append(ps.save(gid=gid, checkpoint="pregame", kind="pregame", model=mid, live=None, basis=basis, snapshot_sha256=snaps["pregame"]["sha256"],
                                     payload={k: f[k] for k in ("p_home", "margin", "total", "p_ot")}, model_version=f["model_version"], cutoff=out["cutoff"])["id"])
        for pair, res in out["live"].items():
            for c, r in ({k: v for k, v in res.items() if k in ("halftime", "media_2h")} if isinstance(res, dict) and "status" not in res else {}).items():
                if r.get("status") == "ok":
                    m, l = pair.split("x")
                    saved.append(ps.save(gid=gid, checkpoint=c, kind="live", model=m, live=l, basis=basis, snapshot_sha256=snaps[c]["sha256"], payload=r["forecast"],
                                         model_version=out["forecasts"][m]["model_version"], cutoff=snaps[c]["decision"]["event_time_ns"] and str(snaps[c]["decision"]["event_time_ns"]) or "")["id"])
        out["saved_ids"] = saved
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ncaab_machine.replay_cli")
    ap.add_argument("--gid", required=True)
    ap.add_argument("--store", required=True)
    ap.add_argument("--models", default="M1")
    ap.add_argument("--live", default="")
    ap.add_argument("--basis", default="event_time", choices=["event_time", "receipt_time_reconstructed"])
    ap.add_argument("--n-sims", type=int, default=2000)
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--data", default=None)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    r = replay_game(Path(a.store), a.gid, [x for x in a.models.split(",") if x], [x for x in a.live.split(",") if x], a.basis, a.n_sims, save=a.save, data_dir=Path(a.data) if a.data else None)
    if a.json:
        print(json.dumps(r, indent=1))
        return 0
    g = r["game"]
    print(f"{g['gid']} {g['home']} v {g['away']} tip {g['tip']} final {g['final']} class {g['game_class']} neutral {g['neutral']} basis {r['basis']}")
    for c, s in r["snapshots"].items():
        sc = s.get("score")
        print(f"[{c}] {s['status']} sha {s['sha256'][:12]} " + (f"score {sc['home']}-{sc['away']} period {s['decision']['period']} clock {s['decision']['clock_s']} events {s['events_included']}" if sc else (s.get("reason") or f"cutoff {s['decision']['cutoff']}")))
    for m, f in r["forecasts"].items():
        print(f"  pregame {m}: " + (f"p_home {f['p_home']:.3f} margin {f['margin']['mean']:.1f} total {(f['total'] or {}).get('mean', float('nan')):.1f}" if f["status"] == "ok" else f"{f['status']}: {f.get('reason')}"))
    for pair, res in r["live"].items():
        for c, x in ({k: v for k, v in res.items() if k in ("halftime", "media_2h")} if "status" not in res else {}).items():
            fc = x.get("forecast") or {}
            print(f"  live {pair} @ {c}: {x['status']} " + (f"p_home {fc.get('p_home'):.3f}" if fc.get("p_home") is not None else (x.get('reason') or '')))
    if "saved_ids" in r:
        print("saved", len(r["saved_ids"]), "records")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
