"""Original predictions are immutable (spec §6)."""
from __future__ import annotations

import json

from ncaab_machine.prediction_store import PredictionStore


def save(ps, payload, **kw):
    d = dict(gid="G1", checkpoint="halftime", kind="live", model="M1", live="L1", basis="event_time", snapshot_sha256="abc", payload=payload, model_version="v", cutoff="c")
    d.update(kw)
    return ps.save(**d)


def test_resave_never_overwrites_original(tmp_path):
    ps = PredictionStore(tmp_path)
    r1 = save(ps, {"p_home": 0.6})
    raw1 = ps.path.read_bytes()
    r2 = save(ps, {"p_home": 0.9})                       # "correction"
    assert ps.path.read_bytes().startswith(raw1)         # first line byte-identical, append only
    assert r1["original"] and not r2["original"] and r2["version"] == 2 and r2["supersedes"] == r1["id"]
    got = ps.get("G1", "halftime", "live", "M1", "L1")
    assert got["payload"] == {"p_home": 0.6} and got["id"] == r1["id"]
    assert ps.get("G1", "halftime", "live", "M1", "L1", latest=True)["payload"] == {"p_home": 0.9}
    assert ps.verify()["ok"]


def test_key_includes_basis_checkpoint_model_live(tmp_path):
    ps = PredictionStore(tmp_path)
    a = save(ps, {"x": 1})
    for kw in ({"basis": "receipt_time_reconstructed"}, {"checkpoint": "media_2h"}, {"model": "M2"}, {"live": "L2"}):
        r = save(ps, {"x": 2}, **kw)
        assert r["original"] and r["version"] == 1, kw
    assert ps.get("G1", "halftime", "live", "M1", "L1")["id"] == a["id"]


def test_tampering_is_detected(tmp_path):
    ps = PredictionStore(tmp_path)
    save(ps, {"p_home": 0.6})
    save(ps, {"p_home": 0.7}, gid="G2")
    lines = ps.path.read_text().splitlines()
    rec = json.loads(lines[0])
    rec["payload"]["p_home"] = 0.99                      # edit history in place
    lines[0] = json.dumps(rec)
    ps.path.write_text("\n".join(lines) + "\n")
    v = ps.verify()
    assert not v["ok"] and 1 in v["bad_lines"]


def test_deleting_a_middle_record_is_detected(tmp_path):
    ps = PredictionStore(tmp_path)
    for i in range(3):
        save(ps, {"i": i}, gid=f"G{i}")
    lines = ps.path.read_text().splitlines()
    ps.path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    assert not ps.verify()["ok"]


def test_saved_record_carries_snapshot_hash_model_version_cutoff_and_time(tmp_path):
    ps = PredictionStore(tmp_path)
    r = save(ps, {"p": 1})
    for k in ("snapshot_sha256", "model_version", "cutoff", "saved_at", "id", "prev_hash"):
        assert k in r
