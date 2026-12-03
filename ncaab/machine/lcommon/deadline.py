"""Deadline logic for media-timeout decisions.

A decision is triggered by an event received at T (official TV timeout, halftime, tip). The forecast must be ready inside the compute
deadline (CLOUD_OPS: 105 s) and must be usable inside the stoppage: NCAA media timeouts run roughly 2 minutes; a forecast that arrives
after the play resumed is LATE and is recorded but not published as a pre-resume forecast. Methods that simulate take `n_sims` from
the budget so a slow host degrades sample size (flagged) instead of missing the deadline.
"""
from __future__ import annotations
import time
from dataclasses import dataclass, field

COMPUTE_DEADLINE_S = 105.0
STOPPAGE_NOMINAL_S = {"MEDIA_TIMEOUT": 120.0, "HALFTIME": 900.0, "TIP": 600.0, "TEAM_TIMEOUT": 60.0}
MIN_SIMS = 500


@dataclass
class Budget:
    deadline_s: float = COMPUTE_DEADLINE_S
    trigger: str = "MEDIA_TIMEOUT"
    n_sims_max: int = 5000
    est_sims_per_s: float = 20000.0         # planning figure; replaced by measurement in replay
    started: float = field(default_factory=time.perf_counter)

    def elapsed(self) -> float:
        return time.perf_counter() - self.started

    def left(self) -> float:
        return self.deadline_s - self.elapsed()

    def plan_sims(self) -> int:
        """Largest n_sims (<= n_sims_max, >= MIN_SIMS) projected to finish in 60 % of what is left."""
        n = int(0.6 * max(self.left(), 0.0) * self.est_sims_per_s)
        return max(MIN_SIMS, min(self.n_sims_max, n))

    def report(self, runtime_s: float) -> dict:
        window = STOPPAGE_NOMINAL_S.get(self.trigger, 60.0)
        return {"trigger": self.trigger, "compute_deadline_s": self.deadline_s, "runtime_s": round(runtime_s, 4),
                "on_time": runtime_s <= self.deadline_s, "stoppage_nominal_s": window,
                "usable_in_stoppage": runtime_s <= min(self.deadline_s, window)}


def classify_arrival(trigger_receipt_ns: int, ready_ns: int, deadline_s: float = COMPUTE_DEADLINE_S) -> str:
    """ON_TIME | LATE for a forecast ready at ready_ns for a trigger received at trigger_receipt_ns."""
    return "ON_TIME" if (ready_ns - trigger_receipt_ns) / 1e9 <= deadline_s else "LATE"
