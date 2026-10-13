"""Grading / benchmark / consensus tests (no network)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions import grade  # noqa: E402

G = {"event_id": "1", "status": "STATUS_FINAL", "home_score": 110, "away_score": 104,
     "close": {"spread_home": -4.5, "total": 220.5}}


def P(**k):
    base = {"event_id": "1", "source": "s", "author": "a", "kind": "expert", "market": "moneyline", "side": "home",
            "line": None, "prob": None, "capture": "pre_tip", "captured_at": "2026-10-12T20:00:00+00:00",
            "season_type": "regular", "tip": "2026-10-12T23:00:00Z", "weight": None}
    base.update(k)
    return base


def test_moneyline_spread_total_and_push():
    assert grade.outcome(P(), G)["result"] == "W"
    assert grade.outcome(P(side="away"), G)["result"] == "L"
    # home won by 6: -4.5 covers, -6 pushes, away +4.5 loses; no stated line -> the close
    assert grade.outcome(P(market="spread", line=-4.5), G)["result"] == "W"
    assert grade.outcome(P(market="spread", line=-6), G)["result"] == "P"
    assert grade.outcome(P(market="spread", side="away", line=4.5), G)["result"] == "L"
    assert grade.outcome(P(market="spread", side="away"), G)["line_used"] == 4.5
    assert grade.outcome(P(market="total", side="under", line=None), G)["result"] == "W"   # 214 < 220.5
    assert grade.outcome(P(market="total", side="over", line=214), G)["result"] == "P"


def test_not_final_is_ungraded():
    assert grade.outcome(P(), {**G, "status": "STATUS_SCHEDULED"}) is None


def test_latest_pre_tip_wins_over_later_post_tip():
    a = P(side="home", captured_at="2026-10-12T18:00:00+00:00")
    b = P(side="away", captured_at="2026-10-12T22:00:00+00:00")
    c = P(side="home", captured_at="2026-10-13T02:00:00+00:00", capture="post_tip")
    assert grade.latest_per_key([a, b, c]) == [b]
    assert grade.latest_per_key([c]) == [c]


def test_retro_is_kept_out_of_the_record():
    rows = grade.graded([P(capture="post_tip")], {"1": G})
    b = grade.benchmarks(rows)[0]
    assert b["n"] == 0 and b["retro_n"] == 1 and b["hit"] is None


def test_wilson_and_shrinkage():
    lo, hi = grade.wilson(55, 100)
    assert 0.45 < lo < 0.46 and 0.64 < hi < 0.65
    assert grade.wilson(0, 0) == (None, None)
    rows = grade.graded([P(event_id=str(i), prob=0.6) for i in range(10)], {str(i): {**G, "event_id": str(i)} for i in range(10)})
    b = grade.benchmarks(rows)[0]
    assert b["w"] == 10 and b["hit"] == 1.0
    assert abs(b["skill"] - (10 + grade.PRIOR) / (10 + 2 * grade.PRIOR)) < 1e-4
    assert abs(b["brier"] - 0.16) < 1e-6


def test_consensus_weights_by_record_and_averages_models():
    ps = [P(author="x"), P(author="y", side="away"), P(author="m", kind="model", prob=0.7),
          P(author="market:kalshi", kind="market", prob=0.6, side="away")]
    c = grade.consensus(ps, {("s", "x", "moneyline"): 0.6, ("s", "y", "moneyline"): 0.5})["moneyline"]
    assert c["votes"] == {"home": ["m", "x"], "away": ["y"]}
    assert c["model_prob_home"] == 0.7
    assert c["market_prob_home"] == {"market:kalshi": 0.4}
    assert c["weighted_lean"] > 0          # x has a record, y is at 50% and counts 0
