"""Chronological PIT backfill of every registered model on finished 2026-27 games (supervisor path: registry.predict(GameInputs)).

For each game: cutoff = tip - 12 h (the supervisor's initial trigger), inputs = what the store/provider knows at that cutoff,
coefficients refit strictly before min(game ET date, cutoff ET date) by each model. Resumable JSONL (skips done (gid, model)).
Records status ok | not_eligible | unavailable | error with the reason, so cold-start counts are measured, never dropped.
  python tools/backfill_models.py --store ~/MomentoArchive/ncaab/machine/v1 --out ~/MomentoArchive/ncaab/machine/v1/compare [--dates 2026-11-24 ...]
One heavy job at a time (RAM rule); this process is single-threaded apart from the models' own limits."""
from __future__ import annotations

import argparse, datetime as dt, json, os, resource, sys, time, warnings  # noqa: E401
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--dates", nargs="*")
    ap.add_argument("--n-sims", type=int, default=2000)
    ap.add_argument("--models", nargs="*")
    ap.add_argument("--offset-h", type=float, default=12.0)
    a = ap.parse_args()
    os.environ["NCAAB_STRYKE_DATA"] = a.store
    from ncaab_machine import registry as REG, supervisor as SUP, multi
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    f = out / "forecasts.jsonl"
    done = set()
    if f.exists():
        for line in f.read_text().splitlines():
            r = json.loads(line)
            done.add((r["gid"], r["model_id"]))
    db = Path(a.store) / "db" / "ncaab_stryke.duckdb"
    prov = SUP.StrykeDbProvider(db)
    reg = REG.get()
    models = {k: v for k, v in sorted(reg.models.items()) if not a.models or k in a.models}
    games = [g for g in prov.games("2026-27") if g["final_score"] and g["tip_utc"] and (not a.dates or g["date_et"] in a.dates)]
    games.sort(key=lambda g: (g["tip_utc"], g["gid"]))
    print(f"{len(games)} finished games, models {list(models)}, load_errors {list(reg.load_errors)}", flush=True)
    t0 = time.time()
    n = 0
    with f.open("a") as fh:
        for g in games:
            tip = dt.datetime.fromisoformat(g["tip_utc"])
            cut = tip - dt.timedelta(hours=a.offset_h)
            gm = SUP.Game(g["gid"], g["home"]["id"], g["away"]["id"], tip, g["neutral"], g["date_et"])
            todo = [m for m in models if (g["gid"], m) not in done]
            if not todo:
                continue
            fp, det = prov.availability(gm, cut)
            for mid in todo:
                inp = REG.GameInputs(gid=gm.gid, home=gm.home, away=gm.away, tip=tip, date_et=gm.date_et, neutral=gm.neutral, cutoff=cut, now=cut,
                                     seed=multi.seed_for(gm.gid, mid, cut.isoformat()), availability_fp=fp, availability=det, n_sims=a.n_sims, provider=prov)
                t1 = time.time()
                rec = {"gid": gm.gid, "model_id": mid, "date_et": gm.date_et, "tip": tip.isoformat(), "cutoff": cut.isoformat(), "neutral": gm.neutral,
                       "home": g["home"], "away": g["away"], "home_score": g["final_score"]["home"], "away_score": g["final_score"]["away"]}
                try:
                    fc = models[mid].predict(inp)
                    rec |= {"status": "ok", "model_version": fc.model_version, "p_home": fc.p_home, "margin_mean": (fc.margin or {}).get("mean"),
                            "margin_sd": (fc.margin or {}).get("sd"), "total_mean": (fc.total or {}).get("mean"), "total_sd": (fc.total or {}).get("sd"),
                            "p_ot": fc.p_ot}
                except REG.NotEligible as e:
                    rec |= {"status": "not_eligible", "reason": str(e)[:200]}
                except REG.Unavailable as e:
                    rec |= {"status": "unavailable", "reason": str(e)[:200]}
                except Exception as e:  # noqa: BLE001
                    rec |= {"status": "error", "reason": f"{type(e).__name__}: {str(e)[:200]}"}
                rec["runtime_s"] = round(time.time() - t1, 2)
                fh.write(json.dumps(rec, default=float) + "\n")
                fh.flush()
                n += 1
            if n and n % 200 < len(models):
                print(f"{g['date_et']} {n} forecasts, {time.time() - t0:.0f}s, maxrss {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6:.2f} GB", flush=True)
    print(f"done {n} forecasts in {time.time() - t0:.0f}s; maxrss {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6:.2f} GB", flush=True)


if __name__ == "__main__":
    main()
