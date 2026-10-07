"""Alerts, storage accounting and health."""

from __future__ import annotations

import json
from collections import namedtuple
from datetime import datetime, timezone
from pathlib import Path

import pytest

from momento_archive import alerts as A
from momento_archive import health as H
from momento_archive import storage as S
from momento_archive import tape as T

Usage = namedtuple("Usage", "total used free")


class Clock:
    def __init__(self, t=1_790_000_000.0):
        self.t = t

    def __call__(self):
        self.t += 1.0
        return self.t


# ------------------------------------------------------------------ alerts
def test_alert_open_dedupe_escalate_resolve_and_persist(tmp_path):
    clk = Clock()
    a = A.AlertStore(tmp_path, clock=clk)
    assert a.raise_alert("BOOK_GAP", "KXNBAGAME-X", "gap", severity="WARN") is True
    assert a.raise_alert("BOOK_GAP", "KXNBAGAME-X", "gap again", severity="WARN") is False
    assert a.raise_alert("BOOK_GAP", "KXNBAGAME-X", "worse", severity="CRITICAL") is True
    active = a.active("BOOK_GAP")
    assert len(active) == 1 and active[0]["count"] == 3 and active[0]["severity"] == "CRITICAL"
    # durable: a fresh store sees the same active set
    b = A.AlertStore(tmp_path, clock=clk)
    assert [x["key"] for x in b.active()] == ["KXNBAGAME-X"]
    assert b.resolve("BOOK_GAP", "KXNBAGAME-X", "ok") is True
    assert b.resolve("BOOK_GAP", "KXNBAGAME-X") is False
    events = [json.loads(l)["event"] for l in (tmp_path / "alerts" / "alerts.jsonl").read_text().splitlines()]
    assert events == ["OPEN", "ESCALATE", "RESOLVE"]
    assert json.loads((tmp_path / "alerts" / "active.json").read_text())["alerts"] == []


def test_alert_unknown_kind_and_severity_rejected(tmp_path):
    a = A.AlertStore(tmp_path)
    with pytest.raises(ValueError):
        a.raise_alert("NOPE", "k", "m")
    with pytest.raises(ValueError):
        a.raise_alert("BOOK_GAP", "k", "m", severity="LOUD")


def test_alert_sync_opens_and_clears(tmp_path):
    a = A.AlertStore(tmp_path, clock=Clock())
    a.sync("SETTLEMENT_MISSING", {"g1": ("WARN", "m1", None), "g2": ("WARN", "m2", None)})
    assert {x["key"] for x in a.active("SETTLEMENT_MISSING")} == {"g1", "g2"}
    a.sync("SETTLEMENT_MISSING", {"g2": ("WARN", "m2", None)})
    assert {x["key"] for x in a.active("SETTLEMENT_MISSING")} == {"g2"}


# ------------------------------------------------------------------ storage
def test_disk_thresholds():
    th = S.DiskThresholds(warn_free_gb=40, critical_free_gb=15, halt_optional_free_gb=25)
    gb = S.GB
    assert S.disk_status("/", th, usage=lambda p: Usage(500 * gb, 400 * gb, 100 * gb)).level == "OK"
    st = S.disk_status("/", th, usage=lambda p: Usage(500 * gb, 470 * gb, 30 * gb))
    assert st.level == "WARN" and st.halt_optional is False
    st = S.disk_status("/", th, usage=lambda p: Usage(500 * gb, 480 * gb, 20 * gb))
    assert st.level == "WARN" and st.halt_optional is True
    st = S.disk_status("/", th, usage=lambda p: Usage(500 * gb, 490 * gb, 10 * gb))
    assert st.level == "CRITICAL" and st.halt_optional is True


def _tape(tmp_path):
    clk = Clock(1_790_000_000)
    w = T.TapeWriter(tmp_path, T.STREAM_KALSHI, market_of=T.market_of_ws_frame,
                     clock=lambda: (int(clk() * 1e9), int(clk() * 1e9)), block_interval_s=0.0)
    for i in range(300):
        tk = "KXNBAGAME-26OCT06MIATOR-MIA" if i % 3 else "KXNBAGAME-26OCT06MIATOR-TOR"
        w.append(T.KIND_WS_FRAME, json.dumps({"type": "orderbook_delta", "sid": 1, "seq": i,
                                              "msg": {"market_ticker": tk, "price_dollars": "0.5000",
                                                      "delta_fp": "1.00", "side": "yes"}}).encode())
    w.close()


def test_segment_sizes_match_writer_output(tmp_path):
    _tape(tmp_path)
    seg = T.list_segments(tmp_path / "tape" / "kalshi")[0]
    s = S.segment_sizes(seg)
    assert s["file_bytes"] == seg.stat().st_size
    assert s["compressed_bytes"] > 0 and s["uncompressed_bytes"] > s["compressed_bytes"]
    rep = S.stream_report(tmp_path, "kalshi")
    assert rep["total"]["segments"] == 1 and rep["total"]["ratio"] > 1


def test_tape_share_attributed_by_record_share(tmp_path):
    _tape(tmp_path)
    mia = S.tape_share_for_game(tmp_path, ["KXNBAGAME-26OCT06MIATOR-MIA"])
    tor = S.tape_share_for_game(tmp_path, ["KXNBAGAME-26OCT06MIATOR-TOR"])
    both = S.tape_share_for_game(tmp_path, ["KXNBAGAME-26OCT06MIATOR-MIA", "KXNBAGAME-26OCT06MIATOR-TOR"])
    assert mia["compressed"] > tor["compressed"] > 0
    assert both["compressed"] == pytest.approx(mia["compressed"] + tor["compressed"])


def test_projection_uses_only_measured_bytes():
    p = S.project([100 * 1024 ** 2, 300 * 1024 ** 2], games_per_week=60,
                  games_per_season={"NBA": 1230, "NCAAB": None})
    assert p["avg_bytes_per_game"] == 200 * 1024 ** 2
    assert p["by_sport"]["NBA"]["season_gb"] == pytest.approx(200 * 1230 / 1024)
    assert p["by_sport"]["NCAAB"]["status"] == "UNKNOWN"
    assert p["gb_per_week"] == pytest.approx(200 * 60 / 1024)
    empty = S.project([], games_per_week=None, games_per_season={"NBA": 1230})
    assert empty["by_sport"]["NBA"]["status"] == "UNKNOWN" and empty["gb_per_week"] is None


# ------------------------------------------------------------------ health
def _registry(root: Path, games: list[dict], date="2026-10-06"):
    p = root / "registry" / "games"
    p.mkdir(parents=True)
    (p / f"{date}.json").write_text(json.dumps({"registry_version": 1, "schedule_date": date, "games": games}))


def _game(key, start, frm, until, **kw):
    g = {"game_key": key, "sport": "NBA", "schedule_date": "2026-10-06",
         "scheduled_start_utc": start, "subscribe_from_utc": frm, "subscribe_until_utc": until,
         "state": "scheduled", "espn_game_id": "401"}
    g.update(kw)
    return g


def test_health_reports_running_degraded_and_incomplete(tmp_path):
    now = datetime(2026, 10, 7, 1, 0, tzinfo=timezone.utc).timestamp()
    _registry(tmp_path, [
        _game("G_LIVE", "2026-10-07T00:00:00Z", "2026-10-06T22:30:00Z", "2026-10-07T08:00:00Z"),
        _game("G_DONE", "2026-10-06T00:00:00Z", "2026-10-05T22:30:00Z", "2026-10-06T08:00:00Z"),
        _game("G_NOMAN", "2026-10-05T00:00:00Z", "2026-10-04T22:30:00Z", "2026-10-05T08:00:00Z",
              espn_game_id=None),
        _game("G_BAD", "2026-10-05T01:00:00Z", "2026-10-04T23:30:00Z", "2026-10-05T09:00:00Z"),
    ])
    (tmp_path / "health").mkdir()
    (tmp_path / "health" / "collector.json").write_text(json.dumps({
        "pid": 111, "now": now - 5, "subscribed_markets": 4, "markets_healthy": 3,
        "markets_degraded": 1, "last_event_age_s": 0.4, "drops_total": 0, "ws_connected": True,
        "conn_gen": 2, "power": {"source": "AC", "percent": 100}}))
    (tmp_path / "health" / "agent.json").write_text(json.dumps({"pid": 222, "now": now - 10}))
    (tmp_path / "health" / "jobs.json").write_text(json.dumps({"last_ok": now - 60, "last_compaction_ok": now - 120}))
    for key, cls in (("G_DONE", "COMPLETE"), ("G_BAD", "FAILED")):
        d = tmp_path / "games" / "NBA" / "2026-10-06" / key
        d.mkdir(parents=True)
        (d / "manifest.json").write_text(json.dumps({"classification": cls}))
    st = H.collect_status(tmp_path, now=now, pid_check=lambda pid: True)
    assert st["ARCHIVER_RUNNING"] is True
    assert st["CURRENT_GAMES"] == ["G_LIVE"]
    assert (st["MARKETS_SUBSCRIBED"], st["MARKETS_HEALTHY"], st["MARKETS_DEGRADED"]) == (4, 3, 1)
    assert st["FAILED_GAMES"] == ["G_BAD"]
    assert st["INCOMPLETE_GAMES"] == ["G_NOMAN"]
    assert st["UNMAPPED_GAMES"] == ["G_NOMAN"]
    assert st["LAST_SUCCESSFUL_COMPACTION"] == now - 120
    assert st["CAPTURE_STOPPED_DURING_LIVE_GAME"] is False
    text = H.render_status(st)
    assert "ARCHIVER_RUNNING = True" in text and "CURRENT_GAMES = G_LIVE" in text


def test_health_flags_dead_collector_during_live_game(tmp_path):
    now = datetime(2026, 10, 7, 1, 0, tzinfo=timezone.utc).timestamp()
    _registry(tmp_path, [_game("G_LIVE", "2026-10-07T00:00:00Z", "2026-10-06T22:30:00Z", "2026-10-07T08:00:00Z")])
    (tmp_path / "health").mkdir()
    (tmp_path / "health" / "collector.json").write_text(json.dumps({"pid": 111, "now": now - 300}))
    st = H.collect_status(tmp_path, now=now, pid_check=lambda pid: True)
    assert st["ARCHIVER_RUNNING"] is False and st["COLLECTOR_RUNNING"] is False
    assert st["CAPTURE_STOPPED_DURING_LIVE_GAME"] is True
    st = H.collect_status(tmp_path, now=now, pid_check=lambda pid: False)
    assert st["COLLECTOR_RUNNING"] is False


def test_health_with_no_files_does_not_crash(tmp_path):
    st = H.collect_status(tmp_path)
    assert st["ARCHIVER_RUNNING"] is False and st["CURRENT_GAMES"] == []
    assert isinstance(H.render_status(st), str)


def test_historical_unavailable_is_unrecoverable_not_incomplete(tmp_path):
    now = datetime(2026, 10, 7, 1, 0, tzinfo=timezone.utc).timestamp()
    _registry(tmp_path, [_game("G_OLD", "2026-10-05T00:00:00Z", "2026-10-04T22:30:00Z", "2026-10-05T08:00:00Z")])
    d = tmp_path / "games" / "NBA" / "2026-10-06" / "G_OLD"
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"classification": "HISTORICAL_UNAVAILABLE"}))
    st = H.collect_status(tmp_path, now=now, pid_check=lambda pid: True)
    assert st["INCOMPLETE_GAMES"] == [] and st["UNRECOVERABLE_GAMES"] == ["G_OLD"] and st["FAILED_GAMES"] == []
