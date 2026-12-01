#!/usr/bin/env python3
"""Read-only: web/grid_winner.json, the 64-grid ensemble as a GAME-WINNER model (owner-approved for display, development evidence, no edge claim).
Source of record: hz-1 copy ~/MomentoArchive/machine-cellrun-fresh64-hz1/slate.json (the Mac copy is frozen and not used). Per game: latest decision's voting block (primary rule,
p per rule, n members, weights of the primary rule), the vote history (p_blend by decision), score/clock joined from web/ingame_chain.json by decision_id when present, and the
pregame M5..M8 anchor equal mean (labelled as such). Nothing is filled: no members -> vote null ('no vote yet'). Only the full-game winner (MONEYLINE_HOME_WIN) has a vote; no period-winner votes exist.
No Kalshi price, no outcome. Self-check: python3 bin/grid_winner_data.py --selftest"""
import json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.expanduser("~/MomentoArchive/machine-cellrun-fresh64-hz1/slate.json")
OUT = os.path.join(HERE, "..", "web", "grid_winner.json")
CHAIN = os.path.join(HERE, "..", "web", "ingame_chain.json")
PRE = "M5 M6 M7 M8".split()


def anchor_mean(cells):
    """Equal mean of the distinct M5..M8 pregame anchors (one per M; anchors repeat across L). None when no anchor is present."""
    per = {}
    for c in (cells or {}).values():
        a = (c or {}).get("anchor") or {}
        if c.get("m") in PRE and a.get("p_home") is not None:
            per.setdefault(c["m"], a["p_home"])
    return (sum(per.values()) / len(per), sorted(per)) if per else (None, [])


def game_rec(g, chain_by_dec=None):
    v = g.get("voting") or {}
    rules = {n: {"status": r.get("status"), "p": r.get("p_home"), "n": len(r.get("members_used") or [])} for n, r in (v.get("rules") or {}).items()}
    pr = v.get("primary_display_rule")
    prim = (v.get("rules") or {}).get(pr) or {}
    p = prim.get("p_home") if prim.get("status") == "VOTE" and prim.get("p_home") is not None else None
    nm = len(prim.get("members_used") or [])
    if nm == 0:
        p = None
    pre, pre_m = anchor_mean(g.get("cells"))
    st = (chain_by_dec or {}).get(g.get("decision_id")) or {}
    return {"away": g.get("away"), "home": g.get("home"), "tip": g.get("tip"), "decision_id": g.get("decision_id"), "T_d_ns": g.get("T_d_ns"), "period": g.get("period"),
            "trigger": g.get("trigger_type"), "pregame": str(g.get("trigger_type") or "").startswith("PREGAME_T-"), "rule": pr, "p": p, "n_members": nm if p is not None else 0, "n_members_total": v.get("n_members"), "rules": rules,
            "weights": prim.get("weights") if p is not None else None, "state": st.get("state"), "no_vote_reason": None if p is not None else (prim.get("reason") or "no members forecast for this decision"),
            "pregame_anchor_mean": pre, "pregame_anchor_members": pre_m,
            "history": [{"T_d_ns": h.get("T_d_ns"), "period": h.get("period"), "trigger": h.get("trigger_type"), "p": h.get("p_blend"), "n": h.get("n_members")} for h in g.get("history") or []]}


def make(src=SRC, chain=CHAIN):
    try:
        d = json.load(open(src))
    except (OSError, ValueError) as e:
        return {"available": False, "reason": f"hz-1 slate.json {type(e).__name__}", "games": {}}
    by = {}
    try:
        for gm in json.load(open(chain)).get("games", []):
            for x in gm.get("decisions", []):
                by[x["key"].split("|")[-1]] = {"state": x.get("state")}
    except (OSError, ValueError, KeyError):
        pass
    return {"available": True, "built_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "source": "hz-1 fresh64 slate.json", "source_generated_utc": d.get("generated_utc"),
            "source_mtime_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(os.path.getmtime(src))),
            "label": "ENSEMBLE (development evidence; owner-approved for display)", "horizons": ["game"],
            "games": {str(g.get("game")): game_rec(g, by) for g in d.get("games", [])}}


def selftest():
    cells = {"M5xL1": {"m": "M5", "anchor": {"p_home": .4}}, "M5xL2": {"m": "M5", "anchor": {"p_home": .4}}, "M8xL1": {"m": "M8", "anchor": {"p_home": .6}}, "M3xL1": {"m": "M3", "anchor": {"p_home": .9}}, "M6xL1": {"m": "M6", "anchor": None}}
    assert anchor_mean(cells) == (0.5, ["M5", "M8"]) and anchor_mean({}) == (None, [])
    g = {"game": "G", "decision_id": "d", "cells": cells, "voting": {"primary_display_rule": "INV_BRIER", "n_members": 2, "rules": {"INV_BRIER": {"status": "VOTE", "p_home": .3, "members_used": ["a", "b"], "weights": {"a": .5, "b": .5}}}}, "history": []}
    r = game_rec(g, {"d": {"state": {"period": 2}}}); assert r["p"] == .3 and r["n_members"] == 2 and r["state"] == {"period": 2} and r["pregame_anchor_mean"] == .5
    g["voting"]["rules"]["INV_BRIER"] = {"status": "NO_WEIGHTED_MEMBER", "p_home": None, "members_used": [], "reason": "none"}
    r = game_rec(g); assert r["p"] is None and r["n_members"] == 0 and r["no_vote_reason"] == "none"
    g["voting"] = None; r = game_rec(g); assert r["p"] is None and r["rule"] is None
    assert make("/nonexistent/x")["available"] is False
    print("grid_winner selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        out = make(); tmp = OUT + ".tmp"; json.dump(out, open(tmp, "w"), separators=(",", ":")); os.replace(tmp, OUT)
        print("grid_winner:", len(out["games"]), "games, with vote:", sum(1 for g in out["games"].values() if g["p"] is not None))
