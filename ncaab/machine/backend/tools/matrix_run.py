"""Run all 64 M x L cells through the supervisor path on real finished games (receipt-time replay) and store per-cell results.
  python tools/matrix_run.py --store ~/MomentoArchive/ncaab/machine/v1 --date 2026-11-28 --n 6 --data <dir> --n-sims 1000
Phase 1: supervisor T-12h cycle (all registered models, real provider, PIT). Phase 2: for each game, clock = tip + 4 h and every (M, L) cell replays
the stored plays as observations (matrix_run.run_matrix). Writes <data>/matrix/cells.jsonl; prints the aggregate."""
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
    ap.add_argument("--n", type=int, default=6)
    ap.add_argument("--data", required=True)
    ap.add_argument("--n-sims", type=int, default=1000)
    ap.add_argument("--skip-pregame", action="store_true")
    a = ap.parse_args()
    os.environ["NCAAB_MACHINE_DATA"], os.environ["NCAAB_STRYKE_DATA"] = a.data, a.store
    from ncaab_machine import registry as REG, supervisor as SUP, multi, matrix_run as MR
    prov = SUP.StrykeDbProvider(Path(a.store) / "db" / "ncaab_stryke.duckdb")
    games = [g for g in prov.games("2026-27") if g["date_et"] == a.date and g["final_score"] and g["tip_utc"]]
    games = [g for g in sorted(games, key=lambda g: g["tip_utc"]) if prov.observations(g["gid"], 0)][:a.n]       # games WITH stored plays
    gl = [SUP.Game(g["gid"], g["home"]["id"], g["away"]["id"], dt.datetime.fromisoformat(g["tip_utc"]), g["neutral"], g["date_et"]) for g in games]
    clock = {"t": min(g.tip for g in gl) - dt.timedelta(hours=11, minutes=59)}
    reg = REG.get()
    sup = SUP.Supervisor(prov, Path(a.data), clock=lambda: clock["t"], settings={"n_sims": a.n_sims, "max_per_cycle": 100, "horizon_days": 2}, registry=reg)
    prov.slate = lambda now, h: [g for g in gl if g.tip >= now]
    t0 = time.time()
    if not a.skip_pregame:
        # one cycle per distinct due time so every game gets its own T-12h cutoff
        for g in sorted(gl, key=lambda g: g.tip):
            clock["t"] = g.tip - dt.timedelta(hours=11, minutes=59)
            sup.cycle()
    print(f"pregame {time.time() - t0:.0f}s: models per game", dict(sup.db.execute("SELECT model_id, count(DISTINCT gid) FROM forecasts GROUP BY 1").fetchall()), flush=True)
    live = multi.LiveRunner(sup, reg, lambda: clock["t"])
    t1 = time.time()
    r = MR.run_matrix(live, [g.gid for g in gl], lambda gid: next(x.tip for x in gl if x.gid == gid) + dt.timedelta(hours=4), Path(a.data))
    print(f"matrix {time.time() - t1:.0f}s", r, flush=True)
    agg = MR.aggregate(Path(a.data), reg)
    Path(a.data, "matrix", "aggregate.json").write_text(json.dumps(agg, indent=1))
    print(json.dumps(agg["summary"]), "serving", agg["cells_serving"], "/64; declared", agg["cells_declared"])
    for m in MR.M_IDS:
        print(m, " ".join(f"{agg['cells'][f'{m}x{l}']['status'][:6]:>6}" + f"({agg['cells'][f'{m}x{l}']['served']}/{agg['cells'][f'{m}x{l}']['total']})" for l in MR.L_IDS))


if __name__ == "__main__":
    main()
