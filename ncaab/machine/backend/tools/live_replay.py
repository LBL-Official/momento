"""Run L1-L8 through the supervisor path on FINISHED games with receipt-time replay (no network, no deploy).
For each selected game: Supervisor T-12h run (all registered models, real provider) -> clock = tip + 4 h -> multi.LiveRunner replays the stored
plays as receipt-ordered observations (received_ns = the play's recorded wallclock; reconstructed for backfilled games) into every ACTIVE
pairing (M x L declared by the adapter). Reports per pairing: games run, live forecasts, errors, seconds per game.
  python tools/live_replay.py --store ... --date 2026-11-24 --n 4 --data /tmp/x --n-sims 1000"""
from __future__ import annotations

import argparse, datetime as dt, json, os, sys, time, warnings  # noqa: E401
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--date", required=True)
    ap.add_argument("--n", type=int, default=4)
    ap.add_argument("--data", required=True)
    ap.add_argument("--n-sims", type=int, default=1000)
    a = ap.parse_args()
    os.environ["NCAAB_MACHINE_DATA"], os.environ["NCAAB_STRYKE_DATA"] = a.data, a.store
    from ncaab_machine import registry as REG, supervisor as SUP, multi
    prov = SUP.StrykeDbProvider(Path(a.store) / "db" / "ncaab_stryke.duckdb")
    games = sorted((g for g in prov.games("2026-27") if g["date_et"] == a.date and g["final_score"] and g["tip_utc"]), key=lambda g: g["tip_utc"])[:a.n]
    only = {g["gid"] for g in games}
    clock = {"t": dt.datetime.fromisoformat(games[-1]["tip_utc"]) - dt.timedelta(hours=11, minutes=59)}
    reg = REG.get()
    sup = SUP.Supervisor(prov, Path(a.data), clock=lambda: clock["t"], settings={"n_sims": a.n_sims, "max_per_cycle": 50, "horizon_days": 2}, registry=reg)
    gl = [SUP.Game(g["gid"], g["home"]["id"], g["away"]["id"], dt.datetime.fromisoformat(g["tip_utc"]), g["neutral"], g["date_et"]) for g in games]
    prov.slate = lambda now, h: [g for g in gl if g.tip >= now]      # finished games, as if still upcoming
    t0 = time.time()
    r = sup.cycle()
    print("pregame cycle", round(time.time() - t0), "s", json.dumps(r["actions"], default=str)[:600], r["error"], flush=True)
    for row in sup.db.execute("SELECT model_id, status, count(*) n FROM model_status GROUP BY 1,2 ORDER BY 1").fetchall():
        print("  model_status", dict(row))
    live = multi.LiveRunner(sup, reg, lambda: clock["t"])
    res = {}
    for g in games:
        clock["t"] = dt.datetime.fromisoformat(g["tip_utc"]) + dt.timedelta(hours=4)
        t1 = time.time()
        r = live.cycle()
        print(g["gid"], "live", r, f"{time.time() - t1:.1f}s", flush=True)
    recs = live.records()
    by = {}
    for x in recs:
        by.setdefault(x["pairing"], {"games": set(), "n": 0})
        by[x["pairing"]]["games"].add(x["gid"]); by[x["pairing"]]["n"] += 1  # noqa: E702
    print("ACTIVE", [f"{m}x{l}" for m, l in reg.active_pairings()])
    for p in sorted({f"{m}x{l}" for m, l in reg.active_pairings()}):
        b = by.get(p, {"games": set(), "n": 0})
        tm = live.timings.get(p, [])
        errs = [v for (gid, pp), v in live.errors.items() if pp == p]
        print(f"{p}: games_with_forecasts={len(b['games'])}/{len(games)} live_forecasts={b['n']} errors={len(errs)} sec_per_game_mean={sum(tm) / max(len(tm), 1):.1f} {errs[:1]}")
    Path(a.data, "live_replay_summary.json").write_text(json.dumps({"date": a.date, "games": [g["gid"] for g in games], "by_pairing": {k: {"games": sorted(v["games"]), "n": v["n"]} for k, v in by.items()},
                                                                   "errors": {f"{k[0]}:{k[1]}": v for k, v in live.errors.items()}, "timings": {k: sum(v) for k, v in live.timings.items()}}, indent=1))


if __name__ == "__main__":
    main()
