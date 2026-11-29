import pytest
import pin
from pin import Timeline, cross50, fair_over, view

def tl(rows, n_live=10): return Timeline(rows, {"home": "H", "away": "A", "starts": "x", "event_ids": [1], "n_live": n_live})
TOT = {140.5: 0.7, 141.5: 0.62, 142.5: 0.52, 143.5: 0.43, 144.5: 0.33}

def test_cross50_interpolates():
    assert cross50(list(TOT.items())) == pytest.approx(142.5 + (0.52 - 0.5) / (0.52 - 0.43))
    assert cross50([(1, .4), (2, .3)]) is None and cross50([]) is None

def test_fair_over_exact_interp_and_edges():
    assert fair_over(TOT, 142.5) == (0.52, "exact")
    p, how = fair_over(TOT, 142.0); assert how == "interp" and p == pytest.approx(0.57)
    assert fair_over(TOT, 150.5) == (None, None) and fair_over({}, 1) == (None, None)
    assert fair_over({140.5: .7, 150.5: .3}, 145.5) == (None, None)      # gap between posted lines too wide to interpolate

def test_no_lookahead_row_used_only_if_rt_le_t():
    rows = [(1000.0, 0.60, TOT, {}, False, True), (1100.0, 0.70, {k + 10: v for k, v in TOT.items()}, {}, False, True)]
    t = tl(rows)
    assert t.at(999.0) is None
    (r, age) = t.at(1099.9); assert r[0] == 1000.0 and age == pytest.approx(99.9)
    assert t.at(1100.0)[0][0] == 1100.0
    v = view(t, 1099.0, 142.5, 60.0); assert v["ml_home"] == 60.0 and v["total_line"] == pytest.approx(142.72, abs=0.01)

def test_gap_in_points_and_pp():
    t = tl([(1000.0, 0.55, TOT, {}, False, True)]); v = view(t, 1001.0, 143.58, 58.0)
    assert v["gap_pts"] == pytest.approx(143.58 - 142.5 - 0.02 / 0.09, abs=0.01) and v["ml_gap_pp"] == pytest.approx(3.0)

def test_plain_notes_for_missing_and_pregame_only_coverage():
    assert view(None, 1000, 140, 50) == {"covered": False, "note": "No Pinnacle coverage for this game (no matching event in the pinnodds recordings)."}
    t = tl([(1000.0, 0.55, TOT, {}, False, False)], n_live=0); v = view(t, 9000.0, 140, 50)
    assert v["pregame_only"] and "PREGAME" in v["note"]
    assert view(t, 900.0, 140, 50)["live"] is False                   # before the first row

def test_stale_row_flagged():
    t = tl([(1000.0, 0.55, TOT, {}, False, True)]); v = view(t, 1000 + 500, 140, 50); assert v["stale"] and "stale" in v["note"]

def test_devig_power_is_fair_and_sums_to_one():
    p = pin.devig_power if hasattr(pin, "devig_power") else __import__("divergence.core", fromlist=["x"]).devig_power
    a, b = p(1.909, 1.909), p(2.0, 1.8)
    assert a == pytest.approx(0.5, abs=1e-6) and 0.45 < b < 0.5

def test_match_by_team_names_and_time():
    class G: tip = 1_795_000_000.0; home = "Kansas St."; away = "Campbell"; event_suffix = "26NOV20CAMPKSU"
    agg = {("kansas state", "campbell", "x"): {"home": "Kansas State", "away": "Campbell", "starts": "2026-11-21T01:00:00Z", "ids": {1}, "first": 0, "last": 0, "n": 5, "nl": 0}}
    from datetime import datetime, timezone
    G.tip = datetime(2026, 11, 21, 1, 0, tzinfo=timezone.utc).timestamp() + 120
    assert pin.match(G, agg)["ids"] == {1}
    G.tip += 8 * 3600; assert pin.match(G, agg) is None               # wrong day: no match

def test_match_recorder_games_by_code_subsequence():
    from datetime import datetime, timezone
    class G: home = ""; away = ""; event_suffix = "26NOV26SMCUCLA"; tip = datetime(2026, 11, 27, 1, 0, tzinfo=timezone.utc).timestamp()
    agg = {("ucla", "saint marys", "d"): {"home": "UCLA", "away": "Saint Mary's (CA)", "starts": "2026-11-27T01:00:00Z", "ids": {7}, "first": 0, "last": 0, "n": 1, "nl": 1}}
    assert pin.match(G, agg)["ids"] == {7}
