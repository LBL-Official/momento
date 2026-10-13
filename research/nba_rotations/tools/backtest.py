"""Calibrate and validate the MCS on the 2025-26 regular season, walk-forward, against market prices.

    ROLLER/.venv/bin/python research/nba_rotations/tools/backtest.py closes   # ESPN DraftKings closes (network)
    ROLLER/.venv/bin/python research/nba_rotations/tools/backtest.py kalshi   # Kalshi tip / quarter-end mids (local parquet)
    ROLLER/.venv/bin/python research/nba_rotations/tools/backtest.py run      # features, fit, holdout MCS, calibration.json

Design (fixed before looking at holdout results):
- Every prediction for date D uses only games before D (2025-26 so far) plus 2024-25 as the prior.
- Availability uses the boxscore's INACTIVE list, which is published before tip. Who got DNP-coach is not used.
- TRAIN = games before 2026-01-01: fits home edge, beta (on-off weight), pace_sd, tau and kappa.
  HOLDOUT = 2026-01-01 to the end of the regular season: the full MCS is run once with the fitted params.
- Benchmarks: Kalshi KXNBAGAME home YES mid at the last 1-minute candle before the scheduled tip (local
  warehouse candles), DraftKings close from ESPN pickcenter (moneyline devigged, spread, total), and for the
  live check the Kalshi mid at the wall-clock end of Q1 / Q2 / Q3 (period-end timeActual in the play-by-play).
Needs pandas + pyarrow for the Kalshi step only (ROLLER venv). Research only.
"""
from __future__ import annotations

import datetime as dt
import glob
import gzip
import json
import math
import random
import statistics as st
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from nba_rotations import build, core, mcs, profiles, store  # noqa: E402

REPO = ROOT.parents[1]
WH = REPO / "Backtesting Suite" / "Data" / "NBA" / "2025-2026" / "warehouse"
PBP = WH / "raw" / "nba_stats" / "pbp_live"
OUT = core.DATA / "backtest"
SEASON, PRIOR = "2025-26", "2024-25"
SPLIT = "2026-01-01"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"


def reg(games):
    return [g for g in games if g["stype"] == "regular"]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- ESPN closes

def cmd_closes():
    games = reg(store.load_season(SEASON))
    by_date = {}
    for g in games:
        by_date.setdefault(g["date"], []).append(g)
    raw = core.DATA / "raw" / "espn"
    raw.mkdir(parents=True, exist_ok=True)
    out = core.read_json(OUT / "espn_closes.json", {}) or {}
    for d, gs in sorted(by_date.items()):
        if all(g["gid"] in out and out[g["gid"]].get("spread_home") is not None for g in gs):
            continue
        try:
            sb = json.loads(core.http_get(f"{ESPN}/scoreboard?dates={d.replace('-', '')}"))
        except core.HttpError as e:
            log("scoreboard", d, e)
            continue
        ev = {}
        for e in sb.get("events", []):
            c = e["competitions"][0]
            side = {x["homeAway"]: build.ESPN_TO_NBA.get(x["team"]["abbreviation"], x["team"]["abbreviation"]) for x in c["competitors"]}
            ev[(side["away"], side["home"])] = e["id"]
        for g in gs:
            eid = ev.get((g["away"], g["home"]))
            if not eid or (g["gid"] in out and out[g["gid"]].get("spread_home") is not None):
                continue
            p = raw / f"summary_{eid}.json.gz"
            try:
                if p.exists():
                    s = json.loads(gzip.decompress(p.read_bytes()))
                else:
                    b = core.http_get(f"{ESPN}/summary?event={eid}")
                    p.write_bytes(gzip.compress(b))
                    s = json.loads(b)
                    time.sleep(0.25)
            except (core.HttpError, ValueError) as e:
                log("summary", eid, e)
                continue
            pc = (s.get("pickcenter") or [{}])[0]
            if not pc.get("details"):
                # older games: the summary drops pickcenter; ESPN's core odds API keeps the pregame line
                q = raw / f"odds_{eid}.json.gz"
                try:
                    if q.exists():
                        od = json.loads(gzip.decompress(q.read_bytes()))
                    else:
                        b = core.http_get(f"https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{eid}/competitions/{eid}/odds")
                        q.write_bytes(gzip.compress(b))
                        od = json.loads(b)
                        time.sleep(0.2)
                    pre = [it for it in od.get("items", []) if "live" not in ((it.get("provider") or {}).get("name") or "").lower()]
                    if pre:
                        pc = pre[0]
                except (core.HttpError, ValueError) as e:
                    log("odds", eid, e)
            det = pc.get("details") or ""
            sp = None
            if pc.get("spread") not in (None, ""):
                sp = abs(float(pc["spread"]))
                fav = det.split(" ")[0] if det else ""
                fav = build.ESPN_TO_NBA.get(fav, fav)
                sp = -sp if fav == g["home"] else sp            # home view
                if det.upper().startswith("EVEN"):
                    sp = 0.0
            ho, ao = pc.get("homeTeamOdds") or {}, pc.get("awayTeamOdds") or {}
            out[g["gid"]] = {"espn": eid, "book": (pc.get("provider") or {}).get("name"), "details": det,
                             "spread_home": sp, "total": pc.get("overUnder"),
                             "ml_home": ho.get("moneyLine"), "ml_away": ao.get("moneyLine")}
        core.write_json(OUT / "espn_closes.json", out)
        log(d, len(out))
    log("closes", len(out))


# ---------------------------------------------------------------- Kalshi marks

def period_marks(gid):
    p = PBP / f"{gid}.json"
    if not p.exists():
        return {}
    acts = json.loads(p.read_text())["game"]["actions"]
    out = {}
    for a in acts:
        if a.get("actionType") == "period" and a.get("subType") == "end" and a.get("period") in (1, 2, 3):
            out[a["period"]] = {"t": a.get("timeActual"), "home": int(a.get("scoreHome") or 0), "away": int(a.get("scoreAway") or 0)}
    # the 'end' action may carry no score: use the last scored action of the period
    for q in out:
        sc = [a for a in acts if a.get("period") == q and a.get("scoreHome") not in (None, "")]
        if sc:
            out[q]["home"], out[q]["away"] = int(sc[-1]["scoreHome"]), int(sc[-1]["scoreAway"])
    return out


def cmd_kalshi():
    import pandas as pd
    files = {Path(f).stem: f for f in glob.glob(str(WH / "normalized" / "nba" / "candles_1m" / "month=*" / "*.parquet"))}
    games = reg(store.load_season(SEASON))
    out = {}
    miss = 0
    for g in games:
        d = dt.date.fromisoformat(g["date"])
        tk = f"KXNBAGAME-{d:%y%b}{d.day:02d}{g['away']}{g['home']}".upper() + f"-{g['home']}"
        f = files.get(tk)
        if not f:
            miss += 1
            continue
        c = pd.read_parquet(f, columns=["end_period_ts", "yes_bid_close_e4", "yes_ask_close_e4", "price_close_e4"])
        c = c[(c.yes_bid_close_e4 > 0) & (c.yes_ask_close_e4 < 10000) & (c.yes_ask_close_e4 > c.yes_bid_close_e4)]
        c = c.sort_values("end_period_ts")
        tip = dt.datetime.fromisoformat(g["tip"].replace("Z", "+00:00")).timestamp()

        def mid_at(ts, window=1800):
            x = c[(c.end_period_ts <= ts) & (c.end_period_ts > ts - window)]
            if not len(x):
                return None
            r = x.iloc[-1]
            return round((r.yes_bid_close_e4 + r.yes_ask_close_e4) / 2e4, 4), round((r.yes_ask_close_e4 - r.yes_bid_close_e4) / 1e4, 3)
        m = {"ticker": tk, "tip": mid_at(tip)}
        for q, pm in period_marks(g["gid"]).items():
            if pm.get("t"):
                ts = dt.datetime.fromisoformat(pm["t"].replace("Z", "+00:00")).timestamp()
                m[f"q{q}"] = dict(pm, mid=mid_at(ts + 30, 300))
        out[g["gid"]] = m
    core.write_json(OUT / "kalshi_marks.json", out)
    log("kalshi marks", len(out), "missing tickers", miss)


# ---------------------------------------------------------------- walk-forward features

def contexts(games_cur, last):
    """Yield (date, ctx, games_that_day) walking forward through the regular season."""
    last_reg = reg(last)
    lg_last = profiles.league(last_reg)
    last_ratings = profiles.ratings(last_reg, lg=lg_last)
    last_any = profiles.players_any(last_reg)
    by_date = {}
    for g in reg(games_cur):
        by_date.setdefault(g["date"], []).append(g)
    for d in sorted(by_date):
        before = [g for g in games_cur if g["date"] < d]
        yield d, build.Context(before, last, last_any=last_any, last_ratings=last_ratings), by_date[d]


def team_inputs(ctx, g):
    out = {}
    for tri in (g["home"], g["away"]):
        roster = [pid for pid, p in g["players"].items() if p.get("team") == tri]
        outs = {pid: "inactive" for pid in roster if g["players"][pid].get("status") == "INACTIVE"}
        out[tri] = ctx.team(tri, "regular", roster, outs)["_in"]
    return out


def cmd_features():
    cur, last = store.load_season(SEASON), store.load_season(PRIOR)
    rows = []
    p1 = mcs.Params(beta=1.0, hca=0.0)
    for d, ctx, gs in contexts(cur, last):
        for g in gs:
            ti = team_inputs(ctx, g)
            ph, pa, parts = mcs.team_ppp(ti[g["home"]], ti[g["away"]], ctx.lg, p1)
            h, a = g["team"][g["home"]], g["team"][g["away"]]
            mins = (g.get("length_s") or 2880) / 60
            rows.append({"gid": g["gid"], "date": d, "home": g["home"], "away": g["away"],
                         "base_h": parts["base_h"], "base_a": parts["base_a"], "pace": parts["pace"],
                         "avail_h": parts["avail_net48"][g["home"]], "avail_a": parts["avail_net48"][g["away"]],
                         "lg_ppp": ctx.lg["ppp"], "lg_pace": ctx.lg["pace"],
                         "margin": h["pts"] - a["pts"], "total": h["pts"] + a["pts"],
                         "poss48": (h["poss"] + a["poss"]) / 2 * 48 / mins, "ot": mins > 48,
                         "n_out_h": sum(1 for p in ti[g["home"]].players if p.out),
                         "n_out_a": sum(1 for p in ti[g["away"]].players if p.out)})
        log(d, len(rows))
    core.write_json(OUT / "features.json", rows)
    return rows


# ---------------------------------------------------------------- fit + holdout

def Phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def ll(p, y):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return -(y * math.log(p) + (1 - y) * math.log(1 - p))


def brier(ps, ys):
    return sum((p - y) ** 2 for p, y in zip(ps, ys)) / len(ps)


def fit(train):
    best = None
    for beta in (0.0, 0.25, 0.5, 0.75, 1.0):
        mu0 = [(r["base_h"] - r["base_a"]) * r["pace"] + beta * (r["avail_h"] - r["avail_a"]) for r in train]
        hca = st.mean(r["margin"] - m for r, m in zip(train, mu0))
        res = [r["margin"] - m - hca for r, m in zip(train, mu0)]
        sd = st.pstdev(res)
        L = st.mean(ll(Phi((m + hca) / sd), r["margin"] > 0) for r, m in zip(train, mu0))
        if not best or L < best["ll"]:
            best = {"beta": beta, "hca": hca, "sd_margin": sd, "ll": L}
    reg_ = [r for r in train if not r["ot"]]
    best["pace_sd"] = st.pstdev([r["poss48"] - r["pace"] for r in reg_])
    best["sd_total"] = st.pstdev([r["total"] - (r["base_h"] + r["base_a"]) * r["pace"] for r in reg_])
    best["sd_margin_reg"] = st.pstdev([r["margin"] - (r["base_h"] - r["base_a"]) * r["pace"]
                                       - best["beta"] * (r["avail_h"] - r["avail_a"]) - best["hca"] for r in reg_])
    return best


def sim_moments(tau, kappa, pace_sd, lg, n=3000):
    t = mcs.TeamIn("H", lg["ppp"] * 100, lg["ppp"] * 100, lg["pace"])
    u = mcs.TeamIn("A", lg["ppp"] * 100, lg["ppp"] * 100, lg["pace"])
    p = mcs.Params(hca=0, tau=tau, kappa=kappa, beta=0, pace_sd=pace_sd)
    r = mcs.simulate(t, u, lg, p, n=n, seed=11, players=False, raw=True)
    return st.pstdev(r["_margins"]), st.pstdev(r["_totals"])


def tune(f, lg):
    """tau to the train total-residual sd (kappa does not move totals), then kappa to the margin-residual sd."""
    taus = [0.0, 0.01, 0.02, 0.03, 0.04, 0.05, 0.06]
    tm = {tau: sim_moments(tau, 0.0, f["pace_sd"], lg) for tau in taus}
    tau = min(taus, key=lambda x: abs(tm[x][1] - f["sd_total"]))
    grid = []
    for kappa in (0.0, 0.002, 0.005, 0.01, 0.02, 0.03, 0.05):
        sm, stt = sim_moments(tau, kappa, f["pace_sd"], lg)
        grid.append({"kappa": kappa, "sd_margin": round(sm, 2), "sd_total": round(stt, 2)})
    kappa = min(grid, key=lambda g: abs(g["sd_margin"] - f["sd_margin_reg"]))["kappa"]
    return tau, kappa, {"tau_grid": {str(k): [round(a, 2), round(b, 2)] for k, (a, b) in tm.items()}, "kappa_grid": grid}


def calib_table(ps, ys, bins=(0, .2, .35, .5, .65, .8, 1.0001)):
    out = []
    for lo, hi in zip(bins, bins[1:]):
        idx = [i for i, p in enumerate(ps) if lo <= p < hi]
        if idx:
            out.append({"bin": f"{lo:.2f}-{min(hi, 1):.2f}", "n": len(idx), "mean_p": round(st.mean(ps[i] for i in idx), 3),
                        "hit": round(st.mean(ys[i] for i in idx), 3)})
    return out


def logit(p):
    p = min(max(p, 1e-3), 1 - 1e-3)
    return math.log(p / (1 - p))


def logreg(X, y, iters=3000, lr=0.05):
    w = [0.0] * (len(X[0]) + 1)
    for _ in range(iters):
        g = [0.0] * len(w)
        for xi, yi in zip(X, y):
            z = w[0] + sum(a * b for a, b in zip(w[1:], xi))
            e = 1 / (1 + math.exp(-z)) - yi
            g[0] += e
            for j, a in enumerate(xi):
                g[j + 1] += e * a
        w = [a - lr * b / len(X) for a, b in zip(w, g)]
    return w


def cmd_run(n_sims=1000):
    feats = core.read_json(OUT / "features.json") or cmd_features()
    marks = core.read_json(OUT / "kalshi_marks.json", {}) or {}
    closes = core.read_json(OUT / "espn_closes.json", {}) or {}
    train = [r for r in feats if r["date"] < SPLIT]
    hold = [r for r in feats if r["date"] >= SPLIT]
    f = fit(train)
    lg = {"ppp": st.mean(r["lg_ppp"] for r in train), "pace": st.mean(r["lg_pace"] for r in train)}
    tau, kappa, grids = tune(f, lg)
    params = mcs.Params(hca=round(f["hca"], 2), tau=tau, kappa=kappa, beta=f["beta"], pace_sd=round(f["pace_sd"], 2))
    log("fit", f, tau, kappa)
    # holdout: full MCS, rebuilt contexts (only holdout dates)
    cur, last = store.load_season(SEASON), store.load_season(PRIOR)
    hold_ids = {r["gid"] for r in hold}
    out_rows = []
    for d, ctx, gs in contexts(cur, last):
        if d < SPLIT:
            continue
        for g in gs:
            if g["gid"] not in hold_ids:
                continue
            ti = team_inputs(ctx, g)
            th, ta = ti[g["home"]], ti[g["away"]]
            cl = closes.get(g["gid"]) or {}
            lines = {"spread_home": cl.get("spread_home"), "total": cl.get("total")}
            s = mcs.simulate(th, ta, ctx.lg, params, n=n_sims, seed=int(g["gid"]), lines=lines, players=False)
            h, a = g["team"][g["home"]]["pts"], g["team"][g["away"]]["pts"]
            mk = marks.get(g["gid"]) or {}
            row = {"gid": g["gid"], "date": d, "home": g["home"], "away": g["away"], "margin": h - a, "total": h + a,
                   "y": int(h > a), "mcs_p": s["p_home"], "mcs_margin": s["margin_mean"], "mcs_total": s["total_mean"],
                   "mcs_q": s["margin_q"], "mcs_tq": s["total_q"], "p_cover": s.get("p_home_cover"), "p_over": s.get("p_over"),
                   "kalshi_tip": (mk.get("tip") or [None])[0], "dk": cl}
            ph_, pa_ = core_devig(cl.get("ml_home"), cl.get("ml_away"))
            row["dk_p"] = ph_
            for q in (1, 2, 3):
                m = mk.get(f"q{q}")
                if not m or not m.get("mid"):
                    continue
                lv = mcs.LiveIn(elapsed_s=720 * q, home_pts=m["home"], away_pts=m["away"], period=q)
                sl = mcs.simulate(th, ta, ctx.lg, params, live=lv, n=n_sims, seed=int(g["gid"]) + q, players=False)
                row[f"q{q}"] = {"mcs_p": sl["p_home"], "kalshi": m["mid"][0], "spread": m["mid"][1], "home": m["home"], "away": m["away"]}
            out_rows.append(row)
        log(d, len(out_rows))
    summary = summarize(out_rows, f, params, grids, len(train))
    with (OUT / "holdout_games.jsonl").open("w") as fh:
        for r in out_rows:
            fh.write(json.dumps(r) + "\n")
    core.write_json(OUT / "summary.json", summary, indent=1)
    from dataclasses import asdict
    pr = asdict(params)
    pr.pop("calibrated"), pr.pop("source")
    mcs.save_calibration({"validated": True, "generated": core.now_utc().isoformat(timespec="seconds"),
                          "source": f"walk-forward fit on {SEASON} regular season before {SPLIT} (n={len(train)}), "
                                    f"holdout {SPLIT}+ (n={len(out_rows)})",
                          "params": pr, "summary": summary["headline"]})
    print(json.dumps(summary["headline"], indent=1))


def core_devig(mh, ma):
    def p(o):
        if o in (None, "", 0):
            return None
        o = float(o)
        return 100 / (o + 100) if o > 0 else -o / (-o + 100)
    a, b = p(mh), p(ma)
    if a is None or b is None:
        return None, None
    return a / (a + b), b / (a + b)


def summarize(rows, f, params, grids, n_train):
    def cmp(key_a, key_b, sub=None):
        rs = [r for r in rows if r.get(key_a) is not None and r.get(key_b) is not None]
        if not rs:
            return None
        ys = [r["y"] for r in rs]
        a, b = [r[key_a] for r in rs], [r[key_b] for r in rs]
        return {"n": len(rs), f"brier_{key_a}": round(brier(a, ys), 4), f"brier_{key_b}": round(brier(b, ys), 4),
                f"ll_{key_a}": round(st.mean(ll(p, y) for p, y in zip(a, ys)), 4),
                f"ll_{key_b}": round(st.mean(ll(p, y) for p, y in zip(b, ys)), 4)}
    head = {"n_holdout": len(rows), "n_train": n_train, "fit": {k: round(v, 3) for k, v in f.items()},
            "params": {"hca": params.hca, "tau": params.tau, "kappa": params.kappa, "beta": params.beta, "pace_sd": params.pace_sd}}
    ys = [r["y"] for r in rows]
    head["brier_mcs_all"] = round(brier([r["mcs_p"] for r in rows], ys), 4)
    head["vs_kalshi_tip"] = cmp("mcs_p", "kalshi_tip")
    head["vs_dk_ml"] = cmp("mcs_p", "dk_p")
    sp = [r for r in rows if (r["dk"] or {}).get("spread_home") is not None]
    if sp:
        head["margin_mae"] = {"n": len(sp), "mcs": round(st.mean(abs(r["margin"] - r["mcs_margin"]) for r in sp), 2),
                              "dk_spread": round(st.mean(abs(r["margin"] + r["dk"]["spread_home"]) for r in sp), 2)}
        cov = [r for r in sp if r.get("p_cover") is not None and r["margin"] + r["dk"]["spread_home"] != 0]
        hits = [((r["p_cover"] > 0.5) == (r["margin"] + r["dk"]["spread_home"] > 0)) for r in cov]
        strong = [h for r, h in zip(cov, hits) if abs(r["p_cover"] - 0.5) >= 0.05]
        head["ats"] = {"n": len(cov), "hit": round(st.mean(hits), 3), "n_strong": len(strong),
                       "hit_strong": round(st.mean(strong), 3) if strong else None, "breakeven_-110": 0.524}
    tt = [r for r in rows if (r["dk"] or {}).get("total") is not None]
    if tt:
        head["total_mae"] = {"n": len(tt), "mcs": round(st.mean(abs(r["total"] - r["mcs_total"]) for r in tt), 2),
                             "dk_total": round(st.mean(abs(r["total"] - r["dk"]["total"]) for r in tt), 2)}
        ou = [r for r in tt if r.get("p_over") is not None and r["total"] != r["dk"]["total"]]
        head["ou"] = {"n": len(ou), "hit": round(st.mean((r["p_over"] > 0.5) == (r["total"] > r["dk"]["total"]) for r in ou), 3)}
    inside50 = st.mean(r["mcs_q"][1] <= r["margin"] <= r["mcs_q"][3] for r in rows)
    inside90 = st.mean(r["mcs_q"][0] <= r["margin"] <= r["mcs_q"][4] for r in rows)
    head["margin_interval_coverage"] = {"50%": round(inside50, 3), "90%": round(inside90, 3)}
    for q in (1, 2, 3):
        rs = [r for r in rows if r.get(f"q{q}")]
        if rs:
            ys_ = [r["y"] for r in rs]
            head[f"live_end_q{q}"] = {"n": len(rs), "brier_mcs": round(brier([r[f"q{q}"]["mcs_p"] for r in rs], ys_), 4),
                                      "brier_kalshi": round(brier([r[f"q{q}"]["kalshi"] for r in rs], ys_), 4)}
    # does the MCS add anything to Kalshi? logistic on logit(kalshi), logit(mcs): first half of holdout fits, second half scores
    both = [r for r in rows if r.get("kalshi_tip") is not None]
    if len(both) > 100:
        h = len(both) // 2
        X = [[logit(r["kalshi_tip"]), logit(r["mcs_p"])] for r in both]
        w = logreg(X[:h], [r["y"] for r in both[:h]])
        pb = [1 / (1 + math.exp(-(w[0] + w[1] * x[0] + w[2] * x[1]))) for x in X[h:]]
        yb = [r["y"] for r in both[h:]]
        head["blend"] = {"w_const": round(w[0], 3), "w_kalshi": round(w[1], 3), "w_mcs": round(w[2], 3), "n_score": len(yb),
                         "brier_blend": round(brier(pb, yb), 4), "brier_kalshi": round(brier([r["kalshi_tip"] for r in both[h:]], yb), 4)}
    edge = [r for r in both if abs(r["mcs_p"] - r["kalshi_tip"]) >= 0.05]
    if edge:
        # paper EV of buying the side the MCS favours at the Kalshi mid (no fees, no spread): a diagnostic, not a fill
        ev = [(r["y"] - r["kalshi_tip"]) if r["mcs_p"] > r["kalshi_tip"] else ((1 - r["y"]) - (1 - r["kalshi_tip"])) for r in edge]
        head["edge_ge_5pp_vs_kalshi"] = {"n": len(edge), "mean_pnl_per_contract_at_mid": round(st.mean(ev), 4),
                                         "se": round(st.pstdev(ev) / math.sqrt(len(ev)), 4)}
    return {"headline": head, "calibration_mcs": calib_table([r["mcs_p"] for r in rows], ys), "grids": grids}


if __name__ == "__main__":
    {"closes": cmd_closes, "kalshi": cmd_kalshi, "features": cmd_features, "run": cmd_run}[sys.argv[1]]()
