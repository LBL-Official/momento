"""Method-independent preparation: constants, rates, latent posterior, availability shift -> a `Prep` the methods draw from."""
from __future__ import annotations
from dataclasses import dataclass, field
import functools, math
from . import analytic as AN, latent as LT, avail as AV
from .fit_constants import load as _load, OUT
from .interface import Unavailable

POSSESSION_EDGE = True


@functools.lru_cache(maxsize=1)
def constants() -> dict:
    try:
        return _load(OUT)
    except FileNotFoundError:
        raise Unavailable("constants_dev.json missing: run `python -m lcommon.fit_constants`", "CONSTANTS_MISSING")


@dataclass
class Prep:
    c: dict
    rates: AN.Rates
    lat: LT.Latent
    R: float                  # regulation seconds left
    n: float                  # expected possessions per team left in regulation (posterior pace)
    ppp_h: float              # posterior ppp (latent mean applied)
    ppp_a: float
    shift: float              # availability shift of the remaining margin (pts)
    mean_m: float             # E[remaining regulation margin]
    var_m: float
    mean_t: float             # E[remaining regulation total]
    var_t: float
    p_ot: float               # P(home wins an overtime)
    ot_total: float           # expected points in one overtime
    flags: list = field(default_factory=list)


def prepare(snap, *, learn=True, eff_scale=1.0, extra_shift: float = 0.0) -> Prep:
    c = constants()
    st, k = snap.state, snap.contract
    if k.margin_mu is None or k.total_mu is None:
        raise Unavailable("margin_mu and total_mu are required", "UNSUPPORTED_PAIRING")
    rt = AN.base_rates(k, c)
    lat = LT.posterior(st, rt.ppp_h, rt.ppp_a, rt.pi, c, eff_scale=eff_scale, learn=learn)
    R = st.rem_reg_s
    pi = rt.pi * (1.0 + lat.pace[0])
    n = pi * R
    ph, pa = rt.ppp_h * (1.0 + lat.eff_h[0]), rt.ppp_a * (1.0 + lat.eff_a[0])
    shift, flags = AV.margin_shift(snap, R / 2400.0)
    shift += extra_shift
    mean_m = n * (ph - pa) + shift
    if POSSESSION_EDGE and R > 0 and st.possession != 0:
        mean_m += 0.5 * (ph if st.possession > 0 else -pa)
    v = c["ppp_var"]
    var_m = 2 * n * v + (n * rt.ppp_h * lat.eff_h[1]) ** 2 + (n * rt.ppp_a * lat.eff_a[1]) ** 2
    pbar = 0.5 * (ph + pa)
    mean_t = n * (ph + pa)
    var_t = 2 * n * v + (n * rt.ppp_h * lat.eff_h[1]) ** 2 + (n * rt.ppp_a * lat.eff_a[1]) ** 2 + (2 * n * pbar * lat.pace[1]) ** 2
    p_ot = AN.p_ot_home((ph - pa) * pi, pi, v) if not st.in_ot else 0.5
    return Prep(c, rt, lat, R, n, ph, pa, shift, mean_m, var_m, mean_t, var_t, p_ot, 2 * pi * 300.0 * pbar, flags + rt.flags + list(lat.flags))
