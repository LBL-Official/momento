"""L8 -- learned game-state win probability with separately registered calibration overlays (direct value, no path simulation).

Variants:
  L8_LEARNED_STATE_ONLY   logistic on (margin, minutes left, possession, bonus) fitted on 2026-27 DEV games (l8/fit.py); needs no M.
  L8_ANALYTIC_FUND_PRIOR  no fitting: Gaussian remaining margin = M's margin_mu x R/2400 with the league possession variance (constants only).
  L8_LEARNED_FUND_PRIOR / L8_LEARNED_MARKET_PRIOR   BLOCKED: no DEV pregame-prior history / no NCAAB pregame market history (UNAVAILABLE, reason given).
The calibration overlay p_cal = sigmoid(a logit p + b) is its own artifact (own version, names its source model); both raw and calibrated are
returned, the overlay is applied to the headline only when apply_overlay=True. Terminal and overtime: overtime in progress is UNAVAILABLE
(declared unsupported, as in the NBA L8); a regulation tie is the overtime entry (0.5, flagged).
"""
from __future__ import annotations
import json, math, pathlib
import numpy as np
from lcommon.interface import LiveMethod, LiveForecast, STATUS_OK, STATUS_DEGRADED, Unavailable, register_method
from lcommon import core, analytic as AN, logit
from . import features as F

ART = pathlib.Path(__file__).with_name("artifacts") / "l8_models.json"
VARIANTS = ("L8_LEARNED_STATE_ONLY", "L8_ANALYTIC_FUND_PRIOR", "L8_LEARNED_FUND_PRIOR", "L8_LEARNED_MARKET_PRIOR")


def load_models(path=ART) -> dict:
    return json.loads(pathlib.Path(path).read_text())


@register_method
class L8Method(LiveMethod):
    id, version, name = "L8", "0.1.0", "Learned score-state win probability + calibration overlay"
    requires = ()

    def __init__(self, variant: str = "L8_LEARNED_STATE_ONLY", models: dict | None = None, apply_overlay: bool = True):
        if variant not in VARIANTS:
            raise ValueError(variant)
        self.variant, self.apply_overlay, self._models = variant, apply_overlay, models

    @property
    def models(self):
        if self._models is None:
            try:
                self._models = load_models()
            except FileNotFoundError:
                raise Unavailable("l8 models missing: run `python -m l8.fit`", "MODEL_MISSING")
        return self._models

    def _forecast(self, snap, budget):
        st, v = snap.state, self.variant
        if v in ("L8_LEARNED_FUND_PRIOR", "L8_LEARNED_MARKET_PRIOR"):
            raise Unavailable(self.models["blocked"][v], "VARIANT_BLOCKED")
        if st.in_ot:
            raise Unavailable("overtime in progress is not supported by L8", "OVERTIME_UNSUPPORTED")
        flags, extra = [], {"variant": v}
        R = st.rem_reg_s
        if R <= 0:
            p = 1.0 if st.margin > 0 else 0.0 if st.margin < 0 else 0.5
            return LiveForecast(self.id, self.version, STATUS_OK, p_home=p, flags=["REGULATION_END" + ("_OT_ENTRY" if st.margin == 0 else "")], extra=extra,
                                margin_mean=float(st.margin), total_mean=float(st.home + st.away))
        if v == "L8_ANALYTIC_FUND_PRIOR":
            if snap.contract.margin_mu is None:
                raise Unavailable("analytic prior variant needs margin_mu", "UNSUPPORTED_PAIRING")
            c = core.constants()
            pace = (snap.contract.pace or c["pace_per_40"]) / 2400.0
            mean = snap.contract.margin_mu * R / 2400.0
            sd = math.sqrt(2.0 * pace * R * c["ppp_var"])
            raw, tie = AN.win_normal(st.margin, mean, sd, 0.5)
            extra["prior"] = {"margin_mu": snap.contract.margin_mu, "source": snap.contract.m_id}
            return LiveForecast(self.id, self.version, STATUS_OK, p_home=raw, margin_mean=st.margin + mean, margin_sd=sd, p_ot=tie, flags=["NO_LATENT_UPDATE", "NO_AVAILABILITY"], extra=extra)
        m = self.models["variants"][v]
        X = F.build([st.margin], [R], [st.possession], [st.team_fouls[0]], [st.team_fouls[1]])
        raw = float(logit.sigmoid(m["intercept"] + X @ np.array(m["coef"]))[0])
        p = raw
        ov = self.models.get("overlay")
        if ov and ov["source"] == v:
            z = math.log(min(max(raw, 1e-6), 1 - 1e-6) / (1 - min(max(raw, 1e-6), 1 - 1e-6)))
            cal = float(logit.sigmoid(ov["a"] * z + ov["b"]))
            extra["overlay"] = {"version": ov["version"], "p_cal": cal, "applied": self.apply_overlay}
            if self.apply_overlay:
                p = cal
        extra["p_raw"] = raw
        flags.append("NO_PRIOR_NO_LATENT_NO_AVAILABILITY")
        return LiveForecast(self.id, self.version, STATUS_OK, p_home=p, margin_mean=float(st.margin), flags=flags, extra=extra)
