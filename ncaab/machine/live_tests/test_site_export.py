import json
from lcommon import ladder as LD
from lcommon.site_export import ladder_block
from test_ladder import paths


def block(S=1500, strikes=(139.5, 141.5, 144.5, 146.5, 149.5)):
    s, P = paths(S)
    lad = LD.ladder(P, 1200.0, 1200.0, list(strikes), spread_lines=[-3.5, 0.5], team_total_strikes=[70.5])
    return ladder_block(lad, "fixture 31-29", "halftime")


def test_shape_labels_and_json():
    b = block()
    s = json.dumps(b, allow_nan=False)          # JSON-safe, no numpy / NaN
    assert json.loads(s) == b
    lab = b["labels"]
    assert lab["status"] == "EXPERIMENTAL" and lab["receipt_basis"] == "reconstructed" and lab["checkpoint"] == "halftime"
    assert lab["method_id"] == "L1" and lab["n_paths"] == 1500 and lab["mc_se_max"] > 0
    need = {"strike", "additional_points_needed", "required_pts_per_remaining_reg_min", "observed_pts_per_min", "change_vs_observed", "p_over",
            "p_under", "p_push", "mc_se", "p_over_reg_only", "ot_contribution_to_over"}
    assert len(b["totals"]) == 5 and all(set(r) == need for r in b["totals"])
    assert {"possessions_mean", "ppp_home", "ft_points_mean", "total_points_regulation", "home_points"} <= set(b["remaining"])
    assert all(v for v in b["checks"].values() if v is not None)


def test_monotone_unders_and_probability_sum():
    b = block()
    u = [r["p_under"] for r in b["totals"]]
    assert u == sorted(u)
    for r in b["totals"]:
        assert abs(r["p_over"] + r["p_under"] + r["p_push"] - 1) < 1e-9


def test_fixture_numbers():
    r = block(1000, (144.5,))["totals"][0]
    assert r["additional_points_needed"] == 85 and r["required_pts_per_remaining_reg_min"] == 4.25
    assert r["observed_pts_per_min"] == 3.0 and abs(r["change_vs_observed"] - 0.4166667) < 1e-6


def test_bad_checkpoint_rejected():
    import pytest
    s, P = paths(300)
    lad = LD.ladder(P, 1200.0, 1200.0, [144.5])
    with pytest.raises(ValueError):
        ladder_block(lad, "x", "live")
