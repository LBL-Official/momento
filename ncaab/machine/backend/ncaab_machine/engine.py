"""Vectorised possession-level full-game Monte Carlo kernel for MACHINE-NCAAB (ncaab-machine-kernel-0.1.0).

Forked from machine/backend/machine/engine.py @ 5d8f2586 (claude/stoic-chaplygin-203b16), transfer-matrix rows 1, 2,
4, 5, 10, 22 (docs/research_lab/MACHINE_TRANSFER_MATRIX.md). What transferred and what changed:

  class 1, verbatim: the block-structured RNG scheme (one PCG64 stream per block, a fixed-width uniform matrix per
    engine step while the block has an unfinished path, so any path regenerates exactly by re-running its block); the
    game-level pace shock psi = exp(sigma z + sigma^2/2) with E[1/psi] = 1 from its own per-block stream; the 30 s
    score grid; lead/period/possession accounting; the buzzer rule structure; the same-seed additivity contract
    (additions read draws, never make them).
  class 2, adapted: every game-mechanics constant now comes from the RulesEngine — period count and lengths
    (2 x 1200 s halves), OT (300 s, jump ball), team-foul bonus (one-and-one / two via rules.trip_kind), foul resets
    (halftime reset, carry into OT), and the duration bound (30 s shot clock). The free-throw trip is resolved by
    trip KIND from the rules engine and the simulated team-foul count; trip FREQUENCY stays the fitted terminal
    distribution (the exact action solve, model.action_dist, is untouched).
  class 3, left out: the NBA possession-arrow allocation (tip winner gets Q4, loser Q2/Q3) — NCAA uses the
    alternating-possession arrow, which FLIPS on every use; per-player/lineup simulation (v0 is team-level; no player
    arrays, no player tables downstream); the NBA 15-state-class table (college classes live in model.class_of).

v0 simplifications, recorded as future controlled tests (matrix §1 rows 16, 21, 26):
  - all free-throw trips are terminal (a missed final free throw is not rebounded into a continuation);
  - non-shooting common fouls are drawn per possession and feed ONLY the bonus count (trip frequency is fitted);
  - substitutions/rotations do not exist at team level; no dead-ball modelling.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .model import BASE_CLASS, SHOT_VALUE, ParamTable, class_of
from .rng import block_generator, pace_shock_z
from .rules import RulesEngine

U_PER_ACTION = 8
MAX_STEPS = 4000
GRID_STEP = 30.0
TRIP_KINDS = ("shooting", "one_and_one", "two")


# ------------------------------------------------------------------ start state
@dataclass
class StartState:
    """League-generic start state. `arrow` is the side (home/away) holding the alternating-possession arrow; None at
    the opening tip (set from the jump) or when unknown (sampled 50/50 where the rules need it)."""
    period: int = 1
    clock: float | None = None                 # seconds left in the period; None -> full period
    home_score: int = 0
    away_score: int = 0
    possession: str | None = None              # team with the ball: "home" | "away"; None at a period start / jump
    possession_p: float = 1.0
    arrow: str | None = None                   # alternating-possession arrow holder
    team_fouls: dict = field(default_factory=lambda: {"home": 0, "away": 0})
    period_scores: dict = field(default_factory=lambda: {"home": [], "away": []})   # completed periods only

    def elapsed(self, rules: RulesEngine) -> float:
        done = sum(rules.period_length_s(p) for p in range(1, self.period))
        return done + (rules.period_length_s(self.period) - self.clock)

    def normalised(self, rules: RulesEngine) -> "StartState":
        s = StartState(**{k: getattr(self, k) for k in self.__dataclass_fields__})
        if s.clock is None:
            s.clock = rules.period_length_s(s.period)
        if s.clock <= 0.0 and (s.period < rules.n_regulation_periods or s.home_score == s.away_score):
            s.period += 1
            s.clock = rules.period_length_s(s.period)
            if rules.team_fouls_reset(s.period):
                s.team_fouls = {"home": 0, "away": 0}
            s.possession = None
        return s

    def validate(self, rules: RulesEngine) -> None:
        if self.period < 1 or not (0.0 <= self.clock <= rules.period_length_s(self.period)):
            raise ValueError("invalid period / clock")
        if self.home_score < 0 or self.away_score < 0:
            raise ValueError("negative score")
        if self.period > rules.n_regulation_periods and self.clock <= 0 and self.home_score != self.away_score:
            raise ValueError("game already decided")
        for k in ("possession", "arrow"):
            if getattr(self, k) not in (None, "home", "away"):
                raise ValueError(f"{k} must be 'home', 'away' or null")
        if not 0.0 <= self.possession_p <= 1.0:
            raise ValueError("possession_p outside [0, 1]")


# ------------------------------------------------------------------ result
@dataclass
class SimResult:
    sim_id: np.ndarray
    block: np.ndarray
    home_final: np.ndarray
    away_final: np.ndarray
    periods: np.ndarray                 # (n, n_period_slots, 2)
    n_ot: np.ndarray
    n_poss: np.ndarray
    lead_changes: np.ndarray
    max_home_lead: np.ndarray
    max_away_lead: np.ndarray
    final_elapsed: np.ndarray
    grid: np.ndarray                    # (n, G, 2) score at 30-s grid points, -1 where not simulated
    acc: dict
    diag: dict


def elapsed_of(period: np.ndarray, clock: np.ndarray, rules: RulesEngine) -> np.ndarray:
    """Elapsed game seconds from (period, clock) — recomputed every step so period boundaries stay exact."""
    nr, rl, ol = rules.n_regulation_periods, rules.period_length_s(1), rules.period_length_s(rules.n_regulation_periods + 1)
    reg = period <= nr
    return np.where(reg, rl * (period - 1) + (rl - clock), rules.regulation_end_s() + ol * (period - nr - 1) + (ol - clock))


def _grid_len(rules: RulesEngine) -> int:
    return int(rules.regulation_end_s() / GRID_STEP) + int(rules.ot_slots * rules.period_length_s(rules.n_regulation_periods + 1) / GRID_STEP) + 1


class Accumulators:
    """Team-level possession statistics summed over all paths (side 0 = home offence)."""

    def __init__(self):
        z = lambda: np.zeros(2)  # noqa: E731
        self.poss, self.pts, self.fga, self.fgm, self.fg3a, self.fg3m = z(), z(), z(), z(), z(), z()
        self.fta, self.ftm, self.oreb, self.tov, self.ft_trips, self.and1, self.miss = z(), z(), z(), z(), z(), z(), z()
        self.trip_kind = np.zeros((2, len(TRIP_KINDS)))
        self.common_fouls = z()

    def to_dict(self) -> dict:
        return {k: v.tolist() for k, v in self.__dict__.items()}


# ------------------------------------------------------------------ kernel
def simulate(table: ParamTable, rules: RulesEngine, start: StartState, seed: int, blocks: list[int], n_total: int,
             block_size: int, max_actions: int = 6, dur_scale: float = 1.0, pace_sigma: float = 0.0,
             progress=None, cancelled=None) -> SimResult:
    """`dur_scale` multiplies every possession duration (the pinned clock calibration, matrix row 9); `pace_sigma` > 0
    gives each path a game-level pace shock from the block's own pace stream (matrix row 10). Defaults reproduce the
    uncalibrated kernel exactly. Every draw comes from the block's fixed-width uniform matrix, so a path regenerates
    exactly by re-running its block regardless of chunking."""
    start = start.normalised(rules)
    start.validate(rules)
    J = int(max_actions)
    W = J * U_PER_ACTION + 4          # tail: [-4] common foul, [-3] duration, [-2] jump/arrow init, [-1] OT jump
    NR = rules.n_regulation_periods
    N_SLOTS = NR + rules.ot_slots
    REG_END = rules.regulation_end_s()

    ids, blk = [], []
    for b in blocks:
        lo, hi = b * block_size, min((b + 1) * block_size, n_total)
        ids.extend(range(lo, hi))
        blk.extend([b] * (hi - lo))
    sim_id = np.array(ids, np.int64)
    block = np.array(blk, np.int64)
    N = len(sim_id)
    slices = []
    for b in blocks:
        m = np.nonzero(block == b)[0]
        if m.size:
            slices.append((b, m[0], m[-1] + 1))
    gens = {b: block_generator(seed, b) for b in blocks}
    dscale = np.full(N, float(dur_scale))
    if pace_sigma > 0.0:
        for b, lo, hi in slices:
            z = pace_shock_z(seed, b, block_size)[: hi - lo]
            dscale[lo:hi] *= np.exp(pace_sigma * z + 0.5 * pace_sigma ** 2)

    # ---- state
    period = np.full(N, start.period, np.int64)
    clock = np.full(N, float(start.clock))
    sh = np.full(N, int(start.home_score), np.int64)
    sa = np.full(N, int(start.away_score), np.int64)
    fouls = np.zeros((N, 2), np.int64)
    fouls[:, 0], fouls[:, 1] = start.team_fouls.get("home", 0), start.team_fouls.get("away", 0)
    done = np.zeros(N, bool)
    pp = np.zeros((N, N_SLOTS, 2), np.int64)
    for side, key in ((0, "home"), (1, "away")):
        done_p = start.period_scores.get(key) or []
        for i, v in enumerate(done_p[:N_SLOTS]):
            pp[:, i, side] = v
        cur = (start.home_score if side == 0 else start.away_score) - sum(done_p)
        pp[:, min(start.period - 1, N_SLOTS - 1), side] += cur
    n_ot = np.full(N, max(0, start.period - NR), np.int64)
    n_poss = np.zeros(N, np.int64)
    pposs = np.zeros((N, N_SLOTS), np.int64)
    m0 = start.home_score - start.away_score
    last_leader = np.full(N, int(np.sign(m0)), np.int64)
    lead_changes = np.zeros(N, np.int64)
    max_hl = np.full(N, max(0, m0), np.int64)
    max_al = np.full(N, max(0, -m0), np.int64)
    G = _grid_len(rules)
    grid = np.full((N, G, 2), -1, np.int16)
    el0 = start.elapsed(rules)
    gnext = np.full(N, int(np.ceil(el0 / GRID_STEP - 1e-9)), np.int64)

    # ---- opening possession + alternating-possession arrow (NCAA: arrow flips on every use; OT opens with a jump)
    R0 = np.empty((N, 2))
    for b, lo, hi in slices:
        R0[lo:hi] = gens[b].random((hi - lo, 2))
    how = rules.period_start_possession(start.period)
    if start.possession is None:
        if how == "jump":
            offense = np.where(R0[:, 0] < 0.5, 0, 1)
            arrow = np.array([rules.arrow_after_jump(w) for w in (0, 1)])[offense] if start.arrow is None else np.full(N, 0 if start.arrow == "home" else 1)
        else:  # arrow period start: the arrow side takes the ball and the arrow flips
            arrow0 = (np.where(R0[:, 1] < 0.5, 0, 1) if start.arrow is None else np.full(N, 0 if start.arrow == "home" else 1))
            offense = arrow0.copy()
            arrow = 1 - arrow0
    else:
        pos = 0 if start.possession == "home" else 1
        offense = np.where(R0[:, 0] < start.possession_p, pos, 1 - pos)
        arrow = (np.where(R0[:, 1] < 0.5, 0, 1) if start.arrow is None else np.full(N, 0 if start.arrow == "home" else 1))

    acc = Accumulators()
    diag = {"forced_end": 0, "buzzer": 0, "steps": 0, "max_ot": 0, "trips_one_and_one": 0, "trips_two": 0, "trips_shooting": 0}
    R = np.empty((N, W))
    block_active = {b: True for b, _, _ in slices}
    step = 0
    while True:
        act = np.nonzero(~done)[0]
        if act.size == 0:
            break
        if step >= MAX_STEPS:
            raise RuntimeError("step cap reached (possession loop did not terminate)")
        if cancelled is not None and step % 10 == 0 and cancelled():
            raise InterruptedError("cancelled")
        for b, lo, hi in slices:
            if block_active[b]:
                if done[lo:hi].all():
                    block_active[b] = False
                else:
                    R[lo:hi] = gens[b].random((hi - lo, W))
        a = act
        n = a.size
        per, clk = period[a], clock[a]
        off = offense[a]
        margin = sh[a] - sa[a]
        ci = table.classes(per, clk, fouls[a, 1 - off], np.where(off == 0, margin, -margin))        # base class for single-class tables (bit-identical to <= 1.1.0)
        pts = np.zeros(n, np.int64)
        term = np.full(n, -1, np.int64)
        live = np.arange(n)
        rows = R[a]
        for j in range(J):
            if live.size == 0:
                break
            rr = rows[live, j * U_PER_ACTION:(j + 1) * U_PER_ACTION]
            o, cc = off[live], ci[live]
            typ = (table.acdf[o, cc] < rr[:, 0:1]).sum(1)
            # --- field-goal attempts
            fm = typ == 0
            cont = np.zeros(live.size, bool)
            if fm.any():
                f = np.nonzero(fm)[0]
                zone = (table.zcdf[o[f], cc[f]] < rr[f, 1:2]).sum(1)          # 0 = two, 1 = three
                made = rr[f, 2] < table.pm[o[f], cc[f], zone]
                val = SHOT_VALUE[zone]
                mf = f[made]
                pts[live[mf]] += SHOT_VALUE[zone[made]]
                and1 = np.zeros(live.size, bool)
                and1[mf] = rr[mf, 3] < table.and1[o[mf]]
                a1 = mf[and1[mf]]
                ok = rr[a1, 4] < table.ftp_c[o[a1], cc[a1]]
                pts[live[a1]] += ok
                fouls[a[live[a1]], 1 - o[a1]] += 1                            # and-one: foul on the defence
                xf = f[~made]
                oreb = np.zeros(live.size, bool)
                oreb[xf] = rr[xf, 5] < table.por[o[xf]]
                cont[xf[oreb[xf]]] = True
                is3 = zone == 1
                acc.fga += np.bincount(o[f], minlength=2)
                acc.fgm += np.bincount(o[mf], minlength=2)
                acc.fg3a += np.bincount(o[f[is3]], minlength=2)
                acc.fg3m += np.bincount(o[mf[zone[made] == 1]], minlength=2)
                acc.and1 += np.bincount(o[a1], minlength=2)
                acc.miss += np.bincount(o[xf], minlength=2)
                acc.oreb += np.bincount(o[xf[oreb[xf]]], minlength=2)
                acc.fta += np.bincount(o[a1], minlength=2)
                acc.ftm += np.bincount(o[a1], weights=ok.astype(float), minlength=2)
            # --- free-throw trips: KIND from the rules engine and the simulated team-foul count (incl. this foul)
            tm = np.nonzero(typ == 1)[0]
            if tm.size:
                dfouls = fouls[a[live[tm]], 1 - o[tm]] + 1
                kinds = np.array([TRIP_KINDS.index(rules.trip_kind(int(x))) for x in dfouls], np.int64)
                p = table.ftp_c[o[tm], cc[tm]]
                mk = np.zeros(tm.size, np.int64)
                fta = np.zeros(tm.size, np.int64)
                sh_k = kinds == 0                                             # shooting foul: 2 FTs (+3rd on a three-shot trip)
                three = sh_k & (rr[tm, 3] < table.p_three_shot[o[tm]])
                two_k = sh_k | (kinds == 2)
                m1 = rr[tm, 4] < p
                m2 = rr[tm, 5] < p
                m3 = rr[tm, 6] < p
                mk[two_k] = (m1[two_k].astype(np.int64) + m2[two_k] + (three[two_k] & m3[two_k]))
                fta[two_k] = 2 + three[two_k]
                oo = kinds == 1                                               # one-and-one: second shot only after a made first
                mk[oo] = m1[oo].astype(np.int64) + (m1[oo] & m2[oo])
                fta[oo] = 1 + m1[oo]
                pts[live[tm]] += mk
                fouls[a[live[tm]], 1 - o[tm]] += 1
                acc.ft_trips += np.bincount(o[tm], minlength=2)
                acc.fta += np.bincount(o[tm], weights=fta.astype(float), minlength=2)
                acc.ftm += np.bincount(o[tm], weights=mk.astype(float), minlength=2)
                for ki, kn in enumerate(TRIP_KINDS):
                    sel = kinds == ki
                    acc.trip_kind[:, ki] += np.bincount(o[tm][sel], minlength=2)
                    diag[f"trips_{kn}"] += int(sel.sum())
            # --- turnovers
            acc.tov += np.bincount(o[typ == 2], minlength=2)
            if j == J - 1 and cont.any():
                diag["forced_end"] += int(cont.sum())
                cont[:] = False
            ended = ~cont
            term[live[ended]] = typ[ended]
            live = live[cont]
        # --- non-shooting common fouls (bonus count only; trip frequency stays the fitted terminal distribution)
        cf = rows[:, W - 4] < table.p_common_foul[off]
        fouls[a[cf], 1 - off[cf]] += 1
        acc.common_fouls += np.bincount(off[cf], minlength=2)
        # --- duration and clock (bounded by the rules engine's shot clock through the table's knots)
        d = table.duration(term, rows[:, W - 3], ci) * dscale[a]
        buzz = d >= clk
        diag["buzzer"] += int(buzz.sum())
        d = np.where(buzz, clk, d)
        el = elapsed_of(per, clk, rules)
        e1 = el + d
        gi = gnext[a]
        oh, oa = sh[a], sa[a]
        while True:
            m = (gi * GRID_STEP < e1 - 1e-9) & (gi < G)
            if not m.any():
                break
            grid[a[m], gi[m], 0] = oh[m]
            grid[a[m], gi[m], 1] = oa[m]
            gi[m] += 1
        gnext[a] = gi
        home_off = off == 0
        sh[a] += np.where(home_off, pts, 0)
        sa[a] += np.where(home_off, 0, pts)
        slot = np.minimum(per - 1, N_SLOTS - 1)
        pp[a, slot, off] += pts
        pposs[a, slot] += 1
        clock[a] = np.where(buzz, 0.0, clk - d)
        n_poss[a] += 1
        for s in (0, 1):
            ms = off == s
            acc.poss[s] += ms.sum()
            acc.pts[s] += pts[ms].sum()
        # lead tracking
        mg = sh[a] - sa[a]
        ld = np.sign(mg)
        prev = last_leader[a]
        lead_changes[a] += (ld != 0) & (prev != 0) & (ld != prev)
        last_leader[a] = np.where(ld != 0, ld, prev)
        max_hl[a] = np.maximum(max_hl[a], mg)
        max_al[a] = np.maximum(max_al[a], -mg)
        # --- period end / possession change
        pend = clock[a] <= 1e-9
        offense[a] = 1 - off
        if pend.any():
            e = a[pend]
            reg = period[e] < NR
            r = e[reg]
            if r.size:                                        # next regulation period: arrow possession, arrow flips
                period[r] += 1
                clock[r] = np.array([rules.period_length_s(int(p)) for p in period[r]])
                reset = np.array([rules.team_fouls_reset(int(p)) for p in period[r]])
                fouls[r[reset]] = 0                           # NCAA halves: reset at the half
                offense[r] = arrow[r]
                arrow[r] = 1 - arrow[r]
            q = e[~reg]
            tied = sh[q] == sa[q]
            fin = q[~tied]
            done[fin] = True
            ot = q[tied]
            if ot.size:                                       # overtime: 5:00, opened per the rules (NCAA: jump ball)
                period[ot] += 1
                clock[ot] = rules.period_length_s(NR + 1)
                if rules.team_fouls_reset(NR + 1):
                    fouls[ot] = 0
                n_ot[ot] += 1
                if rules.period_start_possession(NR + 1) == "jump":
                    w = np.where(R[ot, W - 1] < 0.5, 0, 1)
                    offense[ot] = w
                    arrow[ot] = 1 - w
                else:
                    offense[ot] = arrow[ot]
                    arrow[ot] = 1 - arrow[ot]
            if fin.size:
                gf = gnext[fin]
                ok = (gf < G) & (gf * GRID_STEP <= elapsed_of(period[fin], clock[fin], rules) + 1e-9)
                grid[fin[ok], gf[ok], 0] = sh[fin[ok]]
                grid[fin[ok], gf[ok], 1] = sa[fin[ok]]
        step += 1
        if progress is not None and step % 25 == 0:
            progress(step, int((~done).sum()), N)
    diag["steps"] = step
    diag["max_ot"] = int(n_ot.max()) if N else 0
    return SimResult(sim_id=sim_id, block=block, home_final=sh, away_final=sa, periods=pp, n_ot=n_ot, n_poss=n_poss,
                     lead_changes=lead_changes, max_home_lead=max_hl, max_away_lead=max_al,
                     final_elapsed=elapsed_of(period, clock, rules), grid=grid,
                     acc={"stats": acc.to_dict(), "period_poss": pposs}, diag=diag)
