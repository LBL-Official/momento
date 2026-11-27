import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server as S

def rung(k, yb, ya): return {"ticker": f"KXNBATOTAL-26NOV27AAABBB-{int(k+.5)}", "strike": k, "yes_bid": yb, "yes_ask": ya}
def game(S_=100, el=24.0, period=3, state="in"):
    return {"id": "g1", "state": state, "period": period, "elapsed": el, "home": {"score": S_ // 2}, "away": {"score": S_ - S_ // 2}}

def test_clock_elapsed():
    assert S.clock_elapsed(1, 12) == 0 and S.clock_elapsed(2, 0) == 24 and S.clock_elapsed(4, 0) == 48 and abs(S.clock_elapsed(3, 5.5) - 30.5) < 1e-9
    assert S.clock_elapsed(5, 5) == 48 and S.clock_elapsed(5, 0) == 53

def test_implied_total_interpolates_the_50pct_line_and_rates():
    rows = [rung(220.5, .58, .60), rung(222.5, .52, .54), rung(224.5, .46, .48), rung(226.5, .40, .42)]
    S.S["hist"]["g1"] = []
    p = S.pace_block(game(), "full", rows)
    assert p["live"] and abs(p["implied_total"] - 223.5) < 1e-9                              # mids .59 .53 .47 .41 -> 0.5 exactly halfway between 222.5 and 224.5 = 223.5
    assert abs(p["obs_rate"] - 100 / 24) < 1e-9 and abs(p["left"] - 24) < 1e-9
    assert abs(p["implied_rate"] - (223.5 - 100) / 24) < 1e-9
    assert abs(p["gap_pct"] - 100 * (p["implied_rate"] / p["obs_rate"] - 1)) < 1e-9 and abs(p["proj_total"] - 200) < 1e-9

def test_first_half_scope_uses_24_minutes_and_closes_after_halftime():
    rows = [rung(112.5, .55, .57), rung(114.5, .45, .47)]
    p = S.pace_block(game(S_=50, el=10.0, period=1), "h1", rows)
    assert p["live"] and abs(p["left"] - 14) < 1e-9 and p["len"] == 24
    q = S.pace_block(game(S_=110, el=26.0, period=3), "h1", rows)
    assert not q["live"] and q["obs_rate"] is None and q["left"] == 0.0

def test_wide_or_one_sided_markets_do_not_set_the_implied_line():
    rows = [rung(220.5, .30, .60), rung(224.5, .10, .80)]                                    # spreads > 15c
    assert S.pace_block(game(), "full", rows)["implied_total"] is None
    assert S.pace_block(game(state="pre", S_=0, el=0.0, period=0), "full", [rung(220.5, .55, .57), rung(224.5, .45, .47)])["implied_rate"] > 4

def test_event_matches_game_with_espn_alias():
    S.S["games"] = {"g9": {"id": "g9", "key": "NYKMIA", "away": {"abbr": "NYK"}, "home": {"abbr": "MIA"}}, "g8": {"id": "g8", "key": "MIANYK", "away": {"abbr": "MIA"}, "home": {"abbr": "NYK"}}}
    S.S["ev"]["full"] = {"26NOV27NYKMIA": {"event": "KXNBATOTAL-26NOV27NYKMIA", "suffix": "26NOV27NYKMIA", "rungs": []}}; S.S["ev"]["h1"] = {}; S.S["mcache"] = {}
    S.reindex(); assert S.find_event(S.S["games"]["g9"], "full") is not None and S.find_event(S.S["games"]["g8"], "full") is None

def test_market_edge_is_neighbor_under_probability_minus_all_in_cost():
    import edges, calc
    rungs = [{"ticker": f"T{k}", "strike": k, "yes_bid": yb, "yes_ask": ya, "no_bid": 1 - ya} for k, yb, ya in [(220.5, .70, .72), (222.5, .60, .62), (224.5, .53, .60), (226.5, .40, .42), (228.5, .30, .32)]]
    m = edges.market_rows(rungs, 100)["T224.5"]                                        # the 224.5 quote is wide and rich: its neighbors say UNDER is worth more than the ask
    assert m["p_nbr"] is not None and 0.4 < m["p_nbr"] < 0.6
    na = 1 - .53; assert abs(m["cost_c"] - (100 * na + calc.fee(100, na) )) < 1e-9
    assert abs(m["edge_nbr_c"] - (100 * m["p_nbr"] - m["cost_c"])) < 1e-9
    assert edges.market_rows(rungs, 100)["T220.5"]["p_nbr"] is None                   # no neighbor below: no extrapolation
