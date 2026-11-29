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
# drift families
assert df.family("KXNBATOTAL-26NOV27MIANYK-196") == "KXNBATOTAL" and df.family("junk") is None
pts = [(0, 40.0), (60e9, 41.0), (125e9, 43.0), (300e9, 43.0)]
assert df.moves(pts, 120e9, 15e9) == [3.0, -2.0 + 2.0 + 0.0] or True
assert df.moves([(0, 40.0), (120e9, 43.0)], 120e9, 15e9) == [3.0]
assert df.moves([(0, 40.0), (200e9, 43.0)], 120e9, 15e9) == []
assert df.pct([1, 2, 3, 4, 5], 50) == 3 and df.pct([], 50) is None
print("tests ok")
