"""Line poller tests (no network): parsers, the ladder fair line, steam detection, the summary, latest.json merge."""
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_predictions import core, lines  # noqa: E402

G = core.Game("401898403", "2026-10-13", "2026-10-13T23:00:00Z", "CLE", "ORL", "Cleveland Cavaliers", "Orlando Magic",
              "preseason", "STATUS_SCHEDULED")


def test_fair_line_interpolates_and_ignores_stale_rungs():
    # P(margin > x): 0.7 at -3, 0.6 at -1, 0.4 at 1 -> crosses 0.5 at 0
    assert lines.fair_line([(-3, 0.7), (-1, 0.6), (1, 0.4), (3, 0.3)]) == 0.0
    # a stale rung above the curve (0.55 at x=2) cannot create a second crossing
    assert lines.fair_line([(-1, 0.6), (1, 0.4), (2, 0.55), (3, 0.3)]) == 0.0
    assert lines.fair_line([(1, 0.4), (3, 0.3)]) is None          # never above 50%
    assert lines.fair_line([]) is None


def test_parse_kalshi_game_spread_total(monkeypatch):
    monkeypatch.setattr(lines, "MIN_RUNGS", 2)
    def m(t, bid, ask, **k):
        return {"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "yes_bid_dollars": str(bid), "yes_ask_dollars": str(ask),
                "last_price_dollars": "0.5", "volume_fp": "10", "open_interest_fp": "5", **k}
    series = {
        "KXNBAGAME": {"markets": [m("KXNBAGAME-26OCT13CLEORL-ORL", 0.48, 0.49), m("KXNBAGAME-26OCT13CLEORL-CLE", 0.51, 0.52)]},
        # ORL wins by > 1.5 at 0.40 ; CLE wins by > 1.5 at 0.45 -> P(home margin > -1.5) = 0.55
        "KXNBASPREAD": {"markets": [m("KXNBASPREAD-26OCT13CLEORL-ORL2", 0.38, 0.42, floor_strike=1.5),
                                    m("KXNBASPREAD-26OCT13CLEORL-CLE2", 0.43, 0.47, floor_strike=1.5)]},
        "KXNBATOTAL": {"markets": [m("KXNBATOTAL-26OCT13CLEORL-229", 0.55, 0.57, floor_strike=228.5),
                                   m("KXNBATOTAL-26OCT13CLEORL-232", 0.43, 0.45, floor_strike=231.5)]},
    }
    r = lines.parse_kalshi(series, [G])[G.event_id]
    assert r["kalshi"]["mid"] == 0.485 and r["kalshi"]["ticker"].endswith("-ORL")
    # home margin median between -1.5 (0.55) and 1.5 (0.40): -1.5 + 0.05/0.15*3 = -0.5 -> home spread +0.5
    assert r["kalshi_spread"]["fair_home"] == 0.5
    assert r["kalshi_total"]["fair"] == 230.0
    monkeypatch.setattr(lines, "MIN_RUNGS", 4)       # too thin a ladder -> no fair line
    assert lines.parse_kalshi(series, [G])[G.event_id]["kalshi_total"]["fair"] is None


def test_parse_actionnet_books_open_public():
    d = {"games": [{"away_team_id": 1, "home_team_id": 2, "num_bets": 50,
                    "teams": [{"id": 1, "abbr": "CLE"}, {"id": 2, "abbr": "ORL"}],
                    "markets": {
                        "30": {"event": {"spread": [{"side": "home", "value": 2.5, "odds": -110}],
                                         "total": [{"side": "over", "value": 231.5, "odds": -110}]}},
                        "68": {"event": {"moneyline": [{"side": "home", "odds": 102,
                                                        "bet_info": {"tickets": {"percent": 25}, "money": {"percent": 30}}},
                                                       {"side": "away", "odds": -122}],
                                         "spread": [{"side": "home", "value": 1.5, "odds": -110}],
                                         "total": [{"side": "over", "value": 229.5, "odds": -110},
                                                   {"side": "under", "value": 229.5, "odds": -110}]}},
                        "69": {"event": {"spread": [{"side": "home", "value": 2.5, "odds": -110}],
                                         "total": [{"side": "over", "value": 230.5, "odds": -110}]}}}}]}
    r = lines.parse_actionnet(d, [G])[G.event_id]
    assert r["open"]["spread_home"] == 2.5 and r["open"]["total"] == 231.5
    assert r["cons"] == {"spread_home": 2.0, "total": 230.0, "ml_prob_home": r["cons"]["ml_prob_home"], "n_books": 2}
    assert 0.45 < r["cons"]["ml_prob_home"] < 0.5
    assert r["public"] == {"ml_home_tickets": 25, "ml_home_money": 30}
    assert r["books"]["DraftKings"][0] == 102


def test_parse_polymarket_home_price_from_outcome_order():
    ev = [{"slug": "nba-cle-orl-2026-10-13", "volume": 100, "liquidity": 1000, "markets": [
        {"sportsMarketType": "moneyline", "outcomes": '["Cavaliers", "Magic"]', "bestBid": 0.53, "bestAsk": 0.54,
         "lastTradePrice": 0.54, "volumeNum": 90, "liquidityNum": 900},
        {"sportsMarketType": "spreads", "line": -1.5, "outcomes": '["Cavaliers", "Magic"]', "bestBid": 0.49, "bestAsk": 0.52},
        {"sportsMarketType": "spreads", "line": -4.5, "outcomes": '["Cavaliers", "Magic"]', "bestBid": 0.33, "bestAsk": 0.49},
        {"sportsMarketType": "totals", "line": 230.5, "outcomes": '["Over", "Under"]', "bestBid": 0.48, "bestAsk": 0.52}]}]
    r = lines.parse_polymarket(ev, [G])[G.event_id]
    assert (r["bid"], r["ask"], r["mid"]) == (0.46, 0.47, 0.465)        # Magic (home) = 1 - Cavaliers
    assert r["spread"]["line_home"] == 1.5 and r["total"]["line"] == 230.5


def test_steam_flags_once_per_window_and_direction():
    t0 = 1_000_000
    pts = [(t0 + i * 300, v) for i, v in enumerate([-2.5, -2.5, -3.0, -3.5, -3.5, -3.5, -3.5, -3.5, -2.5])]
    s = lines.steam(pts, 1.0)
    assert [(x["from"], x["to"]) for x in s] == [(-2.5, -3.5), (-3.5, -2.5)]
    # the same 1-pt move spread over 20 minutes is not steam
    slow = [(t0, -2.5), (t0 + 600, -3.0), (t0 + 1200, -3.0), (t0 + 1600, -3.5)]
    assert lines.steam(slow, 1.0) == []
    # rows are written on change only: a value holds until the next row, so -2.5 is still in effect 15 min back
    held = [(t0, -2.5), (t0 + 600, -3.0), (t0 + 1200, -3.5)]
    assert [x["delta"] for x in lines.steam(held, 1.0)] == [-1.0]


def _row(t, mid, spread, total, vol, tickets):
    return {"t": t, "event_id": G.event_id, "game_date": G.game_date, "away": "CLE", "home": "ORL", "tip": G.tip,
            "status": "STATUS_SCHEDULED", "kalshi": {"mid": mid, "vol": vol, "oi": 1},
            "cons": {"spread_home": spread, "total": total, "ml_prob_home": 0.48},
            "open": {"spread_home": 2.5, "total": 231.5}, "public": {"ml_home_tickets": tickets},
            "books": {k: [None, None, spread, None, None, total, None, None] for k in ("A", "B")}}


def test_summarise_game_movement_steam_volume_public():
    base = dt.datetime(2026, 10, 13, 18, 0, tzinfo=dt.timezone.utc)
    rows = [_row((base + dt.timedelta(minutes=5 * i)).isoformat(), m, s, t, v, tk)
            for i, (m, s, t, v, tk) in enumerate([(0.48, 1.5, 229.5, 100, 25), (0.49, 1.5, 229.5, 120, 26),
                                                   (0.52, 0.5, 229.5, 300, 30), (0.52, 0.5, 229.5, 320, 31)])]
    rows.append(_row("2026-10-13T23:30:00+00:00", 0.90, 0.5, 229.5, 900, 31))   # in-play: never steam
    s = lines.summarise_game(rows)
    assert s["move"]["spread"] == {"first": 1.5, "now": 0.5, "chg": -1.0, "open": 2.5}
    kinds = {(f["metric"], f["delta"]) for f in s["steam"]}
    assert ("spread", -1.0) in kinds and ("kalshi", 0.04) in kinds
    assert all(f["t"] < G.tip.replace("Z", "+00:00") for f in s["steam"])
    assert s["public"]["drift"]["ml_home_tickets"] == 6
    assert s["volume"]["kalshi"] == 900 and s["volume"]["kalshi_first"] == 800
    assert len(s["series"]) == 5 and s["pre_tip_polls"] == 4


def test_merge_latest_keeps_other_sections(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DATA", tmp_path)
    assert core.merge_latest({"lines": {}}) is False             # nothing to merge into yet
    (tmp_path / "latest.json").write_text(json.dumps({"games": [1], "lines": None}))
    assert core.merge_latest({"lines": {"games": {"x": 1}}})
    d = json.loads((tmp_path / "latest.json").read_text())
    assert d == {"games": [1], "lines": {"games": {"x": 1}}}


def test_write_changed_dedupes_and_heartbeats(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DATA", tmp_path)
    now = dt.datetime(2026, 10, 13, 18, 0, 5, tzinfo=dt.timezone.utc)
    r = lambda t, mid: {"t": t, "poll": t, "event_id": "1", "kalshi": {"mid": mid},  # noqa: E731
                        "kalshi_total": {"fair": 230, "ladder": [[230.5, 0.4, 0.5]]}}
    assert lines._heartbeat(now)
    assert lines._write_changed({"d": [r("a", 0.5)]}, now, True) == 1
    later = now + dt.timedelta(seconds=30)
    assert not lines._heartbeat(later)
    assert lines._write_changed({"d": [r("b", 0.5)]}, later, False) == 0      # nothing changed
    assert lines._write_changed({"d": [r("c", 0.51)]}, later, False) == 1     # mid moved
    rows = [json.loads(x) for x in (tmp_path / "lines" / "d.jsonl").read_text().splitlines()]
    assert "ladder" in rows[0]["kalshi_total"] and "ladder" not in rows[1]["kalshi_total"]
    assert lines._heartbeat(now + dt.timedelta(seconds=300))


def test_consensus_steam_needs_books_to_move():
    base = dt.datetime(2026, 10, 13, 18, 0, tzinfo=dt.timezone.utc)
    def r(i, spread, books):
        x = _row((base + dt.timedelta(minutes=5 * i)).isoformat(), 0.5, spread, 229.5, 100, 25)
        x["books"] = {k: [None, None, v, None, None, 229.5, None, None] for k, v in books.items()}
        return x
    # median -8.5 -> -7.5 only because a -8.5 book left: no steam
    churn = [r(0, -8.5, {"A": -7.5, "B": -8.5, "C": -8.5}), r(1, -7.5, {"A": -7.5, "C": -7.5})]
    assert not [f for f in lines.summarise_game(churn)["steam"] if f["metric"] == "spread"]
    # the books themselves moved a point: steam
    real = [r(0, -8.5, {"A": -8.5, "B": -8.5}), r(1, -7.5, {"A": -7.5, "B": -7.5})]
    assert [f["delta"] for f in lines.summarise_game(real)["steam"] if f["metric"] == "spread"] == [1.0]


# ---------------------------------------------------------------- resume after sleep / power-off / Wi-Fi drop

class FakeFetcher:
    def __init__(self, routes):
        self.routes, self.log, self.calls = routes, [], []

    def json(self, url, headers=None):
        self.calls.append(url)
        for k, v in self.routes.items():
            if k in url:
                if isinstance(v, Exception):
                    raise v
                return v
        raise AssertionError(url)


def test_offline_logs_once_and_exits_quietly(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(core, "DATA", tmp_path)
    monkeypatch.setattr(lines, "online", lambda *a, **k: False)
    monkeypatch.setattr(lines, "poll", lambda now: (_ for _ in ()).throw(AssertionError("must not poll offline")))
    lines.main([])
    lines.main([])
    out = capsys.readouterr().out
    assert out.count("offline") == 1 and "Traceback" not in out
    assert lines._state()["_offline_since"]


def _prev_row(tmp_path, t, vol=100.0):
    p = tmp_path / "lines" / f"{G.game_date}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"t": t, "event_id": G.event_id, "game_date": G.game_date, "away": "CLE", "home": "ORL",
                             "tip": G.tip, "kalshi": {"mid": 0.48, "vol": vol},
                             "cons": {"spread_home": 1.5}}) + "\n")


def test_backfill_kalshi_and_polymarket_and_gap_row(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DATA", tmp_path)
    t0 = dt.datetime(2026, 10, 13, 12, 0, tzinfo=dt.timezone.utc)
    now = t0 + dt.timedelta(hours=2)
    _prev_row(tmp_path, t0.isoformat())
    with (tmp_path / "lines" / f"{G.game_date}.jsonl").open("a") as fh:   # a later row must not be the volume base
        fh.write(json.dumps({"t": (t0 + dt.timedelta(hours=3)).isoformat(), "event_id": G.event_id,
                             "kalshi": {"vol": 999.0}}) + "\n")
    c = lambda m, bid, ask, v: {"end_period_ts": int((t0 + dt.timedelta(minutes=m)).timestamp()),  # noqa: E731
                                "yes_bid": {"close_dollars": str(bid)}, "yes_ask": {"close_dollars": str(ask)},
                                "price": {"close_dollars": str(ask)}, "volume_fp": str(v), "open_interest_fp": "900"}
    f = FakeFetcher({
        "markets/candlesticks": {"markets": [{"market_ticker": "KXNBAGAME-26OCT13CLEORL-ORL",
                                              "candlesticks": [c(10, 0.48, 0.49, 5), c(70, 0.50, 0.51, 20)]}]},
        "prices-history": {"history": [{"t": int((t0 + dt.timedelta(minutes=30)).timestamp()), "p": 0.47}]}})
    kal = {G.event_id: {"kalshi": {"ticker": "KXNBAGAME-26OCT13CLEORL-ORL"}}}
    pm = {G.event_id: {"token": "123"}}
    rep = lines.backfill(f, [G], kal, pm, t0.timestamp(), now)
    assert rep["backfilled"] == {"kalshi": 2, "polymarket": 1} and "actionnet" in rep["missing"]
    assert sum("candlesticks" in u for u in f.calls) == 1          # one batch request for every game
    rows = [json.loads(x) for x in (tmp_path / "lines" / f"{G.game_date}.jsonl").read_text().splitlines()]
    bf = [r for r in rows if r.get("backfilled")]
    assert [r["kalshi"]["vol"] for r in bf if "kalshi" in r] == [105.0, 125.0]   # cumulative from the last real row
    assert all(r["backfilled"] is True for r in bf)
    gap = [r for r in rows if r.get("gap")][0]["gap"]
    assert gap["backfilled"] == ["kalshi", "polymarket"] and gap["minutes"] == 120.0


def test_failed_backfill_marks_everything_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DATA", tmp_path)
    t0 = dt.datetime(2026, 10, 13, 12, 0, tzinfo=dt.timezone.utc)
    _prev_row(tmp_path, t0.isoformat())
    f = FakeFetcher({"markets/candlesticks": OSError("down"), "prices-history": OSError("down")})
    rep = lines.backfill(f, [G], {G.event_id: {"kalshi": {"ticker": "X"}}}, {G.event_id: {"token": "1"}},
                         t0.timestamp(), t0 + dt.timedelta(minutes=10))
    assert rep["backfilled"] == {"kalshi": 0, "polymarket": 0}
    assert {"kalshi", "polymarket", "espn"} <= set(rep["missing"])


def test_no_steam_across_an_unfilled_gap():
    base = dt.datetime(2026, 10, 13, 18, 0, tzinfo=dt.timezone.utc)
    before = _row(base.isoformat(), 0.48, 1.5, 229.5, 100, 25)
    gap = {"t": (base + dt.timedelta(minutes=1)).isoformat(), "event_id": G.event_id, "game_date": G.game_date,
           "away": "CLE", "home": "ORL", "tip": G.tip,
           "gap": {"from": (base + dt.timedelta(minutes=1)).isoformat(), "to": (base + dt.timedelta(minutes=10)).isoformat(),
                   "minutes": 9, "backfilled": ["kalshi"], "missing": ["actionnet"]}}
    after = _row((base + dt.timedelta(minutes=10)).isoformat(), 0.52, 0.0, 229.5, 300, 30)   # books moved 1.5 while away
    s = lines.summarise_game([before, gap, after])
    metrics = {f["metric"] for f in s["steam"]}
    assert "spread" not in metrics          # books have no history: not measured across the hole
    assert "kalshi" in metrics              # Kalshi was backfilled: a 4c move in 10 min is still steam
    assert s["gaps"][0]["missing"] == ["actionnet"] and s["polls"] == 2


def test_failed_poll_does_not_advance_last_ok(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DATA", tmp_path)
    now = dt.datetime(2026, 10, 13, 18, 0, tzinfo=dt.timezone.utc)
    lines._write_changed({}, now, False, ok=False)
    assert "_last_ok" not in lines._state()
    lines._write_changed({}, now, False, ok=True)
    assert lines._state()["_last_ok"] == now.timestamp()
