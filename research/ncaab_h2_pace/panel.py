"""Build the frozen panels (PROTOCOL.md §4-6) from OUR archive only.

Inputs (local mirrors of the S3 archive):
  ~/MomentoArchive/ncaab/h2pace/norm/{game_state,espn_plays}/   normalized ESPN feed (receipt-stamped)
  ~/MomentoArchive/ncaab/h2pace/norm/catalog_markets/<date>.json  strikes, results, ESPN link
  ~/MomentoArchive/ncaab/h2pace/ext/ticker_updates/               extract.py output (quotes)
Outputs (~/MomentoArchive/ncaab/h2pace/panel/):
  games.parquet     one row per game: labels, pregame priors, coverage flags
  states.parquet    one row per (game, panel clock): decision state + play features at receipt time
  ladder.parquet    one row per (state, strike): quote at t_dec, taker NO price at t_dec+latency, labels
  quotes/<date>.parquet  the ticker_updates of every panel strike (for the price-path test)

  uv run --with duckdb --with pandas --with numpy --with pyarrow --with scipy python panel.py
"""
from __future__ import annotations

import glob
import json
import math
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path.home() / "MomentoArchive/ncaab/h2pace"
NORM, EXT, OUT = ROOT / "norm", ROOT / "ext", ROOT / "panel"
CFG = json.loads((Path(__file__).parent / "config_frozen.json").read_text())
NS = 1_000_000_000


def split_of(d: str) -> str | None:
    if d in CFG["excluded_dates"]:
        return None
    if CFG["dev_dates"][0] <= d <= CFG["dev_dates"][1]:
        return "DEV"
    if CFG["eval_dates"][0] <= d <= CFG["eval_dates"][1]:
        return "EVAL"
    return None


# ------------------------------------------------------------------ catalog
def load_catalog() -> tuple[pd.DataFrame, pd.DataFrame]:
    games, mkts = [], []
    for f in sorted(glob.glob(str(NORM / "catalog_markets/2026-1*.json"))):
        d = Path(f).name[:10]
        if not Path(f).name.endswith(".json") or split_of(d) is None:
            continue
        for g in json.loads(Path(f).read_text())["games"]:
            ms = g.get("markets") or []
            if not ms or ms[0].get("sport") != "NCAAB" or not g.get("espn_game_id"):
                continue
            tot = [m for m in ms if m.get("series_ticker") == "KXNCAAMBTOTAL"]
            if not tot:
                continue
            ev = tot[0]["event_ticker"]
            if ev in CFG["excluded_games"]:
                continue
            games.append({"sched_date": d, "split": split_of(d), "espn_id": g["espn_game_id"], "event": ev,
                          "game_key": g["game_key"], "home_code": g.get("home_code"), "away_code": g.get("away_code"),
                          "title": (g.get("milestone") or {}).get("title"),
                          "sched_start": g.get("scheduled_start_utc")})
            for m in ms:
                if m.get("series_ticker") in ("KXNCAAMBTOTAL", "KXNCAAMBSPREAD", "KXNCAAMBGAME"):
                    mkts.append({"espn_id": g["espn_game_id"], "ticker": m["ticker"], "series": m["series_ticker"],
                                 "strike": m.get("floor_strike"), "team_code": m.get("team_code"),
                                 "result": m.get("result"), "open_time": m.get("open_time"),
                                 "close_time": m.get("close_time")})
    g = pd.DataFrame(games).drop_duplicates("espn_id")
    return g, pd.DataFrame(mkts).drop_duplicates("ticker")


# ------------------------------------------------------------------ ESPN feed
def load_feed(con, ids: list[str]):
    con.execute("create or replace temp table ids(id varchar)")
    con.executemany("insert into ids values (?)", [(i,) for i in ids])
    sb = con.sql(f"""select game_id espn_id, first_seen_ns, status, status_text, period, clock_ms,
                    score_home, score_away from read_parquet('{NORM}/game_state/**/*.parquet', hive_partitioning=true)
                    where source='espn_scoreboard' and game_id in (select id from ids)
                    order by game_id, first_seen_ns""").df()
    pl = con.sql(f"""select espn_game_id espn_id, play_id, sequence, first_seen_ns, wallclock_ns, period, clock_ms,
                    type_text, text, score_home, score_away, scoring_play, score_value, team_id, shooting_play
                    from read_parquet('{NORM}/espn_plays/**/*.parquet', hive_partitioning=true)
                    where espn_game_id in (select id from ids)""").df()
    # one row per play: its first received version (decision time) and its latest text (labels/audit)
    pl = pl.sort_values(["espn_id", "play_id", "first_seen_ns"])
    first = pl.groupby(["espn_id", "play_id"], as_index=False).first()
    nver = pl.groupby(["espn_id", "play_id"]).size().rename("n_versions").reset_index()
    first = first.merge(nver, on=["espn_id", "play_id"])
    return sb, first.sort_values(["espn_id", "sequence"])


def classify(pl: pd.DataFrame) -> pd.DataFrame:
    t = pl["text"].fillna("").str.lower()
    ty = pl["type_text"].fillna("").str.lower()
    ft = t.str.contains("free throw")
    pl = pl.assign(
        is_ft=ft, ftm=ft & pl["scoring_play"].fillna(False),
        is_fga=pl["shooting_play"].fillna(False) & ~ft,
        is_3pa=pl["shooting_play"].fillna(False) & ~ft & t.str.contains("three point"),
        is_3pm=pl["shooting_play"].fillna(False) & ~ft & t.str.contains("three point") & pl["scoring_play"].fillna(False),
        is_oreb=ty.str.contains("offensive rebound"),
        is_to=ty.str.contains("turnover") & ~ty.str.contains("no turnover"),
        is_foul=ty.str.contains("foul") & ~ty.str.contains("turnover"),
        is_tvto=ty.str.contains("officialtvtimeout") | t.str.contains("official tv timeout"))
    return pl


def home_team_id(pl: pd.DataFrame) -> str | None:
    # ESPN sequence is not game order (late inserts): order by period, then clock descending
    s = pl[pl["scoring_play"].fillna(False) & pl["team_id"].notna()].sort_values(
        ["period", "clock_ms", "sequence"], ascending=[True, False, True])
    votes = {}
    ph = pa = 0
    for _, r in s.iterrows():
        dh, da = (r.score_home or 0) - ph, (r.score_away or 0) - pa
        ph, pa = r.score_home or ph, r.score_away or pa
        if dh > 0 and da == 0:
            votes[r.team_id] = votes.get(r.team_id, 0) + 1
        elif da > 0 and dh == 0:
            votes[r.team_id] = votes.get(r.team_id, 0) - 1
    return max(votes, key=votes.get) if votes else None


def play_features(p: pd.DataFrame, home: str | None, period_now: int) -> dict:
    """Features from plays received by t_dec (p already filtered), per team and combined."""
    out = {"plays_n": len(p)}
    if not len(p):
        return out
    for side, sel in (("h", p["team_id"] == home), ("a", (p["team_id"] != home) & p["team_id"].notna())):
        q = p[sel]
        fga, oreb, to, fta = q.is_fga.sum(), q.is_oreb.sum(), q.is_to.sum(), q.is_ft.sum()
        out.update({f"{side}_fga": fga, f"{side}_3pa": q.is_3pa.sum(), f"{side}_3pm": q.is_3pm.sum(),
                    f"{side}_fta": fta, f"{side}_ftm": q.ftm.sum(), f"{side}_oreb": oreb, f"{side}_to": to,
                    f"{side}_poss": fga - oreb + to + 0.44 * fta})
        q2 = q[q["period"] == 2]
        out.update({f"{side}_poss_2h": q2.is_fga.sum() - q2.is_oreb.sum() + q2.is_to.sum() + 0.44 * q2.is_ft.sum(),
                    f"{side}_fouls_half": int(q[q["period"] == period_now].is_foul.sum()),
                    f"{side}_fta_2h": q2.is_ft.sum()})
    return out


# ------------------------------------------------------------------ quotes
def quote_index(qdf: pd.DataFrame) -> dict:
    idx = {}
    for t, g in qdf.groupby("ticker", sort=False):
        g = g.sort_values("wall_ns")
        idx[t] = (g["wall_ns"].to_numpy(), g["yes_bid_e4"].to_numpy(), g["yes_ask_e4"].to_numpy(),
                  g["price_e4"].to_numpy(), g["volume_h"].to_numpy())
    return idx


def asof(idx, t, ns, after=False):
    if t not in idx:
        return None
    w, b, a, p, v = idx[t]
    i = np.searchsorted(w, ns, side="left" if after else "right") - (0 if after else 1)
    if i < 0 or i >= len(w):
        return None
    return {"q_ns": int(w[i]), "bid": b[i], "ask": a[i], "last": p[i], "vol": v[i]}


def valid(q, ns) -> bool:
    if q is None or q["bid"] is None or q["ask"] is None or pd.isna(q["bid"]) or pd.isna(q["ask"]):
        return False
    if q["bid"] <= 0 or q["ask"] >= 10000 or q["ask"] <= q["bid"]:
        return False
    return abs(ns - q["q_ns"]) <= CFG["quote_max_age_s"] * NS and (q["ask"] - q["bid"]) <= CFG["max_spread_c"] * 100


def ladder_center(rows: list[tuple[float, float]]) -> tuple[float | None, float | None]:
    """(median total, normal sd) implied by [(strike, P(over))]; monotone-cleaned, linear interpolation at 0.5,
    sd from a probit least-squares fit (needs >= 3 strikes inside 0.05..0.95)."""
    from scipy.stats import norm
    r = sorted(rows)
    if len(r) < 2:
        return None, None
    k = np.array([x for x, _ in r]); p = np.minimum.accumulate(np.array([y for _, y in r]))
    med = None
    for i in range(len(k) - 1):
        if p[i] >= 0.5 >= p[i + 1] and p[i] != p[i + 1]:
            med = k[i] + (p[i] - 0.5) / (p[i] - p[i + 1]) * (k[i + 1] - k[i]); break
    sel = (p > 0.05) & (p < 0.95)
    sd = None
    if sel.sum() >= 3:
        z = norm.ppf(1 - p[sel]); A = np.vstack([np.ones(sel.sum()), z]).T
        (mu, s), *_ = np.linalg.lstsq(A, k[sel], rcond=None)
        sd = float(s) if s > 0 else None
        med = med if med is not None else float(mu)
    return med, sd


# ------------------------------------------------------------------ main
def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    games, mk = load_catalog()
    print(f"catalog games {len(games)} (DEV {sum(games.split == 'DEV')}, EVAL {sum(games.split == 'EVAL')})")
    con.sql("set memory_limit='1500MB'; set threads=2; set preserve_insertion_order=false")
    (OUT / "quotes").mkdir(exist_ok=True)
    G, S, L = [], [], []
    for d, gd in games.groupby("sched_date"):
        # one schedule date at a time keeps memory flat (quotes for ~50 games, not the whole season)
        ids = gd.espn_id.tolist()
        sb, pl = load_feed(con, ids)
        pl = classify(pl)
        mkd = mk[mk.espn_id.isin(ids)]
        con.execute("create or replace temp table tk(t varchar)")
        con.executemany("insert into tk values (?)", [(t,) for t in mkd.ticker])
        dd = pd.Timestamp(d)
        parts = [str(EXT / "ticker_updates" / f"date={(dd + pd.Timedelta(days=k)).date()}" / "*.parquet")
                 for k in (0, 1) if (EXT / "ticker_updates" / f"date={(dd + pd.Timedelta(days=k)).date()}").exists()]
        if not parts:
            print(d, "no quotes extracted"); 
        q = con.sql(f"""select ticker, wall_ns, yes_bid_e4, yes_ask_e4, price_e4, volume_h
                       from read_parquet({parts!r}) where ticker in (select t from tk)""").df() if parts else \
            pd.DataFrame(columns=["ticker", "wall_ns", "yes_bid_e4", "yes_ask_e4", "price_e4", "volume_h"])
        q.to_parquet(OUT / "quotes" / f"{d}.parquet")
        qi = quote_index(q)
        print(f"{d}: games {len(gd)} quotes {len(q)} scoreboard {len(sb)} plays {len(pl)}", flush=True)
        sbg, plg, mkg = dict(tuple(sb.groupby("espn_id"))), dict(tuple(pl.groupby("espn_id"))), dict(tuple(mkd.groupby("espn_id")))
        del q, sb, pl
        for g in gd.itertuples():
            row = g._asdict(); row.pop("Index")
            s, p, m = sbg.get(g.espn_id), plg.get(g.espn_id), mkg.get(g.espn_id)
            row.update(has_scoreboard=s is not None, has_plays=p is not None)
            tot = m[m.series == "KXNCAAMBTOTAL"] if m is not None else None
            res = tot[tot.result.isin(["yes", "no"])] if tot is not None else None
            row["settled"] = res is not None and len(res) > 0
            if s is None or p is None or not row["settled"]:
                G.append(row); continue
            p = p.sort_values(["period", "clock_ms", "sequence"], ascending=[True, False, True])
            home = home_team_id(p)
            row["home_team_id"] = home
            # labels (retrospective, from the full play list)
            p1, p2 = p[p.period == 1], p[p.period == 2]
            F = int(p1.score_home.max() + p1.score_away.max()) if len(p1) else None
            reg = int((p2.score_home.max() or 0) + (p2.score_away.max() or 0)) if len(p2) else None
            fin = s[s.status == "STATUS_FINAL"]
            final = int(fin.iloc[-1].score_home + fin.iloc[-1].score_away) if len(fin) else int(p.score_home.max() + p.score_away.max())
            ot = bool((p.period >= 3).any())
            plays_final = int(p.score_home.max() + p.score_away.max())
            row["plays_complete"] = plays_final == final and F is not None and reg is not None
            row.update(F=F, reg_total=reg, final_total=final, ot=ot, ot_points=(final - reg) if reg is not None else None,
                       S2=(reg - F) if reg is not None and F is not None else None,
                       final_margin=int(fin.iloc[-1].score_home - fin.iloc[-1].score_away) if len(fin) else None)
            # settlement cross-check: every strike's result vs final total
            chk = [(r.strike, r.result) for r in res.itertuples()]
            row["settle_mismatch"] = sum((final > k) != (rr == "yes") for k, rr in chk)
            # pregame prior: ladder 15 min before the first in-progress scoreboard row
            live = s[s.status == "STATUS_IN_PROGRESS"]
            tip = int(live.first_seen_ns.iloc[0]) if len(live) else None
            row["tip_ns"] = tip
            if tip:
                t0 = tip - 15 * 60 * NS
                pts = []
                for r in tot.itertuples():
                    qq = asof(qi, r.ticker, t0)
                    if qq and valid(qq, t0) or (qq and qq["bid"] and qq["ask"] and abs(t0 - qq["q_ns"]) < 3600 * NS):
                        pts.append((r.strike, (qq["bid"] + qq["ask"]) / 20000))
                row["pre_total"], row["pre_sd"] = ladder_center(pts)
                sp = m[m.series == "KXNCAAMBSPREAD"]
                spts = []
                for r in sp.itertuples():
                    qq = asof(qi, r.ticker, t0)
                    if qq and qq["bid"] and qq["ask"] and abs(t0 - qq["q_ns"]) < 3600 * NS:
                        pr = (qq["bid"] + qq["ask"]) / 20000  # P(team wins by > strike)
                        spts.append((r.strike, pr) if r.team_code == g.home_code else (-r.strike, 1 - pr))
                row["pre_home_margin"], _ = ladder_center(spts) if len(spts) >= 2 else (None, None)
            G.append(row)
            # decision states
            s2 = s[(s.period == 2)]
            targets = [("HALF", 1200)] + [(f"C{x // 60}", x) for x in CFG["secondary_clocks_s"] if x != 1200]
            targets.insert(1, ("PRIMARY", CFG["primary_clock_s"]))
            states = []
            for name, X in targets:
                if name == "HALF":
                    c = s[s.status == "STATUS_HALFTIME"]
                    if not len(c):
                        c = s2[s2.clock_ms >= 1200 * 1000]
                else:
                    c = s2[(s2.status == "STATUS_IN_PROGRESS") & (s2.clock_ms <= X * 1000)]
                    if len(c) and c.iloc[0].clock_ms < (X - CFG["clock_tolerance_s"]) * 1000:
                        states.append({"panel": name, "missing": "CLOCK_GAP", "gap_clock_ms": int(c.iloc[0].clock_ms)}); continue
                if not len(c):
                    states.append({"panel": name, "missing": "NO_STATE"}); continue
                states.append({"panel": name, "r": c.iloc[0]})
            for tv in p2[p2.is_tvto].itertuples():
                r = s[s.first_seen_ns <= tv.first_seen_ns]
                if len(r) and r.iloc[-1].period == 2:
                    rr = r.iloc[-1].copy(); rr["first_seen_ns"] = tv.first_seen_ns
                    states.append({"panel": "TVTO", "r": rr, "tv_clock_ms": tv.clock_ms})
            for st in states:
                base = {"espn_id": g.espn_id, "split": g.split, "panel": st["panel"]}
                if "r" not in st:
                    S.append({**base, "missing": st["missing"]}); continue
                r = st["r"]; t = int(r.first_seen_ns)
                clock = 1200 if st["panel"] == "HALF" else int(r.clock_ms) // 1000
                m_rem = clock / 60.0
                Sc = int(r.score_home + r.score_away)
                seen = p[p.first_seen_ns <= t]
                feats = play_features(seen, home, 2 if st["panel"] != "HALF" else 1)
                ps = seen.iloc[-1] if len(seen) else None
                stt = {**base, "missing": None, "t_dec": t, "clock_s": clock, "m": m_rem, "S": Sc,
                       "score_home": int(r.score_home), "score_away": int(r.score_away),
                       "margin": int(r.score_home - r.score_away), "F_seen": F,
                       "plays_score_lag": Sc - int((ps.score_home or 0) + (ps.score_away or 0)) if ps is not None else None,
                       "tv_clock_ms": st.get("tv_clock_ms"), **feats}
                # ladder at t_dec
                lad = []
                for k in tot.itertuples():
                    if k.open_time and pd.Timestamp(k.open_time).value > t:
                        continue
                    qq = asof(qi, k.ticker, t)
                    if not valid(qq, t):
                        continue
                    mid = (qq["bid"] + qq["ask"]) / 20000
                    lad.append((k, qq, mid))
                stt["n_valid_strikes"] = len(lad)
                stt["mkt_median"], stt["mkt_sd"] = ladder_center([(k.strike, mid) for k, _, mid in lad])
                S.append(stt)
                if not lad:
                    continue
                best = min(lad, key=lambda x: (abs(x[2] - 0.5), x[0].strike))[0].ticker
                for k, qq, mid in lad:
                    tq = asof(qi, k.ticker, t + CFG["latency_s"] * NS, after=True)
                    tq_ok = tq is not None and tq["q_ns"] - (t + CFG["latency_s"] * NS) <= CFG["quote_max_age_s"] * NS \
                        and tq["bid"] and tq["bid"] > 0
                    H = math.floor(k.strike) + 1 - Sc
                    ro = Sc / (40 - m_rem) if m_rem < 40 else None
                    L.append({"espn_id": g.espn_id, "split": g.split, "panel": st["panel"], "t_dec": t,
                              "ticker": k.ticker, "strike": k.strike, "primary_strike": k.ticker == best,
                              "yes_bid": qq["bid"] / 1e4, "yes_ask": qq["ask"] / 1e4, "mid": mid,
                              "quote_age_s": (t - qq["q_ns"]) / NS,
                              "no_ask_taker": (1 - tq["bid"] / 1e4) if tq_ok else None,
                              "no_bid_maker": 1 - qq["ask"] / 1e4,
                              "H": H, "m": m_rem, "S": Sc, "r_required": H / m_rem if m_rem > 0 else None,
                              "r_observed": ro, "raw_gap": (H / m_rem - ro) if ro and m_rem > 0 else None,
                              "raw_accel": (H / m_rem / ro - 1) if ro and m_rem > 0 else None,
                              "result": k.result, "under": k.result == "no"})
        del qi, sbg, plg, mkg
    pd.DataFrame(G).to_parquet(OUT / "games.parquet")
    pd.DataFrame(S).to_parquet(OUT / "states.parquet")
    pd.DataFrame(L).to_parquet(OUT / "ladder.parquet")
    print(f"games {len(G)} states {len(S)} ladder rows {len(L)} -> {OUT}")


if __name__ == "__main__":
    sys.exit(main())
