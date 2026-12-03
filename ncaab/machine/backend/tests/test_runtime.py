"""V1 runtime: supervisor (T-12 h, catch-up, lineup reruns, freeze, supersede), shadow freeze, evaluation, PIT."""
from __future__ import annotations

import datetime as dt
import gzip
import json

import numpy as np
import pytest

from ncaab_machine import estimation as EST
from ncaab_machine import evaluation as EV
from ncaab_machine import supervisor as SUP
from ncaab_machine.rules import active_rules
from ncaab_machine.shadow import FileLinesSource, ShadowCollector

from test_estimation import synth_rows

UTC = dt.timezone.utc
TIP = dt.datetime(2026, 12, 5, 0, 0, tzinfo=UTC)         # 19:00 ET on Dec 4 -> game date ET 2026-12-04


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def adv(self, **kw):
        self.t += dt.timedelta(**kw)


class FakeProvider:
    """Availability fingerprint depends on signals with receipt <= as_of, like StrykeDbProvider."""
    def __init__(self, games):
        self.slate_games, self.signals, self.finals, self.asof_log = games, [], {}, []

    def slate(self, now, horizon_days):
        return [g for g in self.slate_games if now <= g.tip <= now + dt.timedelta(days=horizon_days, hours=6)]

    def availability(self, game, as_of):
        self.asof_log.append((game.gid, as_of))
        seen = sorted((s[1], s[2]) for s in self.signals if s[0] <= as_of and s[3] == game.gid)
        return (str(hash(tuple(seen)) & 0xFFFFFFFF), {"signals": len(seen)})

    def games(self, season=None):
        return [{"gid": g.gid} for g in self.slate_games]

    def observations(self, gid, since_ns):
        return list(getattr(self, 'obs', {}).get(gid, []))

    def final(self, gid):
        return self.finals.get(gid)


@pytest.fixture(scope="module")
def cs():
    rng = np.random.default_rng(1)
    rows, _ = synth_rows(rng, n_teams=12, games_per_team=10)
    return EST.fit(rows, train_through="2026-12-03")


def make(tmp_path, cs, now, train_through_ok=True):
    games = [SUP.Game("g1", "T00", "T01", TIP, False, "2026-12-04")]
    prov = FakeProvider(games)
    clock = Clock(now)
    bundle = SUP.Bundle(cs, active_rules(), "test-release", "test", n_sims=400)
    sup = SUP.Supervisor(prov, tmp_path, clock=clock, model_loader=lambda: bundle, settings={"n_sims": 400, "epistemic": False, "horizon_days": 2, "release": "none"},
                         registry=__import__("ncaab_machine.registry", fromlist=["x"]).Registry())   # no real M2..M8 in unit tests
    return sup, prov, clock


def test_t12_trigger_waits_then_runs(tmp_path, cs, monkeypatch):
    monkeypatch.setenv("NCAAB_WATCH_EVERY_CYCLE", "1")
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=20))
    r = sup.cycle()
    assert r["actions"]["discovered"] == 1 and r["actions"]["done"] == 0       # due at T-12 h, not yet
    clock.adv(hours=8, minutes=1)                                              # T-11h59
    r = sup.cycle()
    assert r["actions"]["done"] == 1
    run = sup.runs("g1")[0]
    assert run["classification"] == "experimental" and run["kind"] == "initial"
    assert dt.datetime.fromisoformat(run["cutoff"]) <= dt.datetime.fromisoformat(run["received_at"]) <= TIP
    assert sup.cycle()["actions"]["done"] == 0                                 # idempotent: dedup key


def test_sleep_catchup_cutoff_is_min_now_tip(tmp_path, cs):
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=30))
    sup.cycle()
    clock.t = TIP - dt.timedelta(minutes=40)                                   # Mac woke 40 min before tip
    assert sup.cycle()["actions"]["done"] == 1
    run = sup.runs("g1")[0]
    assert dt.datetime.fromisoformat(run["cutoff"]) == clock.t                 # cutoff = now (< tip)
    # woke after tip: nothing runs, trigger skipped
    sup2, _, c2 = make(tmp_path / "b", cs, TIP - dt.timedelta(hours=30))
    sup2.cycle()
    c2.t = TIP + dt.timedelta(minutes=1)
    sup2.db.execute("UPDATE triggers SET due_at='2020-01-01T00:00:00+00:00'")
    sup2.dispatch(c2.t, {"skipped": 0, "blocked": 0, "dispatched": 0, "done": 0, "failed": 0})
    assert sup2.runs("g1") == [] and sup2.triggers()[0]["status"] == "skipped"


def test_lineup_change_rerun_supersedes_and_freeze(tmp_path, cs, monkeypatch):
    monkeypatch.setenv("NCAAB_WATCH_EVERY_CYCLE", "1")
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    sup.cycle(); sup.cycle()                                                   # noqa: E702  initial run, then a watch with no change
    assert len(sup.runs("g1")) == 1 and sup.triggers()[0]["status"] == "done"
    clock.adv(hours=6)
    prov.signals.append((clock.t, "p1", "out", "g1"))                          # a signal RECEIVED now
    sup.cycle()                                                                # lineup_change trigger -> new run
    runs = sup.runs("g1")
    assert len(runs) == 2 and runs[0]["superseded_by"] == runs[1]["run_id"] and runs[1]["superseded_by"] is None
    assert runs[1]["availability_fp"] != runs[0]["availability_fp"] and sup.published("g1")["run_id"] == runs[1]["run_id"]
    # freeze window: signal inside the last 5 minutes creates no rerun
    clock.t = TIP - dt.timedelta(minutes=3)
    prov.signals.append((clock.t, "p2", "out", "g1"))
    sup.cycle()
    assert len(sup.runs("g1")) == 2


def test_pit_no_input_after_cutoff(tmp_path, cs, monkeypatch):
    """Signals received after the run's cutoff never reach its fingerprint; the model never trains on/after the game date."""
    monkeypatch.setenv("NCAAB_WATCH_EVERY_CYCLE", "1")
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    prov.signals.append((clock.t + dt.timedelta(minutes=10), "late", "out", "g1"))   # receipt AFTER the run's cutoff
    sup.cycle()
    run = sup.runs("g1")[0]
    cutoff = dt.datetime.fromisoformat(run["cutoff"])
    assert all(a <= cutoff for g, a in prov.asof_log[:1])                      # availability asked as of the cutoff only
    out = sup.load_run(run["run_id"])
    assert out["supervisor"]["availability"]["signals"] == 0                   # the late signal is invisible
    assert run["train_through"] < "2026-12-04" and run["train_through"] < cutoff.astimezone(SUP.ET).date().isoformat()
    assert out["provenance"]["pit_check"]["eligible"] is True
    # Stale model (train_through on the game date) is refused, never used
    stale = EST.CoefficientSet(**{**cs.__dict__, "train_through": "2026-12-04"})
    sup.model_loader = lambda: SUP.Bundle(stale, active_rules(), "stale", "test", 400)
    sup.db.execute("DELETE FROM triggers"); sup.db.commit()                    # noqa: E702
    clock.adv(minutes=1)
    r = sup.cycle()
    assert r["actions"]["blocked"] == 1 and len(sup.runs("g1")) == 1
    assert sup.triggers()[0]["status"] == "blocked_model"


def test_no_model_waits_never_synthetic(tmp_path, cs):
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=11))
    sup.model_loader = lambda: None
    r = sup.cycle()
    assert r["actions"]["blocked"] == 1 and sup.runs("g1") == []


def test_run_after_tip_is_discarded(tmp_path, cs, monkeypatch):
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(minutes=1))
    real = SUP.runner.simulate_game

    def slow(*a, **k):                            # the clock passes tip while the simulation runs
        out = real(*a, **k)
        clock.t = TIP + dt.timedelta(seconds=1)
        return out
    monkeypatch.setattr(SUP.runner, "simulate_game", slow)
    sup.cycle()
    assert sup.runs("g1") == []


def _line_rows(gid, tip, n=2):
    return [{"captured_at_ns": int((tip - dt.timedelta(minutes=m)).timestamp() * 1e9), "gid": gid, "source": "sportsbook",
             "p_home": p, "spread_home": s, "total": t, "n_books": 5}
            for m, p, s, t in ((760, 0.55, -2.5, 140.5), (20, 0.58, -3.5, 141.5)) ][:n]


def test_shadow_freeze_market_and_evaluation(tmp_path, cs, monkeypatch):
    monkeypatch.setenv("NCAAB_WATCH_EVERY_CYCLE", "1")
    inp = tmp_path / "market_in"; inp.mkdir()                                  # noqa: E702
    rows = _line_rows("g1", TIP)
    (inp / "x.jsonl").write_text(json.dumps(rows[0]) + "\n")                    # opening, captured before the run's cutoff
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    shadow = ShadowCollector(prov, tmp_path, sources=[FileLinesSource(inp)], clock=clock).attach(sup)
    sup.line_fn = shadow.line_at
    assert shadow.cycle()["market_rows"] == 1
    sup.cycle()
    assert sup.load_run(sup.runs("g1")[0]["run_id"])["supervisor"]["market_lines_at_cutoff"]["spread_home"] == -2.5
    clock.t = TIP - dt.timedelta(minutes=19)
    with (inp / "x.jsonl").open("a") as f:
        f.write(json.dumps(rows[1]) + "\n")                                      # closing capture, 20 min before tip
    shadow.cycle()
    assert shadow.cycle()["frozen"] == 0                                       # tip not reached
    clock.t = TIP + dt.timedelta(minutes=5)
    c = shadow.cycle()
    assert c["frozen"] == 1
    prov.finals["g1"] = {"home_score": 75, "away_score": 70, "completed_at_ns": 1}
    assert shadow.cycle()["outcomes"] == 1
    rec = shadow.records()[0]
    sb = rec["market"]["sportsbook"]
    assert sb["closing"]["spread_home"] == -3.5 and sb["opening"]["p_home"] == 0.55
    assert dt.datetime.fromisoformat(rec["received_at"]) <= TIP and rec["classification"] == "experimental"
    assert shadow.cycle()["frozen"] == 0                                       # frozen once
    rep = EV.evaluate(shadow)
    assert rep["contract"] == EV.CONTRACT and rep["population"]["with_outcome"] == 1 and rep["status"] == "exploratory"
    cmpc = rep["markets"]["sportsbook"]["closing"]["comparison"]
    assert cmpc["n_paired"] == 1 and cmpc["verdict"] == "insufficient_sample"
    assert "kalshi" in rep["markets"] and rep["markets"]["kalshi"]["games_with_any_snapshot"] == 0   # Kalshi is a benchmark source now


def test_market_rows_future_or_bad_rejected(tmp_path, cs):
    inp = tmp_path / "market_in"; inp.mkdir()                                  # noqa: E702
    now = TIP - dt.timedelta(hours=1)
    bad = [{"captured_at_ns": int((now + dt.timedelta(hours=1)).timestamp() * 1e9), "gid": "g1", "source": "sportsbook", "p_home": 0.5},
           {"captured_at_ns": 1, "gid": "g1", "source": "sportsbook", "p_home": 1.5},
           {"captured_at_ns": 1, "gid": "g1", "source": "bogus", "p_home": 0.5}]
    (inp / "b.jsonl").write_text("\n".join(json.dumps(r) for r in bad) + "\n")
    sup, prov, clock = make(tmp_path, cs, now)
    sh = ShadowCollector(prov, tmp_path, sources=[FileLinesSource(inp)], clock=clock).attach(sup)
    assert sh.ingest(now) == 0 and sh.integrity["market_rows_rejected"] == 3


# ---- evaluation statistics (pure)
def test_eval_stats_known_values():
    p, y = np.array([0.8, 0.6, 0.3, 0.5]), np.array([1, 1, 0, 0])
    assert EV.brier(p, y).mean() == pytest.approx((0.04 + 0.16 + 0.09 + 0.25) / 4)
    w = EV.wilson(5, 10)
    assert w["lo"] < 0.5 < w["hi"] and w["n"] == 10
    cal = EV.calibration(p, y)
    assert sum(b["n"] for b in cal["bins"]) == 4 and all(b["low_sample"] for b in cal["bins"])
    assert cal["slope_intercept"]["status"] == "insufficient_sample"


def test_eval_verdict_needs_sample_and_detects_difference():
    rng = np.random.default_rng(0)
    n = 800
    truth = rng.uniform(0.2, 0.8, n)
    y = (rng.uniform(size=n) < truth).astype(float)
    good = truth
    bad = np.clip(truth + rng.normal(0, 0.25, n), 0.02, 0.98)
    mk = lambda i: {"p_home": good[i], "bench_p": {"closing": bad[i]}, "y": y[i], "date_et": f"2026-12-{1 + i % 28:02d}"}  # noqa: E731
    rows = [mk(i) for i in range(n)]
    c = EV.compare(rows, "closing")
    assert c["n_paired"] == n and c["verdict"] == "better" and c["diff_brier"]["mean"] < 0
    assert EV.compare(rows[:5], "closing")["verdict"] == "insufficient_sample"
    assert EV.compare(rows, "opening")["n_paired"] == 0
    # calibration slope of a calibrated forecaster is near 1
    cal = EV.calibration(good, y)
    assert 0.7 < cal["slope_intercept"]["slope"] < 1.3


def test_report_without_data_or_market_is_honest():
    assert EV.report([])["status"] == "no_data"
    rec = {"gid": "a", "tip": "2026-12-05T00:00:00+00:00", "date_et": "2026-12-04", "p_home": 0.6, "first_p_home": 0.6,
           "margin": {"mean": 3.0}, "total": {"mean": 140.0}, "market": {"sportsbook": {"n_captures": 0, "opening": None, "at_forecast": None, "closing": None}},
           "outcome": {"home_score": 70, "away_score": 65}}
    rep = EV.report([rec])
    assert rep["markets"]["sportsbook"]["games_with_any_snapshot"] == 0 and "markets_note" in rep


def test_api_routes_registered():
    from ncaab_machine.api import app
    paths = {r.path for r in app.routes}
    assert {"/api/supervisor/status", "/api/supervisor/cycle", "/api/forecast/{gid}", "/api/evaluation/market"} <= paths


def test_api_run_index_matches_publisher_contract(tmp_path, cs, monkeypatch):
    from fastapi.testclient import TestClient
    from ncaab_machine import api
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    cyc = sup.cycle()
    assert cyc["error"] is None, cyc
    monkeypatch.setitem(api._rt, "sup", sup)
    monkeypatch.setitem(api._rt, "shadow", ShadowCollector(prov, tmp_path, sources=[], clock=clock).attach(sup))
    c = TestClient(api.app)
    rows = c.get("/api/runs").json()["runs"]
    need = {"run_id", "gid", "season", "kind", "status", "invalid", "classification", "created_at", "prediction_cutoff", "p_home", "margin_mean",
            "total_mean", "margin_q10", "margin_q90", "total_q10", "total_q90", "home_mean", "away_mean", "coefficients_status"}
    assert need <= set(rows[0]) and rows[0]["kind"] == "pregame" and rows[0]["coefficients_status"] == "FITTED"
    doc = c.get(f"/api/runs/{rows[0]['run_id']}").json()
    assert doc["contract"] == "ncaab-machine-results/0.1" and "trajectory" in doc and doc["provenance"]["coefficients"]["status"] == "FITTED"
    f = c.get("/api/forecast/g1").json()
    assert f["published_run_id"] == rows[0]["run_id"]
    gm = c.get("/api/games").json()["games"][0]
    assert gm["gid"] == "g1" and gm["forecast"]["p_home"] == rows[0]["p_home"] and gm["forecast"]["models"] == ["M1"]
    assert c.get("/api/evaluation/market").json()["status"] == "no_data"
    assert c.get("/api/supervisor/status").json()["supervisor"]["runs"][0]["n"] == 1


def test_stryke_db_provider_reads_and_filters_by_receipt_time(tmp_path):
    import duckdb
    db = tmp_path / "stryke.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE TABLE games (season TEXT, game_id TEXT, date_utc TIMESTAMP, date_et DATE, status TEXT, completed BOOLEAN, neutral_site BOOLEAN,"
                " home_team_id TEXT, away_team_id TEXT, home_score INTEGER, away_score INTEGER, last_play_wallclock_ns BIGINT, venue_state TEXT)")
    con.execute("CREATE TABLE teams (season TEXT, team_id TEXT, display_name TEXT, short_name TEXT)")
    con.execute("CREATE TABLE availability_signals (season TEXT, team_id TEXT, athlete_id TEXT, player_name TEXT, game_id TEXT, status TEXT,"
                " confirmation TEXT, receive_ts_ns BIGINT)")
    con.execute("INSERT INTO games VALUES ('2026-27','g1',?,'2026-12-04','STATUS_SCHEDULED',false,false,'10','20',NULL,NULL,NULL,'OH')", [TIP.replace(tzinfo=None)])
    con.execute("INSERT INTO games VALUES ('2026-27','g0',?,'2026-12-03','STATUS_FINAL',true,false,'10','30',70,60,5,'IN')", [(TIP - dt.timedelta(days=1)).replace(tzinfo=None)])
    con.execute("INSERT INTO teams VALUES ('2026-27','10','Home U','HOM'), ('2026-27','20','Away U','AWY')")
    t_early = int((TIP - dt.timedelta(hours=10)).timestamp() * 1e9)
    t_late = int((TIP - dt.timedelta(hours=1)).timestamp() * 1e9)
    con.execute("INSERT INTO availability_signals VALUES ('2026-27','10','a1','A One',NULL,'questionable','inferred',?)", [t_early])
    con.execute("INSERT INTO availability_signals VALUES ('2026-27','10','a1','A One',NULL,'out','confirmed',?)", [t_late])
    con.close()
    p = SUP.StrykeDbProvider(db)
    now = TIP - dt.timedelta(hours=12)
    sl = p.slate(now, 1)
    assert [g.gid for g in sl] == ["g1"] and sl[0].tip == TIP and sl[0].date_et == "2026-12-04" and sl[0].venue_state == "OH"
    g = sl[0]
    fp0, d0 = p.availability(g, TIP - dt.timedelta(hours=11))       # nothing received yet
    fp1, d1 = p.availability(g, TIP - dt.timedelta(hours=5))        # early signal only
    fp2, d2 = p.availability(g, TIP - dt.timedelta(minutes=30))     # both -> latest per player = out
    assert d0["n_signals"] == 0 and d1["n_signals"] == 1 and d2["n_signals"] == 2
    assert len({fp0, fp1, fp2}) == 3 and d2["players"][0]["status"] == "out"
    assert p.availability(g, TIP - dt.timedelta(hours=5))[0] == fp1   # deterministic
    assert p.final("g0") == {"home_score": 70, "away_score": 60, "completed_at_ns": 5} and p.final("g1") is None
    gm = p.games("2026-27")
    assert {x["gid"] for x in gm} == {"g0", "g1"} and gm[0]["final_score"] == {"home": 70, "away": 60} and gm[1]["home"]["name"] == "Home U"
