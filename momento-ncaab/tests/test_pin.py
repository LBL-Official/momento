import math, sys, json, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pin, calc

def ladder(mu=150.0, sd=14.0, vig=0.04, lines=None):
    out = {}
    for L in lines or [147.5, 148.0, 148.5, 149.0, 149.5, 150.0, 150.5, 151.0, 151.5, 152.0, 152.5]:
        po = 1 - pin._ncdf((L - mu) / sd); a, b = po * (1 + vig), (1 - po) * (1 + vig)
        out[str(L)] = {"points": L, "over": round(1 / a, 3), "under": round(1 / b, 3)}
    return out

def test_power_devig_sums_to_one_and_recovers_fair():
    p = pin.devig_power(1.909, 1.909); assert abs(p - 0.5) < 1e-9
    p = pin.devig_power(1.6, 2.4); q = pin.devig_power(2.4, 1.6); assert abs(p + q - 1) < 1e-6 and p > 0.5
    assert abs(pin.devig_power(2.0, 2.0) - 0.5) < 1e-9          # no vig: unchanged

def test_fit_recovers_mu_sigma_and_ignores_integer_lines():
    f = pin.fit_totals(ladder(150.0, 14.0)); assert abs(f["mu"] - 150.0) < 0.4 and abs(f["sigma"] - 14.0) < 1.0 and f["n"] == 6 and f["resid_pp"] < 0.6
    assert pin.fit_totals({"a": {"points": 150.0, "over": 1.9, "under": 1.9}}) is None and pin.fit_totals({}) is None

def test_p_under_is_exact_on_quoted_lines_monotone_and_extrapolates():
    f = pin.fit_totals(ladder(150.0, 14.0)); assert abs(pin.p_under(f, 150.5) - (1 - f["lines"][[r["line"] for r in f["lines"]].index(150.5)]["p_over"])) < 1e-12
    xs = [pin.p_under(f, k) for k in (120.5, 135.5, 150.5, 165.5, 180.5)]; assert xs == sorted(xs) and xs[0] < .05 and xs[-1] > .95 and 0.45 < xs[2] < 0.55

def test_max_maker_bid_clears_fee_and_margin():
    b = pin.max_maker_bid_c(0.60, 100); assert b is not None and b + 100 * calc.fee(100, b / 100, True) / 100 <= 60 - 1.0 + 1e-9 and (b + 1) + 100 * calc.fee(100, (b + 1) / 100, True) / 100 > 60 - 1.0
    assert pin.max_maker_bid_c(0.005, 100) is None and pin.max_maker_bid_c(None) is None

def test_board_match_requires_both_teams_and_time_and_rejects_ambiguity(tmp_path):
    ev = lambda i, away, home, st: {"event_id": i, "league_name": "NCAA", "starts": st, "last": time.time(), "home": home, "away": away, "event_type": "prematch", "periods": {"num_0": {"status": "open", "totals": ladder()}}}
    f = tmp_path / "board.json"; f.write_text(json.dumps({"now": time.time(), "events": [ev(1, "Utah State", "New Mexico", "2026-11-29T19:00:00Z"), ev(2, "Dartmouth", "Appalachian State", "2026-11-29T18:00:00Z")]}))
    b = pin.Board(f)
    assert b.match("Utah State", "New Mexico", "2026-11-29T19:00:00Z")["event_id"] == 1
    assert b.match("Dartmouth", "Appalachian St.", "2026-11-29T18:00:00Z")["event_id"] == 2          # short vs full name
    assert b.match("Utah State", "New Mexico", "2026-12-05T19:00:00Z") is None                       # wrong date
    assert b.match("Utah State", "Wyoming", "2026-11-29T19:00:00Z") is None                          # one team only
    fit = b.for_kalshi("Utah State", "New Mexico", "2026-11-29T19:00:00Z"); assert fit and abs(fit["mu"] - 150) < 0.5 and fit["live"] is False
    old = time.time() - 4000; import os; os.utime(f, (old, old)); assert b.for_kalshi("Utah State", "New Mexico", "2026-11-29T19:00:00Z") is None     # stale board is not used
