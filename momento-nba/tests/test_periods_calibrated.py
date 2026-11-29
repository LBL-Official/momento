"""periods_calibrated: ADDENDUM_74 payload (q1-q4,h1) preferred; gate applied per period/kind; q2_margin served calibrated with the real frozen file; ADDENDUM_65 fallback keeps q2 flat."""
import hashlib, json, math, os, sys, importlib
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
FROZEN = os.path.expanduser("~/MomentoArchive/machine-markets/periods_fix/PERIODS_FROZEN_v1.json")


def seal(b):
    b = {k: v for k, v in b.items() if k != "payload_sha256"}
    return {**b, "payload_sha256": hashlib.sha256(json.dumps(b, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()}


def payload(pers):
    g = lambda lo, n, mu, sd: [round(1 / (1 + math.exp((lo + i - mu) / sd)), 6) for i in range(n)]
    L, S = {}, {}
    for per in pers:
        w = 2 if per == "h1" else 1
        L[per] = {"total": {"lo": 20.5 * w, "step": 1.0, "p": {"pace": g(20.5 * w, 70 * w, 57 * w, 4 * w), "raw": [0.5] * 70}},
                  "margin": {"lo": -35.5, "step": 1.0, "p": {"pace": g(-35.5, 71, 2, 3), "raw": [0.5] * 71}}}
        S[per] = {"total_mean": 57.0 * w, "margin_mean": 2.0}
    return seal({"gid": "G1", "errors": {}, "ladders": L, "summaries": {"pace": S}})


@pytest.mark.skipif(not os.path.exists(FROZEN), reason="frozen file absent")
def test_periods2_preferred_and_gated(tmp_path, monkeypatch):
    arch = tmp_path / "arch"
    (arch / "mktforecast").mkdir(parents=True)
    (arch / "mktforecast" / "coverage.json").write_text(json.dumps({"games": [{"gid": "G1", "game": "AAA@BBB", "slate_et": "2026-11-29", "tip": {"utc": "2026-11-29T23:00:00Z"}}]}))
    for src, pers in (("mktforecast_periods", ("q1", "h1")), ("mktforecast_periods2", ("q1", "q2", "q3", "q4", "h1"))):
        (arch / src / "jobs" / "G1").mkdir(parents=True)
        (arch / src / "jobs" / "G1" / "payload.json").write_text(json.dumps(payload(pers)))
    import periods_calibrated as PC
    monkeypatch.setattr(PC, "ARCH", str(arch))
    g = PC.build_all()["games"][0]["periods"]
    assert g["q2"]["margin"]["served"] == "calibrated" and g["q2"]["margin"]["engine_beats_flat"]
    assert g["h1"]["margin"]["served"] == "calibrated"
    for k in (("q2", "total"), ("q3", "margin"), ("q4", "margin"), ("q3", "total"), ("q4", "total"), ("q1", "margin"), ("q1", "total"), ("h1", "total")):
        assert g[k[0]][k[1]]["served"] == "flat", k                     # gate not passed -> flat, calibrated is only a diagnostic
        assert g[k[0]][k[1]]["calibrated"] is not None
    (arch / "mktforecast_periods2" / "jobs" / "G1" / "payload.json").write_text(json.dumps({**payload(("q1", "q2")), "n_paths": 1}))   # tampered -> ADDENDUM_65 fallback
    g = PC.build_all()["games"][0]["periods"]
    assert g["q2"]["margin"]["served"] == "flat" and g["h1"]["margin"]["served"] == "calibrated"
