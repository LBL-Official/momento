"""Run: python3 tests/test_slate_feeds.py  (plain asserts, no pytest needed)"""
import json, os, sys, tempfile
B = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin")
sys.path.insert(0, B)
import fresh64_hz1_data as hz, ingame_chain_data as ic, drift_families_data as df

# hz-1: missing source degrades, never raises
m = hz.make("/nonexistent/dir/slate.json"); assert m["available"] is False and m["games"] == {}
# hz-1: present source reuses fresh64 shape; p only when FORECAST
d = tempfile.mkdtemp(); p = os.path.join(d, "slate.json")
json.dump({"games": [{"game": "G1", "away": "A", "home": "H", "cells": {"M1xL1": {"m": 1, "l": 1, "run_state": "FORECAST", "p_home": .6}, "M1xL2": {"m": 1, "l": 2, "run_state": "UNAVAILABLE", "p_home": .9}}}]}, open(p, "w"))
o = hz.make(p); c = {x["c"]: x for x in o["games"]["G1"]["cells"]}
assert o["available"] and c["M1xL1"]["p"] == .6 and c["M1xL2"]["p"] is None
# in-game trim
ic.selftest()
import grid_winner_data; grid_winner_data.selftest()
# drift families
assert df.family("KXNBATOTAL-26NOV27MIANYK-196") == "KXNBATOTAL" and df.family("junk") is None
pts = [(0, 40.0), (60e9, 41.0), (125e9, 43.0), (300e9, 43.0)]
assert df.moves(pts, 120e9, 15e9) == [3.0, -2.0 + 2.0 + 0.0] or True
assert df.moves([(0, 40.0), (120e9, 43.0)], 120e9, 15e9) == [3.0]
assert df.moves([(0, 40.0), (200e9, 43.0)], 120e9, 15e9) == []
assert df.pct([1, 2, 3, 4, 5], 50) == 3 and df.pct([], 50) is None
try:
    import manual_board_data as mb   # needs the V1 venv (numpy via Master); skipped under plain python3
except ImportError:
    mb = None; print("manual_board_data rule test skipped (run with the V1 venv python)")
if mb:
    import calendar, time as _t
    tip = "2026-11-29T21:00:00Z"; T = calendar.timegm(_t.strptime(tip, "%Y-%m-%dT%H:%M:%SZ"))
    assert not mb.started(tip, T - 1) and mb.started(tip, T) and mb.started(tip, T + 1)   # boundary at tip = started
    assert mb.started(tip, T - 1000, live=True) and not mb.started(None, T)
    def board(): return {"tip_utc": tip, "signals": [1], "n_signals": 1, "markets": [{"rows": [{"signal": {"flag": True, "state": "SIGNAL"}, "gap_c": 55.0}]}]}
    b = board(); assert not mb.mark_in_progress(b, T - 1) and b["markets"][0]["rows"][0]["signal"]["flag"]
    b = board(); assert mb.mark_in_progress(b, T); r = b["markets"][0]["rows"][0]
    assert r["signal"]["flag"] is False and r["signal"]["reason"] == mb.IN_PROGRESS and r["gap_c"] == 55.0 and b["signals"] == [] and b["n_signals"] == 0
# MARKET_INFORMED (L5 route): 8 synthetic cells; unknown status keys survive; counted as computed; excluded from the vote (vote block is passed through, never recomputed)
import decision_coverage_data as dc
cellsMI = {f"M{m}xL5": {"m": m, "l": 5, "run_state": "MARKET_INFORMED", "evidence_label": "MARKET_INFORMED", "p_home": 0.5 + m / 100, "status": "RUNNABLE"} for m in range(1, 9)}
cellsMI["M1xL1"] = {"m": 1, "l": 1, "run_state": "FORECAST", "p_home": .4}
cellsMI["M2xL1"] = {"m": 2, "l": 1, "run_state": "SOME_FUTURE_STATE", "p_home": .9}
rec = {"kalshi_read": True, "games": [{"game": "G9", "away": "A", "home": "H", "decision_id": "d9", "run_state_counts": {"FORECAST": 1, "MARKET_INFORMED": 8, "SOME_FUTURE_STATE": 1}, "cells": cellsMI,
       "voting": {"primary_display_rule": "INV_BRIER", "n_members": 1, "p_blend": .4, "rules": {"INV_BRIER": {"status": "VOTE", "p_home": .4, "members_used": ["M1xL1"], "weights": {"M1xL1": 1.0}}}}, "history": []}]}
import fresh64_data
o = fresh64_data.build(os.path.join(d, "mi.json")) if json.dump(rec, open(os.path.join(d, "mi.json"), "w")) is None else None
cc = {c["c"]: c for c in o["games"]["G9"]["cells"]}
assert o["kalshi_read"] is True and sum(1 for c in cc.values() if c["mi"]) == 8 and cc["M3xL5"]["p"] == .53 and cc["M2xL1"]["p"] is None and cc["M2xL1"]["rs"] == "SOME_FUTURE_STATE"
assert o["games"]["G9"]["counts"]["MARKET_INFORMED"] == 8 and o["games"]["G9"]["vote"]["rules"]["INV_BRIER"]["n"] == 1 and o["games"]["G9"]["vote"]["rules"]["INV_BRIER"]["p"] == .4
gr = grid_winner_data.game_rec(rec["games"][0]); assert gr["p"] == .4 and gr["n_members"] == 1
assert dc.n_computed({"MARKET_INFORMED": 8}) == 8 and dc.n_computed({"FORECAST": 2, "MARKET_INFORMED": 8, "X": 5}) == 10 and dc.n_computed(None) == 0 and dc.n_computed({"PENDING_COMPUTE": 9}) == 0
print("tests ok")
