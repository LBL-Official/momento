"""M4-NCAAB `m4-ncaab-0.1.0`: event-cascade Monte Carlo (Vracar 2017 family), learned from 2026-27 college play-by-play.

M_Evt: multinomial logistic model of the NEXT event token (kind x {same team, other team}) given the previous event kind, who acted, period
class, late-in-period flag, score margin from the previous actor's view, and the rolling-form vectors of both teams (PIT, earlier games only);
all team-vector terms are interacted with the previous kind (one block of weights per previous kind). M_Dur: empirical duration quantiles per
(previous kind, next kind) pair. Simulator: N paths play the game with NCAA structure (two 20-minute halves, 5-minute overtimes, the second half
starts with the team that did not start the first, overtime re-tip 50/50 - declared simplification), until the clock ends each period.
The win probability is the home win share of the simulated games (NOT CALIBRATED: no past calibration partition large enough exists; the raw share
is served and labelled). Margin and total come straight from the simulated score distribution. Epistemic (parameter) uncertainty is NOT
estimated (ticket M4-ncaab-epistemic-bootstrap); only the Monte Carlo sampling error is reported.
Simplifications: free-throw counts are not enforced (the chain learns them), substitutions / timeouts / steals / blocks absent (their time is
folded into durations), no players, no fouls-to-bonus rules, neutral court = home term off
(0.2.0 adds a home term: +1/-1 from the previous actor's view, 0 neutral, interacted with the previous kind).
"""
from __future__ import annotations

import datetime as dt

import numpy as np

from ncaab_machine import m234_common as C
from ncaab_machine.registry import Forecast, GameInputs, NotEligible, Unavailable
from . import events as E

VERSION = "m4-ncaab-0.2.0"
MIN_TRAIN_GAMES = 150
NV = 7
VN = ("efg10", "tov10", "orb10", "ftr10", "fg3r10", "oefg10", "otov10")
BLK = 2 + 2 * NV                  # per-previous-kind block: intercept + home term + prev-team vector + other-team vector
NS = 6                            # state features
NCLS = 20                         # (kind-1)*2 + flip for kinds 1..10
_FIT: dict = {}
FEATURES = VN


def design(T):          # for the eval harness' baselines (team-form vectors, home - away)
    X = np.array([[x[f"d_{k}"] for k in ("net10", "margin10", "efg10", "oefg10", "tov10", "orb10", "ftr10", "pace10")] for x in T["X"]])
    return X, (lambda x: np.array([[x[f"d_{k}"] for k in ("net10", "margin10", "efg10", "oefg10", "tov10", "orb10", "ftr10", "pace10")]]))


def feat_fn(hist, home, away, date, neutral, cutoff_ns=None):
    """Team-form vectors for both teams (PIT) packaged with the usual differences used by the baselines."""
    fh, fa = C.team_form(hist.rows_before(home, date, cutoff_ns)), C.team_form(hist.rows_before(away, date, cutoff_ns))
    if fh is None or fa is None:
        return None
    x = {f"d_{k}": fh[k] - fa[k] for k in ("net10", "margin10", "efg10", "oefg10", "tov10", "orb10", "ftr10", "pace10")}
    x.update({"vh": np.array([fh[k] for k in VN]), "va": np.array([fa[k] for k in VN]), "neutral": 1.0 if neutral else 0.0})
    return x


def _state(late, pclass, diff):
    h2 = (pclass == 1).astype(float); ot = (pclass == 2).astype(float); d = np.clip(diff, -20, 20) / 10.0
    return np.stack([late, h2, ot, d, d * late, d * h2], 1)


def _events(hist):
    key = ("ev", hist.fingerprint())
    if key not in _FIT:
        _FIT[key] = E.load_events(hist.db, hist.season, {g.gid: g.home for g in hist.games})
    return _FIT[key]


def _build(hist, ev_all, before, cutoff_ns):
    """Training transitions for every game dated < before whose two teams have a form vector and whose events exist."""
    games = [g for g in hist.games if g.date < before and (cutoff_ns is None or g.pit_ns is None or g.pit_ns <= cutoff_ns)]
    forms = {}
    rows = {k: [] for k in ("pk", "pt", "kind", "flip", "dur", "late", "pcl", "diff", "vh", "va", "neu")}
    n_games = 0
    for g in games:
        ev = ev_all.get(g.gid)
        if ev is None or len(ev["kind"]) < 80:
            continue
        x = feat_fn(hist, g.home, g.away, g.date, g.neutral, cutoff_ns)
        if x is None:
            continue
        tr = E.transitions(ev); m = len(tr["kind"])
        rows["pk"].append(tr["prev_kind"]); rows["pt"].append(tr["prev_team"]); rows["kind"].append(tr["kind"]); rows["flip"].append(tr["flip"]); rows["dur"].append(tr["dur"])
        rows["late"].append(tr["late"]); rows["pcl"].append(tr["pclass"]); rows["diff"].append(tr["diff"])
        rows["neu"].append(np.full(m, x["neutral"])); rows["vh"].append(np.tile(x["vh"], (m, 1))); rows["va"].append(np.tile(x["va"], (m, 1)))
        n_games += 1
    if n_games < MIN_TRAIN_GAMES:
        raise NotEligible(f"M4-NCAAB needs >= {MIN_TRAIN_GAMES} completed games with play-by-play and form vectors dated before the target; have {n_games}")
    return {k: np.concatenate(v) for k, v in rows.items()}, n_games


def _hm(pt, neu):
    """Home term from the previous actor's view: +1 previous actor is the home team, -1 away, 0 on a neutral court."""
    return (1.0 - neu) * np.where(pt == 0, 1.0, -1.0)


def _design_sparse(pk, pt, late, pcl, diff, vh, va, neu, mu, sd):
    from scipy import sparse
    n = len(pk)
    vp = np.where(pt[:, None] == 0, vh, va); vo = np.where(pt[:, None] == 0, va, vh)
    base = np.concatenate([np.ones((n, 1)), _hm(pt, neu)[:, None], (vp - mu) / sd, (vo - mu) / sd], 1)
    st = _state(late, pcl, diff)
    cols = np.concatenate([(pk[:, None] * BLK + np.arange(BLK)[None, :]), np.tile(len(E.KINDS) * BLK + np.arange(NS), (n, 1))], 1)
    data = np.concatenate([base, st], 1)
    return sparse.csr_matrix((data.ravel(), cols.ravel(), np.arange(0, (BLK + NS) * (n + 1), BLK + NS)), shape=(n, len(E.KINDS) * BLK + NS))


def fit_bundle(hist, before: dt.date, cutoff_ns=None, seed: int = 0) -> dict:
    from sklearn.linear_model import LogisticRegression
    R, n_games = _build(hist, _events(hist), before, cutoff_ns)
    allv = np.concatenate([R["vh"], R["va"]]); mu, sd = allv.mean(0), allv.std(0) + 1e-9
    cls = (R["kind"] - 1) * 2 + R["flip"]
    X = _design_sparse(R["pk"], R["pt"], R["late"], R["pcl"], R["diff"], R["vh"], R["va"], R["neu"], mu, sd)
    lr = LogisticRegression(C=0.5, solver="lbfgs", max_iter=150).fit(X, cls)
    W = np.zeros((NCLS, X.shape[1])); W[lr.classes_] = lr.coef_
    b0 = np.full(NCLS, -30.0); b0[lr.classes_] = lr.intercept_
    # durations: 101 quantiles per (prev kind, next kind) pair, fallback = next-kind marginal (n < 30)
    nk = len(E.KINDS); Q = np.zeros((nk, nk, 101)); cnt = np.zeros((nk, nk), int)
    marg = {k: np.quantile(np.clip(R["dur"][R["kind"] == k], 0, 60), np.linspace(0, 1, 101)) for k in range(1, nk) if (R["kind"] == k).sum() >= 30}
    for a in range(nk):
        for k in range(1, nk):
            d = np.clip(R["dur"][(R["pk"] == a) & (R["kind"] == k)], 0, 60)
            cnt[a, k] = len(d)
            Q[a, k] = np.quantile(d, np.linspace(0, 1, 101)) if len(d) >= 30 else marg.get(k, np.zeros(101))
    return {"W": W, "b0": b0, "mu": mu, "sd": sd, "Q": Q, "cnt": cnt, "n_games": n_games, "n_trans": int(len(cls)), "train_before": before.isoformat(),
            "class_freq": np.bincount(cls, minlength=NCLS) / len(cls)}


def simulate(bundle: dict, vh: np.ndarray, va: np.ndarray, n: int, seed: int, max_steps: int = 1400, neutral: bool = False) -> dict:
    """Vectorised cascade simulation. Returns home/away final scores, OT periods, per path."""
    rng = np.random.default_rng(seed)
    W, b0, mu, sd, Q = bundle["W"], bundle["b0"], bundle["mu"], bundle["sd"], bundle["Q"]
    nk = len(E.KINDS)
    Wb = W[:, : nk * BLK].reshape(NCLS, nk, BLK).transpose(1, 2, 0)     # (prevkind, BLK, class)
    Ws = W[:, nk * BLK:].T                                               # (NS, class)
    zh, za = (vh - mu) / sd, (va - mu) / sd
    hs = np.zeros(n, int); as_ = np.zeros(n, int); per = np.ones(n, int); clock = np.full(n, 1200.0)
    arrow0 = rng.integers(0, 2, n)                                       # team that starts H1 (tip winner)
    pk = np.zeros(n, int); pt = 1 - arrow0                               # START team = opposite of the team that will act
    done = np.zeros(n, bool); ot = np.zeros(n, int)
    unif = np.arange(101)
    for _ in range(max_steps):
        act = np.where(~done)[0]
        if len(act) == 0:
            break
        k0, t0 = pk[act], pt[act]
        vp = np.where(t0[:, None] == 0, zh, za); vo = np.where(t0[:, None] == 0, za, zh)
        base = np.concatenate([np.ones((len(act), 1)), np.full((len(act), 1), 0.0 if neutral else 1.0) * np.where(t0 == 0, 1.0, -1.0)[:, None], vp, vo], 1)
        lg = np.einsum("ni,nic->nc", base, Wb[k0]) + b0
        diff = np.where(t0 == 0, hs[act] - as_[act], as_[act] - hs[act])
        pclass = np.where(per[act] == 1, 0, np.where(per[act] == 2, 1, 2))
        late = (clock[act] < 120.0).astype(float)
        lg += _state(late, pclass, diff) @ Ws
        lg -= lg.max(1, keepdims=True); p = np.exp(lg); p /= p.sum(1, keepdims=True)
        c = (p.cumsum(1) > rng.random((len(act), 1))).argmax(1)
        kind, flip = c // 2 + 1, c % 2
        team = t0 ^ flip
        d = Q[k0, kind, rng.integers(0, 101, len(act))]
        newc = clock[act] - d
        ended = newc <= 0
        # events inside the period
        ok = ~ended
        i_ok = act[ok]; kk, tt = kind[ok], team[ok]
        pts = np.where((kk == 1), 2, np.where(kk == 3, 3, np.where(kk == 5, 1, 0)))
        np.add.at(hs, i_ok[tt == 0], pts[tt == 0]); np.add.at(as_, i_ok[tt == 1], pts[tt == 1])
        clock[i_ok] = newc[ok]; pk[i_ok] = kk; pt[i_ok] = tt
        # period ends
        i_end = act[ended]
        if len(i_end):
            p_end = per[i_end]
            first_half = p_end == 1
            tied = hs[i_end] == as_[i_end]
            fin = (~first_half) & (~tied)
            done[i_end[fin]] = True
            go = i_end[~fin]
            if len(go):
                pe = per[go]
                per[go] = pe + 1
                clock[go] = np.where(pe + 1 <= 2, 1200.0, 300.0)
                ot[go[pe >= 2]] += 1
                new_arrow = np.where(pe == 1, 1 - arrow0[go], rng.integers(0, 2, len(go)))
                pk[go] = 0; pt[go] = 1 - new_arrow
                done[go[per[go] > 12]] = True
    return {"hs": hs, "as_": as_, "ot": ot, "unfinished": int((~done).sum())}


def forecast_from_sims(r: dict) -> dict:
    m = (r["hs"] - r["as_"]).astype(float); t = (r["hs"] + r["as_"]).astype(float)
    win = (m > 0) | ((m == 0) & False)
    n = len(m)
    p = float(win.mean())
    return {"p_home": p, "p_se": float(np.sqrt(max(p * (1 - p), 1e-9) / n)), "margin": C.quantiles(m), "total": C.quantiles(t), "p_ot": float((r["ot"] > 0).mean()), "n": n}


class M4Model:
    model_id = "M4"
    version = VERSION
    reads_availability = False
    uses_market = False
    status = "development"
    n_sims_cap = 4000

    def __init__(self, hist_loader=None):
        self._hist_loader = hist_loader

    def predict(self, inputs: GameInputs) -> Forecast:
        hist = C.history_for(inputs, self._hist_loader)
        if inputs.cutoff > inputs.tip:
            raise NotEligible("cutoff after tip: not a pregame forecast")
        date = dt.date.fromisoformat(inputs.date_et); cutoff_ns = int(inputs.cutoff.timestamp() * 1e9)
        x = feat_fn(hist, inputs.home, inputs.away, date, inputs.neutral, cutoff_ns)
        if x is None:
            raise Unavailable(f"COLD_START: a team has < {C.MIN_GAMES} earlier 2026-27 games (no team vector; nothing filled)")
        key = ("fit", hist.fingerprint(), inputs.date_et)
        if key not in _FIT:
            _FIT[key] = fit_bundle(hist, date, cutoff_ns)
            for k in [k for k in _FIT if k[0] == "fit" and k != key][:-1]:
                _FIT.pop(k)
        b = _FIT[key]
        n = int(min(max(inputs.n_sims, 500), self.n_sims_cap))
        r = simulate(b, x["vh"], x["va"], n, inputs.seed, neutral=bool(inputs.neutral))
        if r["unfinished"]:
            raise Unavailable(f"simulation did not finish for {r['unfinished']} paths (event chain degenerate)")
        f = forecast_from_sims(r); gate = C.season_gate(hist)
        return Forecast(
            model_id="M4", model_version=VERSION, p_home=f["p_home"], margin=f["margin"], total=f["total"], p_ot=f["p_ot"],
            extras={"p_home_calibrated": False, "n_sims": n, "n_train_games": b["n_games"], "n_train_transitions": b["n_trans"], "neutral_court_flag": x["neutral"],
                    "home_term": "per-previous-kind home weight; 0 on a neutral court"},
            uncertainty={"monte_carlo_se_p_home": f["p_se"], "predictive": "empirical quantiles of simulated outcomes",
                         "epistemic": "NOT estimated (ticket M4-ncaab-epistemic-bootstrap)"},
            provenance={"train_before_et": inputs.date_et, "cutoff_utc": inputs.cutoff.isoformat(), "data_fingerprint": hist.fingerprint(), "season": gate["season"],
                        "season_gate": gate["status"], "code_sha": C.code_fingerprint(__file__, __file__.replace("model.py", "events.py")), "seed": inputs.seed,
                        "labels": {"status": "experimental", "out_of_sample": False, "calibration": "raw simulated share, NOT calibrated",
                                   "evidence": "walk-forward dev eval only (docs/models/M4.md)"}},
            not_modelled=["players/lineups/injuries", "substitutions, timeouts, steals, blocks (folded into durations)", "bonus/foul-count rules",
                          "free-throw count constraint (learned, not enforced)", "market prices", "parameter uncertainty"])
