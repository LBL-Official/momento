"""Auto Roller NBA step: season label, offseason skip, overlap guard, stale binary, validation, freshness."""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from roller.auto_roller import nba_ingest as n
from roller.config import RollerConfig


def test_season_label_rolls_over_in_july():
    assert n.current_nba_season(date(2026, 10, 6)) == "2026-2027"
    assert n.current_nba_season(date(2027, 3, 1)) == "2026-2027"
    assert n.current_nba_season(date(2027, 6, 30)) == "2026-2027"
    assert n.current_nba_season(date(2027, 7, 1)) == "2027-2028"


def test_in_season_window():
    assert n.in_nba_season(date(2026, 10, 1))
    assert n.in_nba_season(date(2027, 6, 30))
    assert not n.in_nba_season(date(2027, 7, 15))
    assert not n.in_nba_season(date(2026, 9, 30))


def _fake_root(tmp_path: Path, monkeypatch, *, stale: bool) -> Path:
    root = tmp_path / "repo"
    (root / "target/release").mkdir(parents=True)
    (root / "Backtesting Suite/Data").mkdir(parents=True)
    src = root / "apps/nba-data/src"
    src.mkdir(parents=True)
    (src / "main.rs").write_text("fn main(){}")
    exe = root / "target/release/nba-data"
    exe.write_bytes(b"\x7fELF")
    old, new = time.time() - 1000, time.time() - 10
    os.utime(src / "main.rs", (new, new) if stale else (old, old))
    os.utime(exe, (old, old) if stale else (new, new))
    monkeypatch.setattr(n, "momento_root", lambda _r: root)
    return root


def _write_validation(root: Path, season: str, status: str):
    p = root / "Backtesting Suite/Data/NBA" / season / "warehouse/manifests/nba/validation.txt"
    p.parent.mkdir(parents=True)
    p.write_text(f"Candles:\n2677\n\nLatest candle:\n2026-10-06T09:00:00+00:00\n\nValidation status:\n{status}\n")


class Runner:
    def __init__(self, fail_on: str | None = None):
        self.calls, self.fail_on = [], fail_on

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        rc = 1 if self.fail_on and self.fail_on in " ".join(map(str, cmd)) else 0
        return SimpleNamespace(returncode=rc, stdout="", stderr="boom" if rc else "")


def test_offseason_is_skipped_without_running_anything(tmp_path, monkeypatch):
    _fake_root(tmp_path, monkeypatch, stale=False)
    r = Runner()
    act, err = n.ingest_nba(RollerConfig(), today=date(2027, 8, 1), run=r, pgrep=lambda p: False)
    assert act["status"] == "SKIPPED_OFFSEASON" and err is None and r.calls == []


def test_overlap_guard_skips(tmp_path, monkeypatch):
    _fake_root(tmp_path, monkeypatch, stale=False)
    r = Runner()
    act, err = n.ingest_nba(RollerConfig(), today=date(2026, 10, 6), run=r, pgrep=lambda p: True)
    assert act["status"] == "SKIPPED_ACTIVE" and err is None and r.calls == []


def test_success_passes_explicit_season_and_requires_validation_pass(tmp_path, monkeypatch):
    root = _fake_root(tmp_path, monkeypatch, stale=False)
    _write_validation(root, "2026-2027", "PASS")
    r = Runner()
    act, err = n.ingest_nba(RollerConfig(), today=date(2026, 10, 6), run=r, pgrep=lambda p: False)
    assert err is None and act["status"] == "INGESTED" and act["validation"]["candles"] == "2677"
    dl = r.calls[0]
    assert dl[1] == "download-candles" and dl[dl.index("--season") + 1] == "2026-2027"
    espn = r.calls[1]
    assert espn[espn.index("--season") + 1] == "2026-2027"
    assert not any("cargo" in str(c[0]) for c in r.calls)


def test_validation_fail_is_an_error(tmp_path, monkeypatch):
    root = _fake_root(tmp_path, monkeypatch, stale=False)
    _write_validation(root, "2026-2027", "FAIL")
    act, err = n.ingest_nba(RollerConfig(), today=date(2026, 10, 6), run=Runner(), pgrep=lambda p: False)
    assert act["status"] == "FAILED" and "expected PASS" in err


def test_stale_binary_triggers_rebuild_first(tmp_path, monkeypatch):
    root = _fake_root(tmp_path, monkeypatch, stale=True)
    _write_validation(root, "2026-2027", "PASS")
    r = Runner()
    act, err = n.ingest_nba(RollerConfig(), today=date(2026, 10, 6), run=r, pgrep=lambda p: False)
    assert err is None and act["rebuilt_binary"] is True
    assert r.calls[0][0] == "cargo" and "--offline" in r.calls[0]


def test_rebuild_failure_stops_before_download(tmp_path, monkeypatch):
    _fake_root(tmp_path, monkeypatch, stale=True)
    r = Runner(fail_on="cargo")
    act, err = n.ingest_nba(RollerConfig(), today=date(2026, 10, 6), run=r, pgrep=lambda p: False)
    assert act["status"] == "FAILED" and len(r.calls) == 1


def test_download_failure_is_an_error(tmp_path, monkeypatch):
    _fake_root(tmp_path, monkeypatch, stale=False)
    act, err = n.ingest_nba(RollerConfig(), today=date(2026, 10, 6), run=Runner(fail_on="download-candles"), pgrep=lambda p: False)
    assert act["status"] == "FAILED" and "download-candles failed" in err


def test_preflight_reports_permission_error(tmp_path, monkeypatch):
    def boom(_p):
        raise PermissionError("Operation not permitted")
    monkeypatch.setattr(n.os, "listdir", boom)
    msg = n.preflight(tmp_path)
    assert msg and "Full Disk Access" in msg


def test_freshness_flags_finalized_game_without_candles(tmp_path, monkeypatch):
    root = _fake_root(tmp_path, monkeypatch, stale=False)
    wh = root / "Backtesting Suite/Data/NBA/2026-2027/warehouse/normalized/nba"
    (wh / "games").mkdir(parents=True)
    (wh / "candles_1m/month=2026-10").mkdir(parents=True)
    (wh / "pbp").mkdir(parents=True)
    games = [{"event_id": "KXNBAGAME-26OCT05AAABBB", "event_status": "finalized", "game_date": "2026-10-05",
              "market_tickers": ["KXNBAGAME-26OCT05AAABBB-AAA", "KXNBAGAME-26OCT05AAABBB-BBB"]}]
    (wh / "games/nba_games.json").write_text(json.dumps(games))
    r = n.freshness_check(RollerConfig(), today=date(2026, 10, 6))
    assert not r["ok"] and r["n_missing"] == 1
    for t in games[0]["market_tickers"]:
        (wh / "candles_1m/month=2026-10" / f"{t}.parquet").write_bytes(b"x")
    (wh / "pbp/espn_game_crosswalk.json").write_text(json.dumps([{"event_id": games[0]["event_id"], "raw_path": "x"}]))
    assert n.freshness_check(RollerConfig(), today=date(2026, 10, 6))["ok"]
    assert n.freshness_check(RollerConfig(), today=date(2027, 8, 1))["ok"]  # offseason never fails


def test_status_file_has_the_observable_fields(tmp_path, monkeypatch):
    root = _fake_root(tmp_path, monkeypatch, stale=False)
    _write_validation(root, "2026-2027", "PASS")
    wh = root / "Backtesting Suite/Data/NBA/2026-2027/warehouse/normalized/nba"
    (wh / "games").mkdir(parents=True)
    (wh / "games/nba_games.json").write_text(json.dumps([{"event_id": "e1", "event_status": "finalized", "game_date": "2026-10-05"},
                                                         {"event_id": "e2", "event_status": "active", "game_date": "2026-10-09"}]))
    cfg = RollerConfig()
    monkeypatch.setattr(n, "status_path", lambda c=None: tmp_path / "status.json")
    n.write_status(cfg, "2026-10-06T09:00:00Z", "2026-10-06T09:01:00Z", {"status": "INGESTED"}, None, today=date(2026, 10, 6))
    rec = json.loads((tmp_path / "status.json").read_text())
    for k in ("LAST_INGEST_START", "LAST_INGEST_END", "LAST_INGEST_RESULT", "LATEST_GAME_DATE", "CANDLE_COUNT", "TRADE_COUNT",
              "ESPN_GAME_COUNT", "VALIDATION_STATUS"):
        assert k in rec
    assert rec["LATEST_GAME_DATE"] == "2026-10-05" and rec["VALIDATION_STATUS"] == "PASS" and rec["LAST_INGEST_RESULT"] == "INGESTED"


def test_launchd_status_reports_owner_action_not_a_workaround():
    blocked = n.launchd_status(RollerConfig(), log_text="/bin/bash: x.sh: Operation not permitted", loaded=True)
    assert blocked["LAUNCHD_SCHEDULER"] == "OWNER_ACTION_REQUIRED"
    assert n.launchd_status(RollerConfig(), log_text="", loaded=False)["LAUNCHD_SCHEDULER"] == "FAIL"
    assert n.launchd_status(RollerConfig(), log_text="ok", loaded=True)["LAUNCHD_SCHEDULER"] == "PASS"
