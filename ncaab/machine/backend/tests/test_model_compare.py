import numpy as np
from ncaab_machine import model_compare as MC


def synth(n=200, seed=0):
    rng = np.random.default_rng(seed)
    rows, k = [], {}
    for i in range(n):
        truth = rng.uniform(0.15, 0.85)
        hs = 70 + (8 if rng.uniform() < truth else -8)
        base = {"gid": f"g{i}", "date_et": f"2026-11-{1 + i % 20:02d}", "tip": f"2026-11-{1 + i % 20:02d}T23:00:00+00:00", "home_score": hs, "away_score": 70, "neutral": False}
        rows.append(base | {"model_id": "A", "status": "ok", "p_home": truth, "margin_mean": (truth - 0.5) * 30, "margin_sd": 10.0, "total_mean": 140.0, "total_sd": 12.0, "runtime_s": 1})
        rows.append(base | {"model_id": "B", "status": "ok", "p_home": 0.99 if truth > 0.5 else 0.01, "margin_mean": 0.0, "total_mean": None, "runtime_s": 1})
        rows.append(base | {"model_id": "C", "status": "unavailable" if i < 150 else "ok", "reason": "COLD_START: x", "p_home": 0.5, "runtime_s": 1})
        k[f"g{i}"] = {"gid": f"g{i}", "at_forecast": {"p_home": float(np.clip(truth + rng.normal(0, 0.05), 0.02, 0.98)), "age_min": 12.0}, "closing": None} if i % 2 else {"gid": f"g{i}", "at_forecast": None, "closing": None}
    return rows, k


def test_build_counts_overconfidence_kalshi_and_markdown():
    rows, k = synth()
    rep = MC.build(rows, k, {"x": 1})
    assert rep["population"]["finished_games"] == 200 and set(rep["models"]) == {"A", "B", "C"}
    c = rep["models"]["C"]
    assert c["n_scored"] == 50 and c["cold_start_count"] == 150 and c["coverage"] == 0.25
    b = rep["models"]["B"]["metrics"]
    assert b["margin"]["status"] == "not_modelled" and b["total"]["status"] == "not_modelled"
    assert b["overconfidence"]["n_extreme"] == 200 and b["overconfidence"]["n_wrong"] > 20 and b["overconfidence"]["flag"] is True
    a = rep["models"]["A"]["metrics"]
    assert a["overconfidence"]["flag"] is False and a["brier"] < b["brier"] and "mae" in a["margin"]
    assert rep["common"]["models"] == ["A", "B"] and rep["common"]["n_games"] == 200
    h = rep["head_to_head_common"]["A_vs_B"]
    assert h["n_paired"] == 200 and h["verdict"] == "better"
    kk = rep["kalshi"]["at_forecast"]
    assert kk["n_games_with_quote"] == 100 and kk["models"]["A"]["paired_vs_kalshi"]["n_paired"] == 100
    assert rep["kalshi"]["closing"]["n_games_with_quote"] == 0 and rep["kalshi"]["closing"]["models"]["A"]["paired_vs_kalshi"]["verdict"] == "insufficient_sample"
    md = MC.to_markdown(rep)
    assert "OVERCONFIDENT" in md and "Versus Kalshi" in md


def test_empty_model_and_small_sample_verdict():
    rows, k = synth(10)
    rep = MC.build(rows, {}, {})
    assert rep["head_to_head_common"] == {} or all(v["verdict"] == "insufficient_sample" for v in rep["head_to_head_common"].values())
    assert rep["kalshi"]["at_forecast"]["n_games_with_quote"] == 0
