"""Run: python3 tests/test_decision_coverage.py  (plain asserts; pending/latency logic only, synthetic values in memory)"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
import decision_coverage_data as dc
NS = dc.NS
T = 1000 * NS
# classify
assert dc.classify(T, T + 45 * NS, T + 999 * NS) == {"state": "DONE", "latency_s": 45.0, "age_s": None, "red": False}
assert dc.classify(T, None, T - 1)["state"] == "WAITING" and not dc.classify(T, None, T - 1)["red"]
assert not dc.classify(T, None, T + 120 * NS)["red"]                       # exactly 120 s is not "more than"
c = dc.classify(T, None, T + 121 * NS); assert c["state"] == "PENDING" and c["red"] and c["age_s"] == 121.0
assert dc.classify(T, T + 500 * NS, T + 900 * NS)["red"] is False         # done late is not pending
# decision_view: mac forecast -> computed by mac; hz1 only -> computed by hz1; neither -> pending/red; chain judged separately
d = {"T_d_ns": T}
v = dc.decision_view(d, {"first_forecast_ns": T + 60 * NS}, None, {"recorded_at_ns": T + 70 * NS}, T + 100 * NS)
assert v["earliest"] == "mac" and v["compute"]["latency_s"] == 60.0 and v["chain"]["latency_s"] == 70.0 and not v["red"]
v = dc.decision_view(d, {"first_forecast_ns": None, "counts": {"PENDING_COMPUTE": 53}}, {"computed": True}, None, T + 50 * NS)
assert v["earliest"] == "hz1" and v["compute"]["state"] == "DONE" and v["chain"]["state"] == "PENDING" and not v["red"]
v = dc.decision_view(d, None, None, None, T + 200 * NS)
assert v["earliest"] is None and v["compute"]["red"] and v["chain"]["red"] and v["red"]
v = dc.decision_view(d, {"first_forecast_ns": T + 10 * NS}, None, None, T + 300 * NS)
assert v["red"] and not v["compute"]["red"] and v["chain"]["red"]          # chain pending >120 s turns the row red
# summarize: median / max / oldest pending
vs = [dc.decision_view(d, {"first_forecast_ns": T + x * NS}, None, {"recorded_at_ns": T + 2 * x * NS}, T + 400 * NS) for x in (10, 20, 90)]
vs.append(dc.decision_view(d, None, None, None, T + 400 * NS))
s = dc.summarize(vs)
assert s["seen"] == 4 and s["computed"] == 3 and s["lat_mac"] == {"n": 3, "median_s": 20.0, "max_s": 90.0}
assert s["lat_chain"]["max_s"] == 180.0 and s["oldest_pending_s"] == 400.0 and s["compute_pending"] == 1 and s["red"]
assert dc.summarize([])["oldest_pending_s"] is None and dc.lat_stats([None]) == {"n": 0, "median_s": None, "max_s": None}
# observer-based: events win over write time; hz-1 earliest; baseline-only hz1 = computed without time
v = dc.decision_view(d, {"first_forecast_ns": T + 400 * NS}, None, None, T + 500 * NS, {"mac": T + 90 * NS, "hz1": T + 60 * NS})
assert v["mac"]["latency_s"] == 90.0 and v["mac"]["source"] == "observer" and v["hz1"]["latency_s"] == 60.0 and v["earliest"] == "hz1" and v["compute"]["latency_s"] == 60.0
v = dc.decision_view(d, {"first_forecast_ns": T + 40 * NS}, {"computed": True}, None, T + 500 * NS, {})
assert v["mac"]["source"] == "write_time" and v["earliest"] == "mac" and v["hz1"]["computed"] and v["hz1"]["state"] == "PENDING" and v["hz1"]["latency_s"] is None
v = dc.decision_view(d, None, None, None, T + 100 * NS, {"hz1": T + 80 * NS}); assert v["earliest"] == "hz1" and not v["red"] and v["mac"]["state"] == "PENDING"
s = dc.summarize([dc.decision_view(d, None, None, None, T + 500 * NS, {"mac": T + x * NS, "hz1": T + (x + 20) * NS}) for x in (10, 30, 50)])
assert s["lat_hz1"] == {"n": 3, "median_s": 50.0, "max_s": 70.0} and s["lat_mac"]["median_s"] == 30.0
# read_observer: baseline ignored for latency, first non-baseline wins
import json, tempfile
f = tempfile.mktemp(); open(f, "w").write("\n".join(json.dumps(r) for r in [
  {"event": "FIRST_FORECAST", "host": "mac", "decision_id": "a", "baseline": True, "ts_ns": 5},
  {"event": "FIRST_FORECAST", "host": "hz1", "decision_id": "a", "ts_ns": 9}, {"event": "FIRST_FORECAST", "host": "hz1", "decision_id": "a", "ts_ns": 7},
  {"event": "SEEN", "host": "mac", "decision_id": "a", "ts_ns": 1}]) + "\n")
o = dc.read_observer({"a"}, f)["a"]; os.remove(f)
assert o == {"mac_base": True, "hz1": 7}, o
# coverage monitor passthrough (temp file, never persisted)
dc.COVMON_LATEST = tempfile.mktemp()
json.dump({"schema": "timeout_coverage-1", "generated_utc": "x", "constants": {"TIMELY_S": 300}, "miss_causes": {"GRID_BACKLOG": 2},
           "summary": {"finished_games": {"n_games": 5, "all": {"expected": 68, "detected": 36}}, "all_games_incl_live": {"n_games": 15, "all": {"expected": 80}}}, "games": []}, open(dc.COVMON_LATEST, "w"))
m = dc.build()["coverage_monitor"]; os.remove(dc.COVMON_LATEST)
assert m["finished"]["expected"] == 68 and m["finished"]["n_games"] == 5 and m["miss_causes"] == {"GRID_BACKLOG": 2} and m["timely_s"] == 300
# host detection comparison
rows = [{"kind": "TRIGGER", "game_id": "g", "trigger_id": i, "trigger_type": ty, "eligibility": el} for i, ty, el in
        (("a", "TIMEOUT", "ELIGIBLE"), ("b", "END_Q1", "ELIGIBLE"), ("c", "TIMEOUT", "EXCLUDED_BATCH_RECEIPT"), ("d", "TIMEOUT", "ELIGIBLE"))]
ids = dc.in_scope_ids(rows, {"d"}); assert ids == {"g": {"a": "TIMEOUT", "b": "END_Q1"}}
cmpd = dc.compare_hosts(ids["g"], {"a": "TIMEOUT", "z": "END_Q2"})
assert cmpd["mac"]["TIMEOUT"] == 1 and cmpd["mac"]["END_Q1"] == 1 and cmpd["hz1"]["END_Q2"] == 1 and cmpd["only_mac"] == ["b"] and cmpd["only_hz1"] == ["z"]
assert dc.read_hz1_triggers("/nonexistent/x.sqlite")[2] is not None
print("tests ok")
