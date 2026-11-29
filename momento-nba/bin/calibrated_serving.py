#!/usr/bin/env python3
"""Pure-python serving layer for the ADDENDUM_93 derived period-market calibration (read-only; no numpy; no network).
Input: per-path home/away points of a game (the board's `_team_pts` lists), the frozen file DERIVED_FROZEN_v1.json (fitted on 2023-24 dev train games, gated on later test games).
Output per market group: calibrated probabilities where the registered gate passed, else the flat league-average baseline, with the honest label.
Cells: winner/tie q1,q2,q3,q4,h1,h2 ; quantities h2_total, h2_margin, tt_h1_home, tt_h1_away, tt_full_home, tt_full_away.
Never VERIFIED. Missing/unregistered frozen file -> everything flat (FLAT_BASELINE), never CALIBRATED.
JSON shape of serve_game(): {"frozen":{"addendum","registered","train_last","test_first"},
  "period_winner":{cell:{"label":"CALIBRATED|FLAT_BASELINE","served":"calibrated|flat","p":{"home":x,"tie":x,"away":x},"engine_raw":{...},"note":str}},
  "quantity":{q:{"label","served","mean","sd","ladder":{"strikes":[..],"p_over":[..]},"note"}}}"""
import json, math, os, sys

ARCH = os.path.expanduser("~/MomentoArchive/machine-markets")
FROZEN = os.environ.get("DERIVED_FROZEN", os.path.join(ARCH, "derived_cal", "DERIVED_FROZEN_v1.json"))
CELLS = ("q1", "q2", "q3", "q4", "h1", "h2")
QUANT = ("h2_total", "h2_margin", "tt_h1_home", "tt_h1_away", "tt_full_home", "tt_full_away")
LAB_CAL, LAB_FLAT = "CALIBRATED", "FLAT_BASELINE"
NOTE_CAL = "calibrated: frozen dev-fitted recalibration beat the flat baseline on strictly later dev test games (ADDENDUM_93 gate); development-grade, not an edge claim"
NOTE_FLAT = "flat league-average baseline (2022-23): the engine does not beat it on dev test games, so the baseline is served"


def load_frozen(path=FROZEN):
    try:
        f = json.load(open(path))
    except (OSError, ValueError):
        return None
    if f.get("schema") != "derived_frozen_v1" or str(f.get("addendum", "UNREGISTERED")).startswith("UNREGISTERED"):
        return None
    return f


def _sig(x):
    return 1.0 / (1.0 + math.exp(-x))


def _logit(p):
    return math.log(p / (1.0 - p))


def _counts(c):
    t = float(sum(c.values())); return [(float(k), v / t) for k, v in c.items()]


def _flat3(fr, cell):
    m = _counts(fr["flat"][cell]["margin_counts"]); gt = sum(w for k, w in m if k > 0); lt = sum(w for k, w in m if k < 0); tie = sum(w for k, w in m if k == 0)
    tie = min(max(tie, 0.005), 0.6); lead = gt / (gt + lt)
    return {"home": round((1 - tie) * lead, 5), "tie": round(tie, 5), "away": round((1 - tie) * (1 - lead), 5)}


def serve_winner(fr, cell, home, away):
    """home/away: per-path points of the cell (h2 = Q3+Q4(+OT) paths). Returns the served 3-way probabilities."""
    flat = _flat3(fr, cell) if fr else None
    if not fr or not home or len(home) != len(away):
        return {"label": LAB_FLAT, "served": "flat", "p": flat, "engine_raw": None, "note": NOTE_FLAT + " (no usable paths)" if flat else "no frozen file"}
    n = len(home); d = [h - a for h, a in zip(home, away)]
    pH, pT, pA = sum(1 for x in d if x > 0) / n, sum(1 for x in d if x == 0) / n, sum(1 for x in d if x < 0) / n
    lead = min(max(pH / max(1e-9, pH + pA), 0.002), 0.998)
    raw = {"home": round(pH, 5), "tie": round(pT, 5), "away": round(pA, 5)}
    if fr["gate"].get("winner_" + cell) == "calibrated":
        w = fr["winner_params"][fr["winner_group_of_cell"][cell]]
        p = _sig(w["platt_intercept"] + w["platt_slope"] * _logit(lead)); tie = min(max(w["tie_scale"] * pT, 0.005), 0.6)
        return {"label": LAB_CAL, "served": "calibrated", "p": {"home": round((1 - tie) * p, 5), "tie": round(tie, 5), "away": round((1 - tie) * (1 - p), 5)}, "engine_raw": raw, "note": NOTE_CAL}
    return {"label": LAB_FLAT, "served": "flat", "p": flat, "engine_raw": raw, "note": NOTE_FLAT}


def _over(vals, strikes):
    """vals: [(value, mass)] -> P(X > strike)."""
    return [round(sum(w for v, w in vals if v > s), 5) for s in strikes]


def _strikes(vals, k=4.5):
    mu = sum(v * w for v, w in vals); sd = math.sqrt(sum((v - mu) ** 2 * w for v, w in vals)); lo = math.floor(mu - k * sd) + 0.5
    return mu, sd, [lo + i for i in range(int(2 * k * sd) + 2)]


def serve_quantity(fr, q, home, away, strikes=None):
    """q in QUANT. home/away: per-path points for the relevant span (h2: Q3+Q4 paths; tt_h1: H1 paths; tt_full: Q1-Q4 paths). Returns ladder on `strikes` (default: auto grid)."""
    flat_vals = None
    if fr:
        cell = "h2" if q.startswith("h2") else "h1" if q.startswith("tt_h1") else "full"; blk = fr["flat"][cell]
        key = "margin_counts" if q.endswith("margin") else "home_counts" if q.endswith("home") else "away_counts" if q.endswith("away") else "total_counts"
        flat_vals = _counts(blk[key])
    cal = fr and fr["gate"].get(q) == "calibrated" and home and len(home) == len(away)
    if cal:
        x = [(h - a) if q.endswith("margin") else (h + a) if q.endswith("total") else (h if q.endswith("home") else a) for h, a in zip(home, away)]
        p = fr["quant_params"][q]; m = sum(x) / len(x); cen = p["alpha"] + p["beta"] * m
        vals = [(cen + p["scale"] * (v - m), 1.0 / len(x)) for v in x]; label, served, note = LAB_CAL, "calibrated", NOTE_CAL
    elif flat_vals:
        vals, label, served, note = flat_vals, LAB_FLAT, "flat", NOTE_FLAT
    else:
        return {"label": "NO_MODEL", "served": None, "note": "no frozen file", "ladder": None}
    mu, sd, grid = _strikes(vals); st = list(strikes) if strikes else grid
    return {"label": label, "served": served, "mean": round(mu, 3), "sd": round(sd, 3), "ladder": {"strikes": st, "p_over": _over(vals, st)}, "note": note}


def serve_game(fr, paths, strikes=None):
    """paths: {"q1":(h,a),..,"q4":(h,a),"h1":(h,a),"h2":(h,a),"full":(h,a)} lists of per-path points (any missing key -> that market is served flat).
    strikes: optional {q: [strikes]} for quantity ladders (e.g. the Kalshi-listed lines)."""
    strikes = strikes or {}; out = {"frozen": None, "period_winner": {}, "quantity": {}}
    if fr:
        out["frozen"] = {"addendum": fr["addendum"], "registered": True, "train_last": fr["fit"]["train_last"], "test_first": fr["fit"]["test_first"], "gate": fr["gate"]}
    for c in CELLS:
        h, a = paths.get(c, (None, None)); out["period_winner"][c] = serve_winner(fr, c, h, a)
    for q in QUANT:
        src = "h2" if q.startswith("h2") else "h1" if q.startswith("tt_h1") else "full"; h, a = paths.get(src, (None, None))
        out["quantity"][q] = serve_quantity(fr, q, h, a, strikes.get(q))
    return out


def group_status(fr):
    """Label per board group for pages/briefs: what is CALIBRATED, what is FLAT_BASELINE, what has no calibration yet."""
    g = fr["gate"] if fr else {}
    s = {k: ("CALIBRATED" if v == "calibrated" else "FLAT_BASELINE") for k, v in g.items()}
    pf = load_props_frozen()
    ps = props_group_status(pf) if pf else {}
    s.update({"props_pts_reb_ast_3pt": ("; ".join(f"{k}={v}" for k, v in ps.items()) if ps else "UNCALIBRATED (no props frozen file)"), "pra_stl_blk_stock": "NO_MODEL"})
    return s


# ---------------------------------------------------------------------------------------------------------------- ADDENDUM_94 player props (pts, reb, ast, fg3m)
PROPS_FROZEN = os.environ.get("PROPS_FROZEN", os.path.join(ARCH, "props_cal", "PROPS_FROZEN_v1.json"))
PROP_STATS = ("pts", "reb", "ast", "fg3m")
PLAB = {"calibrated": "CALIBRATED", "baseline": "BASELINE", "uncal": "UNCALIBRATED"}
PNOTE = {"calibrated": "calibrated: frozen dev-fitted recalibration of the props model beat the player season-to-date baseline on strictly later dev test games (ADDENDUM_94 gate); conditional on the player playing; the recalibration itself moves Brier by under 0.0002 versus the raw model (the gain is the model over the baseline); development-grade, not an edge claim",
         "baseline": "player season-to-date rate baseline: the recalibrated props model did not beat it on dev test games (ADDENDUM_94), so the baseline is served; conditional on the player playing",
         "uncal": "uncalibrated props model: the recalibration did not beat the season-to-date baseline on dev test games (ADDENDUM_94) and the model was no worse than the baseline on train; not calibrated; conditional on the player playing"}


def load_props_frozen(path=PROPS_FROZEN):
    try:
        f = json.load(open(path))
    except (OSError, ValueError):
        return None
    if f.get("schema") != "props_frozen_v1" or str(f.get("addendum", "UNREGISTERED")).startswith("UNREGISTERED"):
        return None
    return f


def _tier(mu, edges):
    return sum(1 for e in edges if mu >= e)


def _pbucket(fr, stat, k):
    g = fr["grid"][stat]; kk = min(max(int(k), g[0]), g[-1]); return fr["bucket"][stat][str(kk)]


def _pcal(fr, stat, k, p):
    """frozen shrunk recalibration (logit scale): bucket intercept + (1+d)*logit."""
    eps = fr["eps"]; z = _logit(min(max(p, eps), 1 - eps)); m = fr["params"][stat][fr["served_member"]]
    return _sig(z + m["a"][_pbucket(fr, stat, k)] + m["d"] * z)


def _pbase(fr, stat, k, mu_min, std_games=None, std_hits=None):
    """season-to-date baseline: (hits + m*prior)/(games + m); prior = frozen train league rate of the minutes tier. Without season-to-date counts it is the tier prior alone (flagged)."""
    g = fr["grid"][stat]; kk = str(min(max(int(k), g[0]), g[-1])); b = fr["baseline"]
    prior = b["prior"][stat][kk][_tier(mu_min, b["prior_tier_edges"])]
    if std_games is None or std_hits is None:
        return prior, False
    return (std_hits + b["m"] * prior) / (std_games + b["m"]), True


def serve_prop(fr, stat, k, p_model, mu_min=None, std_games=None, std_hits=None):
    """One prop P(X >= k | player plays). p_model = survival from the props model draws (props.model, frozen PARAMS_v1) for threshold k.
    Returns {"label","served","p","p_model_raw","note"}; the served variant is the frozen per-stat gate outcome (ADDENDUM_94). No frozen file -> the raw model, UNCALIBRATED.
    When the served variant is the baseline, std_games/std_hits (the player's prior played games this season and how many reached k) are needed; if absent the tier prior is returned and flagged."""
    raw = None if p_model is None else round(float(p_model), 5)
    if not fr or stat not in PROP_STATS or fr["gate"].get(stat) is None:
        return {"label": PLAB["uncal"], "served": "uncal", "p": raw, "p_model_raw": raw, "note": "no registered props calibration: raw model, not calibrated; conditional on the player playing"}
    served = fr["gate"][stat]["served"]
    if served == "shrunk" and p_model is not None:
        return {"label": PLAB["calibrated"], "served": "calibrated", "p": round(_pcal(fr, stat, k, float(p_model)), 5), "p_model_raw": raw, "note": PNOTE["calibrated"]}
    if served == "baseline" and mu_min is not None:
        p, full = _pbase(fr, stat, k, float(mu_min), std_games, std_hits)
        return {"label": PLAB["baseline"], "served": "baseline", "p": round(p, 5), "p_model_raw": raw, "note": PNOTE["baseline"] + ("" if full else " (no season-to-date counts supplied: minutes-tier prior only)")}
    return {"label": PLAB["uncal"], "served": "uncal", "p": raw, "p_model_raw": raw, "note": PNOTE["uncal"]}


def props_group_status(fr):
    return {s: (PLAB.get({"shrunk": "calibrated"}.get(v["served"], v["served"]), "UNCALIBRATED")) for s, v in (fr["gate"].items() if fr else [])}
