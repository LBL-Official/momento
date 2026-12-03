import copy, pytest
from lcommon import events as EV
from lcommon.snapshot import freeze, verify, PitViolation
from lcommon.interface import MarketObs, AvailItem
from helpers import *


def test_builder_basics():
    P = toy_game()
    s = EV.state_at(P, "g1", H, A)
    assert (s.period, s.home, s.away) == (2, 20, 18)
    assert s.team_fouls == (0, 1)                      # reset at the half, one away foul in the 2nd half
    assert "h3" in s.dq and s.player_fouls["h3"] == 5  # fifth personal foul = DQ
    assert s.media_timeouts == 0                       # reset at the half (count is per half)
    assert s.poss_n[0] >= 1 and s.poss_n[1] >= 1 and s.poss_pts[0] == 2 and s.poss_pts[1] == 3
    assert s.arrow == -1                               # home won the tip, the arrow is away's


def test_tv_timeout_counted_and_flagged():
    P = toy_game()[:13]
    s = EV.state_at(P, "g1", H, A)
    assert s.media_timeouts == 1 and s.stoppage == "MEDIA_TIMEOUT"


def test_triggers_tip_tv_halftime():
    tr = EV.triggers(toy_game(), "g1", H, A)
    assert [t["kind"] for t in tr] == ["TIP", "MEDIA_TIMEOUT", "HALFTIME"]
    assert tr[0]["state"].elapsed_s == 0.0


def test_state_is_prefix_function():
    """PIT mutation test: appending, deleting or rewriting events AFTER the cutoff cannot change the state at the cutoff."""
    P = toy_game()
    cut = EV.receipt_of(P[8])
    base = EV.state_at(P, "g1", H, A, cutoff_ns=cut)
    Q = copy.deepcopy(P)
    for e in Q[9:]:
        e["home_score"], e["away_score"], e["type_text"] = 99, 0, "PersonalFoul"
    Q.append(play("JumpShot", 2, 5, H, "h1", 130, 0, scoring=True, value=2, wall=10 ** 18))
    assert EV.state_at(Q, "g1", H, A, cutoff_ns=cut).to_json() == base.to_json()
    assert EV.state_at(P[:9], "g1", H, A).to_json() == base.to_json()


def test_receipt_lag_reconstructed():
    s = EV.state_at(toy_game(), "g1", H, A)
    assert s.pit_basis == "reconstructed"
    e = play("JumpShot", 1, 1100, H, "h1", 2, 0, wall=5 * NS)
    assert EV.receipt_of(e) == 5 * NS + int(EV.RECEIPT_LAG_S * 1e9)
    e["receipt_ns"] = 7 * NS
    assert EV.receipt_of(e) == 7 * NS


def test_freeze_refuses_future_inputs():
    st, k = state(), contract()
    with pytest.raises(PitViolation):
        freeze(st, k, 50 * NS)                                           # state received at 100 s > decision 50 s
    with pytest.raises(PitViolation):
        freeze(st, k, 200 * NS, market=(MarketObs(300 * NS, 0.5),))
    with pytest.raises(PitViolation):
        freeze(st, k, 200 * NS, avail=(AvailItem(H, "p", "OUT", 1.0, receipt_ns=300 * NS),))
    k2 = contract(); k2.cutoff_ns = 300 * NS
    with pytest.raises(PitViolation):
        freeze(st, k2, 200 * NS)


def test_snapshot_hash_stable_and_sensitive():
    a, b = snap(), snap()
    assert a.sha256 == b.sha256 and verify(a)
    assert snap(state(home=41)).sha256 != a.sha256
    a.state.home = 99
    assert not verify(a)
