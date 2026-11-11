"""Per-game distribution panel on a 15 s grid (tip - 30 min .. final): quotes, game state, fits A / B / C.

Point-in-time: quotes by collector receipt time (wall_ns <= t), game state by first_seen_ns <= t.
Output: ~/MomentoArchive/rv_mm/jd1/panel/<game>.npz  (+ anchors: sportsbook closing consensus, Kalshi pregame fit)
Usage: s03_fit.py [--workers 8] [--games ...]
"""
import argparse, glob, json, os, sys, time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jd.common import NS, WORK, build_grid, have_data, load, universe  # noqa: E402
from jd.dist import fit_joint, fit_marginal, ladder_obs, tau_remaining  # noqa: E402
from jd.payoff import contract_specs  # noqa: E402

LINES = os.path.expanduser("~/MomentoArchive/predictions/data/lines")
STEP_S = 15.0
MAX_AGE_S = 120.0     # a quote unchanged for longer is not used in a FIT (it stays executable in the scanner)


def sportsbook_anchor(reg_game):
    """Last pre-tip consensus (>= 3 books) of the Action Network line poller. Point-in-time (poll time < tip)."""
    eid = str(reg_game.get("espn_game_id")); tip = reg_game["scheduled_start_utc"]
    best = None
    d0 = tip[:10]
    import datetime as dt
    days = [d0, (dt.date.fromisoformat(d0) - dt.timedelta(days=1)).isoformat(), (dt.date.fromisoformat(d0) + dt.timedelta(days=1)).isoformat()]
    for d in days:
        f = f"{LINES}/{d}.jsonl"
        if not os.path.exists(f):
            continue
        for line in open(f):
            if eid not in line:
                continue
            r = json.loads(line)
            if str(r.get("event_id")) != eid:
                continue
            c = r.get("cons") or {}
            t = r["t"][:19] + "Z"
            if t < tip and (c.get("n_books") or 0) >= 3 and c.get("spread_home") is not None and c.get("total") is not None:
                if best is None or t > best["t"]:
                    best = dict(t=t, T0=float(c["total"]), M0=-float(c["spread_home"]), n_books=int(c["n_books"]))
    return best


def fit_game(gk):
    out = f"{WORK}/panel/{gk}.npz"
    if os.path.exists(out):
        return gk, "cached"
    t0 = time.time()
    cs, reg, _, _ = universe()
    g = load(gk)
    if g.live_start_ns is None or g.live_end_ns is None or not g.quotes or not len(g.state_t):
        return gk, "skipped"
    specs = contract_specs(g.contracts)
    n = len(specs)
    G = build_grid(g, g.live_start_ns - 1800 * NS, g.live_end_ns, STEP_S, MAX_AGE_S)
    N = len(G.t)
    si = np.searchsorted(g.state_t, G.t, side="right") - 1
    has = si >= 0
    st = {k: np.where(has, g.state[k][np.where(has, si, 0)], np.nan) for k in ("period", "clock_ms", "score_home", "score_away")}
    pre = G.t < g.live_start_ns
    for k in ("score_home", "score_away"):
        st[k] = np.where(pre, 0.0, np.nan_to_num(st[k]))
    tau = np.where(pre, 1.0, tau_remaining(st["period"], st["clock_ms"]))
    bid = np.full((N, n), np.nan, np.float32); ask = np.full((N, n), np.nan, np.float32)
    bq = np.zeros((N, n), np.float32); aq = np.zeros((N, n), np.float32)
    for j, s in enumerate(specs):
        if s.ticker in G.valid:
            v = G.valid[s.ticker] & (G.t < g.determined.get(s.ticker, 2 ** 62))
            bid[:, j] = np.where(v, G.bid[s.ticker], np.nan); ask[:, j] = np.where(v, G.ask[s.ticker], np.nan)
            bq[:, j] = np.where(v, np.nan_to_num(G.bq[s.ticker]), 0); aq[:, j] = np.where(v, np.nan_to_num(G.aq[s.ticker]), 0)
    marg = {v: np.full((N, 7), np.nan) for v in "TMHA"}       # mu, sigma, se_mu, se_sigma, skew, se_skew, chi2/dof
    nobs = {v: np.zeros(N, int) for v in "TMHA"}
    C = np.full((N, 5), np.nan); Cse = np.full((N, 5), np.nan); Cchi = np.full(N, np.nan)
    last = {}
    lastC = None
    for i in range(N):
        obs = ladder_obs(specs, bid[i].astype(float), ask[i].astype(float))
        ok = True
        cur = {}
        for v in "TMHA":
            _, k, p, sd = obs[v]
            nobs[v][i] = len(k)
            f = fit_marginal(k, p, sd, last.get(v)) if len(k) >= 3 else None
            if f is None and len(k) >= 3:
                f = fit_marginal(k, p, sd)
            if f is None or not np.isfinite(f["se_mu"]):
                ok = False; last.pop(v, None); continue
            fs = fit_marginal(k, p, sd, [f["mu"], np.log(f["sigma"])], skew=True) if len(k) >= 5 else None
            marg[v][i] = [f["mu"], f["sigma"], f["se_mu"], f["se_sigma"], fs["skew"] if fs else np.nan,
                          fs["se_skew"] if fs else np.nan, f["chi2"] / f["dof"]]
            last[v] = [f["mu"], np.log(f["sigma"])]; cur[v] = f
        if not ok:
            lastC = None; continue
        x0 = lastC
        if x0 is None:
            sH, sA = cur["H"]["sigma"], cur["A"]["sigma"]
            rho = (cur["T"]["sigma"] ** 2 - cur["M"]["sigma"] ** 2) / (4 * sH * sA)
            x0 = [cur["H"]["mu"], cur["A"]["mu"], sH, sA, float(np.clip(rho, -0.9, 0.9))]
        fj = fit_joint(obs, x0)
        if fj is None or not np.all(np.isfinite(fj["theta"])):
            lastC = None; continue
        C[i] = fj["theta"]; Cse[i] = fj["se"]; Cchi[i] = fj["chi2"] / fj["dof"]; lastC = list(fj["theta"])
    # anchors
    sb = sportsbook_anchor(reg[gk])
    prei = np.flatnonzero(pre & np.isfinite(C[:, 0]) & (G.t <= g.live_start_ns - 60 * NS))
    ka = None
    if len(prei):
        j = prei[-1]
        ka = dict(t_ns=int(G.t[j]), T0=float(C[j, 0] + C[j, 1]), M0=float(C[j, 0] - C[j, 1]), theta=C[j].tolist())
    results = {s.ticker: g.contracts[s.ticker].result for s in specs}
    meta = dict(game=gk, home=g.home, away=g.away, live_start_ns=int(g.live_start_ns), live_end_ns=int(g.live_end_ns),
                tip_ns=int(g.tip_ns), sportsbook_anchor=sb, kalshi_anchor=ka, results=results,
                final_home=float(np.nan_to_num(g.state["score_home"][-1])), final_away=float(np.nan_to_num(g.state["score_away"][-1])),
                specs=[[s.ticker, s.var, s.k, s.sign, s.series, s.family] for s in specs], seconds=round(time.time() - t0, 1))
    np.savez_compressed(out + ".part.npz", t=G.t, period=st["period"], clock_ms=st["clock_ms"], sh=st["score_home"], sa=st["score_away"],
                        tau=tau, bid=bid, ask=ask, bq=bq, aq=aq, C=C, Cse=Cse, Cchi=Cchi,
                        **{f"m{v}": marg[v] for v in "TMHA"}, **{f"n{v}": nobs[v] for v in "TMHA"},
                        meta=json.dumps(meta))
    os.replace(out + ".part.npz", out)
    return gk, f"{meta['seconds']}s valid C {np.isfinite(C[:,0]).mean():.2f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--games", default="")
    a = ap.parse_args()
    os.makedirs(f"{WORK}/panel", exist_ok=True)
    cs, reg, keys, sp = universe()
    keys = a.games.split(",") if a.games else [k for k in keys if have_data(k, reg)]
    with ProcessPoolExecutor(a.workers) as ex:
        for n, (gk, msg) in enumerate(ex.map(fit_game, keys)):
            print(n + 1, gk, msg, flush=True)


if __name__ == "__main__":
    main()
