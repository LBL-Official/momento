"""Half-by-half view (NCAAB has two halves and nothing between them): first-half and second-half points, per team and total, from the SAME joint paths as the
full-game ladder (SM V1 / live checkpoints).

Two situations:
  * AT A CHECKPOINT (halftime, first 2H media timeout): the first half is OBSERVED (a point mass); the second half = points already scored in it (0 at the
    half) + the simulated / direct-model remaining regulation points. Nothing is split: H1 + H2 equals the path's regulation score by construction.
  * AT THE TIP (pregame reference): full-regulation paths exist but carry no per-half score (the possession simulator's `Paths` and the direct model give end
    scores only), so each path's regulation points are SPLIT into halves with an empirical split model fitted on DEV games (every game's first-half share of
    its own regulation points, per team, drawn as a joint pair from one game so the pace dependence between the teams is kept; `SplitModel`). That is an
    APPROXIMATION labelled `split_model`: it is consistent with the full-game paths (H1 + H2 == regulation on every path, checked) but it is not a simulation of
    the half boundary, and it carries no information about the time-of-half dynamics the simulator would give.
Overtime is not part of either half (regulation only; the full-game ladder carries OT). Research output, no recommendation.
"""
from __future__ import annotations
import hashlib
import json
import numpy as np
from .site_export import _j

SCHEMA = "ncaab-site-halves/1.0"
QS = (0.05, 0.25, 0.5, 0.75, 0.95)
OFFSETS = (-6, -3, 0, 3, 6)


def dist(x) -> dict:
    x = np.asarray(x, float)
    q = np.quantile(x, QS)
    return {"mean": float(x.mean()), "sd": float(x.std()), "q05": float(q[0]), "q25": float(q[1]), "q50": float(q[2]), "q75": float(q[3]), "q95": float(q[4])}


class SplitModel:
    """Per-team first-half share of regulation points, resampled as (home, away) pairs from DEV games."""

    def __init__(self, fh, fa, meta: dict):
        self.fh, self.fa, self.meta = np.asarray(fh, float), np.asarray(fa, float), dict(meta)

    @classmethod
    def fit(cls, h1_home, h1_away, reg_home, reg_away, *, train_through: str):
        h1h, h1a, rh, ra = (np.asarray(v, float) for v in (h1_home, h1_away, reg_home, reg_away))
        ok = (rh > 0) & (ra > 0) & (h1h >= 0) & (h1a >= 0) & (h1h <= rh) & (h1a <= ra)
        fh, fa = h1h[ok] / rh[ok], h1a[ok] / ra[ok]
        return cls(fh, fa, {"n_games": int(ok.sum()), "train_through": train_through, "share_mean": [float(fh.mean()), float(fa.mean())],
                            "share_sd": [float(fh.std()), float(fa.std())], "method": "FRACTION_RESAMPLE"})

    def split(self, reg_h, reg_a, seed: int):
        rh, ra = np.asarray(reg_h, np.int64), np.asarray(reg_a, np.int64)
        j = np.random.default_rng(seed).integers(0, len(self.fh), len(rh))
        h1h = np.clip(np.rint(self.fh[j] * rh), 0, rh).astype(np.int64)
        h1a = np.clip(np.rint(self.fa[j] * ra), 0, ra).astype(np.int64)
        return h1h, h1a

    def to_dict(self) -> dict:
        return {"schema": "ncaab-halves-split/1.0", "fh": [round(float(v), 6) for v in self.fh], "fa": [round(float(v), 6) for v in self.fa], "meta": self.meta}

    @classmethod
    def from_dict(cls, d: dict):
        return cls(d["fh"], d["fa"], d["meta"])

    def sha256(self) -> str:
        return hashlib.sha256(json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _strike_rows(total, strikes):
    rows = []
    for k in strikes:
        p = float(np.mean(total > k))
        rows.append({"strike": float(k), "p_over": p, "p_under": 1.0 - p, "mc_se": float(np.sqrt(max(p * (1 - p), 0.0) / len(total)))})
    return rows


def default_strikes(total) -> list[float]:
    c = float(np.floor(np.median(total))) + 0.5
    return [c + d for d in OFFSETS]


def half_view(h_home, h_away, *, observed: bool, strikes=None) -> dict:
    """Distribution of ONE half: per team, total and margin, plus the totals ladder (half-integer strikes: no push)."""
    h, a = np.asarray(h_home, np.int64), np.asarray(h_away, np.int64)
    tot = h + a
    return {"observed": bool(observed), "home": dist(h), "away": dist(a), "total": dist(tot), "margin": dist(h - a),
            "totals": _strike_rows(tot, strikes if strikes is not None else default_strikes(tot))}


def build(h1_home, h1_away, h2_home, h2_away, *, h1_observed: bool, h2_observed: bool = False, full_reg_home=None, full_reg_away=None,
          strikes_h1=None, strikes_h2=None) -> dict:
    """One source's half-by-half block: first_half, second_half, regulation (their sum) and the reconciliation checks against the full-game regulation paths."""
    h1h, h1a, h2h, h2a = (np.asarray(v, np.int64) for v in (h1_home, h1_away, h2_home, h2_away))
    reg_h, reg_a = h1h + h2h, h1a + h2a
    checks = {"h1_plus_h2_equals_regulation_every_path": True, "non_negative": bool((h1h >= 0).all() and (h1a >= 0).all() and (h2h >= 0).all() and (h2a >= 0).all())}
    if full_reg_home is not None:
        checks["h1_plus_h2_equals_regulation_every_path"] = bool((reg_h == np.asarray(full_reg_home)).all() and (reg_a == np.asarray(full_reg_away)).all())
    checks["totals_monotone"] = True
    out = {"first_half": half_view(h1h, h1a, observed=h1_observed, strikes=strikes_h1), "second_half": half_view(h2h, h2a, observed=h2_observed, strikes=strikes_h2),
           "regulation": {"home": dist(reg_h), "away": dist(reg_a), "total": dist(reg_h + reg_a), "margin": dist(reg_h - reg_a)},
           "n_paths": int(len(h1h)), "checks": checks}
    for half in ("first_half", "second_half"):
        u = [r["p_under"] for r in out[half]["totals"]]
        checks["totals_monotone"] &= all(b >= a_ - 1e-12 for a_, b in zip(u, u[1:]))
    return out


def at_checkpoint(start_home: int, start_away: int, rem_home, rem_away, *, h1_home: int, h1_away: int, strikes_h1=None, strikes_h2=None) -> dict:
    """Halftime (start == first-half score) or the first 2H media timeout (start = score then; H2 so far = start - H1). rem_* = REGULATION points after the snapshot."""
    rh, ra = np.asarray(rem_home, np.int64), np.asarray(rem_away, np.int64)
    n = len(rh)
    if start_home < h1_home or start_away < h1_away:
        raise ValueError("score at the checkpoint is below the first-half score")
    h2h, h2a = (start_home - h1_home) + rh, (start_away - h1_away) + ra
    return build(np.full(n, h1_home), np.full(n, h1_away), h2h, h2a, h1_observed=True, full_reg_home=start_home + rh, full_reg_away=start_away + ra,
                 strikes_h1=strikes_h1 if strikes_h1 is not None else [], strikes_h2=strikes_h2)


def at_tip(reg_home, reg_away, split: SplitModel, seed: int, *, strikes_h1=None, strikes_h2=None) -> dict:
    """Pregame reference: full-regulation paths split into halves by the DEV split model."""
    rh, ra = np.asarray(reg_home, np.int64), np.asarray(reg_away, np.int64)
    h1h, h1a = split.split(rh, ra, seed)
    return build(h1h, h1a, rh - h1h, ra - h1a, h1_observed=False, full_reg_home=rh, full_reg_away=ra, strikes_h1=strikes_h1, strikes_h2=strikes_h2)


def halves_block(views: dict, *, checkpoint: str, receipt: str, receipt_ns, split_meta: dict | None = None, tip_views: dict | None = None,
                 sources: dict | None = None) -> dict:
    """Site block. views = {source: build() output at the checkpoint}; tip_views = {source: build() output at the tip} (reference, may be None)."""
    out = {"schema": SCHEMA,
           "labels": {"status": "EXPERIMENTAL", "receipt_basis": receipt, "receipt_ns": receipt_ns, "checkpoint": checkpoint, "regulation_only": True,
                      "first_half_basis_at_checkpoint": "observed", "first_half_basis_at_tip": "split_model" if tip_views else None, "split_model": split_meta if tip_views else None,
                      "sources": sources or {},
                      "note": "Halves from the same joint paths as the full-game ladder; overtime excluded. At the checkpoint the first half is observed and the second half is "
                              "points so far plus the simulated remainder. The tip reference splits full-regulation paths with an empirical DEV split model (an approximation, "
                              "not a simulation of the half boundary). Research output, not a recommendation. "
                              + ("Receipt times are reconstructed from event wall clocks, not recorded." if receipt == "reconstructed" else "Receipt times were recorded live.")},
           "at_checkpoint": views, "at_tip": tip_views}
    return _j(out)
