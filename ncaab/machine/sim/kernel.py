"""Vectorised possession-segment Monte Carlo for NCAA men's basketball (spec 4.3), driven by the tables of `sim.fit`.

One step = one live-ball SEGMENT of one offence: draw elapsed game clock from the state's censored-KM table, cut at the period end if it
outruns the clock, else draw the terminal outcome given the clock (m2 m3 x2 x3 tov ft), resolve it with the rules of the sport:
  * offensive rebound = same offence keeps the ball, NEW segment of kind `oreb` (20 s shot clock), NOT an extra possession;
  * made basket = and-one FT with the fitted rate; turnover / defensive rebound = change of possession;
  * foul trip: kind from the defence's team-foul count INCLUDING the foul and the rules (shooting: 2 FT, 3 w.p. p3; bonus 7-9: one-and-one with the
    fitted share of non-shooting fouls, else two; 10+: two). FTs are DEAD BALL: they consume no game clock, the missed last FT may be rebounded
    (offence keeps it, kind `oreb`);
  * team fouls per half, reset at halftime, carried into overtime; non-FT fouls drawn from the fitted rate so the bonus state evolves;
  * the alternating-possession arrow: the tip loser holds it, it takes the 2H opening possession and flips; overtime opens with a jump ball;
  * a regulation tie -> overtime periods of 300 s from the SAME path until decided (cap 8, then a coin).
Intentional fouling when trailing late and clock-holding when leading are learned in the margin x time x bonus cells, not coded.
Not modelled (declared): substitutions / lineups / foul-outs (no player state in the checkpoint), media-timeout effects on scoring, held balls
(~0.9 per game), technical FTs, shot-clock violations as a separate state (they are the long-duration turnovers of the table).
Reproducible by seed: block-structured PCG64 (ncaab_machine.rng semantics): a path regenerates exactly by re-running its block.
"""
from __future__ import annotations

import sys
import pathlib
from dataclasses import dataclass, field

import numpy as np

_BACKEND = str(pathlib.Path(__file__).resolve().parents[1] / "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
from ncaab_machine.rng import block_generator, pace_shock_z  # noqa: E402

from . import fit as F  # noqa: E402

W = 12                     # uniforms per path per step: 0 def extra foul, 1 off extra foul, 2 duration, 3 outcome, 4 and1, 5 oreb, 6 trip kind, 7-9 FTs, 10 FT oreb, 11 jump / unknown possession
MAX_STEPS = 2500
REG_S, HALF_S, OT_S = 2400.0, 1200, 300
MAX_OT = 8
MEDIA_MARKS_MIN = (16, 12, 8, 4)          # TV timeout marks per half (minutes left): the first dead ball after each is a media timeout


@dataclass
class Start:
    """Game state to start from (home = side 0). clock in whole seconds (the feed's resolution); `possession` None = unknown (50/50);
    `arrow` None = unknown (50/50 when needed); `seg_kind`: None -> period start when the clock is full, else 'other'."""
    period: int = 1
    clock: int = 1200
    home: int = 0
    away: int = 0
    possession: int | None = None
    arrow: int | None = None
    team_fouls: tuple = (0, 0)
    seg_kind: int | None = None

    def validate(self):
        if self.period < 1 or not 0 <= self.clock <= (HALF_S if self.period <= 2 else OT_S):
            raise ValueError("invalid period / clock")
        if self.home < 0 or self.away < 0:
            raise ValueError("negative score")
        for k in ("possession", "arrow"):
            if getattr(self, k) not in (None, 0, 1):
                raise ValueError(f"{k} must be 0 (home), 1 (away) or None")
        if self.period >= 3 and self.clock == 0 and self.home != self.away:
            raise ValueError("game already decided")


@dataclass
class Tilt:
    """Team-specific adjustments relative to the league tables (all default neutral)."""
    pm_mult: tuple = (1.0, 1.0)          # make-probability multiplier of the (home, away) OFFENCE (shot-type totals preserved)
    tov_mult: tuple = (1.0, 1.0)
    ftp: tuple | None = None             # per-offence free-throw probability (None = league)
    dur_scale: float = 1.0               # multiplies every drawn duration (pace); 1 = league clock
    pace_sigma: float = 0.0              # game-level pace shock (lognormal, E[scale]=1) per path
    eff_sigma: float = 0.0               # per-path, per-team (independent) log-sd of the make-probability multiplier (team-efficiency uncertainty)
    eff_common: float = 0.0              # per-path log-sd of a multiplier common to both teams (environment / total uncertainty)


@dataclass
class Paths:
    """One joint set of paths. Arrays are length n_paths; *_rem are points scored AFTER the start state."""
    start: Start
    home_final: np.ndarray
    away_final: np.ndarray
    home_reg: np.ndarray                 # score at the end of regulation (before any OT)
    away_reg: np.ndarray
    n_ot: np.ndarray
    poss: np.ndarray                     # (n, 2) possessions begun after the start, by offence side
    ft_pts: np.ndarray                   # (n, 2)
    fta: np.ndarray
    tov: np.ndarray
    fga: np.ndarray
    oreb: np.ndarray
    fouls_end: np.ndarray                # (n, 2) team fouls at the end of the game (last period)
    block: np.ndarray
    diag: dict = field(default_factory=dict)
    fgm: np.ndarray = None               # (n, 2) made field goals

    @property
    def n(self):
        return len(self.home_final)


class Model:
    """Tables + league scalars, ready for the kernel."""

    def __init__(self, params: dict):
        self.params = params
        t = params["tables"]
        self.DURC = np.cumsum(t["DUR"], axis=-1)
        self.DURC[..., -1] = 1.0
        self.PO = t["PO"]
        L = params["league"]
        self.and1 = np.array([L["and1_m2"], L["and1_m3"]])
        self.oreb = np.array([L["oreb_x2"], L["oreb_x3"]])
        self.ftp = L["ftp"]
        self.p3 = L["p_three_shot_trip"]
        self.pi_oo = np.array([L["pi_one_and_one"]["early"]["pi"], L["pi_one_and_one"]["late"]["pi"]])
        self.q_ftreb = L["q_ft_oreb_given_final_miss"]
        f = params["fouls"]
        self.xdef = np.array([[f["def"][f"{b}{l}"] for l in (0, 1)] for b in range(3)])
        self.xoff = np.array([[f["off"][f"{b}{l}"] for l in (0, 1)] for b in range(3)])

    @property
    def sha(self):
        return self.params.get("sha256")


def _tilt_probs(P, off, tilt: Tilt, path_mult=None):
    """P (n,6) outcome probabilities of the offence `off` (0 home / 1 away) -> tilted & renormalised. `path_mult` (n,) per-path multiplier."""
    pm = np.asarray(tilt.pm_mult)[off]
    if path_mult is not None:
        pm = pm * path_mult
    tm = np.asarray(tilt.tov_mult)[off]
    if not (np.all(pm == 1.0) and np.all(tm == 1.0)):
        P = P.copy()
        for mi, xi in ((0, 2), (1, 3)):
            tot = P[:, mi] + P[:, xi]
            m = np.minimum(P[:, mi] * pm, tot * 0.995)
            P[:, mi], P[:, xi] = m, tot - m
        P[:, 4] *= tm
        P /= P.sum(1, keepdims=True)
    return P


def simulate(model: Model, start: Start, seed: int, n_total: int = 10000, block_size: int = 500, tilt: Tilt | None = None,
             blocks: list[int] | None = None) -> Paths:
    tilt = tilt or Tilt()
    start.validate()
    T = model.params["edges"]
    NB = -(-n_total // block_size)
    blocks = list(range(NB)) if blocks is None else list(blocks)
    ids, blk = [], []
    for b in blocks:
        lo, hi = b * block_size, min((b + 1) * block_size, n_total)
        ids.extend(range(lo, hi))
        blk.extend([b] * (hi - lo))
    N = len(ids)
    block = np.array(blk, np.int64)
    slices = []
    for b in blocks:
        m = np.nonzero(block == b)[0]
        if m.size:
            slices.append((b, m[0], m[-1] + 1))
    gens = {b: block_generator(seed, b) for b, _, _ in slices}
    dscale = np.full(N, float(tilt.dur_scale))
    if tilt.pace_sigma > 0:
        for b, lo, hi in slices:
            z = pace_shock_z(seed, b, block_size)[: hi - lo]
            dscale[lo:hi] *= np.exp(tilt.pace_sigma * z - 0.5 * tilt.pace_sigma ** 2)
    ftp = np.array(tilt.ftp if tilt.ftp is not None else (model.ftp, model.ftp), float)
    eff = None
    if tilt.eff_sigma > 0 or tilt.eff_common > 0:           # own stream per block: adding / removing it never shifts the possession draws
        eff = np.ones((N, 2))
        for b, lo, hi in slices:
            z = np.random.Generator(np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(3_000_000 + b,)))).standard_normal((block_size, 3))[: hi - lo]
            eff[lo:hi] = np.exp(tilt.eff_sigma * z[:, :2] - 0.5 * tilt.eff_sigma ** 2 + (tilt.eff_common * z[:, 2:3] - 0.5 * tilt.eff_common ** 2))

    period = np.full(N, start.period, np.int64)
    clock = np.full(N, int(start.clock), np.int64)
    sh = np.full(N, start.home, np.int64)
    sa = np.full(N, start.away, np.int64)
    tf = np.zeros((N, 2), np.int64)
    tf[:, 0], tf[:, 1] = start.team_fouls
    done = np.zeros(N, bool)
    n_ot = np.full(N, max(0, start.period - 2), np.int64)
    reg_h = np.full(N, -1, np.int64)
    reg_a = np.full(N, -1, np.int64)
    poss = np.zeros((N, 2), np.int64)
    ftpts = np.zeros((N, 2), np.int64)
    fta = np.zeros((N, 2), np.int64)
    tov = np.zeros((N, 2), np.int64)
    fga = np.zeros((N, 2), np.int64)
    orebs = np.zeros((N, 2), np.int64)
    fgm = np.zeros((N, 2), np.int64)
    diag = {"cut_by_buzzer": 0, "steps": 0, "ot_cap": 0, "trips": {"shoot": 0, "oo": 0, "two": 0}}

    # ---- opening possession / arrow
    R0 = np.empty((N, 2))
    for b, lo, hi in slices:
        R0[lo:hi] = gens[b].random((hi - lo, 2))
    full = start.clock == (HALF_S if start.period <= 2 else OT_S)
    sk = np.full(N, 3 if (start.seg_kind is None and full) else (1 if start.seg_kind is None else start.seg_kind), np.int64)
    arrow_u = R0[:, 1]
    if start.possession is not None:
        off = np.full(N, start.possession, np.int64)
        arrow = np.where(arrow_u < 0.5, 0, 1) if start.arrow is None else np.full(N, start.arrow, np.int64)
    elif start.period == 1 and full:                              # opening tip: winner takes the ball, loser holds the arrow
        off = np.where(R0[:, 0] < 0.5, 0, 1)
        arrow = 1 - off
    elif full and start.period == 2:                              # 2H opening possession belongs to the arrow holder; the arrow then flips
        a0 = np.where(arrow_u < 0.5, 0, 1) if start.arrow is None else np.full(N, start.arrow, np.int64)
        off, arrow = a0.copy(), 1 - a0
    elif full and start.period >= 3:                              # overtime tip
        off = np.where(R0[:, 0] < 0.5, 0, 1)
        arrow = 1 - off
    else:
        off = np.where(R0[:, 0] < 0.5, 0, 1)
        arrow = np.where(arrow_u < 0.5, 0, 1) if start.arrow is None else np.full(N, start.arrow, np.int64)

    R = np.empty((N, W))
    def period_end(e):
        p1 = period[e] == 1
        r1 = e[p1]
        if r1.size:                                  # halftime: arrow possession, arrow flips, team fouls reset
            period[r1] = 2
            clock[r1] = HALF_S
            tf[r1] = 0
            off[r1] = arrow[r1]
            arrow[r1] = 1 - arrow[r1]
            sk[r1] = 3
        q = e[~p1]
        if q.size:
            first_end = (period[q] == 2)
            reg_h[q[first_end]] = sh[q[first_end]]
            reg_a[q[first_end]] = sa[q[first_end]]
            tied = sh[q] == sa[q]
            done[q[~tied]] = True
            ot = q[tied]
            if ot.size:
                over = n_ot[ot] >= MAX_OT
                if over.any():
                    diag["ot_cap"] += int(over.sum())
                    flip = R[ot[over], W - 1] < 0.5
                    sh[ot[over]] += flip
                    sa[ot[over]] += ~flip
                    done[ot[over]] = True
                ot = ot[~over]
                period[ot] += 1
                clock[ot] = OT_S
                n_ot[ot] += 1
                w = np.where(R[ot, W - 1] < 0.5, 0, 1)      # jump ball; the loser holds the arrow
                off[ot] = w
                arrow[ot] = 1 - w
                sk[ot] = 3

    block_active = {b: True for b, _, _ in slices}
    step = 0
    TMAX = T["TMAX"]
    R[:] = 0.5
    z0 = np.nonzero(clock <= 0)[0]
    if z0.size:                                                    # a start AT a period boundary: resolve the boundary before any possession
        for b, lo, hi in slices:
            R[lo:hi] = gens[b].random((hi - lo, W))
        period_end(z0)
    mc_edges = np.array(T["MC"])
    while True:
        act = np.nonzero(~done)[0]
        if act.size == 0:
            break
        if step >= MAX_STEPS:
            raise RuntimeError("step cap reached")
        for b, lo, hi in slices:
            if block_active[b]:
                if done[lo:hi].all():
                    block_active[b] = False
                else:
                    R[lo:hi] = gens[b].random((hi - lo, W))
        a = act
        n = a.size
        per, clk, o = period[a], clock[a], off[a]
        d_ = 1 - o
        rows = R[a]
        pt = (per >= 2).astype(np.int64)
        tb = F.tb_of(clk)
        m = sh[a] - sa[a]
        mo = np.where(o == 0, m, -m)
        mc = F.mc_of(mo)
        late = ((pt == 1) & (clk <= 300)).astype(np.int64)
        # ---- non-FT team fouls (bonus count only)
        bo0 = F.bo_of(tf[a, d_])
        xd = rows[:, 0] < model.xdef[bo0, late]
        xo = rows[:, 1] < model.xoff[bo0, late]
        tf[a[xd], d_[xd]] += 1
        tf[a[xo], o[xo]] += 1
        bo = F.bo_of(tf[a, d_])
        s_k = sk[a]
        # ---- duration
        cdf = model.DURC[pt, tb, mc, bo, s_k]
        dur = (cdf < rows[:, 2:3]).sum(1)
        if np.any(dscale[a] != 1.0):
            dur = np.minimum(np.rint(dur * dscale[a]).astype(np.int64), TMAX + 5)
        cut = dur > clk
        diag["cut_by_buzzer"] += int(cut.sum())
        live = ~cut
        pts = np.zeros(n, np.int64)
        next_off = 1 - o
        next_sk = np.ones(n, np.int64)
        d = np.where(cut, clk, dur)
        # ---- outcome
        li = np.nonzero(live)[0]
        if li.size:
            db = F.db_of(d[li])
            P = model.PO[pt[li], tb[li], mc[li], bo[li], s_k[li], db]
            P = _tilt_probs(P, o[li], tilt, None if eff is None else eff[a[li], o[li]])
            oc = (np.cumsum(P, 1) < rows[li, 3:4]).sum(1)
            oc = np.minimum(oc, 5)
            ol, dl = o[li], d_[li]
            gi = a[li]
            r = rows[li]
            # made baskets
            for k, val in ((0, 2), (1, 3)):
                mk = oc == k
                if mk.any():
                    pts[li[mk]] += val
                    fga[gi[mk], ol[mk]] += 1
                    fgm[gi[mk], ol[mk]] += 1
                    a1 = mk & (r[:, 4] < model.and1[k])
                    ok1 = a1 & (r[:, 7] < ftp[ol])
                    pts[li[ok1]] += 1
                    fta[gi[a1], ol[a1]] += 1
                    ftpts[gi[ok1], ol[ok1]] += 1
                    tf[gi[a1], dl[a1]] += 1
                    next_sk[li[mk]] = 0
            # misses
            for k, kk in ((2, 0), (3, 1)):
                xm = oc == k
                if xm.any():
                    fga[gi[xm], ol[xm]] += 1
                    rb = xm & (r[:, 5] < model.oreb[kk])
                    next_off[li[rb]] = ol[rb]
                    next_sk[li[rb]] = 2
                    orebs[gi[rb], ol[rb]] += 1
            # turnovers
            tv = oc == 4
            tov[gi[tv], ol[tv]] += 1
            # foul trips
            ft = oc == 5
            if ft.any():
                f = np.nonzero(ft)[0]
                cnt = tf[gi[f], dl[f]] + 1                                   # defence team fouls INCLUDING this foul
                lt = late[li[f]]
                two = cnt >= 10
                bonus = (cnt >= 7) & ~two
                oo = bonus & (r[f, 6] < model.pi_oo[lt])
                shoot = ~two & ~oo
                three = shoot & (r[f, 6] < model.p3)
                u1, u2, u3 = r[f, 7], r[f, 8], r[f, 9]
                p_ = ftp[ol[f]]
                m1, m2, m3 = u1 < p_, u2 < p_, u3 < p_
                nft = np.where(oo, 1 + m1, np.where(three, 3, 2))
                made = np.where(oo, m1.astype(np.int64) + (m1 & m2), m1.astype(np.int64) + m2 + (three & m3))
                final_made = np.where(oo, np.where(m1, m2, False), np.where(three, m3, m2))
                pts[li[f]] += made
                fta[gi[f], ol[f]] += nft
                ftpts[gi[f], ol[f]] += made
                tf[gi[f], dl[f]] += 1
                diag["trips"]["shoot"] += int(shoot.sum()); diag["trips"]["oo"] += int(oo.sum()); diag["trips"]["two"] += int(two.sum())
                q = model.q_ftreb                       # already conditional on a missed final FT
                rb = (~final_made) & (r[f, 10] < q)
                next_off[li[f[rb]]] = ol[f[rb]]
                next_sk[li[f[rb]]] = 2
                orebs[gi[f[rb]], ol[f[rb]]] += 1
        # ---- apply: points, clock, possession
        home_off = o == 0
        sh[a] += np.where(home_off, pts, 0)
        sa[a] += np.where(home_off, 0, pts)
        clock[a] = clk - d
        cont = (next_off == o) & live                   # an offensive-rebound continuation is not a new possession
        np.add.at(poss, (a[~cont], o[~cont]), 1)
        off[a] = next_off
        sk[a] = np.where(live, next_sk, 3)
        # ---- period end
        pend = clock[a] <= 0
        if pend.any():
            period_end(a[pend])
        step += 1
    diag["steps"] = step
    reg_h = np.where(reg_h < 0, sh, reg_h)
    reg_a = np.where(reg_a < 0, sa, reg_a)
    return Paths(start=start, home_final=sh, away_final=sa, home_reg=reg_h, away_reg=reg_a, n_ot=n_ot, poss=poss, ft_pts=ftpts, fta=fta, tov=tov, fga=fga,
                 oreb=orebs, fgm=fgm, fouls_end=tf, block=block, diag=diag)
