from __future__ import annotations

from ncaab_machine.registry import Forecast, GameInputs, NotEligible, Unavailable
from ncaab_machine.mm import provenance as PV, runtime as R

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
        tier = "full"
        if x is None:
            x, info2 = MD.features(store, g, variant, True, min_games=1)
            if x is None:
                raise Unavailable(f"no team history: {info2['home'].get('cold_start') or info2['away'].get('cold_start')}")
            tier = f"PARTIAL_HISTORY n_home={info2['home']['n_games']} n_away={info2['away']['n_games']} (rates from the games that exist; forest trained on >= 3)"
            info = info2

        def build():
            return MD.Forest(params, 0).fit(MD.build_rows(store, hist.before(inputs.date_et), variant, True))
        try:
            fo = R.cached_fit(("M7", inputs.date_et, variant, str(params)), build)
        except (ValueError, IndexError) as e:
            raise NotEligible(str(e)) from None
        o = fo.predict(x[None, :])
        p = float(o["p"][0])
        L, total, derived = _live(hist, inputs, g)
        from ncaab_machine.mm import derive as DV
        margin = None
        if L["spec"] is not None:
            mu, sd = DV.margin_from_p(p, L["spec"])
            from scipy.stats import norm
            margin = {"mean": mu, "sd": sd, **{f"q{int(q*100):02d}": mu + sd * float(norm.ppf(q)) for q in (0.05, 0.25, 0.5, 0.75, 0.95)}}
            derived["margin"] = "probit_of_p_home (carries no information beyond p_home)"
        return Forecast("M7", MD.VERSION, p, margin=margin, total=total, document=R.pace_document(L["pace"], L["pace_info"]),
                        extras={"history_tier": tier, "pace": L["pace"], "pace_info": L["pace_info"], "derived_fields": derived, "live_derivation_note": L["reason"], "p_raw": float(o["p_raw"][0]), "calibrator_status": fo.cal_status, "variant": variant, "rf_params": params, "availability": info.get("availability"),
                                "n_features_outside_train_range": int(o["n_out_of_train_range"][0])},
                        uncertainty={"tree_probability_sd": float(o["tree_sd"][0]), "note": "internal diagnostic, NOT a confidence interval"},
                        provenance={"training": PV.training_block(fo.train_through, fo.n_train), "train_through": fo.train_through, "n_train": fo.n_train, "n_oof_calibration": fo.n_oof, "fit_data": "2026-27 only", "market_input": False,
                                    "variant_selection": "DEV rolling-origin log loss (optimistic, see docs)"},
                        not_modelled=["own margin/total (margin/total/pace here are DERIVED, see extras.derived_fields)", "players", "in-game state", "injury REPORTS (none exist for college)"])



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
    reg.add_model(M7Model())
