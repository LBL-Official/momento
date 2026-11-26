"""Predeclared policy grid (frozen BEFORE any result was looked at). Every config is hashed (sha256 of its canonical JSON + the shared constants)."""
from __future__ import annotations
import hashlib, json

CONSTANTS = {"qty": 25, "budget_usd": 50, "loop_s": 4, "window_min": [5, 32], "flatten_min": 38, "tp_net_c": 1.25, "age_s": [60, 180, 300],
             "age_max_loss_c": 3.0, "ttl_s": 30, "adverse_c": 2.0, "ambig_s": 1.0, "default_latency_s": 1.0, "latency_sweep_s": [0.5, 1.5, 3.0],
             "v1": {"quote_edge_c": 2.0, "skew_c_per_10": 0.5, "take_edge_c": 5.0, "take_clip": 20, "min_spread_c": 5, "band_c": [25, 75]},
             "e2": {"drop_c": 4, "within_s": 10, "ask_move_c": 1, "fair_move_c": 1.5, "widen_c": 3, "pre_bid_band": [0.20, 0.80], "obs_delay_s": 1.0, "hold_s": 30, "spacing_s": 120},
             "taker_depth": {"cons": "print-supported (5 s of prints at >= bid after arrival)", "opt": "L1-assumed-sufficient"},
             "fills": {"cons": "prints strictly through our price", "opt": "prints at-or-through our price"}}

def _h(o) -> str: return hashlib.sha256(json.dumps(o, sort_keys=True).encode()).hexdigest()[:12]
CONST_HASH = _h(CONSTANTS)

ENTRIES = [{"id": "E0", "mode": "improve", "edge_c": 2, "note": "V1 baseline: min(floor(fair-2), bid+1, ask-1), one strike, qty 25, 30 s expiry, requote >=1c"}]
for e in (2, 3, 4):
    for m in ("join", "improve"):
        if (e, m) == (2, "improve"): continue            # identical to E0 (alias), not run twice
        ENTRIES.append({"id": "E1", "mode": m, "edge_c": e, "note": f"pre-resting at fair-{e}c, {m}"})
ENTRIES.append({"id": "E2", "mode": "reactive", "edge_c": None, "note": "bid the pre-drop bid after a local withdrawal, hold 30 s"})
EXITS = ["X0", "X1", "X2", "X3"]
CANCELS = ["none", "ttl30", "adverse"]

def entry_name(e): return e["id"] if e["id"] in ("E0", "E2") else f"E1-{e['mode']}{e['edge_c']}"

def all_policies():
    out = []
    for e in ENTRIES:
        cs = ["ttl30"] if e["id"] == "E2" else CANCELS
        for c in cs:
            for x in EXITS:
                p = {"entry": e["id"], "mode": e["mode"], "edge_c": e["edge_c"], "exit": x, "cancel": c}
                p["name"] = f"{entry_name(e)}|{x}|{c}"; p["hash"] = _h({"policy": {k: v for k, v in p.items() if k != "name"}, "const": CONST_HASH})
                out.append(p)
    return out

V1_NAME = "E0|X0|ttl30"
