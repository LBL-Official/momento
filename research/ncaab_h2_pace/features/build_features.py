"""Feature collection for the NCAAB over-ladder NO trade (TRADE_FRAME.md). Our archive only.

One row per (game, strike, window) first signal: NO best bid in [25c, 60c], window HALF or 2H 20:00-15:00.
Processes one schedule date at a time (DuckDB capped), appends to
~/MomentoArchive/ncaab/h2pace/features/signals.parquet, and writes the frontend's JSON.

  cd research/ncaab_h2_pace && nice -n 10 uv run --with duckdb --with pandas --with numpy --with pyarrow \
      --with scipy python features/build_features.py [--from 2026-11-02] [--to 2026-11-23]
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from panel import EXT, NORM, NS, asof, classify, home_team_id, ladder_center, load_feed, quote_index  # noqa: E402

OUT = Path.home() / "MomentoArchive/ncaab/h2pace/features"
BAND = (0.25, 0.60)
MAX_SPREAD, MAX_AGE = 0.10, 60 * NS
MOTIVATING = {"KXNCAAMBTOTAL-26NOV24APPYALE", "KXNCAAMBTOTAL-26NOV24MISSBYU"}
LG = {"ppp": 1.03, "three_pct": 0.335}      # replaced by the sample's own 1H values after pass 1 (see finalize)


def split_tag(d: str) -> str:
    if d <= "2026-11-17":
        return "DEV(pace-study)"
    if d <= "2026-11-23":
        return "EVAL(pace-study, spent)"
    return "PROSPECTIVE"


def catalog(d0: str, d1: str):
    games, mk = [], []
    for f in sorted(glob.glob(str(NORM / "catalog_markets/2026-1*.json"))):
        d = Path(f).name[:10]
        if not Path(f).name.endswith(".json") or not (d0 <= d <= d1):
            continue
        for g in json.loads(Path(f).read_text())["games"]:
            ms = g.get("markets") or []
            if not ms or ms[0].get("sport") != "NCAAB" or not g.get("espn_game_id"):
                continue
            tot = [m for m in ms if m.get("series_ticker") == "KXNCAAMBTOTAL"]
            if not tot:
                continue
            games.append({"sched_date": d, "espn_id": g["espn_game_id"], "event": tot[0]["event_ticker"],
                          "home_code": g.get("home_code"), "away_code": g.get("away_code"),
                          "title": (g.get("milestone") or {}).get("title")})
            for m in ms:
                if m.get("series_ticker") in ("KXNCAAMBTOTAL", "KXNCAAMBSPREAD", "KXNCAAMBGAME"):
                    mk.append({"espn_id": g["espn_game_id"], "ticker": m["ticker"], "series": m["series_ticker"],
                               "strike": m.get("floor_strike"), "team_code": m.get("team_code"),
                               "result": m.get("result"), "open_time": m.get("open_time")})
    return pd.DataFrame(games).drop_duplicates("espn_id"), pd.DataFrame(mk).drop_duplicates("ticker")


def fee(p, rate=0.0175, n=100):
    return math.ceil(rate * n * p * (1 - p) * 100 - 1e-9) / 100 / n


def team_box(p: pd.DataFrame, team, period=None) -> dict:
    q = p[p.team_id == team] if team is not None else p.iloc[0:0]
    if period is not None:
        q = q[q.period == period]
    fga, fgm3 = int(q.is_fga.sum()), int(q.is_3pm.sum())
    made = q[q.is_fga & q.scoring_play.fillna(False)]
    return {"fga": fga, "fgm": len(made), "3pa": int(q.is_3pa.sum()), "3pm": fgm3, "fta": int(q.is_ft.sum()),
            "ftm": int(q.ftm.sum()), "oreb": int(q.is_oreb.sum()), "to": int(q.is_to.sum()),
            "fouls": int(q.is_foul.sum()), "poss": fga - int(q.is_oreb.sum()) + int(q.is_to.sum()) + 0.44 * int(q.is_ft.sum())}


def state_features(seen: pd.DataFrame, home, away, sbrow, window: str, pre: dict, first2h_ns) -> dict:
    """All decision-time features from plays received by t and the scoreboard row at t."""
    S = int(sbrow.score_home + sbrow.score_away)
    margin = int(sbrow.score_home - sbrow.score_away)
    clock = 1200.0 if window == "HALF" else sbrow.clock_ms / 1000.0
    m = clock / 60.0
    el = 40 - m
    H1 = {s: team_box(seen, t, 1) for s, t in (("h", home), ("a", away))}
    H2 = {s: team_box(seen, t, 2) for s, t in (("h", home), ("a", away))}
    ALL = {s: team_box(seen, t) for s, t in (("h", home), ("a", away))}
    p1 = seen[seen.period == 1]
    F = int(p1.score_home.max() + p1.score_away.max()) if len(p1) else None
    f = {"S": S, "F_1h": F, "margin_home": margin, "abs_margin": abs(margin), "clock_s": clock, "m": m,
         "elapsed": el, "plays_seen": len(seen)}
    tot = lambda D, k: D["h"][k] + D["a"][k]  # noqa: E731
    poss_all = tot(ALL, "poss") / 2
    poss_1h = tot(H1, "poss") / 2
    poss_2h = tot(H2, "poss") / 2
    f.update({
        "poss_1h_per_team": poss_1h, "poss_2h_per_team": poss_2h,
        "pace40_1h": poss_1h * 2,                        # possessions per team per 40 at 1H rate
        "ppm_obs": S / el if el > 0 else None,
        "ppp_1h": (F / (2 * poss_1h)) if F and poss_1h else None,
        "ppp_all": S / (2 * poss_all) if poss_all else None,
        "fga": tot(ALL, "fga"), "3pa": tot(ALL, "3pa"), "3pm": tot(ALL, "3pm"), "fta": tot(ALL, "fta"),
        "ftm": tot(ALL, "ftm"), "oreb": tot(ALL, "oreb"), "to": tot(ALL, "to"),
        "fouls_1h": tot(H1, "fouls"), "fta_1h": tot(H1, "fta"), "3pa_1h": tot(H1, "3pa"), "3pm_1h": tot(H1, "3pm"),
        "fouls_2h_home": H2["h"]["fouls"], "fouls_2h_away": H2["a"]["fouls"], "fta_2h": tot(H2, "fta"),
        "pts_2h_so_far": S - F if F is not None else None,
        "min_2h_elapsed": (20 - m) if window != "HALF" else 0.0,
    })
    fgm = tot(ALL, "fgm"); fga = f["fga"]
    f["3p_pct"] = f["3pm"] / f["3pa"] if f["3pa"] else None
    f["2p_pct"] = (fgm - f["3pm"]) / (fga - f["3pa"]) if fga - f["3pa"] > 0 else None
    f["efg"] = (fgm + 0.5 * f["3pm"]) / fga if fga else None
    f["ft_pct"] = f["ftm"] / f["fta"] if f["fta"] else None
    f["3pa_rate"] = f["3pa"] / (2 * poss_all) if poss_all else None
    f["3pa_share"] = f["3pa"] / fga if fga else None
    f["fta_rate"] = f["fta"] / fga if fga else None
    f["oreb_rate"] = f["oreb"] / max(1, fga - fgm)
    f["to_rate"] = f["to"] / (2 * poss_all) if poss_all else None
    f["3p_luck_pts"] = 3 * (f["3pm"] - f["3pa"] * LG["three_pct"])
    f["pace_2h_per_min"] = (poss_2h / f["min_2h_elapsed"]) if f["min_2h_elapsed"] > 0.5 else None
    # bonus (2H only; fouls reset at half): offense in bonus when the defense has >= 7 / 10 team fouls
    hb = 2 if H2["a"]["fouls"] >= 10 else 1 if H2["a"]["fouls"] >= 7 else 0
    ab = 2 if H2["h"]["fouls"] >= 10 else 1 if H2["h"]["fouls"] >= 7 else 0
    f.update({"bonus_teams": int(hb > 0) + int(ab > 0), "double_bonus_teams": int(hb == 2) + int(ab == 2),
              "fouls_to_bonus_min": min(max(0, 7 - H2["h"]["fouls"]), max(0, 7 - H2["a"]["fouls"])),
              "fouls_2h_total": H2["h"]["fouls"] + H2["a"]["fouls"]})
    # pregame anchor
    pt, pm = pre.get("pre_total"), pre.get("pre_margin_home")
    if pt:
        pre_poss40 = pt / (2 * LG["ppp"])
        f.update({"pre_total": pt, "pre_ppm": pt / 40, "pre_poss40": pre_poss40,
                  "pace_ratio_1h": f["pace40_1h"] / pre_poss40 if f["pace40_1h"] else None,
                  "ppm_ratio": f["ppm_obs"] / (pt / 40) if f["ppm_obs"] else None,
                  "ppp_vs_pre": (f["ppp_all"] - LG["ppp"]) if f["ppp_all"] else None,
                  "F_vs_pre_half": (F - pt * 0.476) if F is not None else None,   # 1H share of total ~ 47.6%
                  "exp_2h_hist": 13.6 + 0.43 * pt})
    if pm is not None:
        exp_m = pm * el / 40
        fav_sign = 1 if pm >= 0 else -1
        f.update({"pre_margin_home": pm, "abs_pre_margin": abs(pm), "margin_surprise": margin - exp_m,
                  "abs_margin_minus_abs_pre": abs(margin) - abs(pm),
                  "fav_margin": margin * fav_sign,
                  "exp_blowout": int(abs(pm) >= 12), "now_blowout": int(abs(margin) >= 15),
                  "now_close": int(abs(margin) <= 5)})
        q = ("expBO_isBO" if abs(pm) >= 12 and abs(margin) >= 15 else "expBO_close" if abs(pm) >= 12 and abs(margin) <= 7
             else "expClose_isBO" if abs(pm) < 6 and abs(margin) >= 15 else "expClose_close" if abs(pm) < 6 and abs(margin) <= 7
             else "other")
        f["state_quadrant"] = q
    return f


def build_date(con, d: str, games: pd.DataFrame, mk: pd.DataFrame, meta: pd.DataFrame | None) -> list[dict]:
    ids = games.espn_id.tolist()
    sb, pl = load_feed(con, ids)
    pl = classify(pl)
    mkd = mk[mk.espn_id.isin(ids)]
    con.execute("create or replace temp table tk(t varchar)")
    con.executemany("insert into tk values (?)", [(t,) for t in mkd.ticker])
    dd = pd.Timestamp(d)
    parts = [str(EXT / "ticker_updates" / f"date={(dd + pd.Timedelta(days=k)).date()}" / "*.parquet") for k in (0, 1)
             if (EXT / "ticker_updates" / f"date={(dd + pd.Timedelta(days=k)).date()}").exists()]
    if not parts:
        return []
    q = con.sql(f"""select ticker, wall_ns, yes_bid_e4, yes_ask_e4, price_e4, volume_h from read_parquet({parts!r})
                   where ticker in (select t from tk)""").df()
    qi = quote_index(q)
    sbg, plg, mkg = dict(tuple(sb.groupby("espn_id"))), dict(tuple(pl.groupby("espn_id"))), dict(tuple(mkd.groupby("espn_id")))
    del q, sb, pl
    rows = []
    for g in games.itertuples():
        s, p, m = sbg.get(g.espn_id), plg.get(g.espn_id), mkg.get(g.espn_id)
        if s is None or p is None or m is None:
            continue
        tot = m[m.series == "KXNCAAMBTOTAL"]
        if not tot.result.isin(["yes", "no"]).any():
            continue
        p = p.sort_values(["period", "clock_ms", "sequence"], ascending=[True, False, True])
        home = home_team_id(p)
        away = next((t for t in p.team_id.dropna().unique() if t != home), None)
        fin = s[s.status == "STATUS_FINAL"]
        if not len(fin):
            continue
        final = int(fin.iloc[-1].score_home + fin.iloc[-1].score_away)
        p2 = p[p.period == 2]
        reg = int(p2.score_home.max() + p2.score_away.max()) if len(p2) else None
        plays_ok = int(p.score_home.max() + p.score_away.max()) == final
        live = s[s.status == "STATUS_IN_PROGRESS"]
        if not len(live):
            continue
        tip = int(live.first_seen_ns.iloc[0])
        # pregame closing line: ladder at tip - 60 s (quotes up to 1 h old)
        pre = {}
        t0 = tip - 60 * NS
        pts = [(r.strike, (qq["bid"] + qq["ask"]) / 20000) for r in tot.itertuples()
               if (qq := asof(qi, r.ticker, t0)) and qq["bid"] and qq["ask"] and qq["ask"] > qq["bid"] and t0 - qq["q_ns"] < 3600 * NS]
        pre["pre_total"], pre["pre_sd"] = ladder_center(pts)
        spts = []
        for r in m[m.series == "KXNCAAMBSPREAD"].itertuples():
            qq = asof(qi, r.ticker, t0)
            if qq and qq["bid"] and qq["ask"] and qq["ask"] > qq["bid"] and t0 - qq["q_ns"] < 3600 * NS:
                pr = (qq["bid"] + qq["ask"]) / 20000
                spts.append((r.strike, pr) if r.team_code == g.home_code else (-r.strike, 1 - pr))
        pre["pre_margin_home"] = ladder_center(spts)[0] if len(spts) >= 2 else None
        # windows
        half = s[s.status == "STATUS_HALFTIME"]
        s2 = s[(s.period == 2) & (s.status == "STATUS_IN_PROGRESS")]
        first2h = int(s2.first_seen_ns.iloc[0]) if len(s2) else None
        wins = []
        if len(half) and first2h:
            wins.append(("HALF", int(half.first_seen_ns.iloc[0]), first2h))
        if len(s2):
            after = s2[s2.clock_ms < 15 * 60 * 1000]
            wins.append(("2H_EARLY", first2h, int(after.first_seen_ns.iloc[0]) if len(after) else int(s2.first_seen_ns.iloc[-1])))
        tvto = p2[p2.is_tvto].first_seen_ns.min() if len(p2) else None
        sb_ns = s.first_seen_ns.to_numpy()
        for wname, ws, we in wins:
            sig = []
            for k in tot.itertuples():
                if k.result not in ("yes", "no") or k.ticker not in qi:
                    continue
                ot_ns = pd.Timestamp(k.open_time).value if k.open_time else 0
                w, b, a, _, vol = qi[k.ticker]
                i0 = max(np.searchsorted(w, ws, side="right") - 1, 0)
                i1 = np.searchsorted(w, we, side="right")
                for i in range(i0, i1):
                    t = max(int(w[i]), ws)
                    if t < ot_ns or b[i] is None or a[i] is None or pd.isna(b[i]) or pd.isna(a[i]) or b[i] <= 0 or a[i] <= b[i]:
                        continue
                    if t - int(w[i]) > MAX_AGE or (a[i] - b[i]) / 1e4 > MAX_SPREAD:
                        continue
                    nobid = 1 - a[i] / 1e4
                    if BAND[0] <= nobid <= BAND[1]:
                        sig.append((t, k, nobid, b[i] / 1e4, a[i] / 1e4, vol[i]))
                        break
            if not sig:
                continue
            first_t = min(x[0] for x in sig)
            for t, k, nobid, yb, ya, vol in sig:
                j = np.searchsorted(sb_ns, t, side="right") - 1
                if j < 0:
                    continue
                sbrow = s.iloc[j]
                if wname == "2H_EARLY" and sbrow.period != 2:
                    continue
                seen = p[p.first_seen_ns <= t]
                f = state_features(seen, home, away, sbrow, wname, pre, first2h)
                # market ladder at t
                lad = [(r.strike, (qq["bid"] + qq["ask"]) / 20000) for r in tot.itertuples()
                       if (qq := asof(qi, r.ticker, t)) and qq["bid"] and qq["ask"] and qq["ask"] > qq["bid"]
                       and t - qq["q_ns"] <= MAX_AGE]
                med, sd = ladder_center(lad)
                Sx, mm = f["S"], f["m"]
                H = math.floor(k.strike) + 1 - Sx
                mid = (yb + ya) / 2
                straight = mm * Sx / f["elapsed"] if f["elapsed"] > 0 else None
                pre_rem = None
                if f.get("pre_total"):
                    exp2h = f["exp_2h_hist"]
                    pre_rem = exp2h if wname == "HALF" else exp2h * mm / 20 * 1.0 + 0.0
                mkt_rem = (med - Sx) if med is not None else None
                anchor_w = ((mkt_rem - straight) / (pre_rem - straight)
                            if mkt_rem is not None and pre_rem is not None and straight is not None and abs(pre_rem - straight) >= 2 else None)
                under = k.result == "no"
                row = {"espn_id": g.espn_id, "event": g.event, "title": g.title, "sched_date": d, "split": split_tag(d),
                       "motivating": g.event in MOTIVATING, "window": wname, "ticker": k.ticker, "strike": k.strike,
                       "t_signal": t, "secs_into_window": (t - ws) / NS, "first_in_game": t == first_t,
                       "no_bid": nobid, "no_ask": 1 - yb, "yes_bid": yb, "yes_ask": ya, "spread": ya - yb,
                       "p_under_mkt": 1 - mid, "vol_strike": vol / 100 if vol is not None and not pd.isna(vol) else None,
                       "H": H, "r_required": H / mm if mm > 0 else None,
                       "raw_accel_obs": (H / mm) / f["ppm_obs"] - 1 if mm > 0 and f["ppm_obs"] else None,
                       "accel_vs_pre": (H / mm) / f["pre_ppm"] - 1 if mm > 0 and f.get("pre_ppm") else None,
                       "mkt_median": med, "mkt_sd": sd, "mkt_rem": mkt_rem, "straight_rem": straight,
                       "pre_rem_hist": pre_rem, "anchor_weight": anchor_w,
                       "mkt_minus_pre_rem": (mkt_rem - pre_rem) if mkt_rem is not None and pre_rem is not None else None,
                       "mkt_minus_straight_rem": (mkt_rem - straight) if mkt_rem is not None and straight is not None else None,
                       "strike_minus_mkt_median": (k.strike - med) if med is not None else None,
                       "tvto_seen": int(tvto is not None and not pd.isna(tvto) and tvto <= t),
                       **f, **{kk: v for kk, v in pre.items() if kk not in f},
                       # labels
                       "under": int(under), "pnl_c": 100 * (int(under) - nobid - fee(nobid)),
                       "excess": int(under) - (1 - mid), "final_total": final, "reg_total": reg,
                       "rem_reg": (reg - Sx) if reg is not None else None, "ot": int(final != reg) if reg is not None else None,
                       "plays_complete": plays_ok}
                rows.append(row)
    if meta is not None:
        md = meta.set_index("espn_id")
        for r in rows:
            if r["espn_id"] in md.index:
                mr = md.loc[r["espn_id"]]
                r.update(neutral=bool(mr.neutral), d1_both=bool(mr.d1_both), conf_game=bool(mr.conf_game))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="d0", default="2026-11-02")
    ap.add_argument("--to", dest="d1", default="2026-11-23")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.sql("set memory_limit='1500MB'; set threads=2; set preserve_insertion_order=false")
    games, mk = catalog(a.d0, a.d1)
    mp = Path.home() / "MomentoArchive/ncaab/h2pace/panel/meta.parquet"
    meta = pd.read_parquet(mp) if mp.exists() else None
    allrows = []
    for d, gd in games.groupby("sched_date"):
        rows = build_date(con, d, gd, mk, meta)
        print(f"{d}: games {len(gd)} signals {len(rows)}", flush=True)
        allrows += rows
    df = pd.DataFrame(allrows)
    df.to_parquet(OUT / "signals.parquet")
    print("rows", len(df), "games", df.espn_id.nunique(), "->", OUT / "signals.parquet")


if __name__ == "__main__":
    main()
