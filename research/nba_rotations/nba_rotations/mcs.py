"""Monte Carlo game simulator: possession-level, transparent, stdlib only.

RESEARCH, and UNCALIBRATED unless `calibration.json` (written by tools/backtest.py) is present. The page shows the
backtest result next to every number.

Model, per simulated game:

1. Points per possession for each team: league ppp x (team ORtg / league) x (opponent DRtg / league), plus half
   the home-court edge each way, plus an availability shift: when players are out, their expected minutes go to
   teammates and the team net rating moves by beta * sum(change in minutes share x player on-off).
2. Possessions: both teams get the same count, Normal(game pace x minutes left / 48, pace_sd), game pace =
   pace_home x pace_away / league pace.
3. A game-level strength effect per team, delta ~ Normal(0, tau) on ppp. When the game is live this is the
   posterior given the points scored so far (normal-normal update with per-possession variance s2).
4. Each possession scores 0 / 1 / 2 / 3 from a fixed league shape (p1 fixed, p2 and p3 scaled to hit the mean).
   The deviation of the margin from its expected path reverts by kappa per possession (garbage time, effort);
   without it independent possessions overstate the spread of margins.
5. Tied after regulation: 5-minute overtimes until it is not.
6. Player minutes: minutes so far + expected remaining minutes (rotation heat strip for the minutes left, scaled
   to five players on court), times lognormal noise, with starters' late minutes cut in blowouts. Player points:
   the team's simulated points shared by minutes x points-per-minute, drawn as 2 x Poisson + 3 x Poisson +
   Poisson (shot mix 55 / 30 / 15 % of points), plus points so far.

Outputs: home win probability, margin / total quantiles and histograms, P(cover) / P(over) at given lines,
player minutes and points quantiles.
"""
from __future__ import annotations

import json
import math
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import core
from .profiles import heat_minutes

P1, P2, P3 = 0.04, 0.335, 0.13      # league possession-outcome shape (0 = the rest)
MIX = (0.55, 0.30, 0.15)            # share of a player's points from 2s, 3s, free throws


@dataclass
class Params:
    hca: float = 2.5          # home edge, points per game
    tau: float = 0.035        # sd of a team's game-level ppp effect
    kappa: float = 0.0        # per-possession reversion of the margin's deviation from its expected path
    beta: float = 0.5         # weight of player on-off in the availability shift
    pace_sd: float = 4.0      # possessions per 48
    s2: float = 1.3           # per-possession points variance (live posterior)
    min_sd: float = 0.18      # lognormal sd of player minutes
    calibrated: bool = False
    source: str = "defaults (uncalibrated)"

    @classmethod
    def load(cls, data: Path = core.DATA) -> "Params":
        d = core.read_json(data / "calibration.json")
        if not d:
            return cls()
        known = {k: v for k, v in (d.get("params") or {}).items() if k in cls.__dataclass_fields__}
        return cls(**known, calibrated=bool(d.get("validated")), source=d.get("source", "calibration.json"))


@dataclass
class PlayerIn:
    pid: str
    name: str
    exp_min: float               # expected minutes this game (outs redistributed)
    full_min: float = 0.0        # expected minutes at full strength (for the availability shift)
    ppm: float = 0.46
    onoff: float = 0.0
    heat: list | None = None
    starter: bool = False
    out: bool = False
    played_min: float = 0.0      # live: minutes so far
    pts: int = 0                 # live: points so far
    pf: int = 0                  # live: fouls
    oncourt: bool = False


@dataclass
class TeamIn:
    tri: str
    ortg: float
    drtg: float
    pace: float
    players: list = field(default_factory=list)


@dataclass
class LiveIn:
    elapsed_s: float
    home_pts: int
    away_pts: int
    period: int = 0


def _poisson(lam: float, rnd) -> int:
    if lam <= 0:
        return 0
    if lam > 30:
        return max(0, int(round(rnd.gauss(lam, math.sqrt(lam)))))
    L, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rnd.random()
        if p <= L:
            return k
        k += 1


def _q(xs: list, qs=(0.05, 0.25, 0.5, 0.75, 0.95)) -> list:
    s = sorted(xs)
    n = len(s)
    return [s[min(n - 1, int(q * n))] for q in qs]


def team_ppp(home: TeamIn, away: TeamIn, lg: dict, p: Params) -> tuple[float, float, dict]:
    """Expected points per possession for home and away, and the parts that went into it."""
    lr = lg["ppp"] * 100
    base_h = lg["ppp"] * (home.ortg / lr) * (away.drtg / lr)
    base_a = lg["ppp"] * (away.ortg / lr) * (home.drtg / lr)
    avail = {}
    for t in (home, away):
        d = sum((pl.exp_min - pl.full_min) / 48 * pl.onoff for pl in t.players)   # net per 100 possessions
        avail[t.tri] = p.beta * d                       # converted to points per game below
    pace = home.pace * away.pace / lg["pace"]
    avail = {k: v * pace / 100 for k, v in avail.items()}   # net per 100 -> points per game
    # points per game -> ppp: split half to own offense, half to opponent's
    sh = (avail[home.tri] - avail[away.tri]) / 2 / pace
    hca = p.hca / 2 / pace
    ph, pa = base_h + sh + hca, base_a - sh - hca
    return ph, pa, {"base_h": round(base_h, 4), "base_a": round(base_a, 4), "avail_net48": {k: round(v, 2) for k, v in avail.items()},
                    "hca_ppp": round(hca, 4), "pace": round(pace, 2)}


def simulate(home: TeamIn, away: TeamIn, lg: dict, p: Params, live: LiveIn | None = None, n: int = 4000,
             lines: dict | None = None, seed: int | None = None, players: bool = True, raw: bool = False) -> dict:
    rnd = random.Random(seed)
    ph, pa, parts = team_ppp(home, away, lg, p)
    pace = parts["pace"]
    el = live.elapsed_s if live else 0.0
    sh0, sa0 = (live.home_pts, live.away_pts) if live else (0, 0)
    reg_left = max(0.0, 2880 - el) / 60
    # live: posterior of each team's game effect from the points so far
    th = ta = p.tau
    mh = ma = 0.0
    if live and el > 0 and p.tau > 0:
        n_obs = pace * min(el, 2880) / 60 / 48
        if n_obs > 0:
            prec = n_obs / p.s2 + 1 / p.tau ** 2
            mh = (sh0 - n_obs * ph) / p.s2 / prec
            ma = (sa0 - n_obs * pa) / p.s2 / prec
            th = ta = math.sqrt(1 / prec)
    parts.update(post_h=round(mh, 4), post_a=round(ma, 4), tau_post=round(th, 4))
    margins, totals, hs, as_ = [], [], [], []
    ot_count = 0
    dev_k = p.kappa
    rand = rnd.random
    gauss = rnd.gauss
    for _ in range(n):
        dh, da = gauss(mh, th), gauss(ma, ta)
        uh, ua = max(0.6, ph + dh), max(0.6, pa + da)
        sh, sa = sh0, sa0
        exp_m = 0.0               # expected margin path (no reversion target drift)
        segs = [reg_left] if reg_left > 0 else []
        while True:
            for mins in segs:
                npos = max(0, int(round(gauss(pace * mins / 48, p.pace_sd * math.sqrt(mins / 48)))))
                for _i in range(npos):
                    dev = (sh - sa) - (sh0 - sa0) - exp_m
                    adj = dev_k * dev
                    for side in (0, 1):
                        mu = (uh - adj / 2) if side == 0 else (ua + adj / 2)
                        k = (mu - P1) / (2 * P2 + 3 * P3)
                        c2 = P2 * k
                        c3 = P3 * k
                        r = rand()
                        if r < c3:
                            pts = 3
                        elif r < c3 + c2:
                            pts = 2
                        elif r < c3 + c2 + P1:
                            pts = 1
                        else:
                            pts = 0
                        if side == 0:
                            sh += pts
                        else:
                            sa += pts
                    exp_m += uh - ua
            if sh != sa:
                break
            segs = [5.0]
            ot_count += 1
        margins.append(sh - sa)
        totals.append(sh + sa)
        hs.append(sh)
        as_.append(sa)
    win = sum(m > 0 for m in margins) / n
    out = {
        "n": n, "p_home": round(win, 4), "p_ot": round(ot_count / n, 4),
        "margin_mean": round(sum(margins) / n, 2), "margin_q": _q(margins),
        "total_mean": round(sum(totals) / n, 2), "total_q": _q(totals),
        "home_mean": round(sum(hs) / n, 1), "away_mean": round(sum(as_) / n, 1),
        "ppp_home": round(ph, 4), "ppp_away": round(pa, 4), "parts": parts,
        "margin_hist": _hist(margins, -40, 40, 2), "total_hist": _hist(totals, min(totals) // 5 * 5, max(totals) // 5 * 5 + 5, 5),
        "params": asdict(p),
    }
    if lines:
        sp = lines.get("spread_home")
        if sp is not None:
            out["p_home_cover"] = round(sum(m + sp > 0 for m in margins) / n, 4)
            out["p_push_spread"] = round(sum(m + sp == 0 for m in margins) / n, 4)
            out["spread_home"] = sp
        tl = lines.get("total")
        if tl is not None:
            out["p_over"] = round(sum(t > tl for t in totals) / n, 4)
            out["total_line"] = tl
    if raw:
        out["_margins"], out["_totals"] = margins, totals
    if players:
        out["players"] = _players(home, away, hs, as_, margins, el, sh0, sa0, p, rnd, n)
    return out


def _hist(xs, lo, hi, w):
    lo, hi = int(lo), int(hi)
    bins = [0] * max(1, (hi - lo) // w)
    for x in xs:
        i = int((min(max(x, lo), hi - 1) - lo) // w)
        bins[i] += 1
    n = len(xs) or 1
    return {"lo": lo, "w": w, "p": [round(b / n, 4) for b in bins]}


def remaining_minutes(t: TeamIn, el: float) -> dict:
    """Expected minutes left per player: heat strip over the minutes left (fallback: expected minutes x share of
    the game left), outs and fouled-out players at 0, five on court, a player with 5 fouls at 60 %."""
    from_min = min(48.0, el / 60)
    left = max(0.0, 48 - from_min)
    raw = {}
    for pl in t.players:
        if pl.out or pl.pf >= 6:
            raw[pl.pid] = 0.0
            continue
        h = heat_minutes(pl.heat, from_min) if pl.heat else None
        exp_rest = pl.exp_min * left / 48
        r = exp_rest if h is None else 0.5 * h * (pl.exp_min / pl.full_min if pl.full_min else 1) + 0.5 * exp_rest
        if pl.pf == 5:
            r *= 0.6
        raw[pl.pid] = max(0.0, r)
    s = sum(raw.values())
    f = (5 * left / s) if s > 0 else 0.0
    return {k: v * f for k, v in raw.items()}


def _players(home, away, hs, as_, margins, el, sh0, sa0, p: Params, rnd, n):
    out = {}
    for t, pts_list, sign, base_pts in ((home, hs, 1, sh0), (away, as_, -1, sa0)):
        rem = remaining_minutes(t, el)
        order = sorted(t.players, key=lambda pl: -(pl.exp_min or 0))
        top5 = {pl.pid for pl in order[:5]}
        mins = {pl.pid: [] for pl in t.players}
        ptss = {pl.pid: [] for pl in t.players}
        left = max(0.0, 2880 - el) / 60
        for i in range(n):
            blow = abs(margins[i])
            cut = 0.25 * min(1.0, max(0.0, (blow - 15) / 12)) if left > 6 else 0.0
            m = {}
            moved = 0.0
            for pl in t.players:
                r = rem.get(pl.pid, 0.0)
                if r <= 0:
                    m[pl.pid] = 0.0
                    continue
                r *= math.exp(rnd.gauss(0, p.min_sd) - p.min_sd ** 2 / 2)
                if cut and pl.pid in top5:
                    c = r * cut * min(1.0, 12 / max(left, 1e-9))
                    r -= c
                    moved += c
                m[pl.pid] = r
            bench = [k for k in m if k not in top5 and m[k] > 0]
            bs = sum(m[k] for k in bench)
            for k in bench:
                m[k] += moved * m[k] / bs
            team_rem = max(0, pts_list[i] - base_pts)
            w = {pl.pid: m[pl.pid] * pl.ppm for pl in t.players}
            ws = sum(w.values()) or 1.0
            for pl in t.players:
                lam = team_rem * w[pl.pid] / ws
                draw = 2 * _poisson(lam * MIX[0] / 2, rnd) + 3 * _poisson(lam * MIX[1] / 3, rnd) + _poisson(lam * MIX[2], rnd)
                mins[pl.pid].append(pl.played_min + m[pl.pid])
                ptss[pl.pid].append(pl.pts + draw)
        for pl in t.players:
            if pl.exp_min <= 0 and pl.played_min <= 0:
                continue
            mm, pp = mins[pl.pid], ptss[pl.pid]
            out[pl.pid] = {"team": t.tri, "name": pl.name, "min_mean": round(sum(mm) / n, 1),
                           "min_q": [round(x, 1) for x in _q(mm, (0.1, 0.5, 0.9))],
                           "pts_mean": round(sum(pp) / n, 1), "pts_q": _q(pp, (0.1, 0.5, 0.9))}
    return out


def normal_cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def save_calibration(d: dict, data: Path = core.DATA) -> None:
    core.write_json(data / "calibration.json", d, indent=1)


def dumps(x) -> str:
    return json.dumps(x)
