"""SM V1 section 3 B: scoring and defensive MATCHUP features for NCAAB (`ncaab-matchup/1.0`). Prior games only (ET date strictly before the target, PIT-known at the
cutoff), 2026-27 only, saved per prediction (`snapshot`). Pure numpy + duckdb.

Each stat is kept as (numerator, denominator) so denominators are never lost:
  tov (tov / poss) | orb (oreb / (oreb + opp dreb)) | fg3_rate (3PA / FGA) | fg2_pct | fg3_pct | fta_rate (FTA / FGA) | ft_pct | rim_share (rim attempts / 2PA) | rim_pct
for the team's OFFENCE and for what its DEFENCE ALLOWS (the opponents' offensive numbers against it: turnovers forced, defensive rebounding = 1 - allowed orb, 2P/3P mix and
conversion allowed, free throws allowed = foul propensity), plus `pf_rate` (fouls committed / poss).
Shrinkage (valuable-attempt generation vs small-sample conversion luck): every rate is shrunk toward the league rate by (num + k * lg) / (den + k); k is estimated per stat and per
date by method of moments on the between-team variance (beta-binomial, k = lg(1-lg)/var_true - 1, clipped to [3, 5000]; fewer than 20 teams -> k = 100, flagged). Conversion stats
(2P%, 3P%, FT%, rim%) get large k because their between-team variance is small relative to sampling noise; attempt-generation stats get small k. `conversion_luck_pts_per_game` =
points per game the raw conversion rates are above the shrunk ones (the part of scoring attributed to small-sample luck).
Matchup of home offence vs away defence: e = off_shrunk(home) + allowed_shrunk(away) - league (and symmetrically for the away offence).
Shot-location coverage (2026-27 store snapshot 2026-12-01): rim attempts from ESPN court coordinates (97.9% of shot attempts, all 1,633 games). Transition / fast-break flags,
scheme and defender-on-shot are NOT in the college feed (0 flagged plays; blocks / steals carry the actor only): not built, reported in docs/models/MATCHUP_FEATURES.md."""
from __future__ import annotations

import bisect
import datetime as dt
from pathlib import Path

import numpy as np

from . import m234_common as C

CONTRACT = "ncaab-matchup/1.0"
STATS = ("tov", "orb", "fg3_rate", "fg2_pct", "fg3_pct", "fta_rate", "ft_pct", "rim_share", "rim_pct")
CONVERSION = ("fg2_pct", "fg3_pct", "ft_pct", "rim_pct")
K_MIN, K_MAX, K_DEFAULT, MIN_TEAMS_FOR_K = 3.0, 5000.0, 100.0, 20
_RIM: dict = {}
_TBL: dict = {}


def load_rim(db: str, season: str) -> dict:
    """{(gid, team): (rim_attempts, rim_made)}: two-point attempts within 6 ft of the nearest basket (ESPN coordinates), from plays. Read-only DuckDB."""
    import duckdb
    p = Path(db); key = (str(p), p.stat().st_mtime_ns, season)
    if key in _RIM:
        return _RIM[key]
    con = duckdb.connect(str(p), read_only=True)
    try:
        con.execute("SET memory_limit='1GB'"); con.execute("SET threads=2")
        rows = con.execute("""SELECT game_id, team_id, count(*), sum(scoring::int) FROM plays
            WHERE season = ? AND shooting AND team_id IS NOT NULL AND type_text IN ('JumpShot','LayUpShot','DunkShot','TipShot')
              AND coordinate_x >= 0 AND coordinate_x <= 50 AND coordinate_y >= 0 AND coordinate_y <= 94 AND least(coordinate_y, 94 - coordinate_y) < 6
              AND NOT (coalesce(score_value, 0) = 3 OR lower(coalesce(text, '')) LIKE '%three point%') GROUP BY 1, 2""", [season]).fetchall()
    finally:
        con.close()
    _RIM[key] = {(str(g), str(t)): (int(a), int(m or 0)) for g, t, a, m in rows}
    return _RIM[key]


def _vec(b: dict, o: dict, poss: float, rim: tuple) -> np.ndarray:
    """Per-game counts for one offence b vs opponent o: [tov, poss, oreb, oreb+o_dreb, fg3a, fga, fg2m, fg2a, fg3m, fta, fga, ftm, fta, rim_att, fg2a, rim_made, rim_att, pf, poss]."""
    fg2a, fg2m = b["fga"] - b["fg3a"], b["fgm"] - b["fg3m"]
    return np.array([b["tov"], poss, b["oreb"], b["oreb"] + o["dreb"], b["fg3a"], b["fga"], fg2m, fg2a, b["fg3m"], b["fta"], b["fga"], b["ftm"], b["fta"],
                     rim[0], fg2a, rim[1], rim[0], b["pf"], poss], float)


NUM_IDX = {"tov": (0, 1), "orb": (2, 3), "fg3_rate": (4, 5), "fg2_pct": (6, 7), "fg3_pct": (8, 4), "fta_rate": (9, 10), "ft_pct": (11, 12), "rim_share": (13, 14), "rim_pct": (15, 16)}


class Table:
    """Per-team chronological prefix sums of offence and allowed counts; as-of totals by bisect on the game date."""

    def __init__(self, hist: C.Hist):
        rim = load_rim(hist.db, hist.season) if hist.db else {}
        self.hist, self.rim = hist, rim
        self.dates: dict[str, list] = {}; self.off: dict[str, list] = {}; self.alw: dict[str, list] = {}; self.gids: dict[str, list] = {}
        for g in hist.games:
            pos = g.poss
            vh = _vec(g.bh, g.ba, pos, rim.get((g.gid, g.home), (0, 0))); va = _vec(g.ba, g.bh, pos, rim.get((g.gid, g.away), (0, 0)))
            for t, mine, theirs in ((g.home, vh, va), (g.away, va, vh)):
                self.dates.setdefault(t, []).append(g.date); self.gids.setdefault(t, []).append((g.gid, g.pit_ns))
                self.off.setdefault(t, []).append(mine); self.alw.setdefault(t, []).append(theirs)
        self.cum_off = {t: np.cumsum(np.array(v), 0) for t, v in self.off.items()}
        self.cum_alw = {t: np.cumsum(np.array(v), 0) for t, v in self.alw.items()}

    def totals(self, team: str, date: dt.date, cutoff_ns: int | None = None):
        d = self.dates.get(team)
        if not d:
            return np.zeros(19), np.zeros(19), 0
        k = bisect.bisect_left(d, date)
        if cutoff_ns is not None:                                 # drop games whose result was not yet known at the cutoff (rare: only the day before)
            while k > 0 and self.gids[team][k - 1][1] is not None and self.gids[team][k - 1][1] > cutoff_ns:
                k -= 1
        if k == 0:
            return np.zeros(19), np.zeros(19), 0
        return self.cum_off[team][k - 1], self.cum_alw[team][k - 1], k


def _table(hist: C.Hist) -> Table:
    key = id(hist)
    if key not in _TBL:
        _TBL.clear(); _TBL[key] = Table(hist)
    return _TBL[key]


def _rate(tot: np.ndarray, s: str) -> tuple[float, float, float]:
    n, d = NUM_IDX[s]
    return float(tot[n]), float(tot[d]), (float(tot[n] / tot[d]) if tot[d] > 0 else float("nan"))


_LG: dict = {}


def league(hist: C.Hist, date: dt.date, cutoff_ns: int | None = None) -> dict:
    """League rate and prior strength k per stat as of `date` (PIT): pooled rate over every team's prior offence; k by method of moments on the between-team variance."""
    key = (id(hist), date, cutoff_ns)
    if key in _LG:
        return _LG[key]
    T = _table(hist); offs = []
    for t in T.dates:
        o, _, n = T.totals(t, date, cutoff_ns)
        if n:
            offs.append(o)
    out = {"n_teams": len(offs), "lg": {}, "k": {}, "k_basis": {}}
    if offs:
        M = np.array(offs); pooled = M.sum(0)
        for s in STATS:
            n, d = NUM_IDX[s]; lg = float(pooled[n] / pooled[d]) if pooled[d] > 0 else float("nan"); out["lg"][s] = lg
            ok = M[:, d] > 0
            if ok.sum() >= MIN_TEAMS_FOR_K and 0 < lg < 1:
                r, dd = M[ok, n] / M[ok, d], M[ok, d]
                var_obs = float(np.average((r - lg) ** 2, weights=dd)); samp = lg * (1 - lg) / float(dd.mean())
                tv = max(var_obs - samp, 1e-9); out["k"][s] = float(np.clip(lg * (1 - lg) / tv - 1.0, K_MIN, K_MAX)); out["k_basis"][s] = "method_of_moments"
            else:
                out["k"][s] = K_DEFAULT; out["k_basis"][s] = "default_few_teams"
    _LG[key] = out
    if len(_LG) > 60:
        _LG.pop(next(iter(_LG)))
    return out


def team_side(hist: C.Hist, team: str, date: dt.date, cutoff_ns: int | None = None) -> dict:
    T = _table(hist); lgd = league(hist, date, cutoff_ns); lg, kk = lgd["lg"], lgd["k"]
    o, a, n = T.totals(team, date, cutoff_ns)
    side = {"n_games": n, "off": {}, "allowed": {}, "pf_rate": None}
    luck = 0.0
    for s in STATS:
        for nm, tot in (("off", o), ("allowed", a)):
            num, den, raw = _rate(tot, s)
            shr = (num + kk[s] * lg[s]) / (den + kk[s]) if lg and lg.get(s) == lg.get(s) else float("nan")
            side[nm][s] = {"num": num, "den": den, "raw": raw if den > 0 else None, "shrunk": shr, "k": kk.get(s), "weight_data": den / (den + kk[s]) if kk else 0.0}
    if n:
        side["pf_rate"] = {"num": float(o[17]), "den": float(o[18]), "raw": float(o[17] / o[18])}
        f = side["off"]
        gl = lambda s: f[s]["raw"] is not None
        pg = lambda x: x / n
        if gl("fg2_pct") and gl("fg3_pct") and gl("ft_pct"):
            luck = pg(2 * (f["fg2_pct"]["raw"] - f["fg2_pct"]["shrunk"]) * f["fg2_pct"]["den"] + 3 * (f["fg3_pct"]["raw"] - f["fg3_pct"]["shrunk"]) * f["fg3_pct"]["den"]
                      + (f["ft_pct"]["raw"] - f["ft_pct"]["shrunk"]) * f["ft_pct"]["den"])
    side["conversion_luck_pts_per_game"] = luck
    return side


def snapshot(hist: C.Hist, home: str, away: str, date: dt.date, cutoff_ns: int | None = None) -> dict:
    """Saved-per-prediction matchup snapshot: both teams' offence / allowed (num, den, raw, shrunk, k), expected matchup rates and the league priors used."""
    lgd = league(hist, date, cutoff_ns); h, a = team_side(hist, home, date, cutoff_ns), team_side(hist, away, date, cutoff_ns)
    lg = lgd["lg"]
    exp = lambda off, dfn: {s: off["off"][s]["shrunk"] + dfn["allowed"][s]["shrunk"] - lg[s] for s in STATS} if lg else {}
    return {"contract": CONTRACT, "as_of_et_exclusive": date.isoformat(), "season": hist.season, "source": "STRYKE-NCAAB box scores + play coordinates, prior games only",
            "home": h, "away": a, "expected_home_offence_vs_away_defence": exp(h, a), "expected_away_offence_vs_home_defence": exp(a, h),
            "league": {"rates": lg, "k": lgd["k"], "k_basis": lgd["k_basis"], "n_teams": lgd["n_teams"]},
            "denominators_preserved": True, "coverage_note": "rim share from ESPN coordinates (97.9% of shots); no transition / scheme / defender data in the college feed"}


def features(hist: C.Hist, home: str, away: str, date: dt.date, cutoff_ns: int | None = None, shrunk: bool = True) -> dict:
    """Flat modelling features: for each stat d_ = expected home offence - expected away offence, s_ = sum; plus the luck difference. shrunk=False uses raw rates (ablation)."""
    key = "shrunk" if shrunk else "raw"
    lgd = league(hist, date, cutoff_ns); lg = lgd["lg"]
    h, a = team_side(hist, home, date, cutoff_ns), team_side(hist, away, date, cutoff_ns)
    if not lg:
        return {}
    def e(off, dfn, s):
        ov, dv = off["off"][s][key], dfn["allowed"][s][key]
        ov = lg[s] if ov is None or ov != ov else ov; dv = lg[s] if dv is None or dv != dv else dv
        return ov + dv - lg[s]
    x = {}
    for s in STATS:
        eh, ea = e(h, a, s), e(a, h, s)
        x[f"mu_d_{s}"], x[f"mu_s_{s}"] = eh - ea, eh + ea
    x["mu_d_luck"] = h["conversion_luck_pts_per_game"] - a["conversion_luck_pts_per_game"]
    return x
