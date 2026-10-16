"""Family A — usage & involvement: CSS, URE, UEF, OEI, RSI, USS. All functions take a Scope and a player id and work
on the point-in-time frames (frames.py); context filters are dictionaries of frame columns -> allowed values."""
from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np

from ..metrics.scope import Scope
from . import frames as F
from . import stats as S

EVENT_CLASSES = ("fga", "ft_trip", "turnover")          # possession-ending events credited to a player
CONTEXT_KEYS = ("period", "margin_band", "origin", "is_home")


def _filter(rows: list[dict], ctx: dict | None) -> list[dict]:
    if not ctx:
        return rows
    out = rows
    for k, v in ctx.items():
        if v is None:
            continue
        if k == "teammate_on":
            out = [r for r in out if int(v) in r["off_pids"]]
        elif k == "teammate_off":
            out = [r for r in out if int(v) not in r["off_pids"]]
        elif k == "opp_player_on":
            out = [r for r in out if int(v) in r["def_pids"]]
        elif k == "lineup":
            out = [r for r in out if r.get("off_lineup") == v]
        elif k == "def_lineup":
            out = [r for r in out if r.get("def_lineup") == v]
        elif k == "stint_age_max":
            out = [r for r in out if r.get("stint_age_s") is not None and r["stint_age_s"] <= float(v) * 60]
        elif k == "stint_age_min":
            out = [r for r in out if r.get("stint_age_s") is not None and r["stint_age_s"] >= float(v) * 60]
        elif k == "last_n_games":
            gids = sorted({(r["date"], r["gid"]) for r in out})[-int(v):]
            keep = {g for _, g in gids}
            out = [r for r in out if r["gid"] in keep]
        elif k in ("period", "margin_band", "origin", "is_home", "gid", "opp"):
            vals = v if isinstance(v, (list, tuple, set)) else [v]
            vals = [(_coerce(x)) for x in vals]
            out = [r for r in out if _coerce(r.get(k)) in vals]
    return out


def _coerce(x):
    if isinstance(x, str) and x.lower() in ("true", "false"):
        return x.lower() == "true"
    try:
        return int(x) if isinstance(x, str) and x.lstrip("-").isdigit() else x
    except (TypeError, ValueError):
        return x


# ------------------------------------------------------------------ exposure summary (five representations base)
def exposure(poss: list[dict]) -> dict:
    """Eligible exposure of a player from the offensive possession frame: offensive minutes (game clock), team
    possessions and team FGA while on court, games."""
    t = sum(r["dur"] for r in poss)
    return {"off_minutes": t / 60.0, "team_poss": len(poss), "team_fga_on": sum(r["fga"] for r in poss), "games": len({r["gid"] for r in poss}),
            "team_attributed_endings": sum(1 for r in poss if r["team_attributed_end"])}


def five_representations(events: float, poss: list[dict], opportunities: float | None, expected: float | None = None, half_life_games: float = 10.0) -> dict:
    """Clock / possession / opportunity / context / decayed forms of a count statistic (no shrinkage here)."""
    ex = exposure(poss)
    by_game = defaultdict(lambda: [0.0, 0.0])
    for r in poss:
        by_game[(r["date"], r["gid"])][1] += r["dur"] / 60.0
    out = {"clock_per_min": events / ex["off_minutes"] if ex["off_minutes"] > 0 else None,
           "per_100_poss": 100 * events / ex["team_poss"] if ex["team_poss"] else None,
           "opportunity_prob": (events / opportunities) if opportunities else None,
           "context_adjusted": (events - expected) if expected is not None else None, "exposure": ex}
    return out


# ------------------------------------------------------------------ FEATURE 01 — Conditional Shot Share
def css(scope: Scope, pid: int, ctx: dict | None = None, poss: list[dict] | None = None, kappa: float | None = None) -> dict:
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    sub = _filter(poss, ctx)
    all_fga = sum(r["p_fga"] for r in poss); all_team = sum(r["fga"] for r in poss)
    m = all_fga / all_team if all_team else None
    k = sum(r["p_fga"] for r in sub); n = sum(r["fga"] for r in sub)
    if kappa is None:
        kappa = _css_kappa(poss)
    sh = S.beta_binomial(k, n, m if m is not None else 0.2, kappa) if n or m is not None else {"posterior": None}
    ex = exposure(sub)
    boot = S.cluster_bootstrap(sub, "gid", lambda rs: (sum(r["p_fga"] for r in rs) / sum(r["fga"] for r in rs)) if sum(r["fga"] for r in rs) else None, n_boot=200) if n >= 20 else {"lo": None, "hi": None, "se": None}
    return {"feature": "css", "pid": pid, "context": ctx or {}, "fga": int(k), "team_fga_on": int(n), "raw": (k / n) if n else None, "shrunk": sh.get("posterior"),
            "shrink_lo": sh.get("lo"), "shrink_hi": sh.get("hi"), "boot_lo": boot.get("lo"), "boot_hi": boot.get("hi"), "prior": m, "kappa": kappa, "weight": sh.get("weight"),
            "exposure": ex, "representations": {"per_off_min": k / ex["off_minutes"] if ex["off_minutes"] > 0 else None, "per_100_poss": 100 * k / ex["team_poss"] if ex["team_poss"] else None},
            "eff_n": n, "quality": _quality(n, 40, 150)}


def _css_kappa(poss: list[dict]) -> float:
    """Prior strength for shot share from the game-to-game dispersion of the player's own share (method of moments on
    per-game binomials); bounded to [20, 400] team attempts."""
    by = defaultdict(lambda: [0, 0])
    for r in poss:
        by[r["gid"]][0] += r["p_fga"]; by[r["gid"]][1] += r["fga"]
    ks = np.array([v[0] for v in by.values() if v[1] >= 10], float); ns = np.array([v[1] for v in by.values() if v[1] >= 10], float)
    if len(ks) < 4 or ns.sum() == 0:
        return 100.0
    p = ks.sum() / ns.sum()
    shares = ks / ns
    var = float(np.average((shares - p) ** 2, weights=ns)); noise = float(np.average(p * (1 - p) / ns, weights=ns))
    excess = max(var - noise, 1e-6)
    return float(min(max(p * (1 - p) / excess - 1, 20.0), 400.0))


def css_by_context(scope: Scope, pid: int, key: str, poss: list[dict] | None = None) -> list[dict]:
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    kappa = _css_kappa(poss)
    vals = sorted({r.get(key) for r in poss}, key=lambda x: (x is None, str(x)))
    return [css(scope, pid, {key: v}, poss, kappa) | {"value": v} for v in vals]


# ------------------------------------------------------------------ FEATURE 02 — Usage Redistribution Elasticity
def ure(scope: Scope, pid: int, poss: list[dict] | None = None, min_poss: int = 60, bundle: dict | None = None) -> dict:
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    kappa = _css_kappa(poss)
    mates = Counter()
    for r in poss:
        for q in r["off_pids"]:
            if q != pid:
                mates[q] += 1
    names = F.player_names(list(mates))
    out = []
    base_on = css(scope, pid, None, poss, kappa)
    for j, n_on in mates.most_common():
        n_off = len(poss) - n_on
        if n_on < min_poss or n_off < min_poss:
            continue
        on = css(scope, pid, {"teammate_on": j}, poss, kappa); off = css(scope, pid, {"teammate_off": j}, poss, kappa)
        if not on["shrunk"] or not off["shrunk"]:
            continue
        ratio = off["shrunk"] / on["shrunk"] - 1
        # game-clustered bootstrap of the raw pp difference
        def stat(rs, j=j):
            a = [r for r in rs if j in r["off_pids"]]; b = [r for r in rs if j not in r["off_pids"]]
            na, nb = sum(r["fga"] for r in a), sum(r["fga"] for r in b)
            return (sum(r["p_fga"] for r in b) / nb - sum(r["p_fga"] for r in a) / na) if na and nb else None
        boot = S.cluster_bootstrap(poss, "gid", stat, n_boot=150)
        adj = _ure_adjusted(bundle, poss, pid, j) if bundle else None
        out.append({"teammate": j, "name": names.get(j), "poss_on": n_on, "poss_off": n_off, "css_on": on["shrunk"], "css_off": off["shrunk"], "css_on_raw": on["raw"], "css_off_raw": off["raw"],
                    "ure": ratio, "delta_pp": (off["shrunk"] - on["shrunk"]) * 100, "delta_pp_raw": ((off["raw"] or 0) - (on["raw"] or 0)) * 100 if on["raw"] is not None and off["raw"] is not None else None,
                    "boot_lo_pp": (boot["lo"] * 100) if boot["lo"] is not None else None, "boot_hi_pp": (boot["hi"] * 100) if boot["hi"] is not None else None,
                    "adjusted_delta_pp": adj, "quality": _quality(min(n_on, n_off), 60, 200)})
    pairs = _ure_pairs(poss, pid, kappa, min_poss)
    return {"feature": "ure", "pid": pid, "base_css": base_on["shrunk"], "teammates": out, "pairs": pairs, "kappa": kappa,
            "note": "raw on/off differences are confounded by opponents, score and game phase; adjusted = usage-model Δ P(use) with the teammate swapped in the observed fives (observational, not causal)"}


def _ure_adjusted(bundle: dict, poss: list[dict], pid: int, j: int) -> float | None:
    """Model-based counterfactual: for fives containing both i and j, replace j by the most common substitute observed
    for j in i's lineups and average Δ P(use_i) from the conditional-logit usage model."""
    try:
        um, base, dm = bundle["usage"], bundle["baselines"], bundle["defense"]
    except KeyError:
        return None
    subs = Counter()
    with_j = [r for r in poss if j in r["off_pids"]]
    without = [r for r in poss if j not in r["off_pids"]]
    for r in without:
        for q in r["off_pids"]:
            if q != pid:
                subs[q] += 1
    repl_cands = [q for q, _ in subs.most_common(3) if q != j]
    if not repl_cands or len(with_j) < 20:
        return None
    deltas = []
    for r in with_j[:: max(1, len(with_j) // 60)]:
        five = list(F.lineup_pids(r["off_lineup"]))
        if len(five) != 5:
            continue
        try:
            probs = um.context_probs(five, F.lineup_pids(r["def_lineup"]), base, dm, r["period"], r["score_diff_start"] or 0)
            p_on = probs[five.index(pid)] if pid in five else None
            repl = next((q for q in repl_cands if q not in five), None)
            if repl is None or p_on is None:
                continue
            alt = [repl if q == j else q for q in five]
            probs2 = um.context_probs(alt, F.lineup_pids(r["def_lineup"]), base, dm, r["period"], r["score_diff_start"] or 0)
            p_off = probs2[alt.index(pid)]
            deltas.append(p_off - p_on)
        except Exception:  # noqa: BLE001
            continue
    return float(np.mean(deltas) * 100) if deltas else None


def _ure_pairs(poss, pid, kappa, min_poss):
    pair_on = defaultdict(int)
    for r in poss:
        five = [q for q in r["off_pids"] if q != pid]
        for a in range(len(five)):
            for b in range(a + 1, len(five)):
                pair_on[tuple(sorted((five[a], five[b])))] += 1
    out = []
    names = F.player_names([q for pr in pair_on for q in pr][:400])
    for pr, n_on in sorted(pair_on.items(), key=lambda x: -x[1])[:8]:
        both = [r for r in poss if set(pr) <= set(r["off_pids"])]
        neither = [r for r in poss if not (set(pr) & set(r["off_pids"]))]
        if len(both) < min_poss or len(neither) < min_poss:
            continue
        kb, nb = sum(r["p_fga"] for r in both), sum(r["fga"] for r in both); kn, nn = sum(r["p_fga"] for r in neither), sum(r["fga"] for r in neither)
        if not nb or not nn:
            continue
        out.append({"pair": list(pr), "names": [names.get(q) for q in pr], "poss_both": len(both), "poss_neither": len(neither), "css_both": kb / nb, "css_neither": kn / nn, "ure": (kn / nn) / (kb / nb) - 1 if kb else None})
    return out


# ------------------------------------------------------------------ FEATURE 03 — Usage–Efficiency Frontier
def uef(scope: Scope, pid: int, poss: list[dict] | None = None, shots: list[dict] | None = None, xsv_by_shot: dict | None = None, league_curve: dict | None = None) -> dict:
    """Game-level (usage share, mean xPTS/FGA) pairs weighted by FGA, P-spline with shrinkage toward the league curve."""
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    g_fga = defaultdict(int); g_team = defaultdict(int); g_x = defaultdict(float); g_n = defaultdict(int)
    for r in poss:
        g_fga[r["gid"]] += r["p_fga"]; g_team[r["gid"]] += r["fga"]
    for s in shots:
        x = (xsv_by_shot or {}).get((s["gid"], s["action_number"]))
        if x is None:
            continue
        g_x[s["gid"]] += x; g_n[s["gid"]] += 1
    pts = [(g_fga[g] / g_team[g], g_x[g] / g_n[g], g_n[g]) for g in g_team if g_team[g] >= 15 and g_n.get(g, 0) >= 3]
    if len(pts) < 6:
        return {"feature": "uef", "pid": pid, "unsupported": True, "reason": f"only {len(pts)} games with ≥ 3 valued attempts", "n_games": len(pts)}
    u = np.array([p[0] for p in pts]); y = np.array([p[1] for p in pts]); w = np.array([p[2] for p in pts], float)
    lo, hi = float(np.quantile(u, 0.05)), float(np.quantile(u, 0.95))
    prior_coef = None; prior_lam = 0.0
    if league_curve:
        prior_coef = np.array(league_curve["coef"]); prior_lam = float(league_curve.get("lam_prior", 3.0))
        coef, knots = S.pspline_fit(u, y, w, n_knots=len(prior_coef) - 2, lam=5.0, xmin=league_curve["xmin"], xmax=league_curve["xmax"], prior_coef=prior_coef, prior_lam=prior_lam)
    else:
        coef, knots = S.pspline_fit(u, y, w, n_knots=6, lam=8.0, xmin=max(0.0, lo - 0.02), xmax=hi + 0.02)
    grid = np.linspace(knots[3], knots[-4], 25)
    fhat = S.pspline_eval(coef, knots, grid); slope = S.pspline_eval(coef, knots, grid, deriv=True)
    # bootstrap over games for a band
    rng = np.random.default_rng(0); boots = []
    for _ in range(120):
        idx = rng.integers(0, len(u), len(u))
        try:
            c2, _k = S.pspline_fit(u[idx], y[idx], w[idx], n_knots=len(coef) - 2, lam=8.0, xmin=knots[3], xmax=knots[-4], prior_coef=prior_coef, prior_lam=prior_lam)
            boots.append(S.pspline_eval(c2, knots, grid))
        except np.linalg.LinAlgError:
            continue
    band = np.array(boots) if boots else None
    support = np.array([int(((u >= g - 0.025) & (u <= g + 0.025)).sum()) for g in grid])
    u_mean = float(np.average(u, weights=w))
    return {"feature": "uef", "pid": pid, "n_games": len(pts), "usage_mean": u_mean, "usage_q05": lo, "usage_q95": hi,
            "curve": [{"u": float(g), "xpts_per_fga": float(fh), "slope_per_0.10": float(sl * 0.10), "lo": float(np.quantile(band[:, i], 0.05)) if band is not None else None,
                       "hi": float(np.quantile(band[:, i], 0.95)) if band is not None else None, "support_games": int(support[i]), "supported": bool(support[i] >= 3)} for i, (g, fh, sl) in enumerate(zip(grid, fhat, slope))],
            "slope_at_mean_per_0.10": float(S.pspline_eval(coef, knots, np.array([u_mean]), deriv=True)[0] * 0.10),
            "points": [{"u": float(a), "xpts_per_fga": float(b), "fga": int(c)} for a, b, c in pts], "shrunk_to_league": league_curve is not None,
            "quality": _quality(len(pts), 10, 30), "note": "descriptive conditional relationship; usage is not randomized"}


def league_uef_curve(game_rows: list[tuple[float, float, float]]) -> dict | None:
    """League-wide (usage share, xPTS/FGA, FGA) game rows -> P-spline coefficients used as the hierarchical prior."""
    if len(game_rows) < 50:
        return None
    u = np.array([r[0] for r in game_rows]); y = np.array([r[1] for r in game_rows]); w = np.array([r[2] for r in game_rows], float)
    xmin, xmax = 0.02, float(min(0.6, np.quantile(u, 0.995)))
    coef, knots = S.pspline_fit(u, y, w, n_knots=6, lam=20.0, xmin=xmin, xmax=xmax)
    return {"coef": coef.tolist(), "xmin": xmin, "xmax": xmax, "lam_prior": 3.0, "n": len(u)}


# ------------------------------------------------------------------ FEATURE 04 — Offensive Event Intensity
def oei(scope: Scope, pid: int, poss: list[dict] | None = None, ctx: dict | None = None, priors: dict | None = None) -> dict:
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    sub = _filter(poss, ctx)
    ex = exposure(sub)
    t = ex["off_minutes"]
    # possession-ending events credited to the player (a shooting foul on an attempt is one trip, not FGA + trip)
    counts = Counter()
    for r in sub:
        if not r["ended_by_player"]:
            continue
        if r["end_kind"] in ("fga", "fgm"):
            counts["fga"] += 1
        elif r["end_kind"] == "ft":
            counts["ft_trip"] += 1
        elif r["end_kind"] == "tov":
            counts["turnover"] += 1
    n_poss = len(sub)
    other = sum(1 for r in sub if not r["ended_by_player"] and not r["team_attributed_end"])
    team_att = sum(1 for r in sub if r["team_attributed_end"])
    cont = sum(r["oreb"] for r in sub)
    rates = {}
    for k in EVENT_CLASSES:
        prior_rate, prior_exp = (priors or {}).get(k, (counts[k] / t if t > 0 else 0.0, 20.0))
        rates[k] = S.gamma_poisson(counts[k], t, prior_rate, prior_exp)
    total = counts["fga"] + counts["ft_trip"] + counts["turnover"] + other + team_att
    dist = {k: counts[k] / n_poss for k in EVENT_CLASSES} if n_poss else {}
    dist.update({"other_player_ending": other / n_poss if n_poss else None, "team_attributed_ending": team_att / n_poss if n_poss else None})
    return {"feature": "oei", "pid": pid, "context": ctx or {}, "exposure": ex, "counts": dict(counts) | {"other_player": other, "team_attributed": team_att, "oreb_continuations": cont},
            "rate_per_off_min": {k: v["posterior"] for k, v in rates.items()}, "rate_raw": {k: v["raw"] for k, v in rates.items()}, "rate_lo": {k: v["lo"] for k, v in rates.items()}, "rate_hi": {k: v["hi"] for k, v in rates.items()},
            "per_100_poss": {k: 100 * counts[k] / n_poss for k in EVENT_CLASSES} if n_poss else {},
            "per_possession_distribution": dist, "distribution_sums_to_one": bool(n_poss and abs(sum(v for v in dist.values() if v is not None) - 1) < 1e-9),
            "quality": _quality(n_poss, 100, 400)}


# ------------------------------------------------------------------ FEATURE 05 — Role Stability Index
def rsi(scope: Scope, pid: int, poss: list[dict] | None = None, shots: list[dict] | None = None, windows=(3, 10, 25)) -> dict:
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    games = sorted({(r["date"], r["gid"]) for r in poss})
    out = {"feature": "rsi", "pid": pid, "n_games": len(games), "windows": []}
    if len(games) < 4:
        out["unsupported"] = True; out["reason"] = "fewer than 4 games"
        return out
    for w in windows:
        if w >= len(games):
            continue
        recent = {g for _, g in games[-w:]}; base = {g for _, g in games[:-w]}
        comp = {}
        for name, dist_fn in (("event_mix", _event_mix), ("zone_mix", _zone_mix), ("usage", _usage_mix)):
            P = dist_fn([r for r in (shots if name == "zone_mix" else poss) if r["gid"] in recent]); Q = dist_fn([r for r in (shots if name == "zone_mix" else poss) if r["gid"] in base])
            if P is None or Q is None:
                comp[name] = None; continue
            d = S.jsd(S.dirichlet(P, 1.0, sorted(set(P) | set(Q))), S.dirichlet(Q, 1.0, sorted(set(P) | set(Q))))
            # bootstrap: resample recent games
            rows = [r for r in (shots if name == "zone_mix" else poss) if r["gid"] in recent]
            boot = S.cluster_bootstrap(rows, "gid", lambda rs, Q=Q, fn=dist_fn: (lambda P2: S.jsd(S.dirichlet(P2, 1.0, sorted(set(P2) | set(Q))), S.dirichlet(Q, 1.0, sorted(set(P2) | set(Q)))) if P2 else None)(fn(rs)), n_boot=120)
            comp[name] = {"jsd": d, "stability": 1 - d / S.LN2, "n_recent": sum(P.values()), "n_base": sum(Q.values()), "stability_lo": (1 - boot["hi"] / S.LN2) if boot["hi"] is not None else None, "stability_hi": (1 - boot["lo"] / S.LN2) if boot["lo"] is not None else None}
        vals = [c["stability"] for c in comp.values() if c]
        out["windows"].append({"window": w, "components": comp, "rsi": float(np.mean(vals)) if vals else None})
    return out


def _event_mix(poss):
    c = Counter()
    for r in poss:
        if r["ended_by_player"]:
            c[{"fga": "fga", "fgm": "fga", "ft": "ft_trip", "tov": "turnover"}.get(r["end_kind"], "other")] += 1
    return dict(c) if sum(c.values()) else None


def _zone_mix(shots):
    c = Counter(s["zone"] for s in shots if s.get("zone"))
    return dict(c) if sum(c.values()) else None


def _usage_mix(poss):
    k = sum(r["p_fga"] for r in poss); n = sum(r["fga"] for r in poss)
    return {"player": k, "others": n - k} if n else None


# ------------------------------------------------------------------ FEATURE 06 — Usage Surprise Score
def uss(scope: Scope, pid: int, poss: list[dict] | None = None, last_n: int = 3, bundle: dict | None = None) -> dict:
    """Expectation formed from games BEFORE the window (shrunk pre-window share, or the usage model's P(use) per
    possession when a cutoff-eligible bundle is supplied); observed credited FGA in the window."""
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    games = sorted({(r["date"], r["gid"]) for r in poss})
    if len(games) <= last_n:
        return {"feature": "uss", "pid": pid, "unsupported": True, "reason": "window covers all games"}
    recent = {g for _, g in games[-last_n:]}
    pre = [r for r in poss if r["gid"] not in recent]; win = [r for r in poss if r["gid"] in recent]
    k_pre, n_pre = sum(r["p_fga"] for r in pre), sum(r["fga"] for r in pre)
    kappa = _css_kappa(pre)
    p0 = (k_pre + kappa * 0.2) / (n_pre + kappa) if n_pre else 0.2
    n_win = sum(r["fga"] for r in win); k_win = sum(r["p_fga"] for r in win)
    model_used = "shrunk pre-window share"
    exp_k, var_k = p0 * n_win, p0 * (1 - p0) * n_win + (n_win ** 2) * (p0 * (1 - p0) / (n_pre + kappa))
    if bundle:
        try:
            um, base, dm = bundle["usage"], bundle["baselines"], bundle["defense"]
            ps = []
            for r in win:
                five = list(F.lineup_pids(r["off_lineup"]))
                if len(five) == 5 and pid in five:
                    probs = um.context_probs(five, F.lineup_pids(r["def_lineup"]), base, dm, r["period"], r["score_diff_start"] or 0)
                    ps.append((probs[five.index(pid)], r["fga"]))
            if ps and sum(f for _, f in ps) > 0:
                exp_k = sum(p * fga for p, fga in ps); var_k = sum(p * (1 - p) * fga for p, fga in ps) + 0.1 * exp_k
                model_used = f"usage model {bundle['meta'].get('bundle_id')}"
        except Exception:  # noqa: BLE001
            pass
    z = (k_win - exp_k) / math.sqrt(var_k) if var_k > 0 else None
    return {"feature": "uss", "pid": pid, "window_games": last_n, "expected_fga": exp_k, "actual_fga": int(k_win), "eligible_team_fga": int(n_win), "expected_share": exp_k / n_win if n_win else None,
            "actual_share": k_win / n_win if n_win else None, "predictive_sd": math.sqrt(var_k) if var_k > 0 else None, "z": z, "p_two_sided": S.normal_two_sided_p(z) if z is not None else None,
            "evidence": _quality(n_win, 40, 150), "expectation_source": model_used, "note": "surprise is evidence of unusual involvement, not a confirmed role change"}


def _quality(n: float, low: float, high: float) -> str:
    return "insufficient" if n < low * 0.5 else "low" if n < low else "moderate" if n < high else "high"
