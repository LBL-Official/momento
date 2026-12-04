"""Pregame forecasts of every registered M for the replay games, point in time (cutoff = tip - 1 min), cached as JSONL (resumable).

Candidate pool = the first POOL EVAL games in sha256(salt|game_id) order (outcome-blind); processed in date order (one M1 refit per date);
a game is ELIGIBLE only when every registered M returns a forecast (cold-start / NotEligible / Unavailable games are recorded with the reason and
skipped: the replay measures the live methods, not the M models' coverage). The replay sample is the first N eligible games in sha order.
    python -m lcommon.pregame_cache --pool 56 --out <dir>
"""
from __future__ import annotations
import argparse, datetime as dt, hashlib, json, pathlib, sys, time, traceback

ROOT = pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1"
SALT = "ncaab-live-replay-matrix-v1"


def pool(n, first="2026-11-18"):
    import pandas as pd
    g = pd.read_parquet(ROOT / "prep/games.parquet")
    g["date"] = g["date"].astype(str).str[:10]
    t = pd.read_parquet(ROOT / "prep/team_game.parquet")
    bad = set(t.loc[t.poss < 45, "game_id"])
    g = g[(g.date >= first) & ~g.game_id.isin(bad)]
    g = g.assign(_k=g.game_id.astype(str).map(lambda x: hashlib.sha256(f"{SALT}|{x}".encode()).hexdigest())).sort_values("_k").head(n)
    return g.drop(columns="_k").to_dict("records")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", type=int, default=56)
    ap.add_argument("--out", required=True)
    ap.add_argument("--first", default="2026-11-18")
    ap.add_argument("--n-sims", type=int, default=2000)
    a = ap.parse_args()
    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "backend")]
    from ncaab_machine import supervisor as SUP, registry as RG
    prov = SUP.StrykeDbProvider(ROOT / "db/ncaab_stryke.duckdb")
    reg = RG.get(rediscover=True)
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    f = out / "pregame.jsonl"
    done = {(json.loads(x)["gid"], json.loads(x)["m"]) for x in f.read_text().splitlines()} if f.exists() else set()
    games = sorted(pool(a.pool, a.first), key=lambda g: (str(g["date"])[:10], str(g["game_id"])))
    t0 = time.time()
    for g in games:
        gid = str(g["game_id"])
        row = prov._q("select date_utc, neutral_site, venue_state from games where game_id = ?", [gid])
        if not row:
            continue
        du, neu, vs = row[0]
        tip = du.replace(tzinfo=dt.timezone.utc)
        cut = tip - dt.timedelta(minutes=1)
        game = SUP.Game(gid, str(g["home"]), str(g["away"]), tip, bool(neu), str(g["date"])[:10], vs)
        fp, av = prov.availability(game, cut)
        av = {**av, "venue_state": vs}
        inp = RG.GameInputs(gid, game.home, game.away, tip, game.date_et, bool(neu), cut, cut, int(hashlib.sha256(gid.encode()).hexdigest()[:8], 16),
                            availability_fp=fp, availability=av, provider=prov, n_sims=a.n_sims)
        for m, mod in sorted(reg.models.items()):
            if (gid, m) in done:
                continue
            rec = {"gid": gid, "m": m, "date": game.date_et}
            try:
                fc = mod.predict(inp)
                pace = None
                try:
                    pace = fc.document["provenance"]["pace_estimate"]["target_team_possessions_per_regulation"]
                except Exception:       # noqa: BLE001
                    pace = (fc.extras or {}).get("pace")
                rec.update(ok=True, version=fc.model_version, p_home=fc.p_home, margin=fc.margin, total=fc.total, pace=pace, p_ot=fc.p_ot,
                           fingerprint=(fc.provenance or {}).get("config_fingerprint") or (fc.provenance or {}).get("fingerprint"), availability_fp=fp)
            except Exception as e:      # noqa: BLE001
                rec.update(ok=False, error=f"{type(e).__name__}: {str(e)[:200]}")
            with f.open("a") as fh:
                fh.write(json.dumps(rec, default=float) + "\n")
        print(gid, game.date_et, round(time.time() - t0), "s", flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()
