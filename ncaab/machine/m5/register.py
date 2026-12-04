from __future__ import annotations

from ncaab_machine.registry import Forecast, GameInputs, NotEligible, Unavailable
from ncaab_machine.mm import provenance as PV, runtime as R

from . import model as MD


class M5Model:
    model_id = "M5"
    version = MD.VERSION
    reads_availability = True
    uses_market = False
    status = "development"

    def _spec(self):
        d = R.artifact("m5", "spec.json"); d.pop("selection", None)
        return MD.Spec(**d)

    def predict(self, inputs: GameInputs) -> Forecast:
        hist, layer, store = R.context(inputs.provider)
        spec = self._spec()
        try:
            fit = R.cached_fit(("M5", inputs.date_et, spec.fingerprint()), lambda: MD.Fit(hist.before(inputs.date_et), inputs.date_et, spec))
        except ValueError as e:
            raise NotEligible(str(e)) from None
        f = MD.forecast_game(fit, spec, layer, R.game_dict(inputs), inputs.seed)
        from ncaab_machine.mm import derive as DV
        pace, pinfo = DV.expected_pace(hist, inputs.home, inputs.away, inputs.date_et)
        f["extras"].update({"pace": pace, "pace_info": pinfo, "derived_fields": {"pace": "box_possessions_shrunk_log_additive (mm.derive)"}})
        return Forecast("M5", f"{MD.VERSION}", f["p_home"], margin=f["margin"], total=f["total"], extras=f["extras"], document=R.pace_document(pace, pinfo), uncertainty=f["uncertainty"],
                        provenance={"training": PV.training_block(max((g["date"] for g in hist.before(inputs.date_et)), default=None), fit.n_games), "spec_fingerprint": spec.fingerprint(), "train_before_et_date": inputs.date_et, "season": "2026-27", "fit_data": "2026-27 only",
                                    "availability_basis": f["extras"]["availability_basis"], "market_input": False},
                        not_modelled=["player stats", "minutes redistribution", "OT as separate event (absorbed in sigma_g)", "in-game state", "injury REPORTS (none exist for college)"])


def register(reg) -> None:
    reg.add_model(M5Model())
