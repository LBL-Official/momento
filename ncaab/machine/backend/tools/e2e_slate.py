"""End-to-end local run of the supervisor on a REAL slate date from a STRYKE-NCAAB store (no deploy, no network).

  python tools/e2e_slate.py --store ~/MomentoArchive/ncaab/machine/v1 --date 2026-12-01 --data /tmp/x --n-sims 1000

A fake clock walks from (first tip - 12.5 h) to the last tip in 30-minute steps, so every game of the date gets its T-12 h run with
cutoff = its own due time. The real provider, release refit (PIT), rules and kernel are used. Prints the /api/games view."""
from __future__ import annotations

import argparse, datetime as dt, json, os, sys  # noqa: E401
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--date", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--n-sims", type=int, default=1000)
    ap.add_argument("--max-games", type=int, default=0)
    a = ap.parse_args()
    os.environ["NCAAB_MACHINE_DATA"] = a.data
    os.environ["NCAAB_STRYKE_DATA"] = a.store
    from ncaab_machine import supervisor as SUP, registry as REG
    prov = SUP.StrykeDbProvider(Path(a.store) / "db" / "ncaab_stryke.duckdb")
    games = [g for g in prov.games("2026-27") if g["date_et"] == a.date and g["tip_utc"]]
    if a.max_games:
        games = games[:a.max_games]
    tips = sorted(dt.datetime.fromisoformat(g["tip_utc"]) for g in games)
    clock = {"t": tips[0] - dt.timedelta(hours=12, minutes=30)}
    sup = SUP.Supervisor(prov, Path(a.data), clock=lambda: clock["t"], settings={"n_sims": a.n_sims, "max_per_cycle": 100, "horizon_days": 2},
                         registry=REG.get())
    only = {g["gid"] for g in games}
    orig = prov.slate
    prov.slate = lambda now, h: [g for g in orig(now, h) if g.gid in only]
    while clock["t"] < tips[-1]:
        r = sup.cycle()
        if r["error"]:
            print("CYCLE ERROR", r["error"][:300])
        clock["t"] += dt.timedelta(minutes=30)
    print(json.dumps(sup.status(), indent=1, default=str))
    rows = sup.runs()
    print(f"{len(rows)} runs for {len({r['gid'] for r in rows})}/{len(games)} games; registry: {REG.get().describe()['models'].keys()}")
    for r in rows[:8]:
        print(r["gid"], r["release_id"], r["train_through"], r["classification"], round(r["p_home"], 3), round(r["mean_margin"], 1), round(r["mean_total"], 1))


if __name__ == "__main__":
    main()
