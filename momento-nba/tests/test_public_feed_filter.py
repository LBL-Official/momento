"""Run: python3 tests/test_public_feed_filter.py   (plain asserts, stdlib only, no network).
Synthetic input per file type, fail-closed behaviour (unknown file, unknown fields, leaking text), CLI atomicity, and the
REAL current web/*.json (scan must pass; prints before/after field counts)."""
import json, os, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import public_feed_filter as pf

def run(files):
    return pf.filter_feed(files)

def blob(o): return json.dumps(o)

# ---------- synthetic: slate / live / periods
slate = {"built_utc": "t", "label": "Model forecast. Not a trading signal. No Kalshi price is an input.", "kalshi_note": "x",
         "games": [{"gid": "1", "home": "A", "away": "B", "p_home": 0.6, "total_ladder": [{"x": 1.5, "v": {"pace": .5}}],
                    "kalshi_mid_c": 55, "gap_c": 5.0, "signal": {"flag": True}}]}
pub, man, rep, viol = run({"slate_data.json": slate})
s = pub["slate_data.json"]
assert not viol and s["games"][0]["p_home"] == 0.6 and "kalshi_mid_c" not in s["games"][0] and "gap_c" not in s["games"][0]
assert "signal" not in s["games"][0] and "kalshi_note" not in s and "No market prices are shown" in s["label"]
assert man["public_mode"] is True and man["files"]["slate_data.json"]["sha256"]

# ---------- fresh64: L5 cells neutral, mi flag gone, counts renamed
cells = [{"c": "M1xL1", "m": "M1", "l": "L1", "st": "RUNNABLE", "rs": "FORECAST", "p": .4, "mi": False, "why": "ok", "ev": "P", "deg": False},
         {"c": "M1xL5", "m": "M1", "l": "L5", "st": "PENDING_OWNER", "rs": "NOT_RUN_PENDING_OWNER", "p": .9, "mi": True,
          "why": "PENDING_OWNER: L5 consumes a Kalshi quote as an input (MARKET_INFORMED)", "ev": "P", "deg": False}]
f64 = {"generated_utc": "t", "claim": "none", "cell_status_counts": {"RUNNABLE": 1, "PENDING_OWNER": 1}, "kalshi_read": False,
       "frozen_weights_sha256": "ab", "games": {"1": {"away": "B", "home": "A", "cells": cells, "counts": {"FORECAST": 1, "NOT_RUN_PENDING_OWNER": 1},
                                                      "vote": {"primary": "INV_BRIER", "p_blend": .5, "rules": {}}}}}
pub, man, rep, viol = run({"fresh64_data.json": f64, "fresh64_hz1_data.json": f64})
g = pub["fresh64_data.json"]["games"]["1"]
assert not viol and g["cells"][0]["p"] == .4 and "mi" not in g["cells"][0]
assert g["cells"][1]["p"] is None and g["cells"][1]["rs"] == "NOT_SHOWN" and g["cells"][1]["why"] == "not shown"
assert g["counts"] == {"FORECAST": 1, "NOT_SHOWN": 1} and pub["fresh64_data.json"]["cell_status_counts"] == {"RUNNABLE": 1, "NOT_SHOWN": 1}
assert man["stripped_fields"]["fresh64_data.json"]["not_shown_cells"] == 1
assert "kalshi_read" not in pub["fresh64_data.json"]

# ---------- manual board: market columns, pinnacle, ticker, drift, signals all gone; model content kept
row_model = {"line": "Over 220.5", "side": None, "strike": 220.5, "ticker": "KXNBATOTAL-1", "model": {"p": .5, "ci_lo": .4, "ci_hi": .6, "n": 400, "kalshi_mid_outside_ci": False},
             "alt": None, "kalshi": {"bid_c": 1, "ask_c": 3, "mid_c": 2, "age_s": 5}, "gap_c": 3.0, "signal": {"flag": True},
             "pinnacle": {"p": .5, "devig": "power", "blend": {"lam": .3}}, "calibration": "CALIBRATED", "caveat": "dev grade"}
row_nomodel = {"line": "x", "model": None, "alt": None, "ticker": "KX", "kalshi": {"bid_c": 1}}
board = {"built_utc": "t", "threshold_c": 6.0, "signals": [1], "errors": [], "drift": {"n": 3}, "calibration_serving": {"available": True, "legend": {"CALIBRATED": "cal text", "PROPS_SIGNAL": "needs quote"}},
         "games": [{"available": True, "gid": "1", "away": "B", "home": "A", "code": "26NOV29BA", "kalshi": {"n": 1}, "pinnacle": {"p": .5}, "paths": {"full": "/Users/x/p.json"},
                    "signals": [], "n_signals": 0, "threshold_c": 6, "kalshi_label": "k", "signal_label": "s",
                    "payloads": {"full": {"available": True, "file": "~/MomentoArchive/x", "payload_sha256": "h", "n_paths": 400}},
                    "markets": [{"key": "total", "group": "total", "title": "Total", "calibration": "CALIBRATED", "model_label": "ok", "family": "KXNBATOTAL",
                                 "drift": {"available": False}, "n_signals": 0, "n_rows": 2, "rows": [row_model, row_nomodel]},
                                {"key": "empty", "group": "spread", "title": "S", "rows": [row_nomodel], "n_rows": 1}]}]}
pub, man, rep, viol = run({"manual_board.json": board})
b = pub["manual_board.json"]
assert not viol
gm = b["games"][0]
assert len(gm["markets"]) == 1 and gm["markets"][0]["n_rows"] == 1 and gm["markets"][0]["rows"][0]["model"]["p"] == .5
assert "kalshi_mid_outside_ci" not in gm["markets"][0]["rows"][0]["model"]
txt = blob(b).lower()
for bad in ("kalshi", "pinnacle", "ticker", "gap_c", "signal", "drift", "devig", "lambda", "bid_c", "mid_c", "kx", "/users", "momentoarchive"):
    assert bad not in txt, bad
assert "threshold_c" not in b and "drift" not in b and "signals" not in b
assert gm["payloads"]["full"]["n_paths"] == 400 and "file" not in gm["payloads"]["full"]
assert b["calibration_serving"]["legend"] == {"CALIBRATED": "cal text"}

# ---------- coverage: counts kept, 'gaps' caveat survives under a neutral name, market-informed counter renamed
cov = {"built_utc": "t", "totals": {"seen": 3}, "gaps": ["no END_Q4 trigger"], "errors": [],
       "games": [{"gid": "1", "decisions": [{"mac": {"cells": {"forecast": 1, "market_informed": 4}}, "hz1": {}}]}]}
pub, man, rep, viol = run({"decision_coverage.json": cov})
c = pub["decision_coverage.json"]
assert not viol and c["totals"]["seen"] == 3 and c["known_limitations"] == ["no END_Q4 trigger"]
assert c["games"][0]["decisions"][0]["mac"]["cells"] == {"forecast": 1, "not_shown": 4}

# ---------- other files keep model content
for name, doc in {"live_data.json": {"built_utc": "t", "games": {"1": [{"p_home": .5}]}},
                  "periods_calibrated.json": {"built_utc": "t", "frozen_file": "/Users/x/y.json", "games": [{"gid": "1", "label": "dev; no Kalshi price; no edge claim", "periods": {"q1": {"p": .5}}}]},
                  "grid_winner.json": {"available": True, "games": {"1": {"p": .3, "weights": {"M1xL1": .1}}}},
                  "stack_winner.json": {"built_utc": "t", "games": {"1": {"p_home_stack": .6}}, "sources": {"x": "/Users/u/db"}},
                  "ingame_chain.json": {"built_utc": "t", "label": "no Kalshi input", "games": [{"game_id": "1"}]}}.items():
    pub, man, rep, viol = run({name: doc})
    assert not viol and name in pub, name
    assert "kalshi" not in blob(pub[name]).lower() and "/users" not in blob(pub[name]).lower(), name
assert run({"periods_calibrated.json": {"games": [{"label": "dev; no Kalshi price; no edge claim"}]}})[0]["periods_calibrated.json"]["games"][0]["label"] == "dev; no edge claim"

# ---------- FAIL CLOSED
pub, man, rep, viol = run({"kalshi_data.json": {"games": {}}, "drift_families.json": {"x": 1}, "mystery.json": {"a": 1}, "slate_data.json": slate})
assert set(pub) == {"slate_data.json"} and man["omitted_count"] == 3 and "kalshi_data.json" not in blob(man)
# unknown nested fields whose names contain a forbidden word are dropped at any depth, in any file with a rule
leaky = {"built_utc": "t", "games": {"1": [{"p_home": .5, "x": {"a_bid": 1, "AskSize": 2, "mid_c2": 3, "lambda_x": 4, "drift_foo": 5, "gap": 6, "quote_age": 7,
                                                              "KXFOO": 8, "my_pinnacle": 9, "devig_p": 1, "signal_flag": 1, "ok": 10}}]}}
out = run({"live_data.json": leaky})[0]["live_data.json"]
assert out["games"]["1"][0]["x"] == {"ok": 10} and out["games"]["1"][0]["p_home"] == .5
# an unknown NON-listed top-level key is dropped even with an innocent name
assert "extra" not in run({"live_data.json": {"built_utc": "t", "games": {}, "extra": {"a": 1}}})[0]["live_data.json"]
# a string value that leaks drops its key (or list element); unknown strings are never rewritten
out = run({"live_data.json": {"built_utc": "t", "games": {"1": [{"note": "see Kalshi book", "tags": ["fine", "KXNBAGAME-1", "SIGNAL up"], "p": .5}]}}})[0]["live_data.json"]
assert out["games"]["1"][0] == {"tags": ["fine"], "p": .5}, out
# a rule that raises (unexpected shape) omits the file instead of passing it through
pub, man, rep, viol = run({"manual_board.json": ["not", "a", "dict"]})
assert "manual_board.json" not in pub and "rule failed" in rep["omitted"]["manual_board.json"]
# scan itself: catches key and value leaks, honours the disclaimer allowlist
assert list(pf.scan({"a": "Kalshi"})) and list(pf.scan({"bid_c": 1})) and list(pf.scan({"x": ["KX1"]})) and list(pf.scan({"x": "Signal"}))
assert not list(pf.scan({"banner": pf.PUBLIC_DISCLAIMER, "x": "No market prices shown"}))
# a file that leaks despite its rule (simulated rule bug) is caught by the scan and the CLI writes NOTHING
with tempfile.TemporaryDirectory() as td:
    src, out_d = Path(td) / "in", Path(td) / "out"; src.mkdir(); out_d.mkdir()
    (src / "slate_data.json").write_text(json.dumps(slate)); (src / "kalshi_data.json").write_text("{}")
    (out_d / "kalshi_data.json").write_text("{}")                     # stale private file in the public dir
    orig = pf.SCHEMAS["slate_data.json"]
    pf.SCHEMAS["slate_data.json"] = lambda d, st: {"games": [], "oops": "kalshi"}
    pf.sanitize_orig = pf.sanitize; pf.sanitize = lambda o, st, k="": o      # simulate a sanitizer bug
    assert pf.run(src, out_d) == 1 and not (out_d / "slate_data.json").exists() and not (out_d / "feed_manifest.json").exists()
    pf.sanitize = pf.sanitize_orig; pf.SCHEMAS["slate_data.json"] = orig
    assert pf.run(src, out_d) == 0 and not (out_d / "kalshi_data.json").exists()   # stale file removed
    m = json.loads((out_d / "feed_manifest.json").read_text())
    assert m["public_mode"] is True and set(m["files"]) == {"slate_data.json"}
    import hashlib
    assert hashlib.sha256((out_d / "slate_data.json").read_bytes()).hexdigest() == m["files"]["slate_data.json"]["sha256"]
    # CLI
    r = subprocess.run([sys.executable, str(ROOT / "bin" / "public_feed_filter.py"), "--in", str(src), "--out", str(Path(td) / "o2")], capture_output=True, text=True)
    assert r.returncode == 0 and (Path(td) / "o2" / "feed_manifest.json").exists(), r.stderr

# ---------- REAL current files
web = ROOT / "web"
real = {p.name: json.loads(p.read_bytes()) for p in web.glob("*.json")}
if "slate_data.json" in real:
    pub, man, rep, viol = run(real)
    assert not viol, viol[:5]
    assert "kalshi_data.json" not in pub and "drift_families.json" not in pub
    for n, o in pub.items():
        t = blob(o)
        for bad in ("kalshi", "pinnacle", "KX", "bid_c", "ask_c", "mid_c", "signal"):
            assert (bad in t) is False if bad == "KX" else bad not in t.lower(), (n, bad)
    # model content survived
    assert pub["slate_data.json"]["games"] and "p_home" in blob(pub["slate_data.json"])
    nb = rep["files"]["fresh64_data.json"]["categories"].get("l5_cells_replaced", 0)
    assert nb == sum(1 for g in real["fresh64_data.json"]["games"].values() for c in g["cells"] if c["c"].endswith("xL5"))
    print("real files: public scan clean; %d files published, %d omitted" % (len(pub), man["omitted_count"]))
    print("%-26s %9s %9s %9s" % ("file", "before", "after", "removed"))
    tb = ta = 0
    for n, r in sorted(rep["files"].items()):
        print("%-26s %9d %9d %9d" % (n, r["fields_before"], r["fields_after"], r["fields_removed"])); tb += r["fields_before"]; ta += r["fields_after"]
    for n, why in sorted(rep["omitted"].items()):
        tb += pf.count_fields(real[n]); print("%-26s %9d %9s   OMITTED" % (n, pf.count_fields(real[n]), "-"))
    print("%-26s %9d %9d %9d" % ("TOTAL", tb, ta, tb - ta))
else:
    print("web/slate_data.json absent: real-file check skipped")
print("OK test_public_feed_filter")
