import json, pathlib, shutil, pytest
from lcommon import fit_constants as FC, matrix as MX


def test_constants_dev_only_and_sane():
    c = FC.load()
    assert c["fit_games_through"] <= FC.DEV_LAST == "2026-11-17"
    assert 0.9 < c["ppp_mean"] < 1.3 and 0.9 < c["poss_check"]["mean_ratio_pbp_over_box"] < 1.05
    assert abs(sum(c["pts_dist"]) - 1.0) < 1e-9 and abs(sum(c["mix"]) - 1.0) < 1e-9 and 60 < c["pace_per_40"] < 80


def test_constants_tamper_refused(tmp_path):
    p = tmp_path / "c.json"
    shutil.copy(FC.OUT, p)
    pathlib.Path(str(p) + ".sha256").write_text(pathlib.Path(str(FC.OUT) + ".sha256").read_text())
    FC.load(p)
    d = json.loads(p.read_text()); d["ppp_mean"] = 2.0; p.write_text(json.dumps(d))
    with pytest.raises(RuntimeError):
        FC.load(p)
    d = json.loads(FC.OUT.read_text()); d["fit_games_through"] = "2026-11-30"
    q = tmp_path / "e.json"; q.write_text(json.dumps(d))
    with pytest.raises(RuntimeError):
        FC.load(q)


def test_matrix_honest_about_missing_providers():
    m = MX.build(registered_models=("M1",), results={"cells": {}})
    assert m["M2xL2"]["status"] == "NOT_RUNNABLE" and "no pregame model" in m["M2xL2"]["reason"]
    assert m["M1xL1"]["status"] == "CONTRACT_COMPATIBLE"
    m2 = MX.build(registered_models=("M1", "M2"), results={"cells": {}})
    assert m2["M2xL1"]["status"] == "NOT_RUNNABLE" and "engine" in m2["M2xL1"]["reason"]      # L1 needs the M1 kernel inputs
    assert m2["M2xL2"]["status"] == "CONTRACT_COMPATIBLE"
