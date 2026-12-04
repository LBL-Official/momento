"""M4-NCAAB `m4-ncaab-0.1.0`: event-cascade Monte Carlo (Vracar 2017 family), learned from 2026-27 college play-by-play.

M_Evt: multinomial logistic model of the NEXT event token (kind x {same team, other team}) given the previous event kind, who acted, period
class, late-in-period flag, score margin from the previous actor's view, and the rolling-form vectors of both teams (PIT, earlier games only);
all team-vector terms are interacted with the previous kind (one block of weights per previous kind). M_Dur: empirical duration quantiles per
(previous kind, next kind) pair. Simulator: N paths play the game with NCAA structure (regulation periods and overtime length from the rules interface (NCAAB: two 20-minute halves, 5-minute OTs), 5-minute overtimes, the second half
starts with the team that did not start the first, overtime re-tip 50/50 - declared simplification), until the clock ends each period.
The win probability is the home win share of the simulated games (NOT CALIBRATED: no past calibration partition large enough exists; the raw share
is served and labelled). Margin and total come straight from the simulated score distribution. Epistemic (parameter) uncertainty is NOT
estimated (ticket M4-ncaab-epistemic-bootstrap); only the Monte Carlo sampling error is reported.
Simplifications: free-throw counts are not enforced (the chain learns them), substitutions / timeouts / steals / blocks absent (their time is
folded into durations), no players, no fouls-to-bonus rules, neutral court = home term off
(0.3.0 pins a duration scale on training totals; 0.2.0 adds a home term: +1/-1 from the previous actor's view, 0 neutral, interacted with the previous kind).
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np

from ncaab_machine import m234_common as C
from ncaab_machine import matchup as MU
from ncaab_machine.registry import Forecast, GameInputs, NotEligible, Unavailable
from . import events as E

VERSION = "m4-ncaab-0.4.0"
MIN_TRAIN_GAMES = 150
NV = 7
VN = ("efg10", "tov10", "orb10", "ftr10", "fg3r10", "oefg10", "otov10")
BLK = 2 + 2 * NV + 4              # per-previous-kind block: intercept + home term + prev-team vector + other-team vector + 4 bonus flags (1-and-1 / double, each team)
NS = 6                            # state features
NCLS = 20                         # (kind-1)*2 + flip for kinds 1..10
_FIT: dict = {}
FEATURES = VN
PARAMS = {"fitted_on_ncaab_2026_27": ["M_Evt weights (multinomial logistic, all team/home/bonus/state terms)", "M_Dur duration quantiles per event pair", "dur_scale (pace pin on past training totals)", "feature standardisation"],
          "from_rules_interface": ["period lengths", "regulation periods", "overtime length", "bonus thresholds (1-and-1 7-9, double 10+)", "team-foul reset per period"],
          "borrowed_or_assumed": ["L2 C=0.5 regularisation (a priori)", "team-form window 10 / PARTIAL_K=3", "second half starts with the team that did not start the first (alternating arrow)", "overtime re-tip 50/50", "no media-timeout / shot-clock-violation events (absorbed in durations)"]}


def design(T):          # for the eval harness' baselines (team-form vectors, home - away)
    X = np.array([[x[f"d_{k}"] for k in ("net10", "margin10", "efg10", "oefg10", "tov10", "orb10", "ftr10", "pace10")] for x in T["X"]])
    return X, (lambda x: np.array([[x[f"d_{k}"] for k in ("net10", "margin10", "efg10", "oefg10", "tov10", "orb10", "ftr10", "pace10")]]))


def feat_fn(hist, home, away, date, neutral, cutoff_ns=None, partial=False):
    """Team-form vectors for both teams (PIT) packaged with the usual differences used by the baselines. partial=True: the LABELLED partial-history rule
    (C.partial_form: shrunk toward / replaced by the cold-group prior); never used for training or the served path."""
    rh, ra = hist.rows_before(home, date, cutoff_ns), hist.rows_before(away, date, cutoff_ns)
    modes = ["observed", "observed"]
    if partial:
        (fh, m1), (fa, m2) = C.partial_form(hist, home, rh, date, cutoff_ns), C.partial_form(hist, away, ra, date, cutoff_ns); modes = [m1, m2]
    else:
        fh, fa = C.team_form(rh), C.team_form(ra)
    if fh is None or fa is None:
        return None
    x = {f"d_{k}": fh[k] - fa[k] for k in ("net10", "margin10", "efg10", "oefg10", "tov10", "orb10", "ftr10", "pace10")}
    x.update({"vh": np.array([fh[k] for k in VN]), "va": np.array([fa[k] for k in VN]), "neutral": 1.0 if neutral else 0.0,
              "partial_modes": modes, "pace_est": 0.5 * (fh["pace10"] + fa["pace10"])})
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
    rows = {k: [] for k in ("pk", "pt", "kind", "flip", "dur", "late", "pcl", "diff", "vh", "va", "neu", "nfp", "nfo")}
    n_games = 0
    info = []
    for g in games:
        ev = ev_all.get(g.gid)
        if ev is None or len(ev["kind"]) < 80:
            continue
        x = feat_fn(hist, g.home, g.away, g.date, g.neutral, cutoff_ns)
        if x is None:
            continue
        tr = E.transitions(ev); m = len(tr["kind"])
        rows["pk"].append(tr["prev_kind"]); rows["pt"].append(tr["prev_team"]); rows["kind"].append(tr["kind"]); rows["flip"].append(tr["flip"]); rows["dur"].append(tr["dur"])
        rows["nfp"].append(tr["nf_prev"]); rows["nfo"].append(tr["nf_other"]); rows["late"].append(tr["late"]); rows["pcl"].append(tr["pclass"]); rows["diff"].append(tr["diff"])
        info.append((x["vh"], x["va"], bool(g.neutral), float(g.hp + g.ap))); rows["neu"].append(np.full(m, x["neutral"])); rows["vh"].append(np.tile(x["vh"], (m, 1))); rows["va"].append(np.tile(x["va"], (m, 1)))
        n_games += 1
    if n_games < MIN_TRAIN_GAMES:
        raise NotEligible(f"M4-NCAAB needs >= {MIN_TRAIN_GAMES} completed games with play-by-play and form vectors dated before the target; have {n_games}")
    rows = {k: np.concatenate(v) for k, v in rows.items()}
    rows["_info"] = info
    return rows, n_games


def _hm(pt, neu):
    """Home term from the previous actor's view: +1 previous actor is the home team, -1 away, 0 on a neutral court."""
    return (1.0 - neu) * np.where(pt == 0, 1.0, -1.0)


def _bonus_cols(nfp, nfo):
    bt = np.array([[float(k == "one_and_one"), float(k == "two")] for k in C.structure()["bonus"]])
    return np.concatenate([bt[np.minimum(nfp, 20).astype(int)], bt[np.minimum(nfo, 20).astype(int)]], 1)


def _design_sparse(pk, pt, late, pcl, diff, vh, va, neu, nfp, nfo, mu, sd):
    from scipy import sparse
    n = len(pk)
    vp = np.where(pt[:, None] == 0, vh, va); vo = np.where(pt[:, None] == 0, va, vh)
    base = np.concatenate([np.ones((n, 1)), _hm(pt, neu)[:, None], (vp - mu) / sd, (vo - mu) / sd, _bonus_cols(nfp, nfo)], 1)
    st = _state(late, pcl, diff)
    cols = np.concatenate([(pk[:, None] * BLK + np.arange(BLK)[None, :]), np.tile(len(E.KINDS) * BLK + np.arange(NS), (n, 1))], 1)
    data = np.concatenate([base, st], 1)
    return sparse.csr_matrix((data.ravel(), cols.ravel(), np.arange(0, (BLK + NS) * (n + 1), BLK + NS)), shape=(n, len(E.KINDS) * BLK + NS))


def fit_bundle(hist, before: dt.date, cutoff_ns=None, seed: int = 0) -> dict:
    from sklearn.linear_model import LogisticRegression
    R, n_games = _build(hist, _events(hist), before, cutoff_ns)
    info = R.pop("_info")
    allv = np.concatenate([R["vh"], R["va"]]); mu, sd = allv.mean(0), allv.std(0) + 1e-9
    cls = (R["kind"] - 1) * 2 + R["flip"]
    X = _design_sparse(R["pk"], R["pt"], R["late"], R["pcl"], R["diff"], R["vh"], R["va"], R["neu"], R["nfp"], R["nfo"], mu, sd)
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
    bundle = {"W": W, "b0": b0, "mu": mu, "sd": sd, "Q": Q, "cnt": cnt, "dur_scale": 1.0, "n_games": n_games, "n_trans": int(len(cls)), "train_before": before.isoformat(),
            "class_freq": np.bincount(cls, minlength=NCLS) / len(cls)}
    bundle.update(calibrate_pace(bundle, info))
    return bundle


def calibrate_pace(bundle: dict, info: list, k: int = 60, n: int = 300) -> dict:
    """Pin one duration scale so the simulated MEAN TOTAL over k evenly spaced TRAINING games equals their actual mean total (aggregate of past games only;
    no target-game information). Durations are scaled because the event vocabulary drops substitutions / timeouts / steals / blocks, whose time is folded into
    the kept events (fewer events, fewer points). Total time is fixed (2,400 s), so total points scale ~ 1 / dur_scale. Three secant-style passes."""
    idx = np.linspace(0, len(info) - 1, min(k, len(info))).astype(int)
    actual = float(np.mean([info[i][3] for i in idx]))
    s = 1.0; trace = []
    for it in range(3):
        bundle["dur_scale"] = s
        sims = [forecast_from_sims(simulate(bundle, info[i][0], info[i][1], n, 1000 + it * 977 + j, neutral=info[i][2]))["total"]["mean"] for j, i in enumerate(idx)]
        m = float(np.mean(sims)); trace.append((round(s, 4), round(m, 2)))
        s = s * m / actual
    bundle["dur_scale"] = s
    return {"dur_scale": float(s), "pace_calibration": {"target_mean_total": actual, "trace": trace, "k_games": int(len(idx))}}


def simulate(bundle: dict, vh: np.ndarray, va: np.ndarray, n: int, seed: int, max_steps: int = 1400, neutral: bool = False) -> dict:
    """Vectorised cascade simulation. Returns home/away final scores, OT periods, per path."""
    rng = np.random.default_rng(seed)
    W, b0, mu, sd, Q = bundle["W"], bundle["b0"], bundle["mu"], bundle["sd"], bundle["Q"]
    nk = len(E.KINDS)
    Wb = W[:, : nk * BLK].reshape(NCLS, nk, BLK).transpose(1, 2, 0)     # (prevkind, BLK, class)
    Ws = W[:, nk * BLK:].T                                               # (NS, class)
    zh, za = (vh - mu) / sd, (va - mu) / sd
    st = C.structure(); n_reg = st["n_reg"]; bt = np.array([[float(k == "one_and_one"), float(k == "two")] for k in st["bonus"]])
    nf = np.zeros((n, 2), int)
    hs = np.zeros(n, int); as_ = np.zeros(n, int); per = np.ones(n, int); clock = np.full(n, st["reg_len"])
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
        fp_, fo_ = nf[act, t0], nf[act, 1 - t0]
        bon = np.concatenate([bt[np.minimum(fp_, 20)], bt[np.minimum(fo_, 20)]], 1)
        base = np.concatenate([np.ones((len(act), 1)), np.full((len(act), 1), 0.0 if neutral else 1.0) * np.where(t0 == 0, 1.0, -1.0)[:, None], vp, vo, bon], 1)
        lg = np.einsum("ni,nic->nc", base, Wb[k0]) + b0
        diff = np.where(t0 == 0, hs[act] - as_[act], as_[act] - hs[act])
        pclass = np.where(per[act] > n_reg, 2, np.where(per[act] == 1, 0, 1))
        late = (clock[act] < 120.0).astype(float)
        lg += _state(late, pclass, diff) @ Ws
        lg -= lg.max(1, keepdims=True); p = np.exp(lg); p /= p.sum(1, keepdims=True)
        c = (p.cumsum(1) > rng.random((len(act), 1))).argmax(1)
        kind, flip = c // 2 + 1, c % 2
        team = t0 ^ flip
        d = Q[k0, kind, rng.integers(0, 101, len(act))] * bundle.get("dur_scale", 1.0)
        newc = clock[act] - d
        ended = newc <= 0
        # events inside the period
        ok = ~ended
        i_ok = act[ok]; kk, tt = kind[ok], team[ok]
        pts = np.where((kk == 1), 2, np.where(kk == 3, 3, np.where(kk == 5, 1, 0)))
        np.add.at(hs, i_ok[tt == 0], pts[tt == 0]); np.add.at(as_, i_ok[tt == 1], pts[tt == 1])
        fl = kk == 10
        np.add.at(nf, (i_ok[fl], tt[fl]), 1)
        clock[i_ok] = newc[ok]; pk[i_ok] = kk; pt[i_ok] = tt
        # period ends
        i_end = act[ended]
        if len(i_end):
            p_end = per[i_end]
            first_half = p_end < n_reg
            tied = hs[i_end] == as_[i_end]
            fin = (~first_half) & (~tied)
            done[i_end[fin]] = True
            go = i_end[~fin]
            if len(go):
                pe = per[go]
                per[go] = pe + 1
                clock[go] = np.where(pe + 1 <= n_reg, st["reg_len"], st["ot_len"])
                ot[go[pe >= n_reg]] += 1
                rs = np.array([st["reset"].get(int(q), False) for q in pe + 1], bool)
                nf[go[rs]] = 0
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
        rule = None
        if x is None:
            rule = C.partial_rule(Path(__file__).parent)
            if rule is None:
                raise Unavailable(f"COLD_START: a team has < {C.MIN_GAMES} earlier 2026-27 games and no measured partial-history rule is enabled")
            try:
                x = feat_fn(hist, inputs.home, inputs.away, date, inputs.neutral, cutoff_ns, partial=True)
            except KeyError:
                x = None
            if x is None:
                raise Unavailable("COLD_START: no prior available for the partial-history rule (too little 2026-27 history)")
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
        if rule is not None:
            f["margin"], f["total"] = C.inflate(f["margin"], rule["margin_inflation"]), C.inflate(f["total"], rule["total_inflation"])
        return Forecast(
            model_id="M4", model_version=VERSION, p_home=f["p_home"], margin=f["margin"], total=f["total"], p_ot=f["p_ot"],
            extras={"p_home_calibrated": False, "n_sims": n, "n_train_games": b["n_games"], "n_train_transitions": b["n_trans"], "dur_scale": b["dur_scale"], "pace": x["pace_est"], "partial_history": rule is not None, "matchup": MU.snapshot(hist, inputs.home, inputs.away, date, cutoff_ns), "live_prior": C.live_prior(f["p_home"], f["margin"], f["total"], x["pace_est"], f["p_ot"]), "neutral_court_flag": x["neutral"],
                    "home_term": "per-previous-kind home weight; 0 on a neutral court"},
            uncertainty={"monte_carlo_se_p_home": f["p_se"], "predictive": "empirical quantiles of simulated outcomes",
                         "epistemic": "NOT estimated (ticket M4-ncaab-epistemic-bootstrap)"},
            provenance={**C.training_provenance(hist, inputs.date_et, {"parameters": PARAMS}), "train_before_et": inputs.date_et, "cutoff_utc": inputs.cutoff.isoformat(), "data_fingerprint": hist.fingerprint(), "season": gate["season"],
                        "season_gate": gate["status"], "code_sha": C.code_fingerprint(__file__, __file__.replace("model.py", "events.py")), "seed": inputs.seed,
                        "labels": {"status": "experimental", "out_of_sample": False, "calibration": "raw simulated share, NOT calibrated",
                                   **({"partial_history": {"modes": x["partial_modes"], "rule": rule["rule"], "margin_inflation": rule["margin_inflation"], "total_inflation": rule["total_inflation"],
                                                           "measured_on": rule["measured_on"]}} if rule is not None else {}),
                                   "evidence": "walk-forward dev eval only (docs/models/M4.md)"}},
            not_modelled=["players/lineups/injuries", "substitutions, timeouts, steals, blocks (folded into durations)", "bonus/foul-count rules",
                          "free-throw count constraint (learned, not enforced)", "market prices", "parameter uncertainty"])
