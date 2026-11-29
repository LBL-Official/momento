"""Integration on a real cached game pack (skipped when the archive is absent). Checks no-look-ahead, rewind determinism, and the two-bound property."""
import pytest
import feed, stats, session

GID = "h2:26NOV16CLMBNW"
try: G = feed.get_game(GID)
except Exception: G = None
pytestmark = pytest.mark.skipif(G is None, reason="archive not available")
S = stats.Stats() if G is not None else None

def mk(): return session.Session("t", G, S, None)

def test_frame_uses_only_data_at_or_before_t():
    s = mk(); half = s.half_t; s.seek(half + 5); f = s.frame()
    assert f["state"]["age"] >= 0 and all(r["age"] >= 0 for r in f["ladder"])
    assert all(e["t"] <= f["t"] for e in f["events"]) and all(p["t"] <= f["t"] for p in f["prints"])
    assert f["stats"]["half_row"] is not None                                   # half row appears only once the half has been reached
    s.seek(G.tip + 60); f2 = s.frame(); assert f2["stats"]["half_row"] is None and f2["pace"].get("gap") is None

def test_half_row_hides_the_final_total():
    s = mk(); s.seek(s.half_t + 5); hr = s.frame()["stats"]["half_row"]; assert "final_total" not in hr and "miss" not in hr

def test_rewind_discards_later_actions_and_replays_deterministically():
    s = mk(); s.seek(s.half_t); f = s.frame(); r = next(x for x in f["ladder"] if x["nb"] and x["mid"] and 30 < x["mid"] < 70)
    assert s.act("place", s=r["s"], side="bid", px=int(r["nb"]) - 2, qty=100)["ok"]
    s.clock.set_speed(30); s.clock.play()
    for _ in range(400): s.tick(0.25)
    a = s.frame(); mid_t = s.half_t + 600; s.seek(mid_t); b = s.frame()
    assert b["t"] == mid_t and len(s.actions) == 1
    for _ in range(200): s.tick(0.5)
    c = s.frame()                              # replay forward in different tick sizes up to ~ the same time
    s.seek(a["t"]); d = s.frame()
    assert d["sim"]["cons"]["n_fills"] == a["sim"]["cons"]["n_fills"] and d["sim"]["opt"]["total"] == a["sim"]["opt"]["total"]
    s.seek(s.half_t - 1); assert len(s.actions) == 0 and s.frame()["sim"]["cons"]["n_fills"] == 0

def test_optimistic_never_fills_less_than_conservative_on_a_resting_bid():
    s = mk(); s.seek(s.half_t); f = s.frame(); r = next(x for x in f["ladder"] if x["nb"] and x["mid"] and 30 < x["mid"] < 70)
    s.act("place", s=r["s"], side="bid", px=int(r["nb"]), qty=300); s.seek(s.half_t + 1800); f = s.frame()
    assert f["sim"]["opt"]["n_fills"] >= f["sim"]["cons"]["n_fills"] and sum(x["qty"] for x in f["sim"]["opt"]["fills"]) >= sum(x["qty"] for x in f["sim"]["cons"]["fills"]) - 1e-6

def test_game_over_scorecard_and_no_actions_after_final():
    s = mk(); s.seek(s.final_t + 1); assert s.frame()["over"]; assert not s.act("place", s=0, side="bid", px=10, qty=1)["ok"]
