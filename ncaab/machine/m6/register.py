from __future__ import annotations

import numpy as np

from ncaab_machine.registry import Forecast, GameInputs, NotEligible, Unavailable
from ncaab_machine.mm import provenance as PV, runtime as R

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
        tier = "full"
        if x is None:
            x, info2 = MD.features(store, g, True, min_games=1)
            if x is None:
                raise Unavailable(f"no team history: {info2['home'].get('cold_start') or info2['away'].get('cold_start')}")
            tier = f"PARTIAL_HISTORY n_home={info2['home']['n_games']} n_away={info2['away']['n_games']} (rolling window shortened to the games that exist; the stack was trained on >= 3)"
            info = info2

        def build():
            rows = [r for r in MD.build_rows(store, hist.before(inputs.date_et), True)]
            return MD.Stack(seed=0).fit(rows)
        try:
            st = R.cached_fit(("M6", inputs.date_et), build)
        except ValueError as e:
            raise NotEligible(str(e)) from None
        o = st.predict(x[None, :])
        p = float(o["p"][0])
        L, total, derived = _live(hist, inputs, g)
        from ncaab_machine.mm import derive as DV
        if L["spec"] is not None:
            mu, sd = DV.margin_from_p(p, L["spec"])
            from scipy.stats import norm
            margin = {"mean": mu, "sd": sd, **{f"q{int(q*100):02d}": mu + sd * float(norm.ppf(q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)}}
            derived["margin"] = "probit_of_p_home (carries no information beyond p_home)"
        else:
            margin = None
        return Forecast("M6", MD.VERSION, p, margin=margin, total=total, document=R.pace_document(L["pace"], L["pace_info"]), extras={"history_tier": tier, "pace": L["pace"], "pace_info": L["pace_info"], "derived_fields": derived, "live_derivation_note": L["reason"], "p_raw": float(o["p_raw"][0]), "calibrator_status": st.cal_status, "features": dict(zip(MD.FEATURES_AVAIL, map(float, x))),
                                                     "availability": info.get("availability"), "base_probabilities": {b: float(o[f"base_{b}"][0]) for b in MD.BASES}},
                        uncertainty={"base_learner_sd": float(o["base_sd"][0]), "note": "disagreement diagnostic, NOT a confidence interval"},
                        provenance={"training": PV.training_block(st.train_through, st.n_train), "train_through": st.train_through, "n_train": st.n_train, "n_meta_oof": st.n_meta, "xgb_backend": MD.XGB_BACKEND, "fit_data": "2026-27 only",
                                    "hyperparameters": "fixed provisional, no search", "market_input": False},
                        not_modelled=["own margin (margin/total/pace here are DERIVED, see extras.derived_fields)", "players", "in-game state", "injury REPORTS (none exist for college)"])



def _live(hist, inputs, g, model_margin=None):
    """Derived total/pace (+ probit margin for probability-only models) for the live adapters. Every derived field is named in derived_fields."""
    L = R.live_fields(hist, inputs.date_et, g)
    derived = {"pace": "box_possessions_shrunk_log_additive (mm.derive)"}
    total = None
    if L["total"] is not None:
        tm, sd = L["total"]["total_mean"], L["total"]["total_sd"]
        from scipy.stats import norm
        total = {"mean": tm, "sd": sd, **{f"q{int(q*100):02d}": tm + sd * float(norm.ppf(q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)}}
        derived["total"] = "M5 ridge total component (team-level), not this model's own"
    return L, total, derived


def register(reg) -> None:
    reg.add_model(M6Model())
