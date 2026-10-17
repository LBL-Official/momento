"""Joint basketball event-transition kernel with semi-Markov timing (pre-MACHINE mandate sections 6 and 7).

ONE coherent conditional distribution P(next play-event class, game-clock elapsed | state) estimated as a discrete-time
competing-risks model. This is the transition contract MACHINE samples from, not a simulator: no loop runs here.

State S_t (all observable at t):
  phase      LIVE (ball live for the offence) | REB (a miss is pending a rebound) | FT (free throws pending in the trip)
             | DEAD (after a foul or violation: free throws, inbound or a jump ball follow)
  origin     how the phase was reached (after_made, after_dreb, after_oreb, after_tov, after_miss, after_foul, after_ft_partial,
             after_jumpball, period_start, other)
  sc         seconds since the offence gained the ball (shot-clock proxy; play-by-play has no shot clock): 0-4, 5-9, 10-14, 15-19, 20+
  clock      Q2 remaining at t: 180+, 60-180, 24-60, <24 s
  margin     offence margin band: <=-10, -9..-4, -3..3, 4..9, >=10
  bonus      the offence is in the penalty (defence team fouls in the period >= 5)
  team       the offence (online shrunk multiplicative effect per class, learned from the team's earlier games)

Event classes (closed): FGA_MADE, FGA_MISSED, FT_MADE, FT_MISSED, OREB_PLAYER, OREB_TEAM, DREB_PLAYER, DREB_TEAM,
TOV_PLAYER, TOV_TEAM, FOUL_SHOOTING, FOUL_PERSONAL, FOUL_OFFENSIVE, FOUL_TECH, JUMPBALL, VIOLATION, PERIOD_END.
Substitutions, timeouts, reviews and steal / block annotations are stoppages or attributes, not play events; they do
not change the phase and consume no game clock.

Allowed transitions (structural zeros; the model puts no mass outside them):
  LIVE -> FGA_*, TOV_*, FOUL_*, JUMPBALL, VIOLATION, PERIOD_END
  REB  -> *REB_*, FOUL_*, TOV_*, JUMPBALL, VIOLATION, PERIOD_END
  FT   -> FT_*, FOUL_*, TOV_*, VIOLATION, OREB_TEAM / DREB_TEAM (the feed's dead-ball team rebound after a missed non-final FT)
  DEAD -> everything LIVE allows + FT_*
Observed transitions outside the graph are feed anomalies: counted per season, excluded from fitting and scoring.

Timing: elapsed game clock Δ to the next play event, in bins EDGES (seconds). Hazards h_c(b | S) for each class c
and bin b; at-risk counts follow the life table; an interval that reaches the end of the quarter is censored in the bin
containing the remaining clock and its probability mass is PERIOD_END. Hence
  P(c, b | S) = Π_{u<b} (1 − Σ_c' h_c'(u|S)) · h_c(b|S)          (bins before the remaining clock)
  P(PERIOD_END | S) = survival to the remaining clock
Every distribution normalises by construction. Backoff: (phase) → (phase, origin) → (phase, origin, sc) →
(phase, origin, sc, clock) → (phase, origin, sc, clock, margin, bonus); each level shrinks toward its parent with
ALPHA pseudo-observations at risk. Game clock ≠ wall clock: wall-clock gaps (stoppages) are summarised separately
(`wall_clock_summary`) and never consumed as game clock."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from collections import Counter, defaultdict

import numpy as np

from .. import config
from ..features import stats as S
from ..store import db
from . import transitions as QT

KERNEL_VERSION = "q2-kernel-1.0.0"
OUT = config.STATE / "readiness"
CLASSES = ("FGA_MADE", "FGA_MISSED", "FT_MADE", "FT_MISSED", "OREB_PLAYER", "OREB_TEAM", "DREB_PLAYER", "DREB_TEAM", "TOV_PLAYER", "TOV_TEAM",
           "FOUL_SHOOTING", "FOUL_PERSONAL", "FOUL_OFFENSIVE", "FOUL_TECH", "JUMPBALL", "VIOLATION", "PERIOD_END")
CI = {c: i for i, c in enumerate(CLASSES)}
PHASES = ("LIVE", "REB", "FT", "DEAD")
ORIGINS = ("period_start", "after_made", "after_dreb", "after_oreb", "after_tov", "after_miss", "after_foul", "after_ft_partial", "after_jumpball", "other")
_LIVE = {"FGA_MADE", "FGA_MISSED", "TOV_PLAYER", "TOV_TEAM", "FOUL_SHOOTING", "FOUL_PERSONAL", "FOUL_OFFENSIVE", "FOUL_TECH", "JUMPBALL", "VIOLATION", "PERIOD_END"}
ALLOWED = {"LIVE": _LIVE, "REB": {"OREB_PLAYER", "OREB_TEAM", "DREB_PLAYER", "DREB_TEAM", "FOUL_SHOOTING", "FOUL_PERSONAL", "FOUL_OFFENSIVE", "FOUL_TECH", "TOV_PLAYER", "TOV_TEAM", "JUMPBALL", "VIOLATION", "PERIOD_END"},
           "FT": {"FT_MADE", "FT_MISSED", "OREB_TEAM", "DREB_TEAM", "FOUL_SHOOTING", "FOUL_PERSONAL", "FOUL_OFFENSIVE", "FOUL_TECH", "TOV_PLAYER", "TOV_TEAM", "VIOLATION"},
           "DEAD": _LIVE | {"FT_MADE", "FT_MISSED"}}
MASK = {ph: np.array([1.0 if c in ALLOWED[ph] and c != "PERIOD_END" else 0.0 for c in CLASSES]) for ph in PHASES}
EDGES = (0.0, 0.5, 2.5, 4.5, 6.5, 9.5, 12.5, 16.5, 20.5, 24.5, 35.5, 1e9)   # bin b covers (EDGES[b], EDGES[b+1]]; bin 0 = same clock (Δ = 0)
NB = len(EDGES) - 1
MID = np.array([0.0, 1.5, 3.5, 5.5, 8.0, 11.0, 14.5, 18.5, 22.5, 30.0, 45.0])
ALPHA = 30.0
TEAM_BETA = 400.0
LEVELS = ("phase", "origin", "sc", "clock", "full")
KEYLEN = (1, 2, 3, 4, 6)


def _cls(e: dict) -> str | None:
    at = e["action_type"]
    if at in ("2pt", "3pt"):
        return "FGA_MADE" if e["shot_result"] == "Made" else "FGA_MISSED"
    if at == "freethrow":
        return "FT_MADE" if e["shot_result"] == "Made" else "FT_MISSED"
    if at == "rebound":
        team_reb = e["pid"] in (None, 0)
        return ("OREB" if e["sub_type"] == "offensive" else "DREB") + ("_TEAM" if team_reb else "_PLAYER")
    if at == "turnover":
        return "TOV_TEAM" if e["pid"] in (None, 0) else "TOV_PLAYER"
    if at == "foul":
        ft = QT.foul_type(e["sub_type"], e["descriptor"])
        return {"shooting": "FOUL_SHOOTING", "non_shooting_personal": "FOUL_PERSONAL", "offensive": "FOUL_OFFENSIVE", "technical": "FOUL_TECH"}.get(ft, "FOUL_PERSONAL")
    if at == "jumpball":
        return "JUMPBALL"
    if at == "violation":
        return "VIOLATION"
    if at == "period" and (e["sub_type"] or "") == "end":
        return "PERIOD_END"
    return None


def _ft_index(sub: str | None) -> tuple[int, int] | None:
    try:
        a, b = (sub or "").split(" of ")
        return int(a), int(b)
    except ValueError:
        return None


def _bin(d: float) -> int:
    for b in range(NB):
        if d <= EDGES[b + 1]:
            return b
    return NB - 1


def _sc_b(s: float) -> int:
    return 0 if s < 5 else 1 if s < 10 else 2 if s < 15 else 3 if s < 20 else 4


def _clock_b(rem: float) -> int:
    return 0 if rem >= 180 else 1 if rem >= 60 else 2 if rem >= 24 else 3


def _margin_b(m: int) -> int:
    return 0 if m <= -10 else 1 if m <= -4 else 2 if m <= 3 else 3 if m <= 9 else 4


_SQL = """SELECT e.gid, g.date, g.season, g.home, g.away, e.order_number, e.action_number, e.clock_s, e.team, e.pid, e.action_type, e.sub_type, e.descriptor, e.shot_result,
                 e.score_home, e.score_away, e.possession, e.time_actual
          FROM events e JOIN games g USING (gid) LEFT JOIN game_quality q ON q.gid = g.gid
          WHERE g.final AND g.stype = ? AND g.season IN (SELECT UNNEST(?::VARCHAR[])) AND e.period = 2 {gfilter}
            AND NOT coalesce(q.quarantined, FALSE)
          ORDER BY g.date, e.gid, e.elapsed_s, e.order_number, e.action_number"""


def transitions(seasons: list[str], stype: str = "regular", gids: list[str] | None = None) -> tuple[list[dict], dict]:
    """Per game, run the phase state machine over the Q2 play events and emit one transition record per play event
    (state before the event, the event class, Δ game clock, Δ wall clock, censoring). Returns (records, audit)."""
    gf = "AND e.gid IN (SELECT UNNEST(?::VARCHAR[]))" if gids else ""
    rows = db.q(_SQL.format(gfilter=gf), [stype, list(seasons)] + ([list(gids)] if gids else []))
    out = []; audit = Counter(); anomalies = Counter()
    by: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by[r["gid"]].append(r)
    for gid, evs in by.items():
        home, away = evs[0]["home"], evs[0]["away"]
        phase, origin = "LIVE", "period_start"
        t_prev = 720.0; wall_prev = None
        off = None; off_since = 720.0
        sh = evs[0]["score_home"] or 0; sa = evs[0]["score_away"] or 0
        team_fouls = {home: 0, away: 0}
        ft_left = 0
        for e in evs:
            c = _cls(e)
            if e["possession"] and e["possession"] != off and c is None:
                pass
            if c is None:
                audit["non_play_events"] += 1
                continue
            clock = float(e["clock_s"] if e["clock_s"] is not None else t_prev)
            d = max(0.0, t_prev - clock)
            if off is None:
                off = e["possession"] or e["team"] or home
                off_since = t_prev
            sc = off_since - t_prev
            margin = (sh - sa) if off == home else (sa - sh)
            defn = away if off == home else home
            rec = {"gid": gid, "date": str(e["date"]), "season": e["season"], "off": off, "phase": phase, "origin": origin, "sc": _sc_b(max(0.0, sc)), "clock": _clock_b(t_prev), "margin": _margin_b(margin),
                   "bonus": 1 if team_fouls.get(defn, 0) >= 5 else 0, "rem": t_prev, "cls": c, "dt": d if c != "PERIOD_END" else t_prev, "bin": _bin(d if c != "PERIOD_END" else t_prev), "censored": c == "PERIOD_END"}
            if e["time_actual"] and wall_prev:
                try:
                    rec["dt_wall"] = (dt.datetime.fromisoformat(e["time_actual"].replace("Z", "+00:00")) - wall_prev).total_seconds()
                except ValueError:
                    pass
            if e["time_actual"]:
                try:
                    wall_prev = dt.datetime.fromisoformat(e["time_actual"].replace("Z", "+00:00"))
                except ValueError:
                    pass
            rec["anomaly"] = c not in ALLOWED[phase]
            if rec["anomaly"]:
                anomalies[f"{phase}->{c}"] += 1
            out.append(rec); audit["play_events"] += 1
            # ---- state update (deterministic rules, observable at the event)
            t_prev = clock
            if e["score_home"] is not None:
                sh, sa = e["score_home"], e["score_away"]
            actor = e["team"]
            new_off = off
            if c == "FGA_MADE":
                phase, origin = "LIVE", "after_made"; new_off = defn if actor == off else off
            elif c == "FGA_MISSED":
                phase, origin = "REB", "after_miss"
            elif c in ("FT_MADE", "FT_MISSED"):
                idx = _ft_index(e["sub_type"]); tech = "technical" in ((e["descriptor"] or "") + (e["sub_type"] or "")).lower()
                if idx and idx[0] < idx[1]:
                    phase, origin = "FT", "after_ft_partial"
                elif tech:
                    phase, origin = "LIVE", "other"
                elif c == "FT_MADE":
                    phase, origin = "LIVE", "after_made"; new_off = defn if actor == off else (away if actor == home else home)
                else:
                    phase, origin = "REB", "after_miss"
            elif c in ("OREB_TEAM", "DREB_TEAM") and phase == "FT":
                pass                          # placeholder rebound between free throws: the trip continues
            elif c in ("OREB_PLAYER", "OREB_TEAM"):
                phase, origin = "LIVE", "after_oreb"; new_off = actor or off
            elif c in ("DREB_PLAYER", "DREB_TEAM"):
                phase, origin = "LIVE", "after_dreb"; new_off = actor or defn
            elif c in ("TOV_PLAYER", "TOV_TEAM"):
                phase, origin = "LIVE", "after_tov"; new_off = (away if actor == home else home) if actor else defn
            elif c == "FOUL_SHOOTING":
                phase, origin = "FT", "after_foul"
                if actor in team_fouls:
                    team_fouls[actor] += 1
            elif c in ("FOUL_PERSONAL", "FOUL_OFFENSIVE", "FOUL_TECH"):
                phase, origin = "DEAD", "after_foul"
                if c == "FOUL_PERSONAL" and actor in team_fouls:
                    team_fouls[actor] += 1
            elif c == "JUMPBALL":
                phase, origin = "LIVE", "after_jumpball"; new_off = e["possession"] or off
            elif c == "VIOLATION":
                phase, origin = "DEAD", "other"
            elif c == "PERIOD_END":
                break
            if e["possession"] and c in ("JUMPBALL", "VIOLATION", "FOUL_OFFENSIVE", "TOV_PLAYER", "TOV_TEAM", "DREB_PLAYER", "DREB_TEAM", "OREB_PLAYER", "OREB_TEAM"):
                new_off = e["possession"]
            if new_off != off:
                off = new_off; off_since = clock
            elif c in ("OREB_PLAYER", "OREB_TEAM"):
                off_since = clock            # offensive rebound resets the shot-clock proxy (14 s rule approximated as a reset)
    audit["games"] = len(by); audit["anomalies"] = sum(anomalies.values())
    return out, {"counts": dict(audit), "anomalies": dict(anomalies.most_common(20)), "anomaly_rate": (sum(anomalies.values()) / max(1, audit["play_events"]))}


# ------------------------------------------------------------------ fitting
def _keys(r: dict) -> tuple:
    p = PHASES.index(r["phase"]); o = ORIGINS.index(r["origin"]) if r["origin"] in ORIGINS else ORIGINS.index("other")
    return (p,), (p, o), (p, o, r["sc"]), (p, o, r["sc"], r["clock"]), (p, o, r["sc"], r["clock"], r["margin"], r["bonus"])


def select(train_recs: list[dict], val_season: str, depths=(2, 3, 4, 5), alphas=(10.0, 30.0, 100.0), max_val: int = 25000) -> dict:
    """Choose backoff depth and α on the LAST training season (fit on the earlier training seasons, score the last one)
    — never on the test season. Returns the grid and the choice."""
    fit_part = [r for r in train_recs if r["season"] != val_season]; val = [r for r in train_recs if r["season"] == val_season][:max_val]
    grid = []
    if not fit_part or not val:
        return {"choice": {"depth": len(LEVELS), "alpha": ALPHA}, "grid": [], "note": "no validation split available"}
    for d in depths:
        for a in alphas:
            k = Kernel(levels=LEVELS[:d], alpha=a).fit(fit_part)
            sc = score(k, val)
            grid.append({"depth": d, "alpha": a, "joint_logscore": sc["joint_logscore"]["mean"], "class_logloss": sc["class_logloss"]["mean"], "timing_crps_s": sc["timing_crps_s"]["mean"]})
    best = min(grid, key=lambda g: g["joint_logscore"])
    return {"choice": {"depth": best["depth"], "alpha": best["alpha"]}, "grid": grid, "validation_season": val_season}


class Kernel:
    def __init__(self, levels: tuple[str, ...] = LEVELS, alpha: float = ALPHA):
        self.levels, self.alpha = levels, alpha
        self.tables: list[dict] = []
        self.meta: dict = {"version": KERNEL_VERSION}

    def fit(self, recs: list[dict], meta: dict | None = None) -> "Kernel":
        use = [r for r in recs if not r["anomaly"]]
        nlev = len(self.levels)
        K = [defaultdict(lambda: np.zeros((NB, len(CLASSES)))) for _ in range(nlev)]
        N = [defaultdict(lambda: np.zeros(NB)) for _ in range(nlev)]
        for r in use:
            ks = _keys(r)[:nlev] if nlev == len(LEVELS) else tuple(_keys(r)[i] for i in range(nlev))
            b = r["bin"]
            for L in range(nlev):
                n = N[L][ks[L]]
                if r["censored"]:
                    # at risk in every bin strictly before the censoring bin; partially in the censoring bin (counted as at risk, no event)
                    n[:b + 1] += 1.0
                else:
                    n[:b + 1] += 1.0
                    K[L][ks[L]][b, CI[r["cls"]]] += 1.0
        tables = []
        for L in range(nlev):
            T = {}
            for k, n in N[L].items():
                ph = PHASES[k[0]]
                prior = tables[L - 1].get(k[:KEYLEN[L - 1]]) if L > 0 else None
                kk = K[L][k] * MASK[ph][None, :]
                if prior is None:
                    h = (kk + 0.5 * MASK[ph][None, :] / MASK[ph].sum()) / (n[:, None] + 1.0)
                else:
                    h = (kk + self.alpha * prior) / (n[:, None] + self.alpha)
                T[k] = h
            tables.append(T)
        self.tables = tables
        self.meta.update(meta or {}, n_transitions=len(use), n_strata=[len(t) for t in tables], alpha=self.alpha, levels=list(self.levels),
                         fingerprint=hashlib.sha1(json.dumps({str(k): v.round(6).tolist() for k, v in list(tables[0].items())}, sort_keys=True).encode()).hexdigest()[:16])
        return self

    def hazards(self, r: dict, depth: int | None = None) -> np.ndarray:
        ks = _keys(r)
        depth = len(self.tables) if depth is None else depth
        h = None
        for L in range(depth):
            t = self.tables[L].get(ks[L])
            if t is None:
                break
            h = t
        if h is None:
            ph = r["phase"]; h = np.tile(MASK[ph] / MASK[ph].sum() * 0.1, (NB, 1))
        return h

    def joint(self, r: dict, team_factor: np.ndarray | None = None, depth: int | None = None) -> tuple[np.ndarray, float]:
        """(P[b, c] over bins inside the remaining clock, P(PERIOD_END)). Sums to one."""
        h = self.hazards(r, depth).copy()
        if team_factor is not None:
            h = h * team_factor[None, :]
            tot = h.sum(1)
            over = tot > 0.999
            if over.any():
                h[over] = h[over] / tot[over, None] * 0.999
        rem = r["rem"]
        P = np.zeros((NB, len(CLASSES))); surv = 1.0
        for b in range(NB):
            lo, hi = EDGES[b], EDGES[b + 1]
            if lo >= rem and b > 0:
                break
            frac = 1.0 if hi <= rem or b == 0 else max(0.0, (rem - lo) / (hi - lo))
            hb = h[b] * frac
            P[b] = surv * hb
            surv *= max(0.0, 1.0 - hb.sum())
        return P, surv


def score(model: Kernel, recs: list[dict], team_online: bool = False, depth: int | None = None, base_for_team: Kernel | None = None) -> dict:
    """Held-out scoring in chronological order. team_online: multiplicative per-(offence, class) factor
    θ = (obs + β)/(exp + β) accumulated from the team's EARLIER test games only (updated after each game)."""
    ll_joint = []; ll_cls = []; brier = []; crps = []; mae = []; pit = []; rel = defaultdict(lambda: [0, 0.0, 0.0])
    obs = defaultdict(lambda: np.zeros(len(CLASSES))); exp_ = defaultdict(lambda: np.zeros(len(CLASSES)))
    pending = defaultdict(list); cur_gid = None
    rng = np.random.default_rng(0)
    for r in recs:
        if r["anomaly"]:
            continue
        if r["gid"] != cur_gid:
            for (t, o, e) in pending.pop("_", []):
                obs[t] += o; exp_[t] += e
            cur_gid = r["gid"]
        tf = None
        if team_online:
            t = r["off"]
            tf = (obs[t] + TEAM_BETA * 0.0 + 1e-9 + TEAM_BETA) / (exp_[t] + TEAM_BETA)
        P, pend = model.joint(r, tf, depth)
        pc = P.sum(0); pc[CI["PERIOD_END"]] += pend
        c = CI[r["cls"]]
        if r["cls"] == "PERIOD_END":
            pj = pend
        else:
            pj = P[r["bin"], c]
        ll_joint.append({"gid": r["gid"], "v": -math.log(max(pj, 1e-12))}); ll_cls.append({"gid": r["gid"], "v": -math.log(max(pc[c], 1e-12))})
        onehot = np.zeros(len(CLASSES)); onehot[c] = 1.0
        brier.append({"gid": r["gid"], "v": float(((pc - onehot) ** 2).sum())})
        # timing given the class (non-terminal events)
        if r["cls"] != "PERIOD_END":
            col = P[:, c]; tot = col.sum()
            if tot > 0:
                pd_ = col / tot; cdf = np.cumsum(pd_)
                crps.append({"gid": r["gid"], "v": float(sum(((cdf[b] - (1.0 if r["bin"] <= b else 0.0)) ** 2) * (min(EDGES[b + 1], 60.0) - EDGES[b]) for b in range(NB - 1)))})
                med = MID[int(np.searchsorted(cdf, 0.5))]
                mae.append({"gid": r["gid"], "v": abs(med - r["dt"])})
                lo = cdf[r["bin"] - 1] if r["bin"] > 0 else 0.0
                pit.append(lo + rng.random() * pd_[r["bin"]])
        pb = min(9, int(pc[CI["FGA_MADE"]] * 10)); cell = rel[pb]; cell[0] += 1; cell[1] += pc[CI["FGA_MADE"]]; cell[2] += 1.0 if r["cls"] == "FGA_MADE" else 0.0
        if team_online:
            pending["_"].append((r["off"], onehot, pc))
    def b(rows):
        if not rows:
            return None
        bb = S.cluster_bootstrap(rows, "gid", lambda rs: float(np.mean([x["v"] for x in rs])), n_boot=120)
        return {"mean": bb["point"], "lo": bb["lo"], "hi": bb["hi"], "n": len(rows)}
    return {"joint_logscore": b(ll_joint), "class_logloss": b(ll_cls), "class_brier": b(brier), "timing_crps_s": b(crps), "timing_mae_median_s": b(mae),
            "timing_pit_hist": np.histogram(pit, bins=10, range=(0, 1))[0].tolist() if pit else None,
            "reliability_p_fga_made": [{"bucket": f"{k / 10:.1f}", "n": v[0], "mean_p": v[1] / v[0], "obs": v[2] / v[0]} for k, v in sorted(rel.items()) if v[0] >= 50],
            "_joint_rows": ll_joint}


class Independent:
    """Baseline: class and timing independent given the phase: P(c|phase)·P(bin|phase), truncated at the quarter end."""

    def fit(self, recs):
        self.pc = defaultdict(lambda: np.zeros(len(CLASSES))); self.pb = defaultdict(lambda: np.zeros(NB))
        for r in recs:
            if r["anomaly"] or r["censored"]:
                continue
            self.pc[r["phase"]][CI[r["cls"]]] += 1; self.pb[r["phase"]][r["bin"]] += 1
        self.pend = Counter(r["phase"] for r in recs if r["censored"]); self.tot = Counter(r["phase"] for r in recs if not r["anomaly"])
        return self

    def joint(self, r, tf=None, depth=None):
        ph = r["phase"]; pc = (self.pc[ph] + 0.5 * MASK[ph]) / (self.pc[ph].sum() + 0.5 * MASK[ph].sum()); pb = (self.pb[ph] + 0.5) / (self.pb[ph].sum() + 0.5 * NB)
        inside = np.array([1.0 if (EDGES[b] < r["rem"] or b == 0) else 0.0 for b in range(NB)])
        pb_in = pb * inside; mass_in = pb_in.sum()
        pend = 1.0 - mass_in if mass_in < 1 else 0.0
        P = pb_in[:, None] * pc[None, :]
        return P, pend


def run(test_seasons: list[str], n_train: int = 3, test_games: int = 300, stype: str = "regular", persist: bool = True, progress=None) -> dict:
    res = {"version": KERNEL_VERSION, "seasons": {}, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "edges_s": list(EDGES[:-1]), "classes": list(CLASSES), "allowed": {k: sorted(v) for k, v in ALLOWED.items()}}
    all_seasons = [r["season"] for r in db.q("SELECT DISTINCT season FROM games WHERE stype = ? ORDER BY season", [stype])]
    for S_ in test_seasons:
        prior = [s for s in all_seasons if s < S_][-n_train:]
        if not prior:
            res["seasons"][S_] = {"unsupported": True, "reason": "no earlier season to train on"}
            continue
        if progress:
            progress(f"kernel {S_}: loading train {prior}")
        tr, aud_tr = transitions(prior, stype)
        gids = [r["gid"] for r in db.q("""SELECT g.gid FROM games g LEFT JOIN game_quality q USING (gid) WHERE g.season = ? AND g.stype = ? AND g.final AND NOT coalesce(q.quarantined, FALSE) ORDER BY g.date, g.gid""", [S_, stype])]
        step = max(1, len(gids) // test_games); test_gids = gids[::step][:test_games]
        te, aud_te = transitions([S_], stype, test_gids)
        if progress:
            progress(f"kernel {S_}: fitting on {len(tr)} transitions, scoring {len(te)}")
        sel = select(tr, prior[-1]) if len(prior) >= 2 else {"choice": {"depth": len(LEVELS), "alpha": ALPHA}, "grid": [], "note": "single training season: default configuration"}
        ch = sel["choice"]
        models = {"league_phase": Kernel(levels=LEVELS[:1]).fit(tr), "league_phase_origin": Kernel(levels=LEVELS[:2]).fit(tr), "full_backoff": Kernel().fit(tr, {"train_seasons": prior}),
                  "selected": Kernel(levels=LEVELS[:ch["depth"]], alpha=ch["alpha"]).fit(tr, {"train_seasons": prior, "selection": ch})}
        prev = Kernel().fit([r for r in tr if r["season"] == prior[-1]])
        indep = Independent().fit(tr)
        scores = {"independent_phase": score(indep, te), "league_phase": score(models["league_phase"], te), "league_phase_origin": score(models["league_phase_origin"], te),
                  "previous_season_full": score(prev, te), "full_backoff": score(models["full_backoff"], te), "full_backoff_team_online": score(models["full_backoff"], te, team_online=True),
                  "selected": score(models["selected"], te)}
        deltas = {}
        base_rows = {r["gid"]: [] for r in scores["league_phase"]["_joint_rows"]}
        for name in ("selected", "full_backoff", "full_backoff_team_online", "independent_phase", "previous_season_full", "league_phase_origin"):
            a = scores[name]["_joint_rows"]; bse = scores["league_phase"]["_joint_rows"]
            rows = [{"gid": x["gid"], "d": x["v"] - y["v"]} for x, y in zip(a, bse)]
            bb = S.cluster_bootstrap(rows, "gid", lambda rs: float(np.mean([z["d"] for z in rs])), n_boot=120)
            deltas[name] = {"mean": bb["point"], "lo": bb["lo"], "hi": bb["hi"], "better": bb["hi"] < 0}
        for v in scores.values():
            v.pop("_joint_rows", None)
        wall = wall_clock_summary(te)
        res["seasons"][S_] = {"train_seasons": prior, "n_train": len(tr), "n_test": len(te), "test_games": len(test_gids), "audit_train": aud_tr, "audit_test": aud_te, "scores": scores, "joint_delta_vs_league_phase": deltas,
                              "fit_meta": models["full_backoff"].meta, "selection": sel, "wall_clock": wall, "durations": duration_models(tr, te)}
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "event_kernel.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def wall_clock_summary(recs: list[dict]) -> dict:
    """Wall-clock seconds between consecutive play events by the class that ENDS the gap (stoppage structure; descriptive)."""
    by = defaultdict(list)
    for r in recs:
        w = r.get("dt_wall")
        if w is not None and 0 <= w < 900:
            by[r["cls"]].append(w)
    return {c: {"n": len(v), "median_wall_s": float(np.median(v)), "p90_wall_s": float(np.quantile(v, 0.9)), "median_game_clock_s": float(np.median([r["dt"] for r in recs if r["cls"] == c and r.get("dt_wall") is not None])) if v else None}
            for c, v in by.items() if len(v) >= 30}


# ------------------------------------------------------------------ derived durations (possession, time to score)
DUR_EDGES = (0, 3, 6, 9, 12, 15, 18, 21, 24, 30, 40, 1e9)


def _episodes(recs: list[dict]) -> tuple[list[dict], list[dict]]:
    """From transition records: possession episodes (start at a change of offence or period start; duration until the
    next change; censored at the quarter end) and team scoring interarrivals (censored at the quarter end)."""
    poss = []; scoring = []
    by = defaultdict(list)
    for r in recs:
        by[r["gid"]].append(r)
    for gid, rs in by.items():
        start = 720.0; off = rs[0]["off"]; origin = rs[0]["origin"]; clock_b = rs[0]["clock"]; margin = rs[0]["margin"]
        last_score = {}
        t = 720.0
        for r in rs:
            t_event = r["rem"] - (r["dt"] if not r["censored"] else r["rem"])
            if r["off"] != off:
                poss.append({"gid": gid, "date": r["date"], "origin": origin, "clock": clock_b, "margin": margin, "dur": max(0.0, start - r["rem"]), "censored": False, "off": off})
                start = r["rem"]; off = r["off"]; origin = r["origin"]; clock_b = r["clock"]; margin = r["margin"]
            if r["cls"] in ("FGA_MADE", "FT_MADE"):
                tm = r["off"]
                prev = last_score.get(tm, 720.0)
                scoring.append({"gid": gid, "team": tm, "gap": max(0.0, prev - t_event), "censored": False, "clock": r["clock"]})
                last_score[tm] = t_event
            if r["censored"]:
                poss.append({"gid": gid, "date": r["date"], "origin": origin, "clock": clock_b, "margin": margin, "dur": start, "censored": True, "off": off})
                for tm, prev in last_score.items():
                    scoring.append({"gid": gid, "team": tm, "gap": prev, "censored": True, "clock": 3})
    return poss, scoring


def _lifetable(rows: list[dict], key, field: str, edges=DUR_EDGES, alpha: float = 50.0) -> dict:
    nb = len(edges) - 1
    def b_of(x):
        for i in range(nb):
            if x < edges[i + 1]:
                return i
        return nb - 1
    tabs = {}
    pool_k = np.zeros(nb); pool_n = np.zeros(nb)
    per = defaultdict(lambda: [np.zeros(nb), np.zeros(nb)])
    for r in rows:
        b = b_of(r[field]); k = key(r)
        per[k][1][:b + 1] += 1; pool_n[:b + 1] += 1
        if not r["censored"]:
            per[k][0][b] += 1; pool_k[b] += 1
    pool_h = (pool_k + 0.5) / (pool_n + 1.0)
    for k, (kk, nn) in per.items():
        tabs[k] = (kk + alpha * pool_h) / (nn + alpha)
    return {"pool": pool_h, "tabs": tabs, "edges": edges, "b_of": b_of}


def _score_lifetable(m: dict, rows: list[dict], key, field: str) -> dict:
    nb = len(m["edges"]) - 1
    ll = []; mae = []; cov = []
    for r in rows:
        h = m["tabs"].get(key(r), m["pool"]); s_ = np.cumprod(np.concatenate([[1.0], 1 - h[:-1]])); pmf = s_ * h; pmf[-1] = s_[-1]
        b = m["b_of"](r[field])
        if r["censored"]:
            continue
        ll.append({"gid": r["gid"], "v": -math.log(max(pmf[b], 1e-12))})
        cdf = np.cumsum(pmf); mid = [(m["edges"][i] + min(m["edges"][i + 1], 60)) / 2 for i in range(nb)]
        mae.append({"gid": r["gid"], "v": abs(mid[int(np.searchsorted(cdf, 0.5))] - r[field])})
        lo_b = int(np.searchsorted(cdf, 0.1)); hi_b = int(np.searchsorted(cdf, 0.9))
        cov.append(1.0 if lo_b <= b <= hi_b else 0.0)
    def bb(rs):
        x = S.cluster_bootstrap(rs, "gid", lambda q: float(np.mean([z["v"] for z in q])), n_boot=100) if rs else None
        return {"mean": x["point"], "lo": x["lo"], "hi": x["hi"], "n": len(rs)} if x else None
    return {"logloss": bb(ll), "mae_median_s": bb(mae), "cov80_bins": float(np.mean(cov)) if cov else None}


def duration_models(train: list[dict], test: list[dict]) -> dict:
    """Possession duration and team time-between-scores: life tables (censored at the quarter end) conditional on
    origin × Q2 clock × margin (possessions) / clock (scoring), shrunk to the pooled table; scored vs the pooled table."""
    p_tr, s_tr = _episodes(train); p_te, s_te = _episodes(test)
    full = lambda r: (r["origin"], r["clock"], r["margin"]); orig = lambda r: (r["origin"],); pool = lambda r: ("all",)
    out = {"possession_duration": {}, "time_between_team_scores": {}}
    for name, key in (("pooled", pool), ("origin", orig), ("origin_clock_margin", full)):
        m = _lifetable(p_tr, key, "dur"); out["possession_duration"][name] = _score_lifetable(m, p_te, key, "dur")
    sk_full = lambda r: (r["clock"],)
    for name, key in (("pooled", pool), ("clock", sk_full)):
        m = _lifetable(s_tr, key, "gap", edges=(0, 10, 20, 30, 45, 60, 90, 120, 180, 1e9)); out["time_between_team_scores"][name] = _score_lifetable(m, s_te, key, "gap")
    out["n"] = {"possessions_train": len(p_tr), "possessions_test": len(p_te), "scoring_gaps_test": len(s_te)}
    return out


_CACHE: dict = {}


def kernel_for(season: str, stype: str = "regular", n_train: int = 3) -> Kernel | None:
    """The kernel trained on the n_train seasons before `season` (every training game ended before any game of `season`)."""
    key = (season, stype, n_train)
    if key in _CACHE:
        return _CACHE[key]
    all_seasons = [r["season"] for r in db.q("SELECT DISTINCT season FROM games WHERE stype = ? ORDER BY season", [stype])]
    prior = [s for s in all_seasons if s < season][-n_train:]
    if not prior:
        _CACHE[key] = None
        return None
    tr, _ = transitions(prior, stype)
    k = Kernel().fit(tr, {"train_seasons": prior, "train_through": prior[-1]})
    _CACHE[key] = k
    return k


def state_distribution(kern: Kernel, state: dict, top: int = 25) -> dict:
    """Typed contract for one state: the joint P(class, bin) table (sparse, top entries), class marginals, timing
    quantiles, P(PERIOD_END), normalisation check."""
    P, pend = kern.joint(state)
    pc = P.sum(0); pc[CI["PERIOD_END"]] += pend
    flat = [(CLASSES[c], b, float(P[b, c])) for b in range(NB) for c in range(len(CLASSES)) if P[b, c] > 0]
    flat.sort(key=lambda x: -x[2])
    tot_time = P.sum(1)
    cdf = np.cumsum(tot_time) / max(tot_time.sum(), 1e-12)
    q = {str(p): float(MID[int(np.searchsorted(cdf, p))]) for p in (0.1, 0.25, 0.5, 0.75, 0.9)}
    return {"schema": KERNEL_VERSION, "state": {k: state[k] for k in ("phase", "origin", "sc", "clock", "margin", "bonus", "rem")}, "class_marginal": {c: float(pc[i]) for i, c in enumerate(CLASSES) if pc[i] > 0},
            "p_period_end": float(pend), "joint_top": [{"class": c, "bin": b, "dt_range_s": [EDGES[b], EDGES[b + 1] if b < NB - 1 else None], "p": p} for c, b, p in flat[:top]],
            "elapsed_quantiles_s": q, "normalisation": float(P.sum() + pend), "train_seasons": kern.meta.get("train_seasons"), "fingerprint": kern.meta.get("fingerprint"),
            "sampling": "draw the bin from the survival chain (bin b with prob Σ_c P[b,c]; PERIOD_END with p_period_end), then the class within the bin ∝ P[b,·]; then participants / subtype / result from the bundle chain (shooter → zone → make; turnover type; foul type); then apply the phase rules",
            "exhaustive": True, "conditional_on": ["phase", "origin", "shot-clock proxy", "Q2 remaining", "offence margin band", "bonus"]}


def latest() -> dict | None:
    p = OUT / "event_kernel.json"
    return json.loads(p.read_text()) if p.exists() else None
