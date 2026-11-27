import gzip, json, math, subprocess, sys, tempfile
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import nba_quant as Q, hist_build as HB

def act(n, per, clk, h, a): return {"orderNumber": n, "period": per, "clock": clk, "scoreHome": str(h), "scoreAway": str(a)}

def test_hist_build_paths_are_as_of_and_ot_is_separate(tmp_path):
    acts = [act(1, 1, "PT12M00.00S", 0, 0), act(2, 1, "PT11M00.00S", 2, 0), act(3, 1, "PT10M59.00S", 2, 3)]       # 1:00 and 1:01 elapsed
    acts += [act(10, 4, "PT00M00.00S", 100, 98), act(11, 5, "PT02M00.00S", 103, 98), act(12, 5, "PT00M00.00S", 105, 101)]
    f = tmp_path / "g_pbp.json.gz"; f.write_bytes(gzip.compress(json.dumps(acts).encode()))
    r = HB.parse(f, "2025-26", "g")
    assert len(r["tp"]) == 49 and len(r["mg"]) == 49 and r["tp"][0] == 0
    assert r["tp"][1] == 2 and r["mg"][1] == 2                       # minute 1 (60 s) sees the 11:00 basket only; the 10:59 three is not yet known
    assert r["tp"][2] == 5 and r["mg"][2] == -1
    assert r["tp"][48] == 198 and r["ot"] == 8 and r["f1"] == r["tp"][24]

def test_hist_build_rejects_non_monotone_scores(tmp_path):
    acts = [act(1, 1, "PT12M00.00S", 0, 0), act(2, 1, "PT11M00.00S", 5, 0), act(3, 1, "PT10M00.00S", 4, 0), act(4, 4, "PT00M00.00S", 90, 90)]
    f = tmp_path / "g_pbp.json.gz"; f.write_bytes(gzip.compress(json.dumps(acts).encode()))
    assert HB.parse(f, "x", "g") is None

def test_history_file_is_nba_length_and_consistent():
    H = json.loads((HERE / "hist" / "games.json").read_text())
    assert len(H) > 2000 and all(len(r["tp"]) == 49 and r["tp"][-1] > 100 for r in H)
    assert all(np.all(np.diff(r["tp"]) >= 0) for r in H[:300])
    assert {r["season"] for r in H} >= {"2024-25", "2025-26"} and sum(1 for r in H if r["pt"]) > 800

def test_live_path_uses_only_scores_known_by_each_minute():
    d = {"plays": [{"id": "1", "period": {"number": 1}, "clock": {"displayValue": "11:00"}, "homeScore": 2, "awayScore": 0},
                   {"id": "2", "period": {"number": 1}, "clock": {"displayValue": "10:30"}, "homeScore": 2, "awayScore": 3},
                   {"id": "2", "period": {"number": 1}, "clock": {"displayValue": "10:30"}, "homeScore": 9, "awayScore": 9},        # duplicate id ignored
                   {"id": "3", "period": {"number": 5}, "clock": {"displayValue": "4:00"}, "homeScore": 120, "awayScore": 120}]}  # OT ignored
    rows = Q.live_rows(d); tp, mg = Q.live_path(rows, 3)
    assert tp == [0, 2, 5, 5] and mg == [0, 2, -1, -1]

def _model_path_ok():
    house, dists = Q.engine(); assert house.L == 48; return house, dists

def test_engine_is_bound_to_nba_history_with_48_minutes():
    house, dists = _model_path_ok()
    assert house.forecast(100, 48, 0)["ok"] is False and house.forecast(100, 24, 0)["ok"] is True and house.forecast(100, 47.5, 0)["ok"] is False
    d = house.distribution(110, 24.0, 2, 228.5)
    assert d is not None and 190 < d.q(.5) < 260 and abs(d.p_le(1000) - 1) < 1e-9 and d.p_le(0) == 0

def test_pregame_anchor_is_centered_on_score_plus_line_share():
    house, _ = _model_path_ok()
    pre, p_le, _ = Q.pregame_anchor(24, 115, 230.0)
    assert abs(pre["mean"] - (115 + 115)) < 4 and 8 < pre["sd"] < 25 and pre["q16"] < pre["q50"] < pre["q84"]
    assert 0.3 < p_le(math.floor(pre["q50"])) < 0.7 and p_le(400) > .999

def test_compute_returns_all_four_curves_and_withholds_early_minutes():
    out = Q.compute(112, 24.0, 3, 229.5, [], [])
    assert out["ok"] and out["L"] == 48 and out["pre"]["n"] > 800 and out["grid"]["pre_cdf"] and out["market"]["q50"] is None
    xs = out["grid"]["x"]; assert xs[0] <= 140 and xs[-1] >= 330
    for k in ("hist_cdf", "house_cdf", "pre_cdf"): assert all(b >= a - 1e-12 for a, b in zip(out["grid"][k], out["grid"][k][1:]))
    assert not Q.compute(4, 1.0, 0, 230, [], [])["ok"] and not Q.compute(230, 48.0, 0, 230, [], [])["ok"]
    assert "pre" not in Q.compute(112, 24.0, 3, None, [], [])

def test_ladder_rows_edges_are_probability_minus_all_in_cost():
    import calc
    rungs = [{"ticker": f"T{k}", "strike": k, "yes_bid": yb, "yes_ask": ya, "no_bid": 1 - ya} for k, yb, ya in [(226.5, .62, .64), (228.5, .52, .54), (230.5, .42, .44), (232.5, .32, .34)]]
    books = {"T228.5": {"yes": [[0.52, 500]], "no": [[0.46, 500]]}}
    p = {"house": lambda fl: 0.6, "hist": lambda fl: 0.5, "pre": None}
    rows = {r["ticker"]: r for r in Q.ladder_rows(rungs, books, 100, p, 100)}
    r = rows["T228.5"]; assert r["depth_ok"] and abs(r["cost_c"] - 100 * (1 - .52) - 100 * calc.fee(100, .48) / 100) < 1e-6
    assert abs(r["edge_house_c"] - (60 - r["cost_c"])) < 1e-9 and abs(r["edge_hist_c"] - (50 - r["cost_c"])) < 1e-9 and r["edge_pre_c"] is None
    assert rows["T226.5"]["cost_c"] is None and rows["T226.5"]["edge_house_c"] is None          # no book fetched: no executable edge
    crossed = Q.ladder_rows(rungs, books, 230, p, 100)
    assert all(x["crossed"] and x["p_house"] == 0.0 for x in crossed if x["strike"] < 230)

def test_verdict_reads_the_validation_file_honestly():
    v = json.loads((HERE / "hist" / "validation.json").read_text()); r = Q.verdict(v)
    assert len(r["per_minute"]) == 3 and r["beats_market_anchor"] == any(o["diff"] < 0 for o in r["per_minute"])
    fake = {"minute_24": {"variants": {"B margin+pretotal": {"crps": 8.0}, "P pregame-line normal (market anchor)": {"crps": 7.0}, "H house-v0 regression (with total)": {"crps": 6.5}}}}
    assert Q.verdict(fake)["beats_market_anchor"] is True

def test_validation_has_a_sealed_holdout_without_totals():
    v = json.loads((HERE / "hist" / "validation.json").read_text())
    for k in [k for k in v if k.startswith("minute")]:
        assert v[k]["holdout"]["n_games"] > 100 and not any(n.startswith(("B ", "H ", "P ")) for n in v[k]["holdout"]["variants"])

def _run(code, env):
    import os
    e = dict(os.environ); e.update(env); e.pop("MOMENTO_HIST", None) if "MOMENTO_HIST" not in env else None
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=e, cwd=str(HERE.parent / "momento-ncaab"))

def test_one_league_per_process_and_ncaab_default_is_unchanged():
    r = _run("import house, dists; print(house.L, len(house.H[0]['tp']), dists.L)", {})
    assert r.stdout.split() == ["40", "41", "40"], r.stderr
    r = _run("import house, dists; print(house.L, dists.L, house.forecast(100, 24, 0)['ok'])", {"MOMENTO_HIST": str(HERE / "hist" / "games.json")})
    assert r.stdout.split() == ["48", "48", "True"], r.stderr

def test_edges_shape_matches_the_engine_contract():
    rows = [{"ticker": "A", "p_house": .6, "p_hist": .5, "p_nbr": .55, "p_pre": .58, "cost_c": 50.0, "edge_house_c": 10.0, "edge_hist_c": 0.0, "edge_pre_c": 8.0, "breakeven_p": .5, "depth_ok": True},
            {"ticker": "B", "p_house": .7, "p_hist": .6, "p_nbr": None, "cost_c": None, "edge_house_c": None, "edge_hist_c": None, "depth_ok": False}]
    e = Q.edges_shape({"ok": True, "rows": rows, "hist": {"n": 9}}, 100)
    assert e["rows"]["A"]["best"] and not e["rows"]["B"]["best"] and e["rows"]["A"]["edge_c"] == 10.0 and e["rows"]["A"]["edge_hist_c"] == 0.0
    assert Q.edges_shape({"ok": False, "reason": "x"}, 100) == {"unavailable": "x", "rows": {}}
