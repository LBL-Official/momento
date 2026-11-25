"""Items 2-4 (EXPLORATORY, Nov 2-23 only; Nov 18-23 was the pace study's spent EVAL):
does knowing WHY scoring is slow at ~16:00 improve the under forecast beyond the live price?

State: the pace study's PRIMARY state (first scoreboard receipt with 2H clock <= 16:00, within 60 s), strike nearest
50% (panel/ladder_scored.parquet). Possessions = FGA - OREB + TO + 0.44*FTA per team.

  * received  : plays with first_seen_ns <= t_dec (what a bot knows)
  * true      : plays at or before the state's game clock, whenever received (retrospective)
  * expected  : (a) TOTAL-IMPLIED  pre_total / (2 * league PPP) per 40, the feature lab's definition;
                (b) TEMPO PRIOR    independent: 2025-26 team possessions per game, multiplicative
                    tA * tB / league, from ~/MomentoArchive/ncaab-public-dev/dev-export/team_game.parquet
    expected PPP: offense x defense / league from the same 2025-26 box scores.

  cd research/ncaab_h2_pace && nice -n 10 uv run --with duckdb --with pandas --with numpy --with pyarrow \
      --with tabulate python persistence/audit.py
Writes persistence/AUDIT.md and ~/MomentoArchive/ncaab/h2pace/persistence/games.parquet
"""
from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
A = Path.home() / "MomentoArchive/ncaab/h2pace"
TG = Path.home() / "MomentoArchive/ncaab-public-dev/dev-export/team_game.parquet"
OUT = A / "persistence"
NS = 1_000_000_000
RNG = np.random.default_rng(1124)
MD = []


def md(s=""):
    MD.append(s)


def poss(df: pd.DataFrame) -> float:
    t = df["text"].fillna("").str.lower(); ty = df["type_text"].fillna("").str.lower()
    ft = t.str.contains("free throw"); sh = df["shooting_play"].fillna(False)
    fga = (sh & ~ft).sum(); fta = ft.sum()
    oreb = ty.str.contains("offensive rebound").sum()
    to = (ty.str.contains("turnover") & ~ty.str.contains("no turnover")).sum()
    return float(fga - oreb + to + 0.44 * fta)


def team_priors():
    c = duckdb.connect(); c.sql("set memory_limit='1GB'")
    tg = c.sql(f"select * from '{TG}' where season = '2025-26'").df()
    tg["poss"] = tg.fga - tg.oreb + tg.tov + 0.44 * tg.fta
    opp = tg[["game_id", "team_id", "points", "poss"]].rename(columns={"team_id": "opp_id", "points": "opp_points", "poss": "opp_poss"})
    m = tg.merge(opp, on="game_id"); m = m[m.team_id != m.opp_id]
    m["gposs"] = (m.poss + m.opp_poss) / 2
    pr = m.groupby("team_id").agg(n=("game_id", "size"), tempo=("gposs", "mean"), off=("points", "sum"),
                                  offp=("poss", "sum"), dfp=("opp_points", "sum"), dfpp=("opp_poss", "sum"))
    pr["oe"] = pr.off / pr.offp; pr["de"] = pr.dfp / pr.dfpp
    lg_t = float(m.gposs.mean()); lg_e = float(m.points.sum() / m.poss.sum())
    return pr[pr.n >= 8][["tempo", "oe", "de", "n"]], lg_t, lg_e


def boot_coef(X: np.ndarray, y: np.ndarray, n=1000):
    X1 = np.column_stack([np.ones(len(X)), X])
    b = np.linalg.lstsq(X1, y, rcond=None)[0]
    bs = []
    for _ in range(n):
        i = RNG.integers(0, len(y), len(y))
        bs.append(np.linalg.lstsq(X1[i], y[i], rcond=None)[0])
    lo, hi = np.percentile(np.array(bs), [2.5, 97.5], axis=0)
    return b[1:], lo[1:], hi[1:]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pr, lg_t, lg_e = team_priors()
    G = pd.read_parquet(A / "panel/games.parquet")
    S = pd.read_parquet(A / "panel/states.parquet")
    L = pd.read_parquet(A / "panel/ladder_scored.parquet")
    S = S[(S.panel == "PRIMARY") & S.missing.isna()]
    L = L[(L.panel == "PRIMARY") & L.primary_strike][["espn_id", "ticker", "strike", "p_under_mkt", "under", "raw_accel",
                                                        "H", "no_ask_taker", "no_bid_maker"]]
    G = G[G.plays_complete.fillna(False) & G.pre_total.notna()]
    x = S.merge(G[["espn_id", "sched_date", "title", "home_team_id", "pre_total", "pre_home_margin", "reg_total", "final_total", "ot"]],
                on=["espn_id"], suffixes=("", "_g")).merge(L, on="espn_id")
    x = x[x.sched_date <= "2026-11-23"]
    con = duckdb.connect(); con.sql("set memory_limit='1500MB'; set threads=2")
    rows = []
    for d, xd in x.groupby("sched_date"):
        ids = xd.espn_id.tolist()
        con.execute("create or replace temp table ids(id varchar)"); con.executemany("insert into ids values (?)", [(i,) for i in ids])
        pl = con.sql(f"""select espn_game_id espn_id, play_id, sequence, first_seen_ns, wallclock_ns, period, clock_ms, type_text,
                       text, score_home, score_away, team_id, shooting_play from read_parquet('{A}/norm/espn_plays/**/*.parquet',
                       hive_partitioning=true) where espn_game_id in (select id from ids)""").df()
        pl = pl.sort_values("first_seen_ns").drop_duplicates(["espn_id", "play_id"])
        for r in xd.itertuples():
            p = pl[pl.espn_id == r.espn_id]
            home, teams = r.home_team_id, [t for t in p.team_id.dropna().unique()]
            away = next((t for t in teams if t != home), None)
            reg = p[p.period <= 2]
            cl = r.clock_s * 1000
            before = (reg.period == 1) | ((reg.period == 2) & (reg.clock_ms >= cl))
            recv = reg[reg.first_seen_ns <= r.t_dec]
            true_t = reg[before]
            missing = true_t[true_t.first_seen_ns > r.t_dec]
            after = reg[~before]
            last = recv.sort_values(["period", "clock_ms"], ascending=[True, False]).iloc[-1] if len(recv) else None
            el = 40 - r.m
            pa, pb = pr.tempo.get(home), pr.tempo.get(away)
            exp_game_tempo = pa * pb / lg_t if pa is not None and pb is not None else np.nan
            oe_h, de_h, oe_a, de_a = (pr.oe.get(home), pr.de.get(home), pr.oe.get(away), pr.de.get(away))
            exp_ppp = np.nan
            if None not in (oe_h, de_h, oe_a, de_a):
                exp_ppp = (oe_h * de_a / lg_e + oe_a * de_h / lg_e) / 2
            prt = poss(true_t) / 2; prr = poss(recv) / 2; pafter = poss(after) / 2
            rows.append({
                "espn_id": r.espn_id, "sched_date": r.sched_date, "split": r.split, "title": getattr(r, "title", None),
                "clock_s": r.clock_s, "m": r.m, "S": r.S, "pre_total": r.pre_total, "abs_pre_margin": abs(r.pre_home_margin) if pd.notna(r.pre_home_margin) else np.nan,
                "p_under_mkt": r.p_under_mkt, "under": int(r.under), "raw_accel": r.raw_accel, "strike": r.strike, "H": r.H,
                "no_bid": r.no_bid_maker, "no_ask_taker": r.no_ask_taker,
                "poss_recv": prr, "poss_true": prt, "poss_missing": prt - prr, "n_plays_missing": len(missing),
                "pts_missing": r.S - (int(last.score_home + last.score_away) if last is not None else r.S),
                "feed_age_s": (r.t_dec - last.wallclock_ns) / NS if last is not None and pd.notna(last.wallclock_ns) else np.nan,
                "exp_poss_total_implied": r.pre_total / (2 * 1.026) * el / 40,
                "exp_poss_tempo": exp_game_tempo * el / 40 if pd.notna(exp_game_tempo) else np.nan,
                "exp_game_tempo": exp_game_tempo, "exp_ppp": exp_ppp,
                "ppp_true": r.S / (2 * prt) if prt else np.nan, "ppp_recv": r.S / (2 * prr) if prr else np.nan,
                "poss_after": pafter, "rem_reg": r.reg_total - r.S, "rem_all": r.final_total - r.S, "ot": int(r.ot),
                "ppp_after": (r.reg_total - r.S) / (2 * pafter) if pafter else np.nan,
                "mkt_median": getattr(r, "mkt_median", np.nan)})
        print(d, len(xd), flush=True)
    g = pd.DataFrame(rows)
    g["mkt_rem"] = g.mkt_median - g.S
    g["pace_dev"] = np.log(g.poss_true / g.exp_poss_tempo)             # slow possessions so far (tempo prior)
    g["pace_dev_recv"] = np.log(g.poss_recv.where(g.poss_recv > 0) / g.exp_poss_tempo)
    g["pace_dev_total"] = np.log(g.poss_true / g.exp_poss_total_implied)
    g["ppp_dev"] = g.ppp_true - g.exp_ppp
    g["after_pace_dev"] = np.log(g.poss_after / (g.exp_game_tempo * g.m / 40))
    g["after_ppp_dev"] = g.ppp_after - g.exp_ppp
    g["mkt_err"] = g.rem_all - g.mkt_rem                               # + = market under-forecast remaining points
    g["excess"] = g.under - g.p_under_mkt
    g.to_parquet(OUT / "games.parquet")
    ok = g.dropna(subset=["pace_dev", "ppp_dev", "after_pace_dev", "p_under_mkt"])

    md("# Why is scoring slow at ~16:00, and does the market price it? (EXPLORATORY, Nov 2–23)\n")
    md(f"State: first scoreboard receipt at 2H ≤ 16:00 (within 60 s), strike nearest 50%. Games with a pregame total, "
       f"complete plays and both teams in the 2025-26 prior: **{len(ok)}** of {len(g)}. 2025-26 league tempo "
       f"{lg_t:.1f} possessions per team per game, league PPP {lg_e:.3f} ({len(pr)} teams with ≥ 8 games).\n")

    # ---------------- item 2
    md("## 2. Pace measurement audit\n")
    md("* Observed possessions per team = (FGA − OREB + TO + 0.44·FTA) summed over both teams / 2, from ESPN plays.\n"
       "* Feature lab / bot `pace_ratio_1h` expected possessions = pregame total / (2 × 1.026) per 40 min, with 1.026 = "
       "median 1H PPP of the Nov 2–23 halftime rows. **It has no independent tempo input**: it is the pregame total "
       "divided by a common PPP, so any game whose total is high because of efficiency looks 'slow'.\n"
       "* Independent alternative used below: 2025-26 team tempo (possessions per game), multiplicative tA·tB/league, "
       "and expected PPP = offence × opposing defence / league.\n")
    c = ok[["exp_poss_total_implied", "exp_poss_tempo"]].corr().iloc[0, 1]
    md(f"Correlation of the two expected-possession measures at 16:00: **{c:.2f}**; "
       f"mean total-implied {ok.exp_poss_total_implied.mean():.1f} vs tempo {ok.exp_poss_tempo.mean():.1f} possessions per team by the clock.\n")
    fa = g.feed_age_s.describe(percentiles=[.5, .9])
    md(f"Play-feed age at the decision (decision time − ESPN event time of the last play received): median "
       f"{fa['50%']:.0f} s, 90th pct {fa['90%']:.0f} s. Plays already played but not yet received: median "
       f"{g.n_plays_missing.median():.0f}, mean {g.n_plays_missing.mean():.1f}; possessions missing per team: mean "
       f"{g.poss_missing.mean():.2f}, 90th pct {g.poss_missing.quantile(.9):.2f}; points the scoreboard shows that plays don't: mean {g.pts_missing.mean():.2f}.\n")
    both = g.dropna(subset=["pace_dev_recv", "pace_dev"])
    md(f"Effect on apparent pace ({len(both)} games; {g.poss_recv.le(0).sum()} had no possessions received yet): log(received/expected) "
       f"averages {both.pace_dev_recv.mean():+.3f} vs true {both.pace_dev.mean():+.3f} "
       f"(received reads {100 * (np.exp(both.pace_dev_recv.mean() - both.pace_dev.mean()) - 1):+.1f}%). "
       f"Received PPP {g.ppp_recv.mean():.3f} vs true {g.ppp_true.mean():.3f} (missing possessions inflate PPP when the scoreboard score is used).\n")
    ex = ["401929285"]
    ok2 = ok.assign(abs_pace=ok.pace_dev.abs())
    picks = pd.concat([ok2.nsmallest(2, "pace_dev"), ok2.nlargest(2, "pace_dev"), ok2.nsmallest(2, "ppp_dev"), ok2.nsmallest(2, "abs_pace")])
    cols = ["sched_date", "espn_id", "clock_s", "S", "pre_total", "poss_recv", "poss_true", "exp_poss_total_implied", "exp_poss_tempo",
            "ppp_true", "exp_ppp", "feed_age_s", "n_plays_missing"]
    md("Contrasting games (slowest, fastest, lowest PPP, on-expectation). App State–Yale (401929285, Nov 24) is "
       "excluded from the panel by protocol; its order-time values are in the hand-off README §3 / MOTIVATING_REPLAY.md.\n")
    md(picks[cols].round(2).to_markdown(index=False))

    # ---------------- item 3
    md("\n## 3. Slow possessions vs low efficiency: do they persist, and does the market price it?\n")
    md("One row per game. Continuous OLS with controls (pregame total, logit market P(under), raw acceleration, "
       "|pregame spread|); bootstrap 95% CI over games. pace_dev = log(true possessions / tempo-prior expected), "
       "ppp_dev = PPP so far − prior PPP.\n")
    lp = np.log(ok.p_under_mkt.clip(.02, .98) / (1 - ok.p_under_mkt.clip(.02, .98)))
    ctrl = np.column_stack([ok.pre_total, lp, ok.raw_accel, ok.abs_pre_margin.fillna(ok.abs_pre_margin.median())])
    X = np.column_stack([ok.pace_dev, ok.ppp_dev, ctrl])
    rows = []
    for y, lab in (("after_pace_dev", "subsequent pace dev (log)"), ("after_ppp_dev", "subsequent PPP dev"),
                   ("mkt_err", "remaining pts − market remaining"), ("excess", "under − market P(under)")):
        keep = ok[y].notna().to_numpy()
        b, lo, hi = boot_coef(X[keep], ok[y].to_numpy()[keep])
        rows.append({"outcome": lab, "games": int(keep.sum()), "coef pace_dev": f"{b[0]:+.3f} [{lo[0]:+.3f}, {hi[0]:+.3f}]",
                     "coef ppp_dev": f"{b[1]:+.3f} [{lo[1]:+.3f}, {hi[1]:+.3f}]"})
    md(pd.DataFrame(rows).to_markdown(index=False))
    sd_p, sd_e = ok.pace_dev.std(), ok.ppp_dev.std()
    md(f"\nScale: 1 SD of pace_dev = {sd_p:.3f} ({100 * (np.exp(sd_p) - 1):.1f}% possessions); 1 SD of ppp_dev = {sd_e:.3f} PPP.\n")
    # matched-style bins: similar totals / prices handled by restricting to the middle of the market, then 2x2
    mid = ok[ok.p_under_mkt.between(0.3, 0.7)]
    lowpace = mid.pace_dev <= mid.pace_dev.quantile(1 / 3); lowppp = mid.ppp_dev <= mid.ppp_dev.quantile(1 / 3)
    groups = {"slow possessions, ordinary PPP": lowpace & ~lowppp, "ordinary possessions, low PPP": ~lowpace & lowppp,
              "both slow and low PPP": lowpace & lowppp, "neither": ~lowpace & ~lowppp}
    rows = []
    for lab, s in groups.items():
        z = mid[s]
        bs = [z.excess.to_numpy()[RNG.integers(0, len(z), len(z))].mean() for _ in range(1000)] if len(z) > 5 else [np.nan]
        rows.append({"group (market P(under) 0.3–0.7)": lab, "games": len(z), "pre_total": z.pre_total.mean(),
                     "raw_accel": z.raw_accel.mean(), "pace_dev": z.pace_dev.mean(), "after_pace_dev": z.after_pace_dev.mean(),
                     "ppp_dev": z.ppp_dev.mean(), "after_ppp_dev": z.after_ppp_dev.mean(), "rem_all": z.rem_all.mean(),
                     "mkt_rem": z.mkt_rem.mean(), "under": z.under.mean(), "mkt_p": z.p_under_mkt.mean(),
                     "excess [95% CI]": f"{z.excess.mean():+.3f} [{np.nanpercentile(bs, 2.5):+.3f}, {np.nanpercentile(bs, 97.5):+.3f}]"})
    md(pd.DataFrame(rows).round(3).to_markdown(index=False))
    md("\nBins are bottom terciles within the 0.3–0.7 market band; the continuous estimate above is the main result.\n")

    # ---------------- item 4
    md("\n## 4. Anchor statistic check\n")
    for src, lab in (("features", "halftime first signals (feature lab)"), ("primary", "16:00 state")):
        if src == "features":
            f = pd.read_parquet(A / "features/signals.parquet")
            f = f[(f.window == "HALF") & f.plays_complete & ~f.motivating]
            f["_k"] = (f.no_bid - .425).abs()
            f = f.sort_values(["t_signal", "_k", "strike"]).groupby("espn_id").head(1)
            f = f[f.sched_date <= "2026-11-23"].assign(rem=lambda t: t.final_total - t.S, pre_rem=lambda t: t.pre_rem_hist,
                                                       straight=lambda t: t.straight_rem, mr=lambda t: t.mkt_rem)
        else:
            f = ok.assign(pre_rem=(13.6 + 0.43 * ok.pre_total) * ok.m / 20, straight=ok.m * ok.S / (40 - ok.m),
                          mr=ok.mkt_rem, rem=ok.rem_all)
        f = f.dropna(subset=["pre_rem", "straight", "mr"]).copy()
        f["D"] = f.pre_rem - f.straight
        f["w"] = np.where(f.D.abs() >= 2, (f.mr - f.straight) / f.D, np.nan)
        md(f"\n**{lab}**: {len(f)} games. |pregame-anchor − straight-line| < 2 pts: {(f.D.abs() < 2).mean():.1%}; < 5: {(f.D.abs() < 5).mean():.1%}. "
           f"Median D {f.D.median():+.1f} pts (IQR {f.D.quantile(.25):+.1f} … {f.D.quantile(.75):+.1f}).\n")
        f["bin"] = pd.cut(f.D.abs(), [-0.1, 2, 5, 10, 99], labels=["<2", "2–5", "5–10", "≥10"])
        t = f.groupby("bin", observed=True).agg(games=("espn_id", "size"), market_minus_anchor=("mr", lambda s: (s - f.loc[s.index, "pre_rem"]).mean()),
                                                market_minus_straight=("mr", lambda s: (s - f.loc[s.index, "straight"]).mean()),
                                                err_market=("rem", lambda s: (s - f.loc[s.index, "mr"]).mean()),
                                                err_anchor=("rem", lambda s: (s - f.loc[s.index, "pre_rem"]).mean()),
                                                err_straight=("rem", lambda s: (s - f.loc[s.index, "straight"]).mean()),
                                                mae_market=("rem", lambda s: (s - f.loc[s.index, "mr"]).abs().mean()),
                                                mae_anchor=("rem", lambda s: (s - f.loc[s.index, "pre_rem"]).abs().mean()),
                                                excess=("under", lambda s: (s - f.loc[s.index, "p_under_mkt"]).mean()))
        md("By |D| (points; err = actual remaining − forecast, + = forecast too low):\n")
        md(t.round(2).to_markdown())
        big = f[f.D.abs() >= 5]
        if len(big) > 30:
            r_w = np.corrcoef(big.w.clip(-2, 3), big.under - big.p_under_mkt)[0, 1]
            r_pts = np.corrcoef(big.mr - big.pre_rem, big.under - big.p_under_mkt)[0, 1]
            md(f"\nWith |D| ≥ 5 ({len(big)} games): corr(anchor weight, excess) {r_w:+.3f}; corr(market − anchor in points, excess) {r_pts:+.3f}.\n")
    (HERE / "AUDIT.md").write_text("\n".join(MD))
    print("\n".join(MD))


if __name__ == "__main__":
    main()
