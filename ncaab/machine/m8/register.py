from __future__ import annotations

import numpy as np

from ncaab_machine.registry import Forecast, GameInputs, NotEligible, Unavailable
from ncaab_machine.mm import provenance as PV, runtime as R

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
        tier = "full"
        if x is None:
            x, info2 = MD.features(store, g, policy, min_games=1)
            if x is None:
                raise Unavailable(f"no team history: {info2['home'].get('cold_start') or info2['away'].get('cold_start')}")
            tier = f"PARTIAL_HISTORY n_home={info2['home']['n_games']} n_away={info2['away']['n_games']} (inputs from the games that exist; refit trained on >= 3)"
            info = info2

        def build():
            return MD.Refit(icpt).fit(MD.build_rows(store, hist.before(inputs.date_et), policy))
        try:
            fo = R.cached_fit(("M8", inputs.date_et, policy, icpt), build)
        except (ValueError, np.linalg.LinAlgError) as e:
            raise NotEligible(str(e)) from None
        o = fo.predict(x[None, :])
        L, total, derived = _live(hist, inputs, g)
        m = float(o["margin"][0]); sd = fo.resid_sd
        from scipy.stats import norm
        return Forecast("M8", MD.VERSION, float(o["p"][0]), margin={"mean": m, "sd": sd, **{f"q{int(q*100):02d}": m + sd * float(norm.ppf(q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)}},
                        total=total, document=R.pace_document(L["pace"], L["pace_info"]),
                        extras={"history_tier": tier, "pace": L["pace"], "pace_info": L["pace_info"], "derived_fields": {**derived, "margin": "NATIVE M8-OLS branch (not derived)"}, "live_derivation_note": L["reason"], "p_logit_raw": float(o["p_raw"][0]), "p_from_margin": float(o["p_from_margin"][0]), "calibrator_status": fo.cal_status,
                                "branch_sign_disagree": bool(o["sign_disagree"][0]), "policy": policy, "intercept": icpt,
                                "features_pp": dict(zip(MD.FEATURES, map(float, x))),
                                "published_nba_as_is": {"p_home": float(o["pub_p"][0]), "margin": float(o["pub_margin"][0]),
                                                        "label": "REFERENCE ONLY: Jones & Magel NBA coefficients applied to college inputs; never headline, never averaged"}},
                        uncertainty={"margin_residual_sd": sd, "note": "no scenario simulation; p is a point estimate of the logit branch"},
                        provenance={"training": PV.training_block(fo.train_through, fo.n_train), "train_through": fo.train_through, "n_train": fo.n_train, "fit_data": "2026-27 only", "market_input": False,
                                    "equation_source": "Jones & Magel (2016), form only; coefficients refit"},
                        not_modelled=["own total/pace (total/pace here are DERIVED team-level, see extras.derived_fields)", "players", "availability (not an input)", "in-game state"])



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
    reg.add_model(M8Model())
