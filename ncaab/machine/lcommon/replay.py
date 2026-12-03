"""Replay harness: the live methods on real 2026-27 games, decision by decision, from the stored STRYKE-NCAAB play-by-play.

Split (declared before any result was read): constants / L8 / drift fitted on DEV (games <= 2026-11-17); this replay uses EVAL games
(>= 2026-11-18) only. M1 is refit as of each game date (PIT). Receipt time is reconstructed (wallclock + 60 s; pit_basis=reconstructed).
Kalshi game-winner quotes (h2pace panel, 2026-11-18..23) feed L5 where they exist. Sample: sha256(salt|game_id) order, first N, outcome-blind.
All scores are DESCRIPTIVE mechanics evidence on a small sample; nothing here is a skill claim.
    python -m lcommon.replay --n 40 --out <dir>
"""
from __future__ import annotations
import argparse, hashlib, json, pathlib, sys, time
import numpy as np

ROOT = pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1"
QUOTES = pathlib.Path.home() / "MomentoArchive/ncaab/h2pace/panel"
EVAL_FIRST = "2026-11-18"
SALT = "ncaab-live-replay-v1"
PLAY_COLS = ("game_id, seq, period, clock_seconds, type_text, text, team_id, athlete_id_1, scoring, score_value, away_score, home_score, wallclock_ns")


def sample_games(prep, n, first=EVAL_FIRST):
    import pandas as pd
    g = pd.read_parquet(prep / "games.parquet")
    g["date"] = g["date"].astype(str).str[:10]
    t = pd.read_parquet(prep / "team_game.parquet")
    bad = set(t.loc[t.poss < 45, "game_id"])
    g = g[(g.date >= first) & ~g.game_id.isin(bad)]
    key = lambda x: hashlib.sha256(f"{SALT}|{x}".encode()).hexdigest()    # noqa: E731
    g = g.assign(_k=g.game_id.astype(str).map(key)).sort_values("_k").head(n)
    return g.drop(columns="_k").to_dict("records")


def load_quotes(game, panel=QUOTES):
    """Home-YES Kalshi quotes (receipt = collector wall_ns) for a game, or None."""
    import pandas as pd
    gm = pd.read_parquet(panel / "games.parquet", columns=["espn_id", "game_key", "home_code"])
    r = gm[gm.espn_id.astype(str) == str(game["game_id"])]
    if r.empty:
        return None
    tick = f"{r.iloc[0].game_key}-{r.iloc[0].home_code}"
    out = []
    for d in {str(game["date"])[:10], (pd.Timestamp(str(game["date"])[:10]) + pd.Timedelta(days=1)).date().isoformat()}:
        f = panel / "quotes" / f"{d}.parquet"
        if f.exists():
            q = pd.read_parquet(f, filters=[("ticker", "==", tick)])
            out.append(q)
    if not out:
        return None
    q = pd.concat(out).sort_values("wall_ns")
    return q if len(q) else None


def market_obs(q, decision_ns, window_s=600):
    from .interface import MarketObs
    if q is None:
        return ()
    lo = decision_ns - int(window_s * 1e9)
    w = q[(q.wall_ns <= decision_ns) & (q.wall_ns >= lo)]
    obs = []
    for r in w.itertuples():
        bid, ask = r.yes_bid_e4 / 1e4, r.yes_ask_e4 / 1e4
        if ask <= bid or ask - bid > 0.2 or not (0 < bid < 1):
            continue
        obs.append(MarketObs(int(r.wall_ns), (bid + ask) / 2.0, "kalshi", "home_yes", ask - bid))
    return tuple(obs[-20:])


def main():
    import duckdb
    from . import core
    from .events import Builder, triggers
    from .interface import METHODS
    from .snapshot import freeze
    from .deadline import Budget
    from .providers import M1Provider, _backend
    from . import playertable as PT, avail as AV
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--out", required=True)
    ap.add_argument("--n-sims-contract", type=int, default=2000)
    a = ap.parse_args()
    _backend()
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    import l1, l2, l3, l4, l5, l6, l7, l8      # noqa: F401  (registers the methods)
    from ncaab_machine import releases as R
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend/tools/v1"))
    from common import team_rows
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    games = sample_games(ROOT / "prep", a.n)
    spec = R.load("ncaab-machine-mcs1/1.0.0")
    prov = M1Provider(spec, team_rows(), a.n_sims_contract)
    con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    cid = core.constants()["constants_id"]
    rows = []
    t0 = time.time()
    for gi, g in enumerate(games):
        gid = str(g["game_id"])
        date = str(g["date"])[:10]
        pl = con.execute(f"SELECT {PLAY_COLS} FROM plays WHERE game_id = ? ORDER BY seq", [gid]).fetchdf().to_dict("records")
        if len(pl) < 150:
            continue
        gm = dict(g, date_et=date, home=str(g["home"]), away=str(g["away"]))
        try:
            k = prov(gm)
        except Exception as e:      # noqa: BLE001
            rows.append({"game_id": gid, "error": f"contract: {e!r}"})
            continue
        y = float(g["home_score"] > g["away_score"])
        table = PT.build(ROOT / "db/ncaab_stryke.duckdb", date, [gm["home"], gm["away"]])
        starters = con.execute("SELECT team_id, athlete_id FROM player_game WHERE game_id = ? AND starter", [gid]).fetchall()
        k.provenance["player_g40"] = table
        q = load_quotes(g)
        trg = triggers(pl, gid, gm["home"], gm["away"], starters=starters)
        for t in trg:
            st = t["state"]
            mk = market_obs(q, t["receipt_ns"])
            snap = freeze(st, k, t["receipt_ns"], avail=(), market=mk, constants_id=cid)
            base = {"game_id": gid, "date": date, "trigger": t["kind"], "seq": t["seq"], "elapsed_s": st.elapsed_s, "margin": st.margin, "y_home": y,
                    "p_pregame": k.p_home, "n_quotes": len(mk), "n_poss_seen": sum(st.poss_n)}
            for lid, cls in sorted(METHODS.items()):
                if lid == "L8":
                    variants = ["L8_LEARNED_STATE_ONLY", "L8_ANALYTIC_FUND_PRIOR"]
                else:
                    variants = [None]
                for v in variants:
                    m = cls(variant=v) if v else cls()
                    f = m.forecast(snap, Budget(trigger=t["kind"] if t["kind"] != "TIP" else "TIP"))
                    rows.append({**base, "method": lid if not v else v, "status": f.status, "p_home": f.p_home, "flags": f.flags, "runtime_s": f.runtime_s,
                                 "on_time": f.deadline.get("on_time"), "err": (f.error or {}).get("kind"), "mc_se": f.mc_se, "channel": f.extra.get("channel")})
        print(gi + 1, "/", len(games), gid, len(trg), "triggers", round(time.time() - t0), "s", flush=True)
    (out / "replay_rows.json").write_text(json.dumps(rows, default=float))
    print("rows", len(rows))


if __name__ == "__main__":
    main()
