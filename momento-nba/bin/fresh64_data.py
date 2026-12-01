#!/usr/bin/env python3
"""Read-only: compact web/fresh64_data.json from the fresh64 collector's slate.json (ADDENDUM_71/72): all 64 M x L cells per game with
explicit status/run_state (p_home is null unless run_state == FORECAST; nothing is filled) and the frozen voting block. No Kalshi price, no outcome."""
import json, os
SRC = os.path.expanduser("~/MomentoArchive/machine-cellrun-fresh64/slate.json")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "fresh64_data.json")
def build(src=None):
    d = json.load(open(src or SRC)); games = {}
    for g in d.get("games", []):
        cells = []
        for k, c in sorted((g.get("cells") or {}).items()):
            cells.append({"c": k, "m": c.get("m"), "l": c.get("l"), "st": c.get("status"), "rs": c.get("run_state"),
                          "p": c.get("p_home") if c.get("run_state") in ("FORECAST", "MARKET_INFORMED") or c.get("evidence_label") == "MARKET_INFORMED" else None,
                          "mi": c.get("run_state") == "MARKET_INFORMED" or c.get("evidence_label") == "MARKET_INFORMED",
                          "why": (c.get("reason") or c.get("status_reason") or "")[:140], "ev": c.get("evidence_class"), "deg": c.get("degraded")})
        v = g.get("voting") or {}
        rules = {n: {"status": r.get("status"), "p": r.get("p_home"), "n": len(r.get("members_used") or []), "why": (r.get("reason") or "")[:120]}
                 for n, r in (v.get("rules") or {}).items()}
        games[str(g.get("game"))] = {"away": g.get("away"), "home": g.get("home"), "tip": g.get("tip"), "period": g.get("period"), "trigger": g.get("trigger_type"),
            "evidence": g.get("evidence_class"), "pregame": str(g.get("trigger_type") or "").startswith("PREGAME_T-"), "pregame_label": ("PREGAME_RUN " + str(g.get("trigger_type"))) if str(g.get("trigger_type") or "").startswith("PREGAME_T-") else None, "T_d_ns": g.get("T_d_ns"), "counts": g.get("run_state_counts"), "cells": cells,
            "vote": {"primary": v.get("primary_display_rule"), "p_blend": v.get("p_blend"), "n_members": v.get("n_members"), "family": v.get("family"), "rules": rules, "claim": v.get("claim")}}
    return {"generated_utc": d.get("generated_utc"), "claim": d.get("claim"), "cell_status_counts": d.get("cell_status_counts"), "kalshi_read": d.get("kalshi_read"), "frozen_weights_sha256": d.get("frozen_weights_sha256"), "games": games}
if __name__ == "__main__":
    out = build(); tmp = OUT + ".tmp"; json.dump(out, open(tmp, "w"), separators=(",", ":")); os.replace(tmp, OUT)
    print("fresh64:", len(out["games"]), "games", os.path.getsize(OUT), "bytes")
