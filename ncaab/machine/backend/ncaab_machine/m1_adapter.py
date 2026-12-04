"""M1 (STRYKE-driven possession-level Monte Carlo) behind the registry interface: wraps the existing runner / release path.

M1 stays the model the publisher contract (`/api/runs`, table `runs`) is built on; the supervisor runs it through
`Supervisor._run` (unchanged). This adapter exists so the registry, evaluation and the public page list M1 like every other
model and so `registry.get().models["M1"].predict(...)` works standalone (tests, backfills). Coefficients come from
`supervisor.load_model` (active release hook or newest <data>/coefficients/*.json); with none, `NotEligible` — never placeholders.
"""
from __future__ import annotations

from . import estimation as EST
from . import runner
from .registry import Forecast, GameInputs, NotEligible


class M1Model:
    model_id = "M1"
    version = "ncaab-machine-mcs1 (kernel ncaab-machine-kernel-0.1.0)"
    reads_availability = False          # team-level v0: availability is not modelled (not_modelled)
    uses_market = False
    status = "development"

    def __init__(self, loader=None):
        self.loader = loader

    def predict(self, inputs: GameInputs) -> Forecast:
        """Same path as the supervisor's M1 run (supervisor.simulate_m1): release refit from the store as of the cutoff, schedule context,
        real neutral flag; v0 coefficient set when no release/store."""
        from types import SimpleNamespace
        from . import config, supervisor as SUP
        sup = SimpleNamespace(provider=inputs.provider, dir=config.data_dir())
        cfg = {**SUP.DEFAULT, "n_sims": inputs.n_sims}
        g = SUP.Game(inputs.gid, inputs.home, inputs.away, inputs.tip, inputs.neutral, inputs.date_et, (inputs.availability or {}).get("venue_state"))
        try:
            out, cs, rid = SUP.simulate_m1(sup, g, (self.loader or SUP.load_model)(), inputs.cutoff, inputs.now, cfg, None, inputs.n_sims, seed=inputs.seed)
        except EST.EstimationError as e:
            raise NotEligible(str(e)) from None
        pts = out["points"]
        return Forecast("M1", rid, out["win"]["p_home"], margin=pts["margin"], total=pts["total"], p_ot=out["p_ot"],
                        uncertainty=out["uncertainty"], provenance=out["provenance"], not_modelled=out["not_modelled"]["stats"], document=out)
