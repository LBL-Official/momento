"""Live checkpoint hook (lcommon/live_checkpoints.py): halftime + first observed 2H media timeout -> immutable hash-chained rows. No network, no database, no host.
The direct model, timeout-state model and half-split artifacts are the repo's frozen ones; the possession simulator is exercised only when its DEV parameters exist locally."""
import datetime as dt
import json
import os
import pathlib
import types
import numpy as np
import pytest
from helpers import H, A, NS, contract
from lcommon import core, live_checkpoints as LC
from lcommon.chain import Chain
from lcommon.snapshot import freeze
from ncaab_machine.registry import Observation

UTC = dt.timezone.utc
B = 1_900_000_000 * NS                      # receipt clock origin
GID = "g-live-1"
TIP = dt.datetime.fromtimestamp(B / 1e9 - 60, UTC)
GAME = {"gid": GID, "tip": TIP, "home": H, "away": A, "date_et": "2026-12-04"}
PRIOR = {"prior_total": 146.0, "prior_margin": 2.0, "prior_pace": 68.0, "n_prior_h": 8, "n_prior_a": 9, "source": "prep", "prep_last_date": "2026-11-30", "topup_games": 0,
         "topup_error": None, "latest_game_date": {H: "2026-11-30", A: "2026-11-28"}}
SIM_PARAMS = pathlib.Path(os.environ.get("NCAAB_SIM_PARAMS", pathlib.Path.home() / "MomentoArchive/ncaab/sim/params_dev")).with_suffix(".npz")


class Clock:
    def __init__(self, ns):
        self.ns = ns

    def __call__(self):
        return dt.datetime.fromtimestamp(self.ns / 1e9, UTC)


class Prov:
    def __init__(self, obs):
        self.obs = obs

    def observations(self, gid, since):
        return [o for o in self.obs if o.received_ns > since]


def ob(t_s, typ, period, clock, home, away, team=None, scoring=False, value=0, seq=None, source="live_poller", athlete=None):
    seq = len(_SEQ) if seq is None else seq
    _SEQ.append(seq)
    return Observation(GID, B + int(t_s * NS), period, float(clock), home, away, None, "timeout" if "TimeOut" in typ else ("final" if typ == "End Game" else "score_state"),
                       {"type": typ, "text": "", "team_id": team, "athlete_id_1": athlete, "seq": seq, "scoring": scoring, "score_value": value, "source": source, "prev_poll_ns": B,
                        "play_id": f"p{seq}"})


_SEQ: list = []


def first_half(source="live_poller", possessions=True):
    """34 alternating made jump shots per side (a plausible possession log), then End Period at receipt t = 2000 s."""
    _SEQ.clear()
    o, h, a = [ob(0, "Jumpball", 1, 1200, 0, 0, team=H)], 0, 0
    for k in range(34):
        h += 2
        o.append(ob(10 + 20 * k, "JumpShot" if possessions else "PersonalFoul", 1, 1200 - 35 * k, h, a, team=H, scoring=possessions, value=2, source=source))
        a += 2
        o.append(ob(20 + 20 * k, "JumpShot" if possessions else "PersonalFoul", 1, 1200 - 35 * k - 17, h, a, team=A, scoring=possessions, value=2, source=source))
    o.append(ob(2000, "End Period", 1, 0, h, a, source=source))
    return o, h, a


def second_half(h, a, t0=3000):
    o = [ob(t0, "JumpShot", 2, 1170, h + 2, a, team=H, scoring=True, value=2), ob(t0 + 20, "JumpShot", 2, 1130, h + 2, a + 3, team=A, scoring=True, value=3),
         ob(t0 + 40, "PersonalFoul", 2, 1100, h + 2, a + 3, team=H, athlete="h9"), ob(t0 + 60, "OfficialTVTimeOut", 2, 960, h + 2, a + 3),
         ob(t0 + 80, "JumpShot", 2, 950, h + 4, a + 3, team=H, scoring=True, value=2)]
    return o


def no_sim(monkeypatch):
    from sim import api as SA
    monkeypatch.setattr(SA, "DEFAULT_PARAMS", "/nonexistent/params_dev")


def make_hook(tmp_path, obs, now_s, **kw):
    clock = Clock(B + int(now_s * NS))
    prov = Prov(obs)
    eng = LC.Engine(prior_fn=kw.pop("prior_fn", lambda h, a, d: PRIOR), n_direct=2000, n_sim=2000, n_ts=500)
    hook = LC.CheckpointHook(tmp_path, prov, clock, engine=eng, games_fn=lambda now: [GAME], contract_fn=kw.pop("contract_fn", lambda g: contract(m_id="M1")),
                             chain_path=tmp_path / "checkpoints" / "chain.jsonl")
    return hook, clock, prov


# ------------------------------------------------------------------------------------------------------------------------------------------------ detection / state
def test_detect_never_imputes_a_missing_second_half_timeout():
    o, h, a = first_half()
    o.append(ob(2100, "OfficialTVTimeOut", 1, 500, h, a))                           # a period-1 timeout is not the 2H media timeout
    o.append(ob(2200, "RegularTimeOut", 2, 1000, h, a))                              # a charged timeout is not the media timeout either
    t = LC.detect(o)
    assert t["halftime"] == 69 and t["first_2h_media_timeout"] is None
    o += second_half(h, a)
    assert LC.detect(o)["first_2h_media_timeout"] is not None


def test_state_at_trigger_ignores_later_observations():
    o, h, a = first_half()
    i = LC.detect(o)["halftime"]
    s1, info1 = LC.build_state(o, i, GID, H, A)
    s2, info2 = LC.build_state(o + second_half(h, a), i, GID, H, A)
    assert s1.to_json() == s2.to_json() and info1["receipt_basis"] == "recorded"
    assert s1.poss_n[0] >= 33 and s1.poss_n[1] >= 33 and (s1.home, s1.away) == (h, a)
    assert info2["same_receipt_after_excluded"] == 0 and info2["trigger"]["first_receipt_ns"] == B + 2000 * NS


def test_reconstructed_observations_are_labelled_reconstructed():
    o, h, a = first_half(source="stryke_plays_reconstructed")
    _, info = LC.build_state(o, LC.detect(o)["halftime"], GID, H, A)
    assert info["receipt_basis"] == "reconstructed"


# ------------------------------------------------------------------------------------------------------------------------------------------------ serving rule
def test_full_is_never_served_without_a_possession_log():
    from helpers import state
    c = core.constants()
    st = state(period=2, clock=600.0, home=40, away=38)
    assert LC.possession_log_ok(st, c)[0]
    assert LC.choose_variant(st, PRIOR, c) == ("FULL", None)
    st.poss_n = (0, 0)
    ok, why = LC.possession_log_ok(st, c)
    assert not ok and "missing" in why
    assert LC.choose_variant(st, PRIOR, c)[0] == "PRIOR_SCORE"
    st.poss_n = (3, 4)                                                              # logged, but implausibly low for 1800 s elapsed
    assert LC.choose_variant(st, PRIOR, c)[0] == "PRIOR_SCORE" and "implausibly low" in LC.choose_variant(st, PRIOR, c)[1]
    assert LC.choose_variant(st, None, c)[0] == "SCORE_ONLY"
    early = state(period=1, clock=1100.0, home=4, away=2)
    assert LC.choose_variant(early, PRIOR, c)[0] == "PRIOR_SCORE"                   # elapsed < 240 s: the log is not usable yet


def test_blank_possession_log_row_uses_prior_score(tmp_path, monkeypatch):
    no_sim(monkeypatch)
    o, h, a = first_half(possessions=False)
    hook, _, _ = make_hook(tmp_path, o, 2005)
    hook.cycle()
    b = hook.chain.rows[0]["body"]
    assert b["models"]["direct"]["variant"] == "PRIOR_SCORE" and "missing" in b["models"]["direct"]["fallback_reason"]
    assert b["components"]["direct"].startswith("DEGRADED")


# ------------------------------------------------------------------------------------------------------------------------------------------------ rows
def test_halftime_row_is_served_labelled_chained_and_reproducible(tmp_path, monkeypatch):
    no_sim(monkeypatch)
    o, h, a = first_half()
    hook, clock, _ = make_hook(tmp_path, o, 2005)
    r = hook.cycle()
    assert [w["key"] for w in r["written"]] == [f"{GID}|halftime"] and r["written"][0]["status"] == "SERVED"
    row = hook.chain.rows[0]
    b = row["body"]
    assert b["checkpoint"] == "halftime" and b["labels"]["receipt_basis"] == "recorded" and b["labels"]["status"] == "EXPERIMENTAL" and b["labels"]["receipt_ns"] == B + 2000 * NS
    assert b["deadline"]["status"] == "SERVED" and b["deadline"]["published"] and b["deadline"]["deadline_s"] == 90.0
    assert b["deadline"]["deadline_ns"] == B + 2000 * NS + 90 * NS and b["deadline"]["latency_s"] == 5.0
    assert b["models"]["direct"]["variant"] == "FULL" and b["components"]["direct"] == "OK" and b["components"]["sim"].startswith("UNAVAILABLE")
    assert b["training_data"]["foreign_league_data"] is False and b["training_data"]["direct"] <= "2026-11-17" and b["training_data"]["timeout_state"] <= "2026-11-17"
    lad = b["ladder"]
    assert b["primary_source"] == "direct" and lad["labels"]["checkpoint"] == "halftime" and lad["labels"]["receipt_basis"] == "recorded" and lad["labels"]["n_paths"] == 2000
    assert all(v for v in lad["checks"].values() if v is not None) and lad["start"]["home"] == h and len(lad["totals"]) >= 9
    assert set(b["ladders"]) == {"direct"}
    r0 = lad["totals"][len(lad["totals"]) // 2]
    assert r0["additional_points_needed"] == int(r0["strike"] - 0.5) + 1 - (h + a)
    assert b["halves"]["at_checkpoint"]["direct"]["first_half"]["observed"] is True and b["halves"]["at_tip"] is None
    assert b["halves"]["at_checkpoint"]["direct"]["checks"]["h1_plus_h2_equals_regulation_every_path"]
    assert b["timeout_state"]["labels"]["observed_available"] is False and set(b["timeout_state"]["fields"]) >= {"elapsed_into_2h_s", "team_fouls_home"}
    # snapshot hash = the freeze of the same state / contract at the trigger receipt
    st, _ = LC.build_state(o, LC.detect(o)["halftime"], GID, H, A)
    st.clock_s = 0.0
    pc = contract(m_id="M1")
    assert b["snapshot_sha256"] == freeze(st, pc, B + 2000 * NS, constants_id=core.constants()["constants_id"]).sha256
    # insert-only + the file verifies
    assert hook.cycle()["written"] == []
    assert Chain(tmp_path / "checkpoints" / "chain.jsonl").verify()["ok"]
    with pytest.raises(ValueError):
        hook.chain.append(row["key"], {})
    json.dumps(b, allow_nan=False)                                                  # JSON-safe, no numpy / NaN


def test_late_row_is_missed_opportunity_and_unpublished(tmp_path, monkeypatch):
    no_sim(monkeypatch)
    o, h, a = first_half()
    hook, _, _ = make_hook(tmp_path, o, 2000 + 120)                                  # the runtime only got to it 120 s after the receipt
    hook.cycle()
    d = hook.chain.rows[0]["body"]["deadline"]
    assert d["status"] == "MISSED_OPPORTUNITY" and d["published"] is False and d["miss_reason"] == "LATE_COMPUTE"
    assert hook.chain.rows[0]["body"]["ladder"] is not None                          # computed for audit


def test_play_resumed_before_ready_is_missed(tmp_path, monkeypatch):
    no_sim(monkeypatch)
    o, h, a = first_half()
    o.append(ob(2030, "JumpShot", 2, 1180, h + 2, a, team=H, scoring=True, value=2))   # play resumed 30 s after the receipt
    hook, _, _ = make_hook(tmp_path, o, 2060)
    hook.cycle()
    d = hook.chain.rows[0]["body"]["deadline"]
    assert d["status"] == "MISSED_OPPORTUNITY" and d["miss_reason"] == "PLAY_RESUMED" and d["play_resume_receipt_ns"] == B + 2030 * NS and d["deadline_ns"] == B + 2030 * NS


def test_future_observations_are_not_read(tmp_path, monkeypatch):
    no_sim(monkeypatch)
    o, h, a = first_half()
    o += second_half(h, a)
    hook, clock, _ = make_hook(tmp_path, o, 2005)                                    # the 2H timeout (t = 3060) has not been received yet
    hook.cycle()
    assert [r["key"] for r in hook.chain.rows] == [f"{GID}|halftime"]
    clock.ns = B + 3065 * NS
    hook.cycle()
    assert [r["key"] for r in hook.chain.rows] == [f"{GID}|halftime", f"{GID}|first_2h_media_timeout"]


def test_timeout_row_scores_the_halftime_state_forecast_and_issues_a_fresh_ladder(tmp_path, monkeypatch):
    no_sim(monkeypatch)
    o, h, a = first_half()
    o += second_half(h, a)
    hook, clock, _ = make_hook(tmp_path, o, 2005)
    hook.cycle()
    clock.ns = B + 3065 * NS
    hook.cycle()
    ht, tv = hook.chain.rows[0]["body"], hook.chain.rows[1]["body"]
    assert tv["checkpoint"] == "first_2h_media_timeout" and tv["deadline"]["status"] == "SERVED" and tv["state"]["period"] == 2
    ts = tv["timeout_state"]
    assert ts["labels"]["observed_available"] and ts["labels"]["halftime_forecast_reproduced"] is True and ts["labels"]["forecast_published"] is True
    f = ts["fields"]
    assert f["home_points_since_half"]["observed"] == 2 and f["away_points_since_half"]["observed"] == 3 and f["elapsed_into_2h_s"]["observed"] == 240.0
    assert f["team_fouls_home"]["observed"] == 1 and f["team_fouls_away"]["observed"] == 0
    assert f["home_points_since_half"]["mean"] == ht["timeout_state"]["fields"]["home_points_since_half"]["mean"]        # the halftime forecast, unchanged
    assert tv["ladder"]["start"]["home"] == h + 2 and tv["ladder"]["labels"]["checkpoint"] == "first_2h_media_timeout"
    hv = tv["halves"]["at_checkpoint"]["direct"]
    assert hv["first_half"]["home"]["mean"] == h and hv["first_half"]["home"]["sd"] == 0.0
    assert hv["second_half"]["home"]["mean"] >= 2 and hv["second_half"]["home"]["q05"] >= 2          # 2 points already scored in the half; never below it
    assert hv["checks"]["h1_plus_h2_equals_regulation_every_path"] and tv["first_half_score"] == [h, a]
    assert Chain(tmp_path / "checkpoints" / "chain.jsonl").verify() == {"ok": True, "n": 2, "head": hook.chain.rows[-1]["hash"]}


def test_timeout_without_a_halftime_row_marks_the_state_forecast_unavailable(tmp_path, monkeypatch):
    no_sim(monkeypatch)
    o, h, a = first_half()
    o += second_half(h, a)
    o = [x for x in o if (x.payload or {}).get("type") != "End Period"]              # the poller missed the End-Period row: no halftime trigger, nothing is imputed
    hook, _, _ = make_hook(tmp_path, o, 3065)
    hook.cycle()
    assert [r["key"] for r in hook.chain.rows] == [f"{GID}|first_2h_media_timeout"]
    b = hook.chain.rows[0]["body"]
    assert b["components"]["timeout_state"].startswith("UNAVAILABLE") and "timeout_state" not in b
    assert b["first_half_score"] is None and b["components"]["halves"].startswith("UNAVAILABLE")


def test_components_fail_independently(tmp_path, monkeypatch):
    no_sim(monkeypatch)
    o, h, a = first_half()
    hook, _, _ = make_hook(tmp_path, o, 2005, prior_fn=lambda *x: (_ for _ in ()).throw(RuntimeError("no prior")))
    hook.cycle()
    b = hook.chain.rows[0]["body"]
    assert b["models"]["direct"]["variant"] == "SCORE_ONLY" and b["models"]["team_form_prior"]["status"] == "UNAVAILABLE"
    assert b["components"]["timeout_state"].startswith("UNAVAILABLE") and b["ladder"] is not None and b["deadline"]["status"] == "SERVED"


def test_contract_missing_sim_unavailable_direct_still_served(tmp_path, monkeypatch):
    o, h, a = first_half()
    hook, _, _ = make_hook(tmp_path, o, 2005, contract_fn=lambda g: None)
    hook.cycle()
    b = hook.chain.rows[0]["body"]
    assert b["components"]["sim"].startswith("UNAVAILABLE") and b["models"]["pregame_contract"]["status"] == "UNAVAILABLE" and b["deadline"]["status"] == "SERVED"


@pytest.mark.skipif(not SIM_PARAMS.exists(), reason="possession-simulator DEV parameters not on this machine")
def test_sim_ladder_and_tip_halves_present_and_consistent(tmp_path):
    o, h, a = first_half()
    hook, _, _ = make_hook(tmp_path, o, 2005)
    hook.cycle()
    b = hook.chain.rows[0]["body"]
    assert b["components"]["sim"] == "OK" and set(b["ladders"]) == {"direct", "sim"}
    s = b["ladders"]["sim"]
    assert all(v for v in s["checks"].values() if v is not None) and s["remaining"]["possessions_mean"] > 20 and s["remaining"]["ft_points_mean"] is not None
    assert b["models"]["sim"]["tilt"]["dur_scale"] > 0 and b["models"]["sim"]["contract"]["m_id"] == "M1"
    tip = b["halves"]["at_tip"]["sim"]
    assert b["halves"]["labels"]["first_half_basis_at_tip"] == "split_model" and tip["checks"]["h1_plus_h2_equals_regulation_every_path"]
    assert 100 < tip["regulation"]["total"]["mean"] < 190
    assert b["halves"]["at_checkpoint"]["sim"]["first_half"]["home"]["mean"] == h


# ------------------------------------------------------------------------------------------------------------------------------------------------ API block / install
def test_api_block_pending_not_observed_rows_and_tamper(tmp_path, monkeypatch):
    no_sim(monkeypatch)
    LC._CACHE.clear()
    assert LC.api_block(tmp_path, GID)["halftime"]["status"] == "PENDING"
    assert LC.api_block(tmp_path, GID, final=True)["halftime"]["status"] == "NOT_OBSERVED"
    o, h, a = first_half()
    o += second_half(h, a)
    hook, clock, _ = make_hook(tmp_path, o, 2005)
    hook.cycle()
    clock.ns = B + 3065 * NS
    hook.cycle()
    blk = LC.api_block(tmp_path, GID)
    assert blk["schema"] == "ncaab-live-checkpoints/1.0" and blk["chain"]["ok"] and blk["chain"]["n_rows"] == 2
    for cp in LC.CHECKPOINTS:
        assert blk[cp]["status"] == "SERVED" and blk[cp]["chain_row"]["key"] == f"{GID}|{cp}" and blk[cp]["labels"]["receipt_basis"] == "recorded"
    assert LC.api_block(tmp_path, "other-game")["halftime"]["status"] == "PENDING"
    p = tmp_path / "checkpoints" / "chain.jsonl"
    lines = p.read_text().splitlines()
    d = json.loads(lines[0])
    d["body"]["state"]["home"] = 99
    p.write_text("\n".join([json.dumps(d)] + lines[1:]) + "\n")
    assert LC.api_block(tmp_path, GID)["chain"]["ok"] is False


def test_install_wraps_cycle_and_can_be_disabled(tmp_path, monkeypatch):
    o, h, a = first_half()
    clock = Clock(B + 2005 * NS)
    runner = types.SimpleNamespace(sup=types.SimpleNamespace(dir=tmp_path, provider=Prov(o)), clock=clock, cycle=lambda: {"live_forecasts": 0})
    monkeypatch.setenv("NCAAB_CHECKPOINTS", "0")
    assert LC.install(runner, thread=False) is None
    monkeypatch.setenv("NCAAB_CHECKPOINTS", "1")
    no_sim(monkeypatch)
    hook = LC.install(runner, thread=False, engine=LC.Engine(prior_fn=lambda *x: PRIOR, n_direct=500, n_sim=500, n_ts=200), games_fn=lambda now: [GAME], contract_fn=lambda g: contract())
    out = runner.cycle()
    assert out["live_forecasts"] == 0 and out["checkpoints"]["written"][0]["key"] == f"{GID}|halftime" and runner.checkpoint_hook is hook


def test_background_thread_writes_the_row_independently_of_the_runner_cycle(tmp_path, monkeypatch):
    import time
    no_sim(monkeypatch)
    o, h, a = first_half()
    clock = Clock(B + 2005 * NS)
    runner = types.SimpleNamespace(sup=types.SimpleNamespace(dir=tmp_path, provider=Prov(o)), clock=clock, cycle=lambda: {"live_forecasts": 0})
    monkeypatch.setenv("NCAAB_CHECKPOINT_EVERY_S", "1")
    hook = LC.install(runner, thread=True, engine=LC.Engine(prior_fn=lambda *x: PRIOR, n_direct=500, n_sim=500, n_ts=200), games_fn=lambda now: [GAME], contract_fn=lambda g: contract())
    try:
        for _ in range(60):
            if hook.chain.rows:
                break
            time.sleep(0.25)
        assert [r["key"] for r in hook.chain.rows] == [f"{GID}|halftime"] and runner.cycle() == {"live_forecasts": 0}      # the runner's own cycle is not wrapped in thread mode
    finally:
        hook._stop.set()
