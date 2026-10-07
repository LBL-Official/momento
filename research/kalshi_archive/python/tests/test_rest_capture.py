"""REST capture: phases, cadence, budget, one-time metadata, final sweep, restart safety."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from urllib.parse import urlparse

from archive_testkit import Clock, ns, make_cfg, read_http, resp

from momento_archive import tape as T
from momento_archive.http_common import SharedTape
from momento_archive.kalshi_public import KalshiPublic
from momento_archive.rest_capture import RestCapture

START = ns(2026, 10, 7, 0, 0)          # tip-off 2026-10-07T00:00Z
EV = "KXNBAGAME-26OCT06NOPOKC"
TICKERS = [f"{EV}-NOP", f"{EV}-OKC"]


def game(**kw) -> dict:
    g = {"game_key": EV, "sport": "NBA", "schedule_date": "2026-10-06", "kalshi_event": EV,
         "kalshi_series": "KXNBAGAME", "tickers": list(TICKERS), "state": "scheduled",
         "scheduled_start_utc": "2026-10-07T00:00:00Z", "subscribe_from_utc": "2026-10-06T22:30:00Z",
         "subscribe_until_utc": "2026-10-07T08:00:00Z", "espn_game_id": "401898389"}
    g.update(kw)
    return g


class World:
    """Scripted Kalshi public API that records every URL it was asked for."""

    def __init__(self, fail_paths=()):
        self.calls: list[str] = []
        self.fail_paths = fail_paths

    def __call__(self, url, headers, timeout):
        self.calls.append(url)
        path = urlparse(url).path
        if any(p in path for p in self.fail_paths):
            raise ConnectionError("boom")
        if path.endswith("/historical/cutoff"):
            return resp({"market_settled_ts": "2026-08-07T00:00:00Z", "trades_created_ts": "2026-08-07T00:00:00Z"})
        if path.endswith("/orderbook"):
            return resp({"orderbook_fp": {"yes_dollars": [["0.5000", "10.00"]], "no_dollars": [["0.4800", "5.00"]]}})
        if path.endswith("/markets/trades") or "/markets/trades" in path:
            return resp({"trades": [], "cursor": ""})
        if path.endswith("/candlesticks"):
            return resp({"candlesticks": []})
        if "/markets/" in path:
            return resp({"market": {"ticker": path.rsplit("/", 1)[1], "status": "active"}})
        if "/events/" in path:
            return resp({"event": {"event_ticker": EV}, "markets": []})
        if "/series/" in path:
            return resp({"series": {"ticker": "KXNBAGAME"}})
        return resp({})

    def count(self, frag: str) -> int:
        return sum(1 for u in self.calls if frag in urlparse(u).path)


def make(tmp_path, games, *, world=None, clock=None, **cfgkw):
    clock = clock or Clock(START - 3 * 3600 * 10**9)      # 21:00Z, before the 22:30Z window
    world = world or World()
    cfg = make_cfg(tmp_path, rest_capture_rps=3.0, **cfgkw)
    tape = SharedTape(T.TapeWriter(tmp_path, T.STREAM_REST, clock=clock, block_interval_s=0.0))
    client = KalshiPublic(cfg, transport=world, tape=tape, sleep=clock.sleep, mono=clock.mono, rps=1000.0)
    rc = RestCapture(cfg, client, games_loader=lambda: list(games), clock=lambda: clock.seconds)
    return rc, clock, world, tape


def at(clock, y, mo, d, h, mi=0):
    clock.w = ns(y, mo, d, h, mi)
    clock.m = clock.w


def test_phase_boundaries(tmp_path):
    rc, clock, *_ = make(tmp_path, [game()])
    g = game()
    t = lambda h, mi=0, d=6: datetime(2026, 10, d, h, mi, tzinfo=timezone.utc).timestamp()   # noqa: E731
    assert rc.phase(g, t(22, 0)) is None                       # before the window
    assert rc.phase(g, t(22, 31)) == "pre"
    assert rc.phase(g, t(0, 1, 7)) == "live"
    assert rc.phase(g, t(4, 30, 7)) == "post"                  # > 4 h after tip
    assert rc.phase(g, t(9, 0, 7)) is None                     # window closed
    assert rc.phase(game(state="final"), t(1, 0, 7)) == "post"
    assert rc.phase(game(state="cancelled"), t(22, 40)) is None


def test_metadata_is_recorded_once_then_books_and_markets_on_cadence(tmp_path):
    rc, clock, world, tape = make(tmp_path, [game()])
    at(clock, 2026, 10, 6, 22, 40)
    rc.step(now=clock.seconds, max_requests=20)
    assert world.count(f"/events/{EV}") == 1 and world.count("/series/KXNBAGAME") == 1
    assert world.count("/orderbook") == 2                      # one per market
    first_markets = world.count("/markets/")
    rc.step(now=clock.seconds + 1, max_requests=20)            # nothing is due yet
    assert world.count(f"/events/{EV}") == 1 and world.count("/orderbook") == 2
    at(clock, 2026, 10, 6, 22, 41)                             # 60 s later: books (pre=30 s) due again
    rc.step(now=clock.seconds, max_requests=20)
    assert world.count("/orderbook") == 4
    assert world.count(f"/events/{EV}") == 1                   # metadata never repeats
    assert world.count("/markets/") > first_markets


def test_requests_are_recorded_with_timestamps_on_the_rest_tape(tmp_path):
    rc, clock, world, tape = make(tmp_path, [game()])
    at(clock, 2026, 10, 6, 22, 40)
    rc.step(now=clock.seconds, max_requests=20)
    tape.flush()
    rows = read_http(tmp_path / "tape" / "rest")
    assert rows and all(m["source"] == "kalshi_rest" for m, _, _ in rows)
    m, body, rec = [r for r in rows if "/orderbook" in r[0]["url"]][0]
    assert m["status"] == 200 and m["req_start_wall_ns"] <= m["resp_recv_wall_ns"]
    assert json.loads(body)["orderbook_fp"]["yes_dollars"]


def test_interval_stretches_on_large_slates_to_stay_in_budget(tmp_path):
    rc, *_ = make(tmp_path, [game()])
    assert rc.interval_s("live", "book", 4) == 15.0            # small slate: the base interval
    big = rc.interval_s("live", "book", 60)                    # 60 markets at 3 rps*0.6
    assert big >= 60 / (0.6 * 3.0) - 1e-9 and big > 15.0
    assert rc.interval_s("pre", "book", 4) == 30.0 and rc.interval_s("post", "book", 4) == 120.0


def test_steady_state_request_rate_stays_under_the_budget(tmp_path):
    games = [game(game_key=f"G{i}", tickers=[f"G{i}-A", f"G{i}-B"], kalshi_event=f"G{i}") for i in range(10)]
    rc, clock, world, tape = make(tmp_path, games)
    at(clock, 2026, 10, 7, 1, 0)                               # all live
    rc.step(now=clock.seconds, max_requests=500)               # meta burst
    n0 = len(world.calls)
    for _ in range(600):                                       # 10 minutes in 1 s ticks
        clock.advance(1.0)
        rc.step(now=clock.seconds, max_requests=500)
    rate = (len(world.calls) - n0) / 600.0
    assert rate <= 0.65 * 3.0, rate                            # 20 markets: stretched under 60% of the cap


def test_final_sweep_runs_once_with_trades_and_candles(tmp_path):
    rc, clock, world, tape = make(tmp_path, [game(state="final")])
    at(clock, 2026, 10, 7, 3, 30)
    rc.step(now=clock.seconds, max_requests=50)
    assert world.count("/candlesticks") == 2 and world.count("/markets/trades") >= 2
    n = len(world.calls)
    rc.step(now=clock.seconds + 1, max_requests=50)
    assert world.count("/candlesticks") == 2                   # sweep not repeated
    assert "final_sweep" in rc.health()["games_done"][EV]


def test_errors_never_raise_are_counted_and_recorded(tmp_path):
    rc, clock, world, tape = make(tmp_path, [game()], world=World(fail_paths=("/orderbook",)))
    at(clock, 2026, 10, 6, 22, 40)
    res = rc.step(now=clock.seconds, max_requests=20)          # must not raise
    assert rc.counters["errors"] >= 2 and rc.last_error
    assert any("err" in e for e in res["executed"])
    tape.flush()
    assert any(m["status"] == 0 for m, _, _ in read_http(tmp_path / "tape" / "rest"))


def test_state_survives_restart_so_metadata_is_not_repeated(tmp_path):
    rc, clock, world, tape = make(tmp_path, [game()])
    at(clock, 2026, 10, 6, 22, 40)
    rc.step(now=clock.seconds, max_requests=20)
    tape.close()
    rc2, clock2, world2, tape2 = make(tmp_path, [game()], clock=clock)
    rc2.step(now=clock.seconds + 1, max_requests=20)
    assert world2.count(f"/events/{EV}") == 0 and world2.count("/series/") == 0
    assert world2.count("/orderbook") == 2                     # fresh in-memory cadence resumes sampling
    tape2.close()


def test_idle_outside_every_window(tmp_path):
    rc, clock, world, tape = make(tmp_path, [game()])
    at(clock, 2026, 10, 6, 12, 0)
    res = rc.step(now=clock.seconds)
    assert res["executed"] == [] and rc.mode == "IDLE" and world.calls == []


def test_metadata_comes_before_periodic_polls_and_book_requests_ask_for_full_depth(tmp_path):
    rc, clock, world, tape = make(tmp_path, [game()])
    at(clock, 2026, 10, 6, 22, 40)
    res = rc.step(now=clock.seconds, max_requests=3)
    assert res["executed"][0].startswith("meta_start")
    rc.step(now=clock.seconds, max_requests=20)
    books = [u for u in world.calls if "/orderbook" in u]
    assert books and all("depth=0" in u for u in books)
