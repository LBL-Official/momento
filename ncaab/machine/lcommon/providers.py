"""Pregame providers: what an M model must supply to the live methods.

M1 (ncaab-machine-mcs1, the team-level possession model) is the one provider that exists today. It is refit AS OF each game date from
2026-27 rows strictly before it (the V1 PIT rule), runs one pregame simulation for the contract moments, and hands its calibrated kernel
inputs (`M1Engine`) to L1. Any other M becomes a provider by emitting an `ncaab-machine-results/0.1` summary: `contract_from_summary`.
M2-M8 register here when their packages exist (see matrix.py: a missing provider is NOT_RUNNABLE, never faked).
"""
from __future__ import annotations
import datetime as dt
from dataclasses import dataclass
import numpy as np
from .interface import PregameContract, register_provider, sha

_BACKEND = None


def _backend():
    global _BACKEND
    if _BACKEND is None:
        import sys, pathlib
        p = str(pathlib.Path(__file__).resolve().parents[1] / "backend")
        if p not in sys.path:
            sys.path.insert(0, p)
        _BACKEND = True


@dataclass
class M1Engine:
    table: object
    rules: object
    dur_scale: float
    pace_sigma: float
    block_size: int
    coefficients_fp: str
    max_possession_s: float


def ns_of(iso: str) -> int:
    t = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return int(t.timestamp() * 1e9)


def contract_from_summary(summary: dict, m_id: str, m_version: str, cutoff_ns: int, *, pace: float | None = None) -> PregameContract:
    """A contract from an ncaab-machine-results/0.1 summary (any M that emits the contract plugs into L2-L8 this way)."""
    pts = summary["points"]
    return PregameContract(m_id=m_id, m_version=m_version, margin_mu=pts["margin"]["mean"], total_mu=pts["total"]["mean"],
                           margin_sd=pts["margin"]["sd"], total_sd=pts["total"]["sd"], p_home=summary["win"]["p_home"], pace=pace,
                           cutoff_ns=cutoff_ns, fingerprint=summary["provenance"]["config_fingerprint"],
                           provenance={"run_identity": summary["provenance"].get("run_identity")})


class M1Provider:
    """M1 as-of-date provider. rows = V1 prep team-game rows (tools/v1/common.team_rows()); spec = releases.load(...)."""

    def __init__(self, spec: dict, rows: list[dict], n_sims: int = 2000):
        _backend()
        from ncaab_machine import releases as R, rules as RU
        self.R, self.spec, self.rows, self.n_sims = R, spec, rows, n_sims
        self.rules = RU.active_rules()
        self._cs: dict = {}

    def _fit(self, date_et: str):
        if date_et not in self._cs:
            train = [r for r in self.rows if str(r["date"])[:10] < date_et]
            if not train:
                raise ValueError(f"no rows before {date_et}")
            tt = max(str(r["date"])[:10] for r in train)
            self._cs[date_et] = self.R.fit_for_release(self.spec, train, train_through=tt)
        return self._cs[date_et]

    def __call__(self, game: dict, as_of: str | None = None) -> PregameContract:
        from ncaab_machine import estimation as EST, pace as PACE
        from ncaab_machine.engine import StartState, simulate
        s = self.spec["settings"]
        date = str(game["date_et"])[:10]
        cs = self._fit(date)
        tip = game["tip_utc"]
        cutoff = tip if isinstance(tip, str) else tip.isoformat()
        neutral = bool(game.get("neutral", False))
        table = EST.game_table(cs, game["home"], game["away"], self.rules.max_possession_s(), neutral=neutral)
        pe = EST.expected_pace(cs, game["home"], game["away"])
        gid = str(game["game_id"])
        cal = PACE.calibrate(table, self.rules, pe["target_team_possessions_per_regulation"], PACE.pilot_seed(gid, cutoff), s["block_size"])
        n = self.n_sims
        res = simulate(table, self.rules, StartState(), int(gid) % 2 ** 31, list(range((n + s["block_size"] - 1) // s["block_size"])), n, s["block_size"],
                       dur_scale=cal["dur_scale"], pace_sigma=cal["pace_sigma"])
        mar = (res.home_final - res.away_final).astype(float)
        tot = (res.home_final + res.away_final).astype(float)
        eng = M1Engine(table, self.rules, float(cal["dur_scale"]), float(cal["pace_sigma"]), int(s["block_size"]), cs.fingerprint, float(self.rules.max_possession_s()))
        return PregameContract(m_id="M1", m_version=self.spec["id"], margin_mu=float(mar.mean()), total_mu=float(tot.mean()), margin_sd=float(mar.std()),
                               total_sd=float(tot.std()), p_home=float((mar > 0).mean() + 0.5 * (mar == 0).mean()),
                               pace=float(pe["target_team_possessions_per_regulation"]), cutoff_ns=ns_of(cutoff) - int(60e9),
                               fingerprint=sha({"cs": cs.fingerprint, "spec": self.spec["spec_sha256"], "gid": gid}),
                               engine=eng, provenance={"train_through": cs.train_through, "release": self.spec["id"], "n_sims": n,
                                                       "pit_rule": "train_through < game ET date"})


def register_m1(spec: dict, rows: list[dict], n_sims: int = 2000) -> M1Provider:
    p = M1Provider(spec, rows, n_sims)
    register_provider("M1", p, label=spec["id"])
    return p
