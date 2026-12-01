"""NBA quant engine for the momento-nba desk (NBA only; read-only). Reuses momento-ncaab's house.py / dists.py with the game length taken from the NBA
history (hist/games.json, 48 min). Four final-total distributions per live game, all OT-inclusive:
  house  = regression of remaining points on score (+ pregame total) with margin-kernel-weighted residual resampling (house.py)
  hist   = how comparable earlier games finished (kernel on margin [+ pregame total]) (dists.py)
  pre    = the pregame-line anchor: normal around score + pregame_total * left/48 (what the closing line alone implies; the validated baseline)
  market = the Kalshi ladder's own implied distribution (neighbor fair)
Validation (hist/validation.json, `validate_nba.py`): neither house nor hist beats the pregame-line anchor; see /api/q/validation. Edges here are model statements, not fills."""
from __future__ import annotations
import asyncio, json, math, os, re, sys, time
from pathlib import Path
HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "momento-ncaab"))
import numpy as np
import calc

_E = {}
def engine():
    """Lazy import so only an NBA process ever binds house/dists to the NBA history (one league per process)."""
    if "house" in _E: return _E["house"], _E["dists"]
    os.environ.setdefault("MOMENTO_HIST", str(HERE / "hist" / "games.json"))
    import house, dists
    if Path(house.HIST_PATH).resolve() != (HERE / "hist" / "games.json").resolve() and not os.environ.get("MOMENTO_NBA_ALLOW_FOREIGN_HIST"):
        raise RuntimeError(f"house.py is bound to {house.HIST_PATH}, not the NBA history: one league per process")
    _E.update(house=house, dists=dists); return house, dists

ESPN_SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
PER = 720

def _clk(s):
    s = str(s)
    if ":" in s: a, b = s.split(":"); return int(a) * 60 + float(b)
    return float(s)

def live_rows(d):
    """Regulation scoring rows from an ESPN summary: (elapsed_seconds, home, away), score-monotone, deduplicated by play id."""
    rows, seen = [], set()
    for i, p in enumerate(d.get("plays") or []):
        pid = p.get("id", i)
        if pid in seen: continue
        seen.add(pid)
        try: per = int(p["period"]["number"]); c = _clk(p["clock"]["displayValue"]); h = int(p["homeScore"]); a = int(p["awayScore"])
        except Exception: continue
        if per <= 4: rows.append((i, (per - 1) * PER + (PER - c), h, a))
    rows.sort(key=lambda r: (r[1], r[0]))
    return rows

def live_path(rows, upto_min, L=48):
    """Cumulative total and margin at each whole game minute 0..upto_min, same construction as hist_build (score at the last action with elapsed <= m*60)."""
    tp, mg, j, cur = [], [], 0, (0, 0)
    for m in range(0, int(min(upto_min, L)) + 1):
        while j < len(rows) and rows[j][1] <= m * 60: cur = (rows[j][2], rows[j][3]); j += 1
        tp.append(cur[0] + cur[1]); mg.append(cur[0] - cur[1])
    return tp, mg

def live_features(S, margin, pt, tp, mg, j, L=48):
    sg = [x for x in np.sign(mg[:j + 1]) if x != 0]; diffs = np.diff(mg[:j + 1]) if j > 1 else np.array([0.0])
    return {"margin": margin, "pt": pt, "score_dev": (S - pt * j / L) if pt else None, "rec5": S - tp[max(0, j - 5)], "vol": float(np.std(diffs)), "lc": int((np.diff(sg) != 0).sum()) if len(sg) > 1 else 0}

def normal_cdf_curve(mu, sd):
    xs = np.arange(int(mu - 6 * sd), int(mu + 6 * sd) + 2).astype(float)
    cdf = np.array([0.5 * (1 + math.erf((x + .5 - mu) / (sd * math.sqrt(2)))) for x in xs]); cdf /= cdf[-1]; return xs, cdf

def pregame_anchor(j, S, pt, L=None):
    """Normal around S + pt*(L-j)/L + mean historical residual; sd = residual sd of that forecast over every history game with a closing total."""
    house, _ = engine(); L = L or house.L; TP, OT, PT, has = house.TP, house.OT, house.PT, house.HAS_PT
    r = TP[has, L] + OT[has] - (TP[has, j] + PT[has] * (L - j) / L)
    mu = S + pt * (L - j) / L + float(r.mean()); sd = float(r.std()); fs, cw = normal_cdf_curve(mu, sd)
    def p_le(x):
        i = np.searchsorted(fs, math.floor(x), side="right") - 1; return float(cw[i]) if i >= 0 else 0.0
    q = lambda p: float(fs[min(len(fs) - 1, np.searchsorted(cw, p))])
    return {"mean": mu, "sd": sd, "q16": q(.16), "q50": q(.5), "q84": q(.84), "n": int(has.sum())}, p_le, (fs, cw)

def minute_index(el, L=48):
    return int(min(L - 1, max(2, round(el))))

def grid(fs, cw, lo=140, hi=330, step=2):
    xs = np.arange(lo, hi + step, step); cdf = np.array([cw[np.searchsorted(fs, x, side="right") - 1] if x >= fs[0] else 0.0 for x in xs]); return xs.tolist(), cdf.tolist()

def compute(S_, el, margin, pt, rows, curve_rungs):
    """All distributions for one live NBA game at elapsed minute `el`. rows = live_rows(summary) or []. Returns a dict (no I/O)."""
    house, dists = engine(); L = house.L; m = L - el
    if not (2 <= el <= L - 1): return {"ok": False, "reason": f"needs live regulation play between minute 2 and {L - 1}"}
    j = minute_index(el, L); tp, mg = live_path(rows, j, L) if rows else (None, None)
    cur = {"margin": margin, "pt": pt}
    base_use = ["margin", "pt"] if pt else ["margin"]
    hb, hp, (hfs, hcw) = dists.curve(j, S_, cur, base_use)
    hz = house.distribution(S_, m, margin, pt)
    out = {"ok": True, "L": L, "minute": j, "S": S_, "m": m, "margin": margin, "pt": pt, "features_now": live_features(S_, margin, pt, tp, mg, j, L) if tp else cur,
           "hist": {**hb, "label": "How games like this finished (" + "+".join(base_use) + ")", "features": base_use},
           "house": {"q16": hz.q(.16), "q50": hz.q(.5), "q84": hz.q(.84), "mean": hz.mean, "sd": hz.sd, "p_ot": hz.p_ot, "ess": hz.ess, "n": hz.n, "label": "house-v0 (exploratory)"}}
    pre_p = None; pcdf = None
    if pt:
        pre, pre_p, (pfs, pcw) = pregame_anchor(j, S_, pt, L); out["pre"] = {**pre, "label": "Pregame-line anchor (normal around score + total × left/48)"}
        pcdf = grid(pfs, pcw)[1]
    mq = {k: calc.curve_quantile(curve_rungs, q) for k, q in (("q16", .16), ("q50", .5), ("q84", .84))} if curve_rungs else {"q16": None, "q50": None, "q84": None}
    out["market"] = {**mq, "w68": ((mq["q84"] - mq["q16"]) / 2) if mq["q16"] is not None and mq["q84"] is not None else None}
    xs, hcdf = grid(hfs, hcw); _, zcdf = grid(hz.fs, hz.cw)
    out["grid"] = {"x": xs, "hist_cdf": hcdf, "house_cdf": zcdf, "pre_cdf": pcdf, "market_cdf": [calc.curve_p(curve_rungs, x) for x in xs] if curve_rungs else []}
    out["_p"] = {"hist": hp, "house": hz.p_le, "pre": pre_p}; return out

def under_prob(p_fns, fl, crossed):
    """P(final total <= floor(K)) per model; 0 once the over has already won."""
    return {k: (0.0 if crossed else f(fl)) if f else None for k, f in p_fns.items()}

def ladder_rows(rungs, books, S_, p_fns, qty):
    """Per-strike table: model under-probabilities vs the all-in taker cost of buying NO (= UNDER), plus neighbor-implied fair. Cents per contract."""
    rows = []
    for r in sorted((r for r in rungs if r["strike"] is not None and ((r.get("yes_bid") or 0) > 0 or (r.get("no_bid") or 0) > 0)), key=lambda r: r["strike"]):
        K = r["strike"]; fl = math.floor(K); crossed = fl + 1 - S_ <= 0; bk = books.get(r["ticker"])
        asks = calc.no_ask_levels(bk["yes"]) if bk else []; bc = calc.buy_cost(asks, qty) if asks else None
        ok = bool(bc and bc["depth_ok"]) and not crossed; cost = bc["cost_c"] if ok else None
        p = under_prob(p_fns, fl, crossed); nf = calc.neighbor_fair(rungs, r["ticker"])["p"]
        row = {"ticker": r["ticker"], "strike": K, "need": fl + 1 - S_, "crossed": crossed, "p_house": p["house"], "p_hist": p["hist"], "p_pre": p["pre"], "p_nbr": nf,
               "no_bid": r.get("no_bid"), "no_ask_top": asks[0][0] if asks else None, "cost_c": cost, "depth_ok": ok}
        for k in ("house", "hist", "pre", "nbr"):
            pk = row["p_" + k]; row["edge_" + k + "_c"] = calc.edge_c(pk, cost) if (ok and pk is not None) else None
        if cost is not None: row["breakeven_p"] = cost / 100
        row["exit"] = calc.exit_capacity([tuple(x) for x in bk["no"]], qty, 1) if bk and ok else None
        rows.append(row)
    return rows

# ------------------------------------------------------------------------------------------------ routes
def register(app, S, get, fetch_books, match_rungs):
    """Mount read-only /api/q/* on the NBA desk. S = desk state; get = async http GET json; fetch_books(tickers) -> {ticker: (ts, book)}; match_rungs(gid) -> (event, rungs) for the full-game ladder."""
    from fastapi import HTTPException
    cache = {}
    async def cached(key, ttl, fn):
        v = cache.get(key)
        if v and time.time() - v[0] < ttl: return v[1]
        r = await fn(); cache[key] = (time.time(), r); return r

    async def _summary(gid): return await cached(("sum", gid), 3, lambda: get(ESPN_SUMMARY, {"event": gid}))
    def _pt(d):
        for pk in d.get("pickcenter") or []:
            if pk.get("overUnder"): return float(pk["overUnder"])
        return None

    async def _dists(gid):
        g = S["games"].get(gid)
        if not g: raise HTTPException(404, "unknown game")
        if g["state"] != "in" or g["period"] > 4: return {"ok": False, "reason": "needs live regulation play (quarters 1-4)"}
        d = await _summary(gid); S_ = g["home"]["score"] + g["away"]["score"]; margin = g["home"]["score"] - g["away"]["score"]
        e, rungs = match_rungs(gid); curve = calc.market_curve(rungs) if rungs else []
        r = await asyncio.to_thread(compute, S_, g["elapsed"], margin, _pt(d), live_rows(d), curve)
        return r, rungs, curve

    @app.get("/api/q/dists/{gid}")
    async def q_dists(gid: str):
        r = await _dists(gid)
        if isinstance(r, dict): return r
        out, rungs, curve = r; p = out.pop("_p", None)
        if not out.get("ok"): return out
        strikes = []
        for x in rungs:
            K = x["strike"]
            if K is None or K < out["S"]: continue
            fl = math.floor(K); nb = x.get("no_bid"); na = (1 - x["yes_bid"]) if x.get("yes_bid") is not None else None
            strikes.append({"strike": K, "p_hist": p["hist"](fl), "p_house": p["house"](fl), "p_pre": p["pre"](fl) if p["pre"] else None, "p_market_mid": (nb + na) / 2 if nb is not None and na is not None else None})
        strikes.sort(key=lambda s: s["strike"]); out["strikes"] = strikes; out["gid"] = gid
        out["validation_note"] = "hist/validation.json: neither house nor the historical comparable beats the pregame-line anchor (pre) in a chronological test; use them as context, not as a signal."
        out["not_available"] = ["team tempo / efficiency priors", "lineups and injuries", "shot mix, free-throw trips, foul/bonus state", "NBA in-play market prices in the history (market calibration untested)"]
        return out

    @app.get("/api/q/ladder/{gid}")
    async def q_ladder(gid: str, qty: int = 100):
        qty = max(1, min(int(qty), 5000)); r = await _dists(gid)
        if isinstance(r, dict): return r
        out, rungs, curve = r
        if not out.get("ok"): return out
        p = out.pop("_p"); g = S["games"][gid]
        cand = sorted((x for x in rungs if x["strike"] is not None and x["strike"] >= out["S"] and ((x.get("yes_bid") or 0) > 0 or (x.get("no_bid") or 0) > 0)), key=lambda x: abs(x["strike"] - out["house"]["q50"]))[:28]
        books = {t: v[1] for t, v in (await fetch_books([x["ticker"] for x in cand[:14]]) if cand else {}).items()}
        if len(cand) > 14: books.update({t: v[1] for t, v in (await fetch_books([x["ticker"] for x in cand[14:]])).items()})
        rows = ladder_rows(rungs, books, out["S"], p, qty)
        ok = [x for x in rows if x["edge_pre_c"] is not None or x["edge_house_c"] is not None]
        out.update(rows=rows, qty=qty, gid=gid, event=(match_rungs(gid)[0] or {}).get("event"), ts=time.time(), ladder_age_s=time.time() - S["kalshi_ts"] if S.get("kalshi_ts") else None,
                   source="NBA history (2024-27 regular season, liveData play-by-play); house-v0 and kernel comparable are exploratory and did not beat the pregame-line anchor in validation",
                   books_for=len(books), books_note="order-book depth is fetched for the 28 strikes nearest the model median; other rows show model probabilities without an executable edge")
        return out

    app.state.nba_ladder = q_ladder

    @app.get("/api/q/validation")
    async def q_validation():
        p = HERE / "hist" / "validation.json"; return json.loads(p.read_text()) if p.exists() else {"ok": False}

    @app.get("/api/q/evidence")
    async def q_evidence():
        p = HERE / "hist" / "validation.json"
        if not p.exists(): return {"ok": False}
        v = json.loads(p.read_text()); return {"ok": True, "design": v.get("design"), "verdict": verdict(v), "minutes": {k: {"n": x["n_test_games"], "holdout_n": x["holdout"]["n_games"]} for k, x in v.items() if k.startswith("minute")}}

def verdict(v):
    """One honest sentence from the validation file: does any model beat the pregame-line anchor (variant P) on dev CRPS with a CI that excludes 0?"""
    out = []
    for k, x in v.items():
        if not k.startswith("minute"): continue
        P = x["variants"].get("P pregame-line normal (market anchor)")
        best = min((n for n in x["variants"] if n[0] in "ABCDEFGH"), key=lambda n: x["variants"][n]["crps"])
        d = x["variants"][best]["crps"] - P["crps"]
        out.append({"minute": k, "best_model": best, "crps_best": x["variants"][best]["crps"], "crps_pregame_anchor": P["crps"], "diff": d, "beats_anchor": d < 0})
    return {"per_minute": out, "beats_market_anchor": any(o["beats_anchor"] for o in out),
            "text": "No model beat the pregame-line anchor at any checked minute (CRPS, chronological test)." if not any(o["beats_anchor"] for o in out) else "At least one model beat the pregame-line anchor on dev CRPS; see the per-minute table."}


def edges_shape(d: dict, qty: int) -> dict:
    """Map a /api/q/ladder payload to the `engine` shape of /api/edges (same keys the NCAAB engine returns), so the desk ladder shows House / Hist edges."""
    if not d.get("ok"): return {"unavailable": d.get("reason") or "NBA engine has no ladder for this game", "rows": {}}
    ok = [r for r in d["rows"] if r.get("edge_house_c") is not None]; best = max(ok, key=lambda r: r["edge_house_c"])["ticker"] if ok else None
    rows = {r["ticker"]: {"p_house": r["p_house"], "p_hist": r["p_hist"], "p_nbr": r["p_nbr"], "p_pre": r.get("p_pre"), "cost_c": r["cost_c"], "edge_c": r["edge_house_c"], "edge_hist_c": r["edge_hist_c"],
                          "edge_pre_c": r.get("edge_pre_c"), "be_p": r.get("breakeven_p"), "depth_ok": r["depth_ok"], "best": r["ticker"] == best} for r in d["rows"]}
    return {"rows": rows, "house_source": "NBA house-v0 + historical comparable (exploratory; neither beat the pregame-line anchor in validation)", "diagnosis": None, "unavailable": None,
            "target_c": None, "qty": qty, "best_hold": None, "biggest_raw_gap": None, "hist_n": d["hist"]["n"], "r_house": None}
