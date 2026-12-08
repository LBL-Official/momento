"""[STRYKE-NCAAB fork of stryke/features/lineups.py (NBA, read-only reference).] College: lineups are the five reconstructed from
substitution plays (games passing quality `possessions` only), stint age restarts at halftime, minimum-sample thresholds and
ridge penalties are rescaled to a college team-season (~13-35 games, ~70 possessions a game) and every threshold is a
function of the 2026-27 sample in scope.

Family D — lineups, temporal patterns & latent structure: LIE, TSMI, SCE, PSA, ORE, CPS."""
from __future__ import annotations

import math
from collections import Counter, defaultdict

import numpy as np

from . import db
from . import fam_common as FC
from . import frames as F
from . import stats as S
from .scope import Scope

STINT_BINS = ((0, 2), (2, 4), (4, 6), (6, 8), (8, 12), (12, 99))


_q = FC.q_label
FIVE = "len(string_split({c}, '-')) = 5"


# ------------------------------------------------------------------ FEATURE 19 — Lineup Interaction Effect
_LIE_CACHE: dict[str, dict] = {}


def lie(scope: Scope, team: str, min_pair_poss: int | None = None, lam_player: float = 20.0, lam_pair: float = 120.0, n_boot: int = 60) -> dict:
    """Ridge regression of possession points (team offence + team defence possessions) on player on/off indicators
    and offensive pair interactions; per-100 effects with a game-clustered bootstrap."""
    key = f"{scope.key()}|{team}|{min_pair_poss}|{lam_player}|{lam_pair}"
    if key in _LIE_CACHE:
        return _LIE_CACHE[key]
    gw, gp = scope.require("possessions").game_where("g")
    rows = db.q(f"""SELECT p.gid, p.off, p.def, p.off_lineup, p.def_lineup, p.pts, p.score_diff_start, p.period FROM possessions p JOIN games g USING (gid)
                    WHERE {gw} AND (p.off = ? OR p.def = ?) AND len(string_split(p.off_lineup, '-')) = 5 AND len(string_split(p.def_lineup, '-')) = 5""", gp + [team, team])
    if len(rows) < 250:
        return {"feature": "lie", "team": team, "unsupported": True, "reason": f"only {len(rows)} possessions"}
    for r in rows:
        r["off_pids"] = frozenset(F.lineup_pids(r["off_lineup"])); r["def_pids"] = frozenset(F.lineup_pids(r["def_lineup"]))
    n_off = sum(1 for r in rows if r["off"] == team)
    min_pair_poss = int(min_pair_poss if min_pair_poss is not None else max(30, round(0.07 * n_off)))     # NBA: 150 of ~8,000 offensive possessions
    min_player_poss = max(40, round(0.05 * len(rows)))                                                   # NBA: 100
    players = Counter()
    for r in rows:
        own = F.lineup_pids(r["off_lineup"] if r["off"] == team else r["def_lineup"])
        players.update(own)
    pl = [p for p, n in players.items() if n >= min_player_poss]
    idx = {p: i for i, p in enumerate(pl)}
    pair_cnt = Counter()
    for r in rows:
        if r["off"] != team:
            continue
        five = [p for p in r["off_pids"] if p in idx]
        for a in range(len(five)):
            for b in range(a + 1, len(five)):
                pair_cnt[tuple(sorted((five[a], five[b])))] += 1
    pairs = [pr for pr, n in pair_cnt.items() if n >= min_pair_poss]
    pidx = {pr: i for i, pr in enumerate(pairs)}
    k = len(pl); kp = len(pairs)
    # design: intercept, offence indicator, own players on offence (+), own players on defence (−), pairs (offence), state
    def design(rs):
        X = np.zeros((len(rs), 2 + 2 * k + kp + 3)); y = np.zeros(len(rs)); g = []
        for i, r in enumerate(rs):
            off_own = r["off"] == team
            X[i, 0] = 1.0; X[i, 1] = 1.0 if off_own else 0.0
            own = F.lineup_pids(r["off_lineup"] if off_own else r["def_lineup"])
            for p in own:
                if p in idx:
                    X[i, 2 + idx[p] + (0 if off_own else k)] = 1.0
            if off_own:
                five = [p for p in own if p in idx]
                for a in range(len(five)):
                    for b in range(a + 1, len(five)):
                        pr = tuple(sorted((five[a], five[b])))
                        if pr in pidx:
                            X[i, 2 + 2 * k + pidx[pr]] = 1.0
            d = r["score_diff_start"] or 0
            X[i, -3] = 1.0 if abs(d) >= 16 else 0.0; X[i, -2] = 1.0 if (r["period"] or 1) >= 4 else 0.0; X[i, -1] = 1.0 if abs(d) <= 5 else 0.0
            y[i] = r["pts"]; g.append(r["gid"])
        return X, y, g

    X, y, g = design(rows)
    pen = np.concatenate([[0.0, 0.0], np.full(2 * k, lam_player), np.full(kp, lam_pair), np.full(3, 1.0)])

    def solve(Xs, ys):
        A = Xs.T @ Xs + np.diag(pen)
        return np.linalg.solve(A, Xs.T @ ys)

    beta = solve(X, y)
    # bootstrap by game
    rng = np.random.default_rng(0)
    games = sorted(set(g)); gi = {gg: i for i, gg in enumerate(games)}
    rows_by_game = defaultdict(list)
    for i, gg in enumerate(g):
        rows_by_game[gg].append(i)
    boots = []
    for _ in range(n_boot):
        pick = rng.integers(0, len(games), len(games))
        sel = np.concatenate([rows_by_game[games[i]] for i in pick])
        boots.append(solve(X[sel], y[sel]))
    B = np.array(boots)
    names = F.player_names(pl)
    def eff(j):
        return {"per_100": float(beta[j] * 100), "lo": float(np.quantile(B[:, j], 0.05) * 100), "hi": float(np.quantile(B[:, j], 0.95) * 100)}
    player_eff = [{"pid": p, "name": names.get(p), "poss": players[p], "offence": eff(2 + idx[p]), "defence_allowed": eff(2 + k + idx[p])} for p in pl]
    pair_eff = [{"pair": list(pr), "names": [names.get(q) for q in pr], "poss": pair_cnt[pr], "interaction": eff(2 + 2 * k + pidx[pr])} for pr in pairs]
    pair_eff.sort(key=lambda e: -abs(e["interaction"]["per_100"]))
    out = {"feature": "lie", "team": team, "n_poss": len(rows), "n_games": len(games), "players": sorted(player_eff, key=lambda e: -e["offence"]["per_100"]), "pairs": pair_eff[:30],
           "baseline_per_100": float(beta[0] * 100), "offence_shift_per_100": float(beta[1] * 100), "penalties": {"player": lam_player, "pair": lam_pair}, "min_pair_poss": min_pair_poss, "min_player_poss": min_player_poss, "exposure": {"offence_poss": n_off, "defence_poss": len(rows) - n_off},
           "note": "ridge with strong partial pooling; pair effects shrink to 0 without support; observational"}
    _LIE_CACHE[key] = out
    return out


def lie_for_player(scope: Scope, pid: int, team: str | None = None) -> dict:
    team = team or F.player_team(scope, pid)
    if not team:
        return {"feature": "lie", "pid": pid, "unsupported": True, "reason": "team unknown"}
    full = lie(scope, team)
    if full.get("unsupported"):
        return full | {"pid": pid}
    mine = [e for e in full["players"] if e["pid"] == pid]
    pairs = [p for p in full["pairs"] if pid in p["pair"]]
    return {"feature": "lie", "pid": pid, "team": team, "n_poss": full["n_poss"], "player": mine[0] if mine else None, "pairs": pairs, "team_baseline_per_100": full["baseline_per_100"], "note": full["note"]}


# ------------------------------------------------------------------ FEATURE 20 — Teammate Shot-Mix Influence
def tsmi(scope: Scope, pid: int, shots: list[dict] | None = None, xs: dict | None = None, min_each: int = 20) -> dict:
    ZONES = FC.ZONES
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    loc = FC.located(shots)      # unlocated college shots have no honest zone
    mates = Counter(q for s in loc for q in s["off_pids"] if q != pid)
    names = F.player_names(list(mates))
    out = []
    for j, n_on in mates.most_common(12):
        on = [s for s in loc if j in s["off_pids"]]; off = [s for s in loc if j not in s["off_pids"]]
        if len(on) < min_each or len(off) < min_each:
            continue
        P = S.dirichlet(Counter(s["zone"] for s in on), 0.5, list(ZONES)); Q = S.dirichlet(Counter(s["zone"] for s in off), 0.5, list(ZONES))
        rec = {"teammate": j, "name": names.get(j), "n_on": len(on), "n_off": len(off), "zone_on": P, "zone_off": Q, "delta_pp": {z: (P[z] - Q[z]) * 100 for z in ZONES}, "jsd_norm": S.jsd(P, Q) / S.LN2,
               "rim_share_on": P["ra"], "rim_share_off": Q["ra"], "three_share_on": P["corner3"] + P["atb3"], "three_share_off": Q["corner3"] + Q["atb3"],
               "pullup_share_on": sum(1 for s in on if s["family"] in ("pullup", "stepback")) / len(on), "pullup_share_off": sum(1 for s in off if s["family"] in ("pullup", "stepback")) / len(off)}
        if xs and not xs.get("unsupported"):
            xon = [xs["per_shot"][(s["gid"], s["action_number"])]["xpts_quality"] for s in on if (s["gid"], s["action_number"]) in xs["per_shot"]]
            xoff = [xs["per_shot"][(s["gid"], s["action_number"])]["xpts_quality"] for s in off if (s["gid"], s["action_number"]) in xs["per_shot"]]
            if xon and xoff:
                rec["xsv_on"] = float(np.mean(xon)); rec["xsv_off"] = float(np.mean(xoff)); rec["delta_xsv"] = rec["xsv_on"] - rec["xsv_off"]
        boot = S.cluster_bootstrap(loc, "gid", lambda rs, j=j: (lambda a, b: (sum(1 for s in a if s["zone"] in ("corner3", "atb3")) / len(a) - sum(1 for s in b if s["zone"] in ("corner3", "atb3")) / len(b)) if a and b else None)([s for s in rs if j in s["off_pids"]], [s for s in rs if j not in s["off_pids"]]), n_boot=100)
        rec["three_share_delta_lo"] = boot["lo"]; rec["three_share_delta_hi"] = boot["hi"]
        rec["quality"] = _q(min(len(on), len(off)), 20, 75)
        out.append(rec)
    return {"feature": "tsmi", "pid": pid, "n": len(loc), "teammates": out, "min_each": min_each, "n_unlocated": len(shots) - len(loc), "note": "on/off splits are confounded by lineups and opponents; minimum %d located attempts per state (rescaled from the NBA 40 to a college sample); on-court status is reconstructed from substitution plays" % min_each}


# ------------------------------------------------------------------ FEATURE 21 — Stint-Conditioned Efficiency
def sce(scope: Scope, pid: int, poss: list[dict] | None = None, shots: list[dict] | None = None, xs: dict | None = None) -> dict:
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    bins = []
    for lo, hi in STINT_BINS:
        P = [r for r in poss if (a := FC.stint_age_s(r, "start_s")) is not None and lo * 60 <= a < hi * 60]
        Sh = [s for s in shots if (a := FC.stint_age_s(s, "elapsed_s")) is not None and lo * 60 <= a < hi * 60]
        t = sum(r["dur"] for r in P) / 60.0
        if t <= 0:
            continue
        fga = sum(r["p_fga"] for r in P); tov = sum(r["p_tov"] for r in P); trips = sum(r["p_trips"] for r in P); team_fga = sum(r["fga"] for r in P)
        rec = {"bin": f"{lo}-{hi if hi < 99 else '∞'} min", "lo": lo, "hi": hi, "off_minutes": t, "poss": len(P), "fga_per_min": fga / t, "tov_per_min": tov / t, "trips_per_min": trips / t,
               "shot_share": fga / team_fga if team_fga else None, "fg_pct": (sum(1 for s in Sh if s["made"]) / len(Sh)) if Sh else None, "n_shots": len(Sh),
               "team_pts_per_100": 100 * sum(r["pts"] for r in P) / len(P) if P else None, "three_share": (sum(1 for s in Sh if s["is3"]) / len(Sh)) if Sh else None}
        if xs and not xs.get("unsupported") and Sh:
            xv = [xs["per_shot"][(s["gid"], s["action_number"])]["xpts_quality"] for s in Sh if (s["gid"], s["action_number"]) in xs["per_shot"]]
            rec["xsv_quality"] = float(np.mean(xv)) if xv else None
            rec["pts_per_fga"] = float(np.mean([s["pts"] for s in Sh]))
        bins.append(rec)
    # smoothed curves (Gaussian kernel over stint age in minutes) for shot rate and xSV
    pa = [(FC.stint_age_s(r, "start_s"), r) for r in poss]
    ages = np.array([a / 60 for a, r in pa if a is not None]); durs = np.array([r["dur"] / 60 for a, r in pa if a is not None]); fg = np.array([r["p_fga"] for a, r in pa if a is not None], float)
    grid = np.arange(0.5, 20.1, 0.5); curve = []
    if len(ages) > 30:
        for g in grid:
            w = np.exp(-0.5 * ((ages - g) / 1.5) ** 2)
            ex = float((w * durs).sum())
            curve.append({"age_min": float(g), "fga_per_min": float((w * fg).sum() / ex) if ex > 0 else None, "exposure_min": ex})
    def_side = _def_by_stint(scope, pid)
    return {"feature": "sce", "pid": pid, "bins": bins, "curve": curve, "defence_by_stint_age": def_side, "coverage": sum(1 for r in poss if r["stint_age_s"] is not None) / len(poss) if poss else None,
            "note": "observational fatigue / rotation proxy from reconstructed stints (age restarts at the second-half tip); physical exertion is not measured", "quality": _q(len(poss), 100, 400)}


def _def_by_stint(scope: Scope, pid: int) -> list[dict]:
    dposs = F.possession_frame(scope, pid, "def")
    out = []
    for lo, hi in STINT_BINS:
        P = [r for r in dposs if (a := FC.stint_age_s(r, "start_s")) is not None and lo * 60 <= a < hi * 60]
        if len(P) >= 12:
            out.append({"bin": f"{lo}-{hi if hi < 99 else '∞'} min", "poss": len(P), "opp_pts_per_100": 100 * sum(r["pts"] for r in P) / len(P)})
    return out


# ------------------------------------------------------------------ FEATURE 22 — Post-Substitution Adaptation
def psa(scope: Scope, pid: int, poss: list[dict] | None = None, team: str | None = None) -> dict:
    """Events of the player in the windows after a substitution on his team, classified by who left / entered."""
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    team = team or F.player_team(scope, pid)
    gw, gp = scope.require("possessions").game_where("g")
    # the team's primary scorer = top season shot share (excluding the player)
    top = db.q(f"""SELECT s.pid, count(*) n FROM shots s JOIN games g USING (gid) WHERE {gw} AND s.team = ? AND s.pid <> ? GROUP BY 1 ORDER BY n DESC LIMIT 1""", gp + [team, pid])
    primary = int(top[0]["pid"]) if top else None
    subs = db.q(f"""SELECT e.gid, e.period, e.elapsed_s, e.pid, e.sub_type FROM events e JOIN games g USING (gid) WHERE {gw} AND e.action_type = 'substitution' AND e.team = ? ORDER BY e.gid, e.elapsed_s""", gp + [team])
    by_game = defaultdict(list)
    for s in subs:
        by_game[s["gid"]].append(s)
    windows = {"0-2": (0, 120), "2-5": (120, 300), "5+": (300, 900)}
    kinds = {"primary_out": [], "primary_in": [], "multi_sub": [], "any": []}
    base_fga = sum(r["p_fga"] for r in poss); base_t = sum(r["dur"] for r in poss) / 60
    base_rate = base_fga / base_t if base_t > 0 else None
    agg = {k: {w: [0.0, 0.0, 0.0] for w in windows} for k in kinds}       # fga, minutes, poss
    for gid, ss in by_game.items():
        P = [r for r in poss if r["gid"] == gid]
        if not P:
            continue
        # group substitutions at the same instant
        groups = defaultdict(list)
        for s in ss:
            groups[round(s["elapsed_s"])].append(s)
        for t0, grp in groups.items():
            outs = {s["pid"] for s in grp if s["sub_type"] == "out"}; ins = {s["pid"] for s in grp if s["sub_type"] == "in"}
            if pid in outs:
                continue
            labels = ["any"]
            if primary in outs:
                labels.append("primary_out")
            if primary in ins:
                labels.append("primary_in")
            if len(outs) >= 2:
                labels.append("multi_sub")
            for r in P:
                if r["start_s"] < t0:
                    continue
                dtm = r["start_s"] - t0
                for w, (a, b) in windows.items():
                    if a <= dtm < b:
                        for lab in labels:
                            agg[lab][w][0] += r["p_fga"]; agg[lab][w][1] += r["dur"] / 60; agg[lab][w][2] += 1
    out = {}
    for lab, ws in agg.items():
        out[lab] = {}
        for w, (fga, mins, n) in ws.items():
            gp_ = S.gamma_poisson(fga, mins, base_rate or 0.3, 20.0) if mins > 0 else None
            out[lab][w] = {"fga": int(fga), "off_minutes": mins, "poss": int(n), "fga_per_min": gp_["posterior"] if gp_ else None, "raw": gp_["raw"] if gp_ else None, "lo": gp_["lo"] if gp_ else None, "hi": gp_["hi"] if gp_ else None,
                           "delta_vs_base": (gp_["posterior"] - base_rate) if gp_ and base_rate is not None else None}
    return {"feature": "psa", "pid": pid, "team": team, "primary_scorer": primary, "primary_name": F.player_names([primary]).get(primary) if primary else None, "base_fga_per_min": base_rate, "windows": out,
            "note": "immediate (0–2 min) vs persistent (5+ min) changes after substitutions on the player's team; observational"}


# ------------------------------------------------------------------ FEATURE 23 — Offensive Role Entropy
def ore(scope: Scope, pid: int | None = None, team: str | None = None, gid: str | None = None, poss: list[dict] | None = None) -> dict:
    """Per lineup (and per lineup stint when gid is given): normalized entropy of shot attempts, credited terminal
    events and points across the five; team-attributed endings reported as coverage."""
    gw, gp = scope.require("possessions").game_where("g")
    team = team or (F.player_team(scope, pid) if pid else None)
    extra = " AND p.gid = ?" if gid else ""
    params = gp + [team] + ([gid] if gid else [])
    rows = db.q(f"""SELECT p.gid, g.date, p.poss_idx, p.period, p.start_s, p.end_s, p.off_lineup, p.end_pid, p.end_kind, p.pts,
                           (SELECT list(s.pid) FROM shots s WHERE s.gid = p.gid AND s.poss_idx = p.poss_idx) AS shooters,
                           (SELECT list(s.pid) FROM shots s WHERE s.gid = p.gid AND s.poss_idx = p.poss_idx AND s.made) AS scorers,
                           (SELECT list(s.pts) FROM shots s WHERE s.gid = p.gid AND s.poss_idx = p.poss_idx AND s.made) AS scorer_pts,
                           (SELECT list(t.pid) FROM ft_trips t WHERE t.gid = p.gid AND t.poss_idx = p.poss_idx) AS ft_pids,
                           (SELECT list(t.made) FROM ft_trips t WHERE t.gid = p.gid AND t.poss_idx = p.poss_idx) AS ft_made
                    FROM possessions p JOIN games g USING (gid) WHERE {gw} AND p.off = ? AND len(string_split(p.off_lineup, '-')) = 5{extra} ORDER BY g.date, p.gid, p.poss_idx""", params)
    if pid:
        rows = [r for r in rows if pid in F.lineup_pids(r["off_lineup"])]
    by_lineup = defaultdict(lambda: {"n": 0, "fga": Counter(), "term": Counter(), "pts": Counter(), "team_att": 0, "secs": 0.0})
    series = []
    cur_key, cur = None, None
    for r in rows:
        L = by_lineup[r["off_lineup"]]
        L["n"] += 1; L["secs"] += (r["end_s"] - r["start_s"])
        for q in (r["shooters"] or []):
            L["fga"][int(q)] += 1
        for q, pts in zip(r["scorers"] or [], r["scorer_pts"] or []):
            L["pts"][int(q)] += int(pts)
        for q, made in zip(r["ft_pids"] or [], r["ft_made"] or []):
            if q:
                L["pts"][int(q)] += int(made)
        if r["end_pid"] in (None, 0):
            L["team_att"] += 1
        else:
            L["term"][int(r["end_pid"])] += 1
        if gid:
            key = r["off_lineup"]
            if key != cur_key:
                if cur:
                    series.append(cur)
                cur_key = key; cur = {"lineup": key, "start_s": r["start_s"], "end_s": r["end_s"], "fga": Counter(), "n": 0}
            cur["end_s"] = r["end_s"]; cur["n"] += 1
            for q in (r["shooters"] or []):
                cur["fga"][int(q)] += 1
    if cur:
        series.append(cur)
    names = F.player_names(sorted({q for L in by_lineup.values() for q in L["fga"]} | {q for key in by_lineup for q in F.lineup_pids(key)}))
    lineups = []
    for key, L in by_lineup.items():
        five = F.lineup_pids(key)
        if L["n"] < 10 and not gid:
            continue
        def H(c):
            tot = sum(c[q] for q in five)
            return S.entropy_norm([c[q] / tot for q in five]) if tot else None
        lineups.append({"lineup": key, "names": [names.get(q) for q in five], "poss": L["n"], "minutes": L["secs"] / 60, "entropy_fga": H(L["fga"]), "entropy_terminal": H(L["term"]), "entropy_pts": H(L["pts"]),
                        "shares_fga": {str(q): L["fga"][q] / max(1, sum(L["fga"][x] for x in five)) for q in five}, "terminal_coverage": sum(L["term"][q] for q in five) / L["n"] if L["n"] else None, "team_attributed_share": L["team_att"] / L["n"] if L["n"] else None})
    lineups.sort(key=lambda x: -x["poss"])
    out = {"feature": "ore", "pid": pid, "team": team, "n_poss": len(rows), "lineups": lineups[:12],
           "team_weighted_entropy_fga": float(np.average([l["entropy_fga"] for l in lineups if l["entropy_fga"] is not None], weights=[l["poss"] for l in lineups if l["entropy_fga"] is not None])) if any(l["entropy_fga"] is not None for l in lineups) else None,
           "note": "H_norm = H/ln 5 over the five on court; team-attributed endings are reported as coverage, not forced into the five"}
    if gid:
        out["series"] = [{"lineup": s["lineup"], "start_s": s["start_s"], "end_s": s["end_s"], "poss": s["n"], "entropy_fga": S.entropy_norm([s["fga"][q] / max(1, sum(s["fga"].values())) for q in F.lineup_pids(s["lineup"])]) if sum(s["fga"].values()) else None} for s in series]
    return out


# ------------------------------------------------------------------ FEATURE 24 — Conditional Performance Surprise
def cps(scope: Scope, pid: int, poss: list[dict] | None = None, shots: list[dict] | None = None, xs: dict | None = None, last_n: int = 5) -> dict:
    """Standardized surprises for the last `last_n` games against expectations formed from the earlier games (and the
    cutoff-eligible bundle for shot making); BH-adjusted flags across the family."""
    poss = poss if poss is not None else F.possession_frame(scope, pid, "off")
    shots = shots if shots is not None else F.shot_frame(scope, pid)
    games = sorted({(r["date"], r["gid"]) for r in poss})
    if len(games) <= last_n + 2:
        return {"feature": "cps", "pid": pid, "unsupported": True, "reason": "not enough games before the window"}
    recent = {g for _, g in games[-last_n:]}
    pre_p = [r for r in poss if r["gid"] not in recent]; win_p = [r for r in poss if r["gid"] in recent]
    pre_s = [s for s in shots if s["gid"] not in recent]; win_s = [s for s in shots if s["gid"] in recent]
    items = []

    def binom(name, k_pre, n_pre, k_win, n_win, kappa=40.0, p0=None):
        if n_win <= 0:
            return
        p = (k_pre + kappa * (p0 if p0 is not None else (k_pre / n_pre if n_pre else 0.5))) / (n_pre + kappa) if n_pre else (p0 or 0.5)
        var = n_win * p * (1 - p) + (n_win ** 2) * p * (1 - p) / (n_pre + kappa)
        z = (k_win - n_win * p) / math.sqrt(var) if var > 0 else None
        items.append({"component": name, "expected": n_win * p, "observed": k_win, "n": int(n_win), "expected_rate": p, "observed_rate": k_win / n_win, "z": z, "p": S.normal_two_sided_p(z) if z is not None else None})

    binom("shot frequency (share of team FGA)", sum(r["p_fga"] for r in pre_p), sum(r["fga"] for r in pre_p), sum(r["p_fga"] for r in win_p), sum(r["fga"] for r in win_p))
    binom("turnovers per credited ending", sum(r["p_tov"] for r in pre_p), sum(1 for r in pre_p if r["ended_by_player"]), sum(r["p_tov"] for r in win_p), sum(1 for r in win_p if r["ended_by_player"]))
    binom("foul trips per credited ending", sum(r["p_trips"] for r in pre_p), sum(1 for r in pre_p if r["ended_by_player"]), sum(r["p_trips"] for r in win_p), sum(1 for r in win_p if r["ended_by_player"]))
    binom("offensive rebounds per team miss on court", sum(r["p_oreb"] for r in pre_p), sum(r["fga"] - r["fgm"] for r in pre_p), sum(r["p_oreb"] for r in win_p), sum(r["fga"] - r["fgm"] for r in win_p))
    binom("three-point share of attempts", sum(1 for s in pre_s if s["is3"]), len(pre_s), sum(1 for s in win_s if s["is3"]), len(win_s))
    pre_l, win_l = FC.located(pre_s), FC.located(win_s)
    binom("rim share of located attempts", sum(1 for s in pre_l if s["zone"] == "ra"), len(pre_l), sum(1 for s in win_l if s["zone"] == "ra"), len(win_l))
    # shot making vs the model's expectation (quality spec) when available, else pre-window FG%
    if xs and not xs.get("unsupported"):
        pr = [xs["per_shot"][(s["gid"], s["action_number"])]["p_conversion"] for s in win_s if (s["gid"], s["action_number"]) in xs["per_shot"]]
        made = [1.0 if s["made"] else 0.0 for s in win_s if (s["gid"], s["action_number"]) in xs["per_shot"]]
        if pr:
            e = sum(pr); v = sum(p * (1 - p) for p in pr)
            z = (sum(made) - e) / math.sqrt(v) if v > 0 else None
            items.append({"component": "shot making vs model (conversion spec)", "expected": e, "observed": sum(made), "n": len(pr), "expected_rate": e / len(pr), "observed_rate": sum(made) / len(pr), "z": z, "p": S.normal_two_sided_p(z) if z is not None else None})
    else:
        binom("field-goal make rate", sum(1 for s in pre_s if s["made"]), len(pre_s), sum(1 for s in win_s if s["made"]), len(win_s))
    # lineup scoring: team points per possession while on vs pre-window
    pre_pts = sum(r["pts"] for r in pre_p); win_pts = sum(r["pts"] for r in win_p)
    if win_p and pre_p:
        mu = pre_pts / len(pre_p); sd_p = math.sqrt(np.var([r["pts"] for r in pre_p]) / len(win_p) + np.var([r["pts"] for r in pre_p]) / len(pre_p))
        z = (win_pts / len(win_p) - mu) / sd_p if sd_p > 0 else None
        items.append({"component": "team points per possession while on", "expected": mu, "observed": win_pts / len(win_p), "n": len(win_p), "expected_rate": mu, "observed_rate": win_pts / len(win_p), "z": z, "p": S.normal_two_sided_p(z) if z is not None else None})
    flags = S.benjamini_hochberg([it["p"] if it["p"] is not None else 1.0 for it in items], q=0.10)
    for it, fl in zip(items, flags):
        it["significant_bh10"] = bool(fl)
    return {"feature": "cps", "pid": pid, "window_games": last_n, "n_pre_games": len(games) - last_n, "components": items, "note": "surprise under the pre-window expectation; not a skill change; BH at q = 0.10 across components"}
