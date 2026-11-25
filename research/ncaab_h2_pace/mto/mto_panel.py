"""Next test, step 1 + 3 data: one snapshot per game at the FIRST CONFIRMED 2H MEDIA TIMEOUT.

Decision time t = our receipt (`first_seen_ns`) of the first 2H "Official TV Timeout" play: the first record
that identifies the stoppage. At t we record the scoreboard score (receipt ≤ t), the last play actually received
(and how far it lags the scoreboard), every total strike with a valid quote (both sides, spread ≤ 10c, age ≤ 60 s),
the NO bid at t+15/30/60 s, and print-based fill evidence for a resting NO buy at the t bid. Our archive only.

  cd research/ncaab_h2_pace && nice -n 10 uv run --with duckdb --with pandas --with numpy --with pyarrow \
      --with scipy python mto/mto_panel.py [--from 2026-11-02] [--to 2026-11-23]
Output: ~/MomentoArchive/ncaab/h2pace/mto/{strikes,games}.parquet
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE.parent / "features"))
from panel import EXT, NS, asof, classify, home_team_id, ladder_center, load_feed, quote_index  # noqa: E402
from build_features import catalog, fee, state_features  # noqa: E402

OUT = Path.home() / "MomentoArchive/ncaab/h2pace/mto"
MAX_AGE, MAX_SPREAD = 60 * NS, 0.10
HIGH_MAJOR = {"2", "4", "7", "8", "23"}


def fills(tr: pd.DataFrame | None, t: int, no_price: float, horizon_s: int) -> dict:
    """Print evidence for a resting NO buy at `no_price` (= a YES ask at 1 - no_price) placed at t.
    A YES-taker print at yes price >= 1 - no_price would have reached our level (optimistic: we are first in
    queue); a print strictly above it traded THROUGH our level (strict: the level was cleared)."""
    if tr is None:
        return {f"fill_opt_{horizon_s}": 0.0, f"fill_strict_{horizon_s}": 0.0}
    w = tr[(tr.wall_ns > t) & (tr.wall_ns <= t + horizon_s * NS) & (tr.taker_side == "yes")]
    lvl = round((1 - no_price) * 1e4)
    return {f"fill_opt_{horizon_s}": float(w[w.yes_price_e4 >= lvl - 0.5].count_h.sum() / 100),
            f"fill_strict_{horizon_s}": float(w[w.yes_price_e4 > lvl + 0.5].count_h.sum() / 100),
            f"t_first_fill_{horizon_s}": float((w[w.yes_price_e4 >= lvl - 0.5].wall_ns.min() - t) / NS)
            if (w.yes_price_e4 >= lvl - 0.5).any() else None}


ANCHOR = "TVTO"   # TVTO = first 2H media-timeout receipt (frozen MTO test); C16 = first 2H scoreboard receipt <= 16:00 (>= 15:00)


def build_date(con, d, games, mk, meta):
    ids = games.espn_id.tolist()
    sb, pl = load_feed(con, ids)
    pl = classify(pl)
    mkd = mk[mk.espn_id.isin(ids)]
    con.execute("create or replace temp table tk(t varchar)")
    con.executemany("insert into tk values (?)", [(t,) for t in mkd.ticker])
    dd = pd.Timestamp(d)
    days = [(dd + pd.Timedelta(days=k)).date() for k in (0, 1)]
    qp = [str(EXT / "ticker_updates" / f"date={x}" / "*.parquet") for x in days if (EXT / "ticker_updates" / f"date={x}").exists()]
    tp = [str(EXT / "trades" / f"date={x}" / "*.parquet") for x in days if (EXT / "trades" / f"date={x}").exists()]
    if not qp:
        return [], []
    q = con.sql(f"select ticker, wall_ns, yes_bid_e4, yes_ask_e4, price_e4, volume_h from read_parquet({qp!r}) "
                f"where ticker in (select t from tk)").df()
    trd = con.sql(f"select ticker, wall_ns, yes_price_e4, count_h, taker_side from read_parquet({tp!r}) "
                  f"where ticker in (select t from tk)").df() if tp else pd.DataFrame()
    qi = quote_index(q)
    tg = dict(tuple(trd.groupby("ticker"))) if len(trd) else {}
    sbg, plg, mkg = dict(tuple(sb.groupby("espn_id"))), dict(tuple(pl.groupby("espn_id"))), dict(tuple(mkd.groupby("espn_id")))
    del q, sb, pl, trd
    G, K = [], []
    for g in games.itertuples():
        s, p, m = sbg.get(g.espn_id), plg.get(g.espn_id), mkg.get(g.espn_id)
        row = {"espn_id": g.espn_id, "event": g.event, "title": g.title, "sched_date": d}
        if s is None or p is None or m is None:
            G.append({**row, "status": "NO_FEED"}); continue
        tot = m[(m.series == "KXNCAAMBTOTAL") & m.result.isin(["yes", "no"])]
        fin = s[s.status == "STATUS_FINAL"]
        live = s[s.status == "STATUS_IN_PROGRESS"]
        if not len(tot) or not len(fin) or not len(live):
            G.append({**row, "status": "UNSETTLED_OR_NO_STATE"}); continue
        p = p.sort_values(["period", "clock_ms", "sequence"], ascending=[True, False, True])
        final = int(fin.iloc[-1].score_home + fin.iloc[-1].score_away)
        plays_ok = int(p.score_home.max() + p.score_away.max()) == final
        home = home_team_id(p); away = next((t for t in p.team_id.dropna().unique() if t != home), None)
        if ANCHOR == "C16":
            c16 = s[(s.period == 2) & (s.status == "STATUS_IN_PROGRESS") & (s.clock_ms <= 960_000)]
            if not len(c16) or c16.iloc[0].clock_ms < 900_000:
                G.append({**row, "status": "NO_16_STATE" if not len(c16) else "CLOCK_GAP"}); continue
            t = int(c16.iloc[0].first_seen_ns)
            tvr = None
        else:
            tv = p[(p.period == 2) & p.is_tvto]
            if not len(tv):
                G.append({**row, "status": "NO_2H_TVTO"}); continue
            tvr = tv.sort_values("first_seen_ns").iloc[0]
            t = int(tvr.first_seen_ns)
        j = s[s.first_seen_ns <= t]
        if not len(j) or j.iloc[-1].period != 2:
            G.append({**row, "status": "NO_SCOREBOARD_AT_T"}); continue
        sbrow = j.iloc[-1]
        tip = int(live.first_seen_ns.iloc[0]); t0 = tip - 60 * NS
        pre = {}
        pts = [(r.strike, (qq["bid"] + qq["ask"]) / 20000) for r in m[m.series == "KXNCAAMBTOTAL"].itertuples()
               if (qq := asof(qi, r.ticker, t0)) and qq["bid"] and qq["ask"] and qq["ask"] > qq["bid"] and t0 - qq["q_ns"] < 3600 * NS]
        pre["pre_total"], pre["pre_sd"] = ladder_center(pts)
        spts = []
        for r in m[m.series == "KXNCAAMBSPREAD"].itertuples():
            qq = asof(qi, r.ticker, t0)
            if qq and qq["bid"] and qq["ask"] and qq["ask"] > qq["bid"] and t0 - qq["q_ns"] < 3600 * NS:
                pr = (qq["bid"] + qq["ask"]) / 20000
                spts.append((r.strike, pr) if r.team_code == g.home_code else (-r.strike, 1 - pr))
        pre["pre_margin_home"] = ladder_center(spts)[0] if len(spts) >= 2 else None
        seen = p[p.first_seen_ns <= t]
        f = state_features(seen, home, away, sbrow, "2H_EARLY", pre, None)
        last = seen.iloc[-1] if len(seen) else None
        f["tvto_clock_s"] = tvr.clock_ms / 1000 if tvr is not None else None
        f["last_play_clock_s"] = last.clock_ms / 1000 if last is not None and last.period == 2 else None
        f["last_play_score"] = int(last.score_home + last.score_away) if last is not None else None
        f["plays_lag_pts"] = f["S"] - (f["last_play_score"] or f["S"])
        f["tvto_receipt_lag_s"] = (t - tvr.wallclock_ns) / NS if tvr is not None and tvr.wallclock_ns else None
        f["feed_age_s"] = (t - last.wallclock_ns) / NS if last is not None and pd.notna(last.wallclock_ns) else None
        f["home_team_id"], f["away_team_id"] = home, away
        mm = meta.get(g.espn_id, {})
        mid = not (str(mm.get("home_conf")) in HIGH_MAJOR or str(mm.get("away_conf")) in HIGH_MAJOR)
        lad = []
        for k in tot.itertuples():
            qq = asof(qi, k.ticker, t)
            if not qq or not qq["bid"] or not qq["ask"] or qq["ask"] <= qq["bid"] or t - qq["q_ns"] > MAX_AGE \
                    or (qq["ask"] - qq["bid"]) / 1e4 > MAX_SPREAD:
                continue
            lad.append((k, qq))
        med, sd = ladder_center([(k.strike, (qq["bid"] + qq["ask"]) / 20000) for k, qq in lad])
        G.append({**row, "status": "OK", "t_dec": t, "final_total": final, "plays_complete": plays_ok, "mid_major": mid,
                  "neutral": mm.get("neutral"), "d1_both": mm.get("d1_both"), "mkt_median": med, "mkt_sd": sd,
                  "n_strikes": len(lad), "rem_all": final - f["S"], **pre, **f})
        for k, qq in lad:
            yb, ya = qq["bid"] / 1e4, qq["ask"] / 1e4
            nb = 1 - ya
            H = math.floor(k.strike) + 1 - f["S"]
            r = {"espn_id": g.espn_id, "sched_date": d, "ticker": k.ticker, "strike": k.strike, "t_dec": t,
                 "yes_bid": yb, "yes_ask": ya, "no_bid": nb, "no_ask": 1 - yb, "p_under_mkt": 1 - (yb + ya) / 2,
                 "quote_age_s": (t - qq["q_ns"]) / NS, "H": H, "under": int(k.result == "no")}
            q2 = asof(qi, k.ticker, t + 2 * NS, after=True)
            r["no_ask_taker_2s"] = (1 - q2["bid"] / 1e4) if q2 and q2["bid"] and q2["q_ns"] - (t + 2 * NS) <= MAX_AGE else None
            for dt in (15, 30, 60):
                q2 = asof(qi, k.ticker, t + dt * NS)
                r[f"no_bid_{dt}s"] = 1 - q2["ask"] / 1e4 if q2 and q2["ask"] else None
            for h in (60, 300):
                r.update(fills(tg.get(k.ticker), t, nb, h))
            r["net_c_at_bid"] = 100 * (r["under"] - nb - fee(nb))
            K.append(r)
    return G, K


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="d0", default="2026-11-02")
    ap.add_argument("--to", dest="d1", default="2026-11-23")
    ap.add_argument("--tag", default="dev")
    ap.add_argument("--anchor", default="TVTO", choices=["TVTO", "C16"])
    a = ap.parse_args()
    global ANCHOR
    ANCHOR = a.anchor
    OUT.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.sql("set memory_limit='1500MB'; set threads=2; set preserve_insertion_order=false")
    games, mk = catalog(a.d0, a.d1)
    mp = Path.home() / "MomentoArchive/ncaab/h2pace/panel/meta.parquet"
    meta = pd.read_parquet(mp).set_index("espn_id").to_dict("index") if mp.exists() else {}
    GA, KA = [], []
    for d, gd in games.groupby("sched_date"):
        G, K = build_date(con, d, gd, mk, meta)
        GA += G; KA += K
        print(f"{d}: games {len(gd)} ok {sum(x.get('status') == 'OK' for x in G)} strikes {len(K)}", flush=True)
    pd.DataFrame(GA).to_parquet(OUT / f"games_{a.tag}.parquet")
    pd.DataFrame(KA).to_parquet(OUT / f"strikes_{a.tag}.parquet")
    print("done", len(GA), len(KA))


if __name__ == "__main__":
    main()
