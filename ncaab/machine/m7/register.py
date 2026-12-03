from __future__ import annotations

from ncaab_machine.registry import Forecast, GameInputs, NotEligible, Unavailable
from ncaab_machine.mm import runtime as R

from . import model as MD


class M7Model:
    model_id = "M7"
    version = MD.VERSION
    reads_availability = True
    uses_market = False
    status = "development"

    def predict(self, inputs: GameInputs) -> Forecast:
        hist, layer, store = R.context(inputs.provider)
        cfg = R.artifact("m7", "spec.json")
        variant, params = cfg["variant"], cfg["params"]
        g = R.game_dict(inputs)
        x, info = MD.features(store, g, variant, True)
        if x is None:
            raise Unavailable(f"cold start: {info['home'].get('cold_start') or info['away'].get('cold_start')}")

        def build():
            return MD.Forest(params, 0).fit(MD.build_rows(store, hist.before(inputs.date_et), variant, True))
        try:
            fo = R.cached_fit(("M7", inputs.date_et, variant, str(params)), build)
        except (ValueError, IndexError) as e:
            raise NotEligible(str(e)) from None
        o = fo.predict(x[None, :])
        return Forecast("M7", MD.VERSION, float(o["p"][0]),
                        extras={"p_raw": float(o["p_raw"][0]), "calibrator_status": fo.cal_status, "variant": variant, "rf_params": params, "availability": info.get("availability"),
                                "n_features_outside_train_range": int(o["n_out_of_train_range"][0])},
                        uncertainty={"tree_probability_sd": float(o["tree_sd"][0]), "note": "internal diagnostic, NOT a confidence interval"},
                        provenance={"train_through": fo.train_through, "n_train": fo.n_train, "n_oof_calibration": fo.n_oof, "fit_data": "2026-27 only", "market_input": False,
                                    "variant_selection": "DEV rolling-origin log loss (optimistic, see docs)"},
                        not_modelled=["margin", "total", "players", "in-game state", "injury REPORTS (none exist for college)"])


def register(reg) -> None:
    reg.add_model(M7Model())
