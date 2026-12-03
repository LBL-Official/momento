"""L5 -- market-observation live filter.

L5 generates no basketball: it FILTERS the expected final margin of a supporting method (default L3) with timestamped market quotes.
  support forecast f  (mean final margin m_f, model-uncertainty variance P_f = latent part of the support's margin variance)
  quote j (P(home win) = p_j at receipt t_j <= decision) -> implied expected final margin z_j = sd * Phi^-1(p_j), sd = support's margin sd,
  noise R_j = (sd / phi(Phi^-1 p_j))^2 * ((spread/2)^2 + TICK^2) + R_MODEL_MARKET + Q_RATE * (decision - t_j)   (staleness inflates)
  posterior: precision-weighted fusion of f and the quotes; a quote with |z - m| > GATE * sqrt(R_j + P_f) is rejected (counted).
  p_home = Phi(m_post / sd_post) with sd_post^2 = support margin variance + posterior latent variance (the market never shrinks sampling noise).
Output is MARKET_INFORMED and always carries the pre-L5 support forecast (never overwritten). With no usable quote the output is the support
forecast flagged BASKETBALL_ONLY_PASSTHROUGH (never labelled market informed). A contract flagged market_conditioned is refused unless the
caller declares the dependence (double-count guard). Constants are PROVISIONAL (no NCAAB live quote history exists to fit them).
"""
from __future__ import annotations
import math
from statistics import NormalDist
from lcommon.interface import LiveMethod, LiveForecast, STATUS_OK, Unavailable, METHODS, register_method

ND = NormalDist()
TICK = 0.01
R_MODEL_MARKET = 2.0 ** 2
Q_RATE = 0.02            # pts^2 per second of quote age
GATE = 5.0
MAX_AGE_S = 600.0


@register_method
class L5Method(LiveMethod):
    id, version, name = "L5", "0.1.0", "Market-observation live filter (Kalman fusion of a supporting forecast and quotes)"
    requires = ("margin_mu", "total_mu")
    uses_market = True

    def __init__(self, support: str = "L3", acknowledge_dependence: bool = False):
        self.support, self.ack = support, acknowledge_dependence

    def _forecast(self, snap, budget):
        if snap.contract.market_conditioned and not self.ack:
            raise Unavailable("the pregame forecast is market-conditioned: using market quotes again double counts; pass acknowledge_dependence", "MARKET_DEPENDENCE")
        if self.support not in METHODS or self.support == "L5":
            raise Unavailable(f"supporting method {self.support} not available", "SUPPORT_UNAVAILABLE")
        sup = METHODS[self.support]().forecast(snap, budget)
        if sup.status == "UNAVAILABLE":
            raise Unavailable(f"supporting {self.support} unavailable: {sup.error}", "SUPPORT_UNAVAILABLE")
        st = snap.state
        quotes = [q for q in snap.market if 0 < q.p_home < 1 and (snap.decision_ns - q.receipt_ns) / 1e9 <= MAX_AGE_S]
        base = {"support": self.support, "support_p_home": sup.p_home, "support_margin_mean": sup.margin_mean}
        if not quotes or st.in_ot:
            out = LiveForecast(self.id, self.version, sup.status, p_home=sup.p_home, margin_mean=sup.margin_mean, margin_sd=sup.margin_sd, total_mean=sup.total_mean,
                               total_sd=sup.total_sd, p_ot=sup.p_ot, mc_se=sup.mc_se, flags=list(sup.flags) + ["BASKETBALL_ONLY_PASSTHROUGH"],
                               extra={**base, "channel": "basketball_only_passthrough", "n_quotes": 0})
            return out
        sd = max(sup.margin_sd, 1e-6)
        lat_var = sup.extra.get("latent_var")
        P_f = max(lat_var if lat_var is not None else (0.15 * sd) ** 2, 1e-6)
        m_f = sup.margin_mean
        num, den, used, rej = m_f / P_f, 1.0 / P_f, 0, 0
        for q in quotes:
            z = sd * ND.inv_cdf(q.p_home)
            dens = math.exp(-0.5 * ND.inv_cdf(q.p_home) ** 2) / math.sqrt(2 * math.pi)
            dp = ((q.spread or 0.0) / 2.0) ** 2 + TICK ** 2
            age = (snap.decision_ns - q.receipt_ns) / 1e9
            R = (sd / max(dens, 1e-4)) ** 2 * dp + R_MODEL_MARKET + Q_RATE * age
            if abs(z - m_f) > GATE * math.sqrt(R + P_f):
                rej += 1
                continue
            num += z / R
            den += 1.0 / R
            used += 1
        m_post, P_post = num / den, 1.0 / den
        if used == 0:
            return LiveForecast(self.id, self.version, sup.status, p_home=sup.p_home, margin_mean=sup.margin_mean, margin_sd=sup.margin_sd, total_mean=sup.total_mean,
                                total_sd=sup.total_sd, p_ot=sup.p_ot, flags=list(sup.flags) + ["BASKETBALL_ONLY_PASSTHROUGH", "ALL_QUOTES_GATED"],
                                extra={**base, "channel": "basketball_only_passthrough", "n_quotes": len(quotes), "n_rejected": rej})
        sd_post = math.sqrt(max(sd ** 2 - P_f + P_post, 1e-6))
        p = ND.cdf(m_post / sd_post)
        return LiveForecast(self.id, self.version, STATUS_OK, p_home=float(min(max(p, 1e-6), 1 - 1e-6)), margin_mean=m_post, margin_sd=sd_post,
                            total_mean=sup.total_mean, total_sd=sup.total_sd, p_ot=sup.p_ot, flags=list(sup.flags) + ["MARKET_INFORMED", "CONSTANTS_PROVISIONAL"],
                            extra={**base, "channel": "market_informed", "n_quotes": len(quotes), "n_used": used, "n_rejected": rej, "posterior_var_margin_mean": P_post})
