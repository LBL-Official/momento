from __future__ import annotations

import numpy as np

from ncaab_machine.registry import Forecast, GameInputs, NotEligible, Unavailable
from ncaab_machine.mm import runtime as R

from . import model as MD


class M6Model:
    model_id = "M6"
    version = MD.VERSION
    reads_availability = True
    uses_market = False
    status = "development"

    def predict(self, inputs: GameInputs) -> Forecast:
        hist, layer, store = R.context(inputs.provider)
        g = R.game_dict(inputs)
        x, info = MD.features(store, g, True)
        if x is None:
            raise Unavailable(f"cold start: {info['home'].get('cold_start') or info['away'].get('cold_start')}")

        def build():
            rows = [r for r in MD.build_rows(store, hist.before(inputs.date_et), True)]
            return MD.Stack(seed=0).fit(rows)
        try:
            st = R.cached_fit(("M6", inputs.date_et), build)
        except ValueError as e:
            raise NotEligible(str(e)) from None
        o = st.predict(x[None, :])
        p = float(o["p"][0])
        return Forecast("M6", MD.VERSION, p, extras={"p_raw": float(o["p_raw"][0]), "calibrator_status": st.cal_status, "features": dict(zip(MD.FEATURES_AVAIL, map(float, x))),
                                                     "availability": info.get("availability"), "base_probabilities": {b: float(o[f"base_{b}"][0]) for b in MD.BASES}},
                        uncertainty={"base_learner_sd": float(o["base_sd"][0]), "note": "disagreement diagnostic, NOT a confidence interval"},
                        provenance={"train_through": st.train_through, "n_train": st.n_train, "n_meta_oof": st.n_meta, "xgb_backend": MD.XGB_BACKEND, "fit_data": "2026-27 only",
                                    "hyperparameters": "fixed provisional, no search", "market_input": False},
                        not_modelled=["margin", "total", "players", "in-game state", "injury REPORTS (none exist for college)"])


def register(reg) -> None:
    reg.add_model(M6Model())
