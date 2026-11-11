import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "backend"))
from divergence import core

def test_devig_pair_sums_to_one():
    p = core.devig_power(1.909, 1.943); q = core.devig_power(1.943, 1.909)
    assert abs(p + q - 1) < 1e-6 and 0.49 < p < 0.51

def test_devig_power_removes_margin_and_keeps_order():
    p = core.devig_power(1.30, 3.80)
    assert p > 1 / 1.30 / (1 / 1.30 + 1 / 3.80) - 0.05 and 0.7 < p < 0.77

def test_names_and_kalshi_event():
    assert core.same_team("Los Angeles Clippers", "LA Clippers")
    assert core.kalshi_event("NBA", "Atlanta Hawks", "Los Angeles Lakers", "2026-11-10T00:10:00Z") == "KXNBAGAME-26NOV09LALATL"
    assert core.kalshi_event("NCAA", "A", "B", "2026-11-10T00:10:00Z") is None

def test_pack_roundtrip():
    u = core.unpack(core.pack(0.4, {-1.5: 0.45, 2.5: 0.6}, {220.5: 0.5}, False))
    assert u["sp"][-1.5] == 0.45 and u["tot"][220.5] == 0.5 and u["ml"] == 0.4
