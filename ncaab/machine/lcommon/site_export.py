"""Site-export block for the live settlement ladder (schema addendum 'ladder (live)', docs/SITE_EXPORT_SCHEMA.md).

Pure: takes the dict returned by lcommon.ladder.ladder() and returns a JSON-safe dict (no numpy, NaN/inf -> null). Additive; it fills the
`ladder` key of a game file (and may sit beside it as `ladder_live`); no existing field changes. Every number is read from the same joint paths.
"""
from __future__ import annotations
import math

SCHEMA = "ncaab-site-ladder/1.0"
CHECKPOINTS = ("pregame", "halftime", "first_2h_media_timeout")
RECEIPTS = ("reconstructed", "recorded")


def _j(x):
    """Recursively convert to plain JSON types; non-finite floats become None."""
    if isinstance(x, dict):
        return {str(k): _j(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_j(v) for v in x]
    if hasattr(x, "item") and not isinstance(x, (str, bytes)):
        x = x.item()
    if isinstance(x, bool) or x is None or isinstance(x, (int, str)):
        return x
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    return str(x)


def ladder_block(lad: dict, source_label: str, checkpoint: str, *, method_id: str = "L1", receipt: str = "reconstructed",
                 receipt_ns: int | None = None, method_version: str | None = None) -> dict:
    if checkpoint not in CHECKPOINTS:
        raise ValueError(f"checkpoint must be one of {CHECKPOINTS}")
    if receipt not in RECEIPTS:
        raise ValueError(f"receipt must be one of {RECEIPTS}")
    st, rem = lad["start"], lad["remaining"]
    totals = sorted(lad["totals"], key=lambda r: r["strike"])
    rows = [{"strike": r["strike"], "additional_points_needed": r["additional_points_needed"],
             "required_pts_per_remaining_reg_min": r["required_pts_per_remaining_reg_min"], "observed_pts_per_min": r["observed_pts_per_min"],
             "change_vs_observed": r["change_vs_observed"], "p_over": r["p_over"], "p_under": r["p_under"], "p_push": r["p_push"], "mc_se": r["mc_se"],
             "p_over_reg_only": r["p_over_reg_only"], "ot_contribution_to_over": r["ot_contribution_to_over"]} for r in totals]
    n = int(lad["n_paths"])
    out = {
        "schema": SCHEMA,
        "labels": {"status": "EXPERIMENTAL", "receipt_basis": receipt, "receipt_ns": receipt_ns, "checkpoint": checkpoint, "source": source_label,
                   "method_id": method_id, "method_version": method_version, "n_paths": n,
                   "mc_se_max": max((r["mc_se"] for r in rows), default=None),
                   "note": "Simulated from one joint set of paths; research output, not a recommendation. "
                           + ("Receipt times are reconstructed from event wall clocks, not recorded." if receipt == "reconstructed" else "Receipt times were recorded live.")},
        "definitions": lad["definitions"],
        "start": {"home": st["home"], "away": st["away"], "current_total": st["home"] + st["away"], "elapsed_s": st["elapsed_s"], "rem_reg_s": st["rem_reg_s"]},
        "p_home": lad["p_home"], "p_home_se": lad["p_home_se"], "p_ot": lad["p_ot"],
        "totals": rows,
        "spreads": [dict(r) for r in lad["spreads"]],
        "team_totals": [dict(r) for r in lad["team_totals"]],
        "remaining": {"possessions_mean": rem["possessions_mean"], "ppp_home": rem["ppp_home"], "ppp_away": rem["ppp_away"],
                      "ft_points_mean": rem["ft_points_mean"], "ot_points_mean": rem["ot_points_mean"],
                      "total_points_regulation": rem["total_points_regulation"], "total_points_incl_ot": rem["total_points_incl_ot"],
                      "home_points": rem["home_points"], "away_points": rem["away_points"]},
        "checks": lad["checks"],
    }
    return _j(out)


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# timeout_state block (addendum 'timeout_state', docs/SITE_EXPORT_SCHEMA.md): the halftime forecast of the state at the first second-half official TV timeout
# (clock, points since the half, team fouls) next to the values observed at the real timeout. Additive; the functions above are unchanged.
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
TIMEOUT_SCHEMA = "ncaab-site-timeout-state/1.0"
TIMEOUT_FIELDS = ("elapsed_into_2h_s", "home_points_since_half", "away_points_since_half", "team_fouls_home", "team_fouls_away")
_SRC = {"t": "elapsed_into_2h_s", "y_h": "home_points_since_half", "y_a": "away_points_since_half", "f_h": "team_fouls_home", "f_a": "team_fouls_away"}


def timeout_state_block(draws: dict, observed: dict | None, source_label: str, *, receipt: str = "reconstructed", receipt_ns: int | None = None,
                        method_version: str | None = None, n_draws: int | None = None, model: str = "ncaab-timeout-state/2") -> dict:
    """draws: {t, y_h, y_a, f_h, f_a} -> arrays of joint samples (ldirect.timeout_state.TimeoutState.sample); observed: the same keys with the values at the real
    timeout (or None when the game has no first-2H TV timeout / it has not happened yet). Output: per field quantiles of the forecast and the observed value."""
    if receipt not in RECEIPTS:
        raise ValueError(f"receipt must be one of {RECEIPTS}")
    import numpy as np
    fields, n = {}, 0
    for k, name in _SRC.items():
        s = np.asarray(draws[k], float)
        n = max(n, len(s))
        q = np.quantile(s, [0.05, 0.25, 0.5, 0.75, 0.95])
        o = None if observed is None or observed.get(k) is None else float(observed[k])
        fields[name] = {"mean": float(s.mean()), "q05": q[0], "q25": q[1], "q50": q[2], "q75": q[3], "q95": q[4], "observed": o,
                        "in_90": None if o is None else bool(q[0] <= o <= q[4]), "in_50": None if o is None else bool(q[1] <= o <= q[3])}
    return _j({"schema": TIMEOUT_SCHEMA,
               "labels": {"status": "EXPERIMENTAL", "receipt_basis": receipt, "receipt_ns": receipt_ns, "checkpoint": "first_2h_media_timeout", "forecast_made_at": "halftime",
                          "source": source_label, "model": model, "method_version": method_version, "n_draws": n_draws or n, "observed_available": observed is not None,
                          "note": "Forecast of the state at the first second-half official TV timeout, made at halftime; observed values are the real timeout state. "
                                  "Team fouls are second-half counts (reset at the half). Research output; no execution or fill claim. "
                                  + ("Receipt times are reconstructed from event wall clocks, not recorded." if receipt == "reconstructed" else "Receipt times were recorded live.")},
               "fields": fields})
