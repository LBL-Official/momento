from __future__ import annotations

import numpy as np

from ncaab_machine.registry import Forecast, GameInputs, NotEligible, Unavailable
from ncaab_machine.mm import runtime as R

from . import model as MD


class M8Model:
    model_id = "M8"
    version = MD.VERSION
    reads_availability = False       # box-score differences only: availability is NOT an input (documented; same as NBA M8)
    uses_market = False
    status = "development"

    def predict(self, inputs: GameInputs) -> Forecast:
        hist, layer, store = R.context(inputs.provider)
        cfg = R.artifact("m8", "spec.json")
        policy, icpt = cfg["policy"], cfg["intercept"]
        g = R.game_dict(inputs)
        x, info = MD.features(store, g, policy)
        if x is None:
            raise Unavailable(f"cold start: {info['home'].get('cold_start') or info['away'].get('cold_start')}")

        def build():
            return MD.Refit(icpt).fit(MD.build_rows(store, hist.before(inputs.date_et), policy))
        try:
            fo = R.cached_fit(("M8", inputs.date_et, policy, icpt), build)
        except (ValueError, np.linalg.LinAlgError) as e:
            raise NotEligible(str(e)) from None
        o = fo.predict(x[None, :])
        m = float(o["margin"][0]); sd = fo.resid_sd
        from scipy.stats import norm
        return Forecast("M8", MD.VERSION, float(o["p"][0]), margin={"mean": m, "sd": sd, **{f"q{int(q*100):02d}": m + sd * float(norm.ppf(q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)}},
                        extras={"p_logit_raw": float(o["p_raw"][0]), "p_from_margin": float(o["p_from_margin"][0]), "calibrator_status": fo.cal_status,
                                "branch_sign_disagree": bool(o["sign_disagree"][0]), "policy": policy, "intercept": icpt,
                                "features_pp": dict(zip(MD.FEATURES, map(float, x))),
                                "published_nba_as_is": {"p_home": float(o["pub_p"][0]), "margin": float(o["pub_margin"][0]),
                                                        "label": "REFERENCE ONLY: Jones & Magel NBA coefficients applied to college inputs; never headline, never averaged"}},
                        uncertainty={"margin_residual_sd": sd, "note": "no scenario simulation; p is a point estimate of the logit branch"},
                        provenance={"train_through": fo.train_through, "n_train": fo.n_train, "fit_data": "2026-27 only", "market_input": False,
                                    "equation_source": "Jones & Magel (2016), form only; coefficients refit"},
                        not_modelled=["total", "possessions", "players", "availability (not an input)", "in-game state"])


def register(reg) -> None:
    reg.add_model(M8Model())
