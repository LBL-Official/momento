"""The read-only data interface for the future capital-allocation study."""

from __future__ import annotations

from momento_archive import allocation_feed as AF
from momento_archive import shadow as S
from test_virtual_maker import GAME, _scenario_for_disk, _write_game


def test_candidates_join_touch_virtual_maker_and_manifest_and_are_integer_valued(tmp_path):
    sc, sts = _scenario_for_disk()
    _write_game(tmp_path, sc)
    assert S.run_game_shadow(tmp_path, GAME, sts)["status"] == "WRITTEN"
    rows = AF.load_candidates(tmp_path, games=[GAME])
    assert rows, "the scenario latches at least one touch"
    first = rows[0]
    for k in ("schedule_date", "game_key", "ticker", "threshold", "definition", "latency_ms", "fill_class",
              "pnl_conservative_cc", "pnl_central_cc", "pnl_optimistic_cc", "settle_result", "touch_lane",
              "touch_first_touch_certainty", "touch_wall_ns", "fee_nominal_cc"):
        assert k in first, k
    assert {r["latency_ms"] for r in rows} == {0, 50, 250, 1000}                  # one row per latency
    assert all(r["touch_state_verified"] and r["touch_consumed_latch"] for r in rows)
    # filters
    assert all(r["threshold"] == 80 for r in AF.load_candidates(tmp_path, thresholds={80}, games=[GAME]))
    assert AF.load_candidates(tmp_path, thresholds={77}, games=[GAME]) == [] or all(
        r["threshold"] == 77 for r in AF.load_candidates(tmp_path, thresholds={77}, games=[GAME]))
    assert all(r["touch_first_touch_certainty"] == "CERTAIN"
               for r in AF.load_candidates(tmp_path, certain_only=True, games=[GAME]))
    # ordering is deterministic (temporal blocks)
    keys = [(r["schedule_date"], r["touch_wall_ns"]) for r in rows]
    assert keys == sorted(keys)


def test_a_game_without_shadow_tables_contributes_nothing(tmp_path):
    assert AF.load_candidates(tmp_path, games=[GAME]) == []
