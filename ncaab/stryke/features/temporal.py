"""[STRYKE-NCAAB fork of stryke/features/temporal.py (NBA, read-only reference).] Game clock = 40 min in two halves (+5-min overtimes); the
per-period plain rates are h1 / h2 / ot (no quarters), prior exposure and change-point reliability thresholds are rescaled to a
college player-season, and the across-game windows include last 5.

Multiscale adaptive statistics: exposure-normalized, recency-weighted event intensities at several half-lives
(within a game on the game clock, and across games), with raw / shrunk / baseline / change / surprise / ESS, and
role change-point detection (BOCPD within a game on minute bins; binary segmentation across games)."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

from . import frames as F
from . import stats as S
from .scope import Scope

HALF_LIVES_MIN = (1, 2, 3, 5, 8, 12)
GAME_HORIZONS = (3, 5, 10, 25)
EVENTS = ("fga", "ft_trip", "turnover", "fg3a")


def _events_in(r: dict) -> dict[str, int]:
    return {"fga": r["p_fga"], "ft_trip": r["p_trips"], "turnover": r["p_tov"], "fg3a": r["p_fg3a"]}


def game_timeline(scope: Scope, pid: int, gid: str, poss: list[dict] | None = None, baseline: dict | None = None, step_s: float = 30.0) -> dict:
    """λ̂(t) at `step_s` resolution through one game for every half-life: eligible exposure = the team's offensive
    possession intervals while the player is on court (game clock); events at possession end times."""
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    P = sorted([r for r in poss if r["gid"] == gid], key=lambda r: r["start_s"])
    if not P:
        return {"feature": "decayed_rate", "pid": pid, "gid": gid, "unsupported": True, "reason": "player not on court in this game"}
    intervals = [(r["start_s"], r["end_s"]) for r in P]
    ev = [(r["end_s"], _events_in(r)) for r in P]
    t_end = max(b for _, b in intervals)
    grid = np.arange(step_s, t_end + step_s, step_s)
    base = baseline or season_baseline(scope, pid, poss, exclude_gid=gid)
    # within a game the across-game prior strength (up to 60 exposure minutes) would flatten every short window to
    # the baseline; use a documented within-game prior of at most 6 exposure minutes (college player ~ 25 min a game) and report raw next to shrunk
    k_prior = min(base.get("prior_exposure_min", 12.0), 6.0) * 60
    # compact columnar series per half-life: t, exposure_min, ess, <event>_raw, <event>_shrunk, <event>_z
    series = {}
    for h in HALF_LIVES_MIN:
        hs = h * 60
        cols = {"t": [], "exposure_min": [], "ess": []}
        for k in EVENTS:
            cols[f"{k}_raw"] = []; cols[f"{k}_shrunk"] = []; cols[f"{k}_z"] = []
        for t in grid:
            expo = S.decayed_exposure(intervals, float(t), hs)
            cols["t"].append(float(t)); cols["exposure_min"].append(round(expo / 60, 3))
            if expo <= 0:
                cols["ess"].append(0.0)
                for k in EVENTS:
                    cols[f"{k}_raw"].append(None); cols[f"{k}_shrunk"].append(None); cols[f"{k}_z"].append(None)
                continue
            w = np.array([S.decay_weight(t - te, hs) for te, _ in ev if te <= t])
            cols["ess"].append(round(S.ess(w), 2) if w.size else 0.0)
            for k in EVENTS:
                num = sum(S.decay_weight(t - te, hs) * e[k] for te, e in ev if te <= t)
                lam0 = base["rates"].get(k, 0.0)
                shr = (num + lam0 * (k_prior / 60)) / (expo / 60 + k_prior / 60)
                sd = math.sqrt(num + lam0 * k_prior / 60 + 1e-9) / (expo / 60 + k_prior / 60)
                cols[f"{k}_raw"].append(round(num / (expo / 60), 4)); cols[f"{k}_shrunk"].append(round(shr, 4)); cols[f"{k}_z"].append(round((shr - lam0) / sd, 3) if sd > 0 else None)
        series[h] = cols
    # per-stint and per-quarter and whole-game plain rates
    plain = {}
    for name, sel in (("game", lambda r: True), ("h1", lambda r: r["period"] == 1), ("h2", lambda r: r["period"] == 2), ("ot", lambda r: r["period"] >= 3)):
        rows = [r for r in P if sel(r)]
        t = sum(r["dur"] for r in rows) / 60
        plain[name] = {"exposure_min": t, **{k: (sum(_events_in(r)[k] for r in rows) / t if t > 0 else None) for k in EVENTS}}
    stints = _stint_rates(P)
    return {"feature": "decayed_rate", "pid": pid, "gid": gid, "step_s": step_s, "half_lives_min": list(HALF_LIVES_MIN), "series": series, "plain": plain, "stints": stints, "baseline": base,
            "exposure_definition": "game-clock seconds of the team's offensive possessions while the player is on court; stoppages create no exposure",
            "within_game_prior_exposure_min": k_prior / 60}


def _stint_rates(P: list[dict]) -> list[dict]:
    out = []; cur = None
    for r in P:
        age = r.get("stint_age_s")
        if age is None:
            continue
        start = r["start_s"] - age
        if cur is None or abs(cur["entry_s"] - start) > 1.0:
            if cur:
                out.append(cur)
            cur = {"entry_s": start, "exit_s": r["end_s"], "exposure_s": 0.0, **{k: 0 for k in EVENTS}}
        cur["exit_s"] = r["end_s"]; cur["exposure_s"] += r["dur"]
        for k, v in _events_in(r).items():
            cur[k] += v
    if cur:
        out.append(cur)
    for s in out:
        t = s["exposure_s"] / 60
        s["rates"] = {k: s[k] / t if t > 0 else None for k in EVENTS}
    return out


def season_baseline(scope: Scope, pid: int, poss: list[dict] | None = None, exclude_gid: str | None = None) -> dict:
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    rows = [r for r in poss if r["gid"] != exclude_gid]
    t = sum(r["dur"] for r in rows) / 60
    rates = {k: (sum(_events_in(r)[k] for r in rows) / t if t > 0 else 0.0) for k in EVENTS}
    # gamma prior strength from game-to-game dispersion of the FGA rate
    by = defaultdict(lambda: [0.0, 0.0])
    for r in rows:
        by[r["gid"]][0] += r["p_fga"]; by[r["gid"]][1] += r["dur"] / 60
    ev = np.array([v[0] for v in by.values()]); ex = np.array([v[1] for v in by.values()])
    k_min = S.prior_exposure_from_population(ev, ex, min_exposure=3.0) if len(ev) >= 5 else 12.0
    return {"rates": rates, "off_minutes": t, "games": len(by), "prior_exposure_min": float(min(max(k_min, 3.0), 40.0))}


def multi_horizon(scope: Scope, pid: int, poss: list[dict] | None = None, half_life_games: float = 5.0) -> dict:
    """Across games: plain windows (last 3 / 10 / 25 / season) and game-decayed rates (half-life in games) for each
    event, with gamma–Poisson shrinkage toward the season baseline and standardized change vs baseline accounting for
    the overlap between the recent window and the baseline (recent games removed from the baseline)."""
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    by = defaultdict(lambda: {"t": 0.0, **{k: 0 for k in EVENTS}})
    for r in poss:
        g = by[(r["date"], r["gid"])]; g["t"] += r["dur"] / 60
        for k, v in _events_in(r).items():
            g[k] += v
    games = sorted(by)
    n = len(games)
    base_all = season_baseline(scope, pid, poss)
    out = {"feature": "decayed_rate", "pid": pid, "n_games": n, "season": {k: base_all["rates"][k] for k in EVENTS}, "season_off_minutes": base_all["off_minutes"], "horizons": [], "decayed": []}
    kmin = base_all["prior_exposure_min"]
    for h in GAME_HORIZONS:
        if h >= n:
            continue
        rec_g = games[-h:]; base_g = games[:-h]
        t_r = sum(by[g]["t"] for g in rec_g); t_b = sum(by[g]["t"] for g in base_g)
        row = {"window": f"last_{h}", "games": h, "off_minutes": t_r, "events": {}}
        for k in EVENTS:
            e_r = sum(by[g][k] for g in rec_g); e_b = sum(by[g][k] for g in base_g)
            lam_b = e_b / t_b if t_b > 0 else 0.0
            gp = S.gamma_poisson(e_r, t_r, lam_b, kmin)
            var_diff = (gp["sd"] ** 2 if gp["sd"] == gp["sd"] else 0) + (lam_b / t_b if t_b > 0 else 0)   # independent samples: recent excluded from baseline
            z = (gp["posterior"] - lam_b) / math.sqrt(var_diff) if var_diff > 0 else None
            row["events"][k] = {"raw": gp["raw"], "shrunk": gp["posterior"], "lo": gp["lo"], "hi": gp["hi"], "baseline": lam_b, "z": z, "p": S.normal_two_sided_p(z) if z is not None else None, "count": int(e_r)}
        out["horizons"].append(row)
    # game-decayed estimate at the end of the season-to-date
    for hl in (3.0, 5.0, 10.0):
        w = np.array([2 ** (-(n - 1 - i) / hl) for i in range(n)])
        t_w = float(sum(w[i] * by[g]["t"] for i, g in enumerate(games)))
        row = {"half_life_games": hl, "ess_games": S.ess(w), "weighted_minutes": t_w, "events": {}}
        for k in EVENTS:
            e_w = float(sum(w[i] * by[g][k] for i, g in enumerate(games)))
            lam0 = base_all["rates"][k]
            shr = (e_w + lam0 * kmin) / (t_w + kmin) if (t_w + kmin) > 0 else lam0
            row["events"][k] = {"raw": e_w / t_w if t_w > 0 else None, "shrunk": shr, "baseline": lam0, "change_vs_season": shr - lam0}
        out["decayed"].append(row)
    out["prior_exposure_min"] = kmin
    out["per_game"] = [{"gid": g[1], "date": g[0], "off_minutes": by[g]["t"], **{k: by[g][k] for k in EVENTS}, "fga_per_min": by[g]["fga"] / by[g]["t"] if by[g]["t"] > 0 else None} for g in games]
    return out


# ------------------------------------------------------------------ change-point detection
def changepoints(scope: Scope, pid: int, poss: list[dict] | None = None, gid: str | None = None, event: str = "fga") -> dict:
    """Across games: binary segmentation on the per-game share of team FGA (binomial LR + BIC). Within a game (gid):
    BOCPD on 1-minute exposure bins of the player's event count with the season rate as the gamma prior mean."""
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    by = defaultdict(lambda: [0, 0])
    for r in poss:
        by[(r["date"], r["gid"])][0] += r["p_fga"]; by[(r["date"], r["gid"])][1] += r["fga"]
    games = sorted(by)
    k = np.array([by[g][0] for g in games], float); n = np.array([by[g][1] for g in games], float)
    cps = S.binary_segmentation_binomial(k, n, min_seg=3) if len(games) >= 6 else []
    for c in cps:
        c["date"] = games[c["index"]][0]; c["gid"] = games[c["index"]][1]
        c["reliability"] = "high" if min(c["n_before"], c["n_after"]) >= 150 and c["gain_ll"] > 6 else "moderate" if min(c["n_before"], c["n_after"]) >= 60 else "low"
    out = {"feature": "changepoint", "pid": pid, "across_games": {"event": "shot share", "n_games": len(games), "changepoints": cps, "method": "binary segmentation, binomial likelihood ratio, BIC penalty ln N", "series": [{"date": g[0], "gid": g[1], "share": (by[g][0] / by[g][1]) if by[g][1] else None, "team_fga": by[g][1]} for g in games]}}
    if gid:
        P = sorted([r for r in poss if r["gid"] == gid], key=lambda r: r["start_s"])
        if P:
            base = season_baseline(scope, pid, poss, exclude_gid=gid)
            lam0 = max(base["rates"].get(event, 0.3), 1e-3)
            t_end = max(r["end_s"] for r in P)
            nb = int(math.ceil(t_end / 60))
            counts = np.zeros(nb); expo = np.zeros(nb)
            for r in P:
                e = _events_in(r)[event]
                b = min(nb - 1, int(r["end_s"] // 60))
                counts[b] += e
                # spread exposure over the minute bins the possession covers
                a0, a1 = r["start_s"], r["end_s"]
                for bb in range(int(a0 // 60), min(nb - 1, int(a1 // 60)) + 1):
                    lo, hi = max(a0, bb * 60), min(a1, (bb + 1) * 60)
                    if hi > lo:
                        expo[bb] += (hi - lo) / 60
            # gamma prior with mean lam0 and strength 5 minutes
            r = S.bocpd_poisson(counts, expo, hazard=1 / 12.0, a0=lam0 * 5.0, b0=5.0, short=3)
            alerts = [{"minute": i, "p_recent_change": p, "rate_estimate": r["expected_rate"][i], "counts_last_3": float(counts[max(0, i - 2):i + 1].sum()), "exposure_last_3_min": float(expo[max(0, i - 2):i + 1].sum())}
                      for i, p in enumerate(r["p_recent_change"]) if i >= 4 and p >= 0.5 and expo[max(0, i - 2):i + 1].sum() >= 1.0]
            for a in alerts:
                a["reliability"] = "moderate" if a["exposure_last_3_min"] >= 2.0 and a["counts_last_3"] >= 3 else "low"
            out["within_game"] = {"gid": gid, "event": event, "minute_bins": nb, "p_recent_change": r["p_recent_change"], "map_run_length": r["map_run_length"], "expected_rate": r["expected_rate"], "counts": counts.tolist(), "exposure_min": expo.tolist(),
                                  "season_rate": lam0, "alerts": alerts, "method": "BOCPD, gamma–Poisson predictive, hazard 1/12 per minute; warm-up bins (< 4) never alert"}
    return out


# registry impl aliases
decayed_rates = multi_horizon
