"""Replay of every M x L cell through the registry adapters on real finished 2026-27 games, with receipt-time observations.

Per cell (M, L): for each replay game where M produced a point-in-time pregame forecast (pregame_cache.py), build the adapter with WrappedAdapter.start
(the same path the supervisor uses: contract from the Forecast, margin/total/pace derived from team form when the M lacks them, L1 kernel moment-matched
for non-M1 models), then feed the game's plays as Observations stamped wallclock + 60 s (reconstructed receipt), interleaved with Kalshi quotes where the
panel has them (L5). Counts what was served per decision, unavailable reasons, exceptions, deadline stats; descriptive log loss vs the M's own pregame p.
    python -m lcommon.matrix_replay --cache <dir with pregame.jsonl> --n 40 --out <dir>
"""
from __future__ import annotations
import argparse, collections, datetime as dt, hashlib, json, pathlib, sys, time, traceback
import numpy as np

ROOT = pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1"
COLS = "game_id, seq, period, clock_seconds, type_text, text, team_id, athlete_id_1, scoring, score_value, away_score, home_score, wallclock_ns"
LAG_NS = int(60e9)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", required=True)
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cells", default="")
    a = ap.parse_args()
    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / "backend")]
    import duckdb
    from ncaab_machine import supervisor as SUP, registry as RG
    from lcommon.adapter import WrappedAdapter
    from lcommon.replay import load_quotes
    from lcommon.interface import METHODS
    import lcommon.matrix as MX
    import l1, l2, l3, l4, l5, l6, l7, l8      # noqa: F401
    prov = SUP.StrykeDbProvider(ROOT / "db/ncaab_stryke.duckdb")
    con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    pre = collections.defaultdict(dict)
    for line in open(pathlib.Path(a.cache) / "pregame.jsonl"):
        r = json.loads(line)
        if r["ok"]:
            pre[r["m"]][r["gid"]] = r
    key = lambda g: hashlib.sha256(f"ncaab-matrix-sample|{g}".encode()).hexdigest()      # noqa: E731
    sample = {m: sorted(g, key=key)[:a.n] for m, g in pre.items()}
    games = sorted({g for gs in sample.values() for g in gs})
    want = set(a.cells.split(",")) if a.cells else None
    out = pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rows = open(out / "cell_rows.jsonl", "a")
    t0 = time.time()
    for gi, gid in enumerate(games):
        gr = con.execute("SELECT home_team_id, away_team_id, date_utc, date_et, neutral_site, venue_state, home_score, away_score, periods FROM games WHERE game_id = ?", [gid]).fetchone()
        home, away, du, det, neu, vs, hs, as_, per = gr
        tip = du.replace(tzinfo=dt.timezone.utc)
        cut = tip - dt.timedelta(minutes=1)
        y = float(hs > as_)
        pl = con.execute(f"SELECT {COLS} FROM plays WHERE game_id = ? ORDER BY seq", [gid]).fetchdf().to_dict("records")
        if len(pl) < 150:
            continue
        q = load_quotes({"game_id": gid, "date": str(det)})
        qs = []
        if q is not None:
            last = 0
            for r in q.itertuples():
                if r.wall_ns - last < 20e9:
                    continue
                bid, ask = r.yes_bid_e4 / 1e4, r.yes_ask_e4 / 1e4
                if 0 < bid < ask < 1 and ask - bid <= 0.2:
                    qs.append((int(r.wall_ns), (bid + ask) / 2, ask - bid))
                    last = r.wall_ns
        game = SUP.Game(str(gid), str(home), str(away), tip, bool(neu), str(det), vs)
        fp, av = prov.availability(game, cut)
        av = {**av, "venue_state": vs}
        inp = RG.GameInputs(str(gid), str(home), str(away), tip, str(det), bool(neu), cut, cut, 1, availability_fp=fp, availability=av, provider=prov)
        events = []                                   # (receipt_ns, kind, payload...) merged in receipt order
        prev = None
        for e in pl:
            kind = "timeout" if "timeout" in str(e["type_text"]).lower() else ("final" if str(e["type_text"]).lower() in ("end game", "end of game") else "score_state")
            events.append((int(e["wallclock_ns"]) + LAG_NS, 0, e, kind))
        for ns, p_, sp in qs:
            events.append((ns, 1, {"p_home": p_, "spread": sp}, "market"))
        events.sort(key=lambda x: (x[0], x[1]))
        for m in sorted(pre):
            if gid not in sample[m]:
                continue
            fr = pre[m][gid]
            fc = RG.Forecast(m, fr["version"], fr["p_home"], margin=fr["margin"], total=fr["total"], p_ot=fr.get("p_ot"),
                             provenance={"config_fingerprint": fr.get("fingerprint")},
                             document={"provenance": {"pace_estimate": {"target_team_possessions_per_regulation": fr["pace"]}}} if fr.get("pace") and m == "M1" else None)
            if m == "M1" and fr.get("pace") is None:
                fc.document = None
            for lid in sorted(METHODS):
                cell = f"{m}x{lid}"
                if want and cell not in want:
                    continue
                rec = {"cell": cell, "gid": gid, "y_home": y, "p_pregame": fr["p_home"]}
                t1 = time.time()
                try:
                    ad = WrappedAdapter(lid, MX.PAIRS_WITH[lid], METHODS[lid], needs_engine=(lid == "L1"))
                    st = ad.start(inp, fc)
                    rec["start_s"] = time.time() - t1
                    rec["derived"] = st.contract.provenance.get("derived")
                    rec["l1_kernel"] = st.contract.provenance.get("l1_kernel")
                    outs, n_trig, nobs = [], 0, 0
                    prev_pub = 0
                    for ns, _o, e, kind in events:
                        if kind == "market":
                            obs = RG.Observation(gid, ns, None, None, 0, 0, None, "market", dict(e))
                        else:
                            obs = RG.Observation(gid, ns, e["period"], e["clock_seconds"], int(e["home_score"] or 0), int(e["away_score"] or 0), int(e["wallclock_ns"]), kind,
                                                 {"type": e["type_text"], "text": e["text"], "team_id": e["team_id"], "athlete_id_1": e["athlete_id_1"], "seq": e["seq"],
                                                  "scoring": bool(e["scoring"]), "score_value": e["score_value"]})
                        st, lf = ad.update(st, obs)
                        if lf is not None:
                            outs.append({"trigger": lf.provenance["trigger"], "p": lf.p_home, "status": lf.provenance["status"], "flags": lf.provenance["flags"],
                                         "runtime_s": lf.provenance["runtime_s"], "on_time": lf.provenance["deadline"].get("on_time"), "elapsed": None,
                                         "channel": lf.extras.get("channel")})
                    rec.update(outs=outs, published=st.published, late=st.late, pit_refused=st.pit_refused, unavail=st.unavail, n_quotes=len(st.market), error=None)
                except Exception as ex:      # noqa: BLE001
                    rec.update(error=f"{type(ex).__name__}: {str(ex)[:200]}", tb=traceback.format_exc()[-500:], outs=[])
                rec["wall_s"] = time.time() - t1
                rows.write(json.dumps(rec, default=float) + "\n")
                rows.flush()
        print(gi + 1, "/", len(games), gid, round(time.time() - t0), "s", flush=True)
    print("done", flush=True)


if __name__ == "__main__":
    main()
