"""Completion pass + site export (spec §7/§8): replay every finished game of a date range at the three checkpoints, SAVE the predictions (immutable store),
and write per-game JSON for the Full Game / Results pages.
  python tools/replay_batch.py --store ~/MomentoArchive/ncaab/machine/v1 --dates 2026-11-28 2026-11-29 2026-11-30 --out ~/MomentoArchive/ncaab/machine/export/site/v1 \
      --pred-dir ~/MomentoArchive/ncaab/machine/v1/predictions_holdout [--models M1,...,M8] [--live L2,L3,L4,L5,L7,L8] [--live-models M1,M5]
Resumable (a game whose JSON exists is skipped). One process, sequential (RAM rule). Schema: docs/SITE_EXPORT_SCHEMA.md."""
from __future__ import annotations

import argparse, json, shutil, sys, time, warnings  # noqa: E401
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--dates", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--pred-dir", required=True)
    ap.add_argument("--models", default="M1,M2,M3,M4,M5,M6,M7,M8")
    ap.add_argument("--live", default="L2,L3,L4,L5,L7,L8")
    ap.add_argument("--live-models", default="M1,M5")
    ap.add_argument("--n-sims", type=int, default=2000)
    ap.add_argument("--max-games", type=int, default=0)
    a = ap.parse_args()
    import os
    os.environ["NCAAB_STRYKE_DATA"] = a.store
    from ncaab_machine import replay_cli, registry as REG, supervisor as SUP, checkpoints as CP
    store = Path(a.store)
    out = Path(a.out); (out / "games").mkdir(parents=True, exist_ok=True)
    prov = SUP.StrykeDbProvider(store / "db" / "ncaab_stryke.duckdb")
    reg = REG.get()
    games = [g for g in prov.games("2026-27") if g["date_et"] in a.dates and g["final_score"] and g["tip_utc"]]
    games.sort(key=lambda g: (g["tip_utc"], g["gid"]))
    if a.max_games:
        games = games[:a.max_games]
    kal = {}
    kf = store / "compare" / "kalshi_quotes.jsonl"
    if kf.exists():
        for line in kf.read_text().splitlines():
            r = json.loads(line); kal[r["gid"]] = r  # noqa: E702
    models, lives, lms = a.models.split(","), [x for x in a.live.split(",") if x], [x for x in a.live_models.split(",") if x]
    index, t0, n = [], time.time(), 0
    for g in games:
        f = out / "games" / f"{g['gid']}.json"
        if not f.exists():
            r = replay_cli.replay_game(store, g["gid"], models, lives, "event_time", a.n_sims, save=True, data_dir=Path(a.pred_dir), with_path=True, registry=reg, provider=prov, live_models=lms)
            gm, plays = CP.load_game(store / "db" / "ncaab_stryke.duckdb", g["gid"])
            _, dd = CP.dedup_order(plays)
            doc = {"schema": "ncaab-site-game/1.0", "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "game": {"gid": g["gid"], "season": g["season"], "date_et": g["date_et"], "tip_utc": g["tip_utc"], "home": g["home"], "away": g["away"], "neutral": g["neutral"],
                            "final": g["final_score"], "game_class": gm["game_class"], "periods": gm["periods"]},
                   "basis": {"replay": "event_time", "note": "event-time replay of the stored (corrected) archive; receipt times are reconstructed (wallclock + lag), not recorded. Pregame forecasts use cutoff = tip - 12 h with a point-in-time fit."},
                   "cutoff": r["cutoff"], "snapshots": r["snapshots"], "pregame": r["forecasts"], "live": r["live"],
                   "market": {"source": "Kalshi public candlesticks (winner market)", "at_forecast": (kal.get(g["gid"]) or {}).get("at_forecast"), "closing": (kal.get(g["gid"]) or {}).get("closing"),
                              "available": g["gid"] in kal, "reason": None if g["gid"] in kal else "no Kalshi event mapped for this game (archive registry covers 11-01..11-14 and 11-28..)"},
                   "ladder": None, "ladder_reason": "totals ladder is produced by the live session's direct/ladder model; not part of this export yet",
                   "input_quality": {"event_quality": dd, "availability_fp_at_cutoff": r["snapshots"]["pregame"]["decision"]["inputs_ts"], "game_class": gm["game_class"],
                                     "models_with_forecast": [m for m, v in r["forecasts"].items() if v["status"] == "ok"],
                                     "models_without_forecast": {m: v.get("reason") for m, v in r["forecasts"].items() if v["status"] != "ok"}},
                   "saved_prediction_ids": r.get("saved_ids", [])}
            f.write_text(json.dumps(doc, default=str))
            n += 1
        d = json.loads(f.read_text())
        index.append({"gid": g["gid"], "date_et": g["date_et"], "tip_utc": g["tip_utc"], "home": g["home"], "away": g["away"], "final": g["final_score"], "game_class": d["game"]["game_class"],
                      "checkpoints": {c: d["snapshots"][c]["status"] for c in ("pregame", "halftime", "media_2h")}, "models": d["input_quality"]["models_with_forecast"], "file": f"games/{g['gid']}.json"})
        if n and n % 10 == 0:
            print(n, "games", round(time.time() - t0), "s", flush=True)
    (out / "index.json").write_text(json.dumps({"schema": "ncaab-site-index/1.0", "dates": a.dates, "n_games": len(index), "games": index}, default=str))
    docs = Path(__file__).resolve().parents[2] / "docs"
    for src, dst in (("SM_V1_CHECKPOINT_COVERAGE.json", "coverage.json"), ("V1_MODEL_COMPARISON.json", "comparison.json"), ("V1_MATRIX_RESULT.json", "matrix.json"), ("SM_V1_COMPONENT_STATUS.json", "component_status.json")):
        if (docs / src).exists():
            shutil.copy(docs / src, out / dst)
    print("done", n, "new games,", len(index), "indexed,", round(time.time() - t0), "s ->", out)


if __name__ == "__main__":
    main()
