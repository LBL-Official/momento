"""lcommon/halves.py: half-by-half distributions consistent with the full-game paths (no network, no database)."""
import json
import numpy as np
import pytest
from lcommon import halves as HV
from lcommon.site_export import _j


def split_model():
    rng = np.random.default_rng(3)
    reg_h, reg_a = rng.integers(55, 90, 400), rng.integers(55, 90, 400)
    h1h, h1a = rng.binomial(reg_h, 0.48), rng.binomial(reg_a, 0.46)
    return HV.SplitModel.fit(h1h, h1a, reg_h, reg_a, train_through="2026-11-17")


def test_split_is_consistent_integer_and_deterministic():
    sm = split_model()
    rh, ra = np.random.default_rng(1).integers(50, 95, 3000), np.random.default_rng(2).integers(50, 95, 3000)
    a1, a2 = sm.split(rh, ra, 5)
    b1, b2 = sm.split(rh, ra, 5)
    assert (a1 == b1).all() and (a2 == b2).all()
    assert (a1 >= 0).all() and (a1 <= rh).all() and (a2 >= 0).all() and (a2 <= ra).all()
    assert abs((a1 / rh).mean() - sm.meta["share_mean"][0]) < 0.01


def test_tip_view_reconciles_to_regulation_paths_and_is_json_safe():
    sm = split_model()
    rh, ra = np.random.default_rng(1).integers(50, 95, 2000), np.random.default_rng(2).integers(50, 95, 2000)
    v = HV.at_tip(rh, ra, sm, 9)
    assert v["checks"]["h1_plus_h2_equals_regulation_every_path"] and v["checks"]["non_negative"] and v["checks"]["totals_monotone"]
    assert abs(v["first_half"]["total"]["mean"] + v["second_half"]["total"]["mean"] - v["regulation"]["total"]["mean"]) < 1e-9
    assert v["first_half"]["observed"] is False
    blk = HV.halves_block({"direct": v}, checkpoint="halftime", receipt="reconstructed", receipt_ns=1, split_meta=sm.meta, tip_views={"sim": v})
    assert json.loads(json.dumps(blk, allow_nan=False)) == blk


def test_checkpoint_view_first_half_observed_second_half_is_points_so_far_plus_remainder():
    rng = np.random.default_rng(4)
    rem_h, rem_a = rng.integers(25, 50, 1500), rng.integers(25, 50, 1500)
    # at the first 2H timeout: score 48-45 with a first half of 35-33 -> 13 / 12 points already scored in the second half
    v = HV.at_checkpoint(48, 45, rem_h, rem_a, h1_home=35, h1_away=33)
    assert v["first_half"]["observed"] is True and v["first_half"]["home"]["sd"] == 0.0 and v["first_half"]["home"]["mean"] == 35
    assert v["first_half"]["totals"] == []
    assert abs(v["second_half"]["home"]["mean"] - (13 + rem_h.mean())) < 1e-9
    assert abs(v["regulation"]["total"]["mean"] - (93 + rem_h.mean() + rem_a.mean())) < 1e-9
    assert v["checks"]["h1_plus_h2_equals_regulation_every_path"]
    ht = HV.at_checkpoint(35, 33, rem_h, rem_a, h1_home=35, h1_away=33)           # halftime: second half == remainder
    assert abs(ht["second_half"]["total"]["mean"] - (rem_h + rem_a).mean()) < 1e-9


def test_checkpoint_view_rejects_score_below_first_half():
    with pytest.raises(ValueError):
        HV.at_checkpoint(30, 33, np.ones(5, int), np.ones(5, int), h1_home=35, h1_away=33)


def test_split_model_round_trip_and_hash():
    sm = split_model()
    sm2 = HV.SplitModel.from_dict(json.loads(json.dumps(sm.to_dict())))
    assert sm2.sha256() == HV.SplitModel.from_dict(sm.to_dict()).sha256()
    assert sm2.meta["n_games"] == 400
