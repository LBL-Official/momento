"""80 Hunt reads the FIRST80 bot-rule wick replay, not the bid-close populations."""

from __future__ import annotations

import pytest

from roller.momento import hunt_first80 as H

pytestmark = pytest.mark.skipif(not (H.records_dir() / "games.csv").is_file(), reason="first80_day_records not present")


def test_nba_touch_matches_day_records_report():
    q = H.query({"populations": ["NBA 2025-26"], "model": "TOUCH"})
    assert (q["result"]["n"], q["result"]["wins"]) == (754, 598)
    assert q["result"]["pnl_total_c"] == pytest.approx(-378.7, abs=1)
    assert q["halves"]["H1"]["n"] + q["halves"]["H2"]["n"] == 754


def test_groups_partition_the_selection():
    q = H.query({"populations": ["NBA 2025-26"], "group_by": "lead", "filters": [{"field": "lane", "in": ["Q2"]}]})
    assert sum(g["n"] for g in q["groups"]) == q["result"]["n"]
    assert all(t["lane"] == "Q2" for t in q["trades"])


def test_numeric_bucket_filter_and_range_filter():
    by_bucket = H.query({"populations": ["NBA 2025-26"], "filters": [{"field": "price", "in": ["79"]}]})
    by_range = H.query({"populations": ["NBA 2025-26"], "filters": [{"field": "price", "min": 79, "max": 79}]})
    assert by_bucket["result"]["n"] == by_range["result"]["n"] > 0


def test_unknown_field_is_an_error():
    with pytest.raises(H.HuntError):
        H.query({"group_by": "not_a_field"})


def test_catalog_lists_presets_for_bracket_boxes():
    c = H.catalog()
    assert c["live_execution"] is False
    assert "signal_generation" in c["presets"]
    assert {"NBA 2025-26", "NBA 2026 preseason"} <= {p["population"] for p in c["populations"]}
