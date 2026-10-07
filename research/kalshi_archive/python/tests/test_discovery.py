"""Discovery end to end with injected fetchers and the real saved ESPN/Kalshi fixtures."""

from __future__ import annotations

import copy
import json
from datetime import date, datetime, timezone

import pytest
from archive_testkit import load, make_cfg

from momento_archive.discovery import Fetchers, build_update, default_fetchers, discover, kalshi_state
from momento_archive.registry import RegistryStore, desired_tickers

TODAY = date(2026, 10, 6)
NOW = datetime(2026, 10, 6, 20, 0, tzinfo=timezone.utc)
KEYS_OCT6 = ["KXNBAGAME-26OCT06BKNCHA", "KXNBAGAME-26OCT06NOPOKC", "KXNBAGAME-26OCT06DENUTA", "KXNBAGAME-26OCT06LALGSW"]
KEYS_OCT5 = ["KXNBAGAME-26OCT05LALSAC", "KXNBAGAME-26OCT05MINMIL", "KXNBAGAME-26OCT05PHXDET",
             "KXNBAGAME-26OCT05NYKPHI", "KXNBAGAME-26OCT05MEMATL"]


class World:
    """Mutable fake ESPN + Kalshi. Pages of settled events can be split to exercise paging."""

    def __init__(self):
        self.scoreboards = {date(2026, 10, 6): load("espn_nba_scoreboard_20261006.json"),
                            date(2026, 10, 5): load("espn_nba_scoreboard_20261005.json")}
        self.ncaab = {}
        self.open = load("kalshi_events_nba_open.json")
        self.settled = load("kalshi_events_nba_settled.json")
        self.ncaab_open = {"events": [], "cursor": ""}
        self.ncaab_settled = {"events": [], "cursor": ""}
        self.espn_fail: set[tuple[str, date]] = set()
        self.kalshi_fail: set[tuple[str, str]] = set()
        self.espn_calls, self.kalshi_calls = [], []

    def espn(self, sport, d):
        self.espn_calls.append((sport, d))
        if (sport, d) in self.espn_fail:
            raise ConnectionError("espn down")
        if sport == "NBA":
            return self.scoreboards.get(d, {"events": []})
        return self.ncaab.get(d, {"events": []})

    def kalshi(self, series, status, cursor):
        self.kalshi_calls.append((series, status, cursor))
        if (series, status) in self.kalshi_fail:
            raise TimeoutError("kalshi down")
        if series == "KXNBAGAME":
            page = {"open": self.open, "settled": self.settled}.get(status, {"events": [], "cursor": ""})
        else:
            page = {"open": self.ncaab_open, "settled": self.ncaab_settled}.get(status, {"events": [], "cursor": ""})
        return {**page, "cursor": ""}

    def fetchers(self):
        return Fetchers(self.espn, self.kalshi)


def run(w, tmp_path, now=NOW, today=TODAY, store=None, **cfg):
    c = make_cfg(tmp_path, **cfg)
    store = store or RegistryStore(tmp_path, clock=lambda: now.timestamp())
    return discover(c, today, w.fetchers(), store=store, now=now), store, c


def games(store):
    return {g["game_key"]: g for _, g in store.all_games()}


# ------------------------------------------------------------------ mixed mapped / unmapped


def test_mixed_mapped_and_unmapped_events_are_all_registered(tmp_path):
    s, store, _ = run(World(), tmp_path)
    assert s["ok"] and s["errors"] == [] and s["registered"] == 11 and s["events_in_window"] == 11
    assert s["mapped"] == {"EXACT": 9, "UNMAPPED": 2}
    assert sorted(u["game_key"] for u in s["unmapped"]) == ["KXNBAGAME-26OCT07MILOKC", "KXNBAGAME-26OCT07MININD"]
    assert all(u["reason"] == "NO_ESPN_CANDIDATE" for u in s["unmapped"])
    g = games(store)
    assert set(g) == set(KEYS_OCT6 + KEYS_OCT5 + ["KXNBAGAME-26OCT07MININD", "KXNBAGAME-26OCT07MILOKC"])
    assert "KXNBAGAME-26OCT20BOSDET" not in g and "KXNBAGAME-26JUN13NYKSAS" not in g       # outside the window / no markets
    assert s["skipped"] == {}
    bkn = g["KXNBAGAME-26OCT06BKNCHA"]
    assert (bkn["espn_game_id"], bkn["mapping_confidence"], bkn["state"], bkn["season_phase"]) == ("401901820", "EXACT", "scheduled", "PRESEASON")
    assert bkn["subscribe_from_utc"] == "2026-10-06T21:30:00Z" and bkn["subscribe_until_utc"] == "2026-10-07T07:00:00Z"
    assert (bkn["away_code"], bkn["home_code"], bkn["exchange_index"], bkn["p5_vs_p5"]) == ("BKN", "CHA", 3, None)
    assert bkn["tickers"] == ["KXNBAGAME-26OCT06BKNCHA-BKN", "KXNBAGAME-26OCT06BKNCHA-CHA"]
    # unmapped: still registered with its Kalshi tickers and a window from the Kalshi estimate (occurrence - 3 h)
    un = g["KXNBAGAME-26OCT07MININD"]
    assert (un["espn_game_id"], un["mapping_confidence"], un["mapping_authority"], un["state"]) == (None, "UNMAPPED", "NONE", "scheduled")
    assert (un["away_code"], un["home_code"]) == ("MIN", "IND") and len(un["tickers"]) == 2
    assert un["subscribe_until_utc"] > un["scheduled_start_utc"] > un["subscribe_from_utc"]
    for key in KEYS_OCT5:                                       # finished games are registered as final, with their windows in the past
        assert g[key]["state"] == "final" and g[key]["mapping_confidence"] == "EXACT"
    assert g["KXNBAGAME-26OCT05LALSAC"]["scheduled_start_utc"] == "2026-10-06T02:00:00Z"
    # files are keyed by the ET schedule date, not the UTC date
    days = {ds: sorted(x["game_key"] for x in store.read_day(ds).games) for ds in store.list_days()}
    assert days["2026-10-05"] == sorted(KEYS_OCT5)
    assert days["2026-10-06"] == sorted(KEYS_OCT6)                      # NOPOKC tips 00:00Z Oct 7 = 8 PM ET Oct 6
    assert days["2026-10-07"] == ["KXNBAGAME-26OCT07MILOKC", "KXNBAGAME-26OCT07MININD"]
    assert s["days_written"] == {"2026-10-05": 1, "2026-10-06": 1, "2026-10-07": 1}
    assert len(s["new_games"]) == 11


def test_the_collector_view_follows_the_registry(tmp_path):
    _, store, _ = run(World(), tmp_path)
    at = lambda h, mi=0, d=6: datetime(2026, 10, d, h, mi, tzinfo=timezone.utc)
    assert desired_tickers(tmp_path, at(21, 0)) == []
    assert desired_tickers(tmp_path, at(21, 30)) == ["KXNBAGAME-26OCT06BKNCHA-BKN", "KXNBAGAME-26OCT06BKNCHA-CHA"]
    tick = desired_tickers(tmp_path, at(1, 30, d=7))
    assert len(tick) == 8 and all(t.startswith("KXNBAGAME-26OCT06") for t in tick)        # all four Oct 6 games, both markets


def test_discovery_is_idempotent_no_generation_bump_no_mapping_lines(tmp_path):
    w = World()
    s1, store, c = run(w, tmp_path)
    n_map = len(store.read_mappings())
    snap = {p.name: p.read_bytes() for p in store.games_dir.iterdir()}
    s2, _, _ = run(w, tmp_path, store=store)
    assert s2["days_written"] == {} and s2["new_games"] == [] and s2["upgraded"] == [] and s2["registered"] == 11
    assert {p.name: p.read_bytes() for p in store.games_dir.iterdir()} == snap          # byte-identical
    assert len(store.read_mappings()) == n_map == 11


# ------------------------------------------------------------------ failures never damage the registry


def test_a_late_espn_mapping_upgrades_the_entry_bumps_generation_and_appends_to_mappings(tmp_path):
    w = World()
    w.scoreboards = {}                                                                    # ESPN knows nothing yet
    s, store, _ = run(w, tmp_path)
    assert s["mapped"] == {"UNMAPPED": 11}
    assert games(store)["KXNBAGAME-26OCT06BKNCHA"]["espn_game_id"] is None
    gen0 = store.read_day("2026-10-06").generation
    w2 = World()                                                                          # ESPN catches up
    s2, _, _ = run(w2, tmp_path, store=store, now=datetime(2026, 10, 6, 20, 10, tzinfo=timezone.utc))
    assert len(s2["upgraded"]) == 9 and s2["mapped"]["EXACT"] == 9
    assert games(store)["KXNBAGAME-26OCT06BKNCHA"]["espn_game_id"] == "401901820"
    assert store.read_day("2026-10-06").generation == gen0 + 1
    up = [m for m in store.read_mappings() if m["event"] == "MAPPING_UPGRADE"]
    assert len(up) == 9 and all(m["prev_confidence"] == "UNMAPPED" and m["mapping_confidence"] == "EXACT" for m in up)


def test_espn_outage_does_not_downgrade_existing_mappings_and_is_reported(tmp_path):
    w = World()
    s, store, _ = run(w, tmp_path)
    before = {k: v["espn_game_id"] for k, v in games(store).items()}
    w.espn_fail = {("NBA", d) for d in (date(2026, 10, 4), date(2026, 10, 5), date(2026, 10, 6), date(2026, 10, 7), date(2026, 10, 8), date(2026, 10, 9))}
    s2, _, _ = run(w, tmp_path, store=store, now=datetime(2026, 10, 6, 20, 10, tzinfo=timezone.utc))
    assert not s2["ok"] and any("espn NBA" in e for e in s2["errors"])
    assert {k: v["espn_game_id"] for k, v in games(store).items()} == before
    assert s2["days_written"] == {} and s2["upgraded"] == [] and len(s2["kept_prior"]) == 11
    # a brand new event during an outage is registered UNMAPPED with an explicit reason
    w.open = copy.deepcopy(w.open)
    ev = copy.deepcopy(next(e for e in w.open["events"] if e["event_ticker"].endswith("26OCT07MININD")))
    ev["event_ticker"] = "KXNBAGAME-26OCT07BOSDET"
    for m in ev["markets"]:
        m["ticker"] = m["ticker"].replace("MININD-MIN", "BOSDET-BOS").replace("MININD-IND", "BOSDET-DET")
    w.open["events"].append(ev)
    s3, _, _ = run(w, tmp_path, store=store, now=datetime(2026, 10, 6, 20, 20, tzinfo=timezone.utc))
    new = next(m for m in store.read_mappings() if m["game_key"] == "KXNBAGAME-26OCT07BOSDET")
    assert new["evidence"]["reason"] == "ESPN_FETCH_FAILED"


def test_kalshi_outage_changes_nothing_and_is_reported(tmp_path):
    w = World()
    s, store, _ = run(w, tmp_path)
    snap = {p.name: p.read_bytes() for p in store.games_dir.iterdir()}
    w.kalshi_fail = {("KXNBAGAME", "open"), ("KXNBAGAME", "settled"), ("KXNBAGAME", "closed")}
    s2, _, _ = run(w, tmp_path, store=store)
    assert not s2["ok"] and len([e for e in s2["errors"] if "kalshi" in e]) >= 3 and s2["registered"] == 0
    assert {p.name: p.read_bytes() for p in store.games_dir.iterdir()} == snap


def test_partial_kalshi_failure_still_registers_what_it_got(tmp_path):
    w = World()
    w.kalshi_fail = {("KXNBAGAME", "settled")}
    s, store, _ = run(w, tmp_path)
    assert not s["ok"] and s["registered"] == 6 and set(games(store)) == set(KEYS_OCT6 + ["KXNBAGAME-26OCT07MININD", "KXNBAGAME-26OCT07MILOKC"])


# ------------------------------------------------------------------ postponements / reschedules


def _with_status(w, factory):
    obj = load(factory)
    w.scoreboards[date(2026, 10, 6)] = obj


def test_postponement_keeps_the_window_and_a_reschedule_moves_it(tmp_path):
    w = World()
    s, store, _ = run(w, tmp_path)
    key = "KXNBAGAME-26OCT06BKNCHA"
    original = {k: games(store)[key][k] for k in ("scheduled_start_utc", "subscribe_from_utc", "subscribe_until_utc")}
    w.scoreboards[date(2026, 10, 6)] = load("espn_nba_scoreboard_postponed_synth.json")
    now2 = datetime(2026, 10, 6, 21, 0, tzinfo=timezone.utc)
    s2, _, _ = run(w, tmp_path, store=store, now=now2)
    assert s2["postponed"] == [key]
    g = games(store)[key]
    assert g["state"] == "postponed" and g["espn_status"] == "STATUS_POSTPONED"
    assert {k: g[k] for k in original} == original                                        # window untouched
    # ESPN reschedules it to Oct 8 (same ESPN id, two days later): the registry follows the id, not the ticker date
    moved = load("espn_nba_scoreboard_20261006.json")
    ev = next(e for e in moved["events"] if e["id"] == "401901820")
    moved["events"].remove(ev)
    ev["date"] = ev["competitions"][0]["date"] = "2026-10-08T23:00Z"
    w.scoreboards[date(2026, 10, 6)] = moved
    w.scoreboards[date(2026, 10, 8)] = {"events": [ev], "leagues": moved["leagues"]}
    s3, _, _ = run(w, tmp_path, store=store, now=datetime(2026, 10, 6, 22, 0, tzinfo=timezone.utc))
    g = games(store)[key]
    assert g["espn_game_id"] == "401901820" and g["state"] == "scheduled" and g["mapping_confidence"] == "EXACT"
    assert (g["scheduled_start_utc"], g["subscribe_from_utc"], g["subscribe_until_utc"]) == (
        "2026-10-08T23:00:00Z", "2026-10-08T21:30:00Z", "2026-10-09T07:00:00Z")
    assert s3["moved"] == [{"game_key": key, "from": "2026-10-06", "to": "2026-10-08"}] and s3["window_moved"] == [key]
    assert key in [x["game_key"] for x in store.read_day("2026-10-08").games]
    assert key not in [x["game_key"] for x in store.read_day("2026-10-06").games]
    assert not any(t.startswith("KXNBAGAME-26OCT06BKNCHA") for t in desired_tickers(tmp_path, datetime(2026, 10, 6, 22, 30, tzinfo=timezone.utc)))
    assert any(t.startswith("KXNBAGAME-26OCT06BKNCHA") for t in desired_tickers(tmp_path, datetime(2026, 10, 8, 22, 30, tzinfo=timezone.utc)))
    ev_map = [m for m in store.read_mappings() if m["event"] == "WINDOW_MOVED"][-1]
    assert ev_map["game_key"] == key and ev_map["new"]["scheduled_start_utc"] == "2026-10-08T23:00:00Z"


def test_a_game_whose_espn_time_changes_moves_its_window_and_file(tmp_path):
    w = World()
    s, store, _ = run(w, tmp_path)
    key = "KXNBAGAME-26OCT06DENUTA"
    sb = copy.deepcopy(w.scoreboards[date(2026, 10, 6)])
    ev = next(e for e in sb["events"] if e["id"] == "401914128")
    ev["date"] = ev["competitions"][0]["date"] = "2026-10-07T03:00Z"                      # 2 h later, still Oct 6 ET
    w.scoreboards[date(2026, 10, 6)] = sb
    s2, _, _ = run(w, tmp_path, store=store, now=datetime(2026, 10, 6, 21, 0, tzinfo=timezone.utc))
    g = games(store)[key]
    assert g["scheduled_start_utc"] == "2026-10-07T03:00:00Z" and g["subscribe_from_utc"] == "2026-10-07T01:30:00Z"
    assert g["subscribe_until_utc"] == "2026-10-07T11:00:00Z"
    assert s2["window_moved"] == [key] and not s2["moved"]
    wm = [m for m in store.read_mappings() if m["event"] == "WINDOW_MOVED"]
    assert wm[-1]["prev"]["scheduled_start_utc"] == "2026-10-07T01:00:00Z" and wm[-1]["new"]["scheduled_start_utc"] == "2026-10-07T03:00:00Z"
    # and into the next ET day: the entry leaves the Oct 6 file for the Oct 7 file
    ev["date"] = ev["competitions"][0]["date"] = "2026-10-07T23:30Z"                       # 7:30 PM ET Oct 7
    s3, _, _ = run(w, tmp_path, store=store, now=datetime(2026, 10, 6, 22, 0, tzinfo=timezone.utc))
    assert s3["moved"] == [{"game_key": key, "from": "2026-10-06", "to": "2026-10-07"}]
    assert key in [x["game_key"] for x in store.read_day("2026-10-07").games]
    assert key not in [x["game_key"] for x in store.read_day("2026-10-06").games]


def test_cancelled_game_is_flagged_and_never_desired(tmp_path):
    w = World()
    sb = copy.deepcopy(w.scoreboards[date(2026, 10, 6)])
    ev = sb["events"][0]
    st = {"clock": 0.0, "displayClock": "0.0", "period": 0, "type": {"id": "7", "name": "STATUS_CANCELED", "state": "post",
                                                                      "completed": False, "description": "Canceled", "detail": "Canceled", "shortDetail": "Canceled"}}
    ev["status"] = st
    ev["competitions"][0]["status"] = copy.deepcopy(st)
    w.scoreboards[date(2026, 10, 6)] = sb
    s, store, _ = run(w, tmp_path)
    assert s["cancelled"] == ["KXNBAGAME-26OCT06BKNCHA"]
    assert games(store)["KXNBAGAME-26OCT06BKNCHA"]["state"] == "cancelled"
    at = datetime(2026, 10, 6, 22, 30, tzinfo=timezone.utc)
    assert not any(t.startswith("KXNBAGAME-26OCT06BKNCHA") for t in desired_tickers(tmp_path, at))
    assert any(t.startswith("KXNBAGAME-26OCT06NOPOKC") for t in desired_tickers(tmp_path, at))


def test_kalshi_finalised_markets_mark_an_unmapped_game_final(tmp_path):
    w = World()
    w.scoreboards = {}
    s, store, _ = run(w, tmp_path)
    assert games(store)["KXNBAGAME-26OCT05LALSAC"]["state"] == "final"
    assert games(store)["KXNBAGAME-26OCT06BKNCHA"]["state"] == "scheduled"
    live = {"markets": [{"status": "active"}, {"status": "active"}]}
    assert kalshi_state(live["markets"], datetime(2026, 10, 7, 1, tzinfo=timezone.utc), datetime(2026, 10, 7, 0, tzinfo=timezone.utc)) == "live"
    assert kalshi_state([], NOW, None) == "scheduled"


# ------------------------------------------------------------------ pair issues, NCAAB, scope


def test_pair_issues_are_reported_but_the_game_is_still_registered(tmp_path):
    w = World()
    w.open = copy.deepcopy(w.open)
    ev = next(e for e in w.open["events"] if e["event_ticker"].endswith("26OCT06LALGSW"))
    ev["mutually_exclusive"] = False
    ev2 = next(e for e in w.open["events"] if e["event_ticker"].endswith("26OCT06DENUTA"))
    ev2["markets"].append({**ev2["markets"][0], "ticker": ev2["markets"][0]["ticker"] + "X"})
    s, store, _ = run(w, tmp_path)
    assert {p["game_key"]: p["reason"] for p in s["pair_issues"]} == {
        "KXNBAGAME-26OCT06LALGSW": "NOT_MUTUALLY_EXCLUSIVE", "KXNBAGAME-26OCT06DENUTA": "NOT_EXACTLY_TWO_MARKETS"}
    g = games(store)
    assert g["KXNBAGAME-26OCT06LALGSW"]["mapping_confidence"] == "EXACT"               # two markets: still mapped
    assert g["KXNBAGAME-26OCT06DENUTA"]["mapping_confidence"] == "UNMAPPED" and len(g["KXNBAGAME-26OCT06DENUTA"]["tickers"]) == 3


def _ncaab_world():
    w = World()
    w.open = {"events": [], "cursor": ""}
    w.settled = {"events": [], "cursor": ""}
    d = date(2026, 1, 10)
    w.ncaab[d] = load("espn_ncaab_scoreboard_20260110.json")

    def ev(away, home, a_name, h_name):
        t = f"KXNCAAMBGAME-26JAN10{away}{home}"
        return {"event_ticker": t, "title": f"{a_name} at {h_name}", "mutually_exclusive": True,
                "product_metadata": {"competition": "CBB", "competition_scope": "Game"},
                "markets": [{"ticker": f"{t}-{away}", "exchange_index": 0, "yes_sub_title": a_name, "status": "finalized",
                             "occurrence_datetime": "2026-01-10T23:00:00Z"},
                            {"ticker": f"{t}-{home}", "exchange_index": 0, "yes_sub_title": h_name, "status": "finalized",
                             "occurrence_datetime": "2026-01-10T23:00:00Z"}]}
    w.ncaab_settled = {"events": [ev("ARIZ", "TCU", "Arizona", "TCU"), ev("DEP", "CONN", "DePaul", "UConn"),
                                  ev("ZZZ", "YYY", "Nowhere", "Noplace")], "cursor": ""}
    return w, d


def test_ncaab_events_map_by_alias_flag_p5_and_register_unknown_teams_unmapped(tmp_path):
    w, d = _ncaab_world()
    now = datetime(2026, 1, 10, 23, 0, tzinfo=timezone.utc)
    s, store, _ = run(w, tmp_path, now=now, today=d, sports=("NCAAB",))
    assert s["ok"] and s["registered"] == 3
    g = games(store)
    a = g["KXNCAAMBGAME-26JAN10ARIZTCU"]
    assert (a["sport"], a["espn_game_id"], a["mapping_confidence"], a["p5_vs_p5"], a["kalshi_series"]) == ("NCAAB", "401827612", "ALIAS", True, "KXNCAAMBGAME")
    assert (a["away_code"], a["home_code"], a["season_phase"], a["exchange_index"]) == ("ARIZ", "TCU", "REGULAR", 0)
    dep = g["KXNCAAMBGAME-26JAN10DEPCONN"]
    assert (dep["espn_game_id"], dep["p5_vs_p5"]) == ("401822893", False)
    z = g["KXNCAAMBGAME-26JAN10ZZZYYY"]
    assert (z["espn_game_id"], z["mapping_confidence"], z["p5_vs_p5"]) == (None, "UNMAPPED", False)
    assert z["scheduled_start_utc"] == "2026-01-10T20:00:00Z"                              # Kalshi occurrence - 3 h
    assert ("NCAAB", d) in w.espn_calls and not any(sp == "NBA" for sp, _ in w.espn_calls)
    s2, _, _ = run(w, tmp_path, now=now, today=d, store=store, sports=("NCAAB",), ncaab_scope="p5_only")
    assert s2["skipped"]["ncaab_scope_p5_only"] == ["KXNCAAMBGAME-26JAN10DEPCONN", "KXNCAAMBGAME-26JAN10ZZZYYY"]
    assert set(games(store)) == {"KXNCAAMBGAME-26JAN10ARIZTCU", "KXNCAAMBGAME-26JAN10DEPCONN", "KXNCAAMBGAME-26JAN10ZZZYYY"}   # never removed


def test_real_ncaab_settled_events_without_nested_markets_are_skipped_not_crashed(tmp_path):
    w = World()
    w.open = {"events": [], "cursor": ""}
    w.settled = {"events": [], "cursor": ""}
    w.ncaab_settled = load("kalshi_events_ncaamb_settled.json")
    s, store, _ = run(w, tmp_path, now=datetime(2026, 4, 4, 20, tzinfo=timezone.utc), today=date(2026, 4, 4), sports=("NCAAB",))
    assert s["registered"] == 0 and len(s["skipped"]["no_markets"]) == 4                  # the four Apr 4 events; Apr 2 is out of the window
    assert store.list_days() == []


# ------------------------------------------------------------------ paging / defaults


def test_settled_paging_stops_once_a_page_is_older_than_the_window(tmp_path):
    w = World()
    pages = []

    def kalshi(series, status, cursor):
        pages.append((series, status, cursor))
        if series != "KXNBAGAME" or status != "settled":
            return {"events": [], "cursor": ""}
        old = copy.deepcopy(w.settled["events"][-1])                                     # June event, outside the window
        if cursor is None:
            return {"events": w.settled["events"][:2], "cursor": "p2"}
        if cursor == "p2":
            return {"events": [old], "cursor": "p3"}
        return {"events": [old], "cursor": "p4"}

    c = make_cfg(tmp_path, kalshi_settled_max_pages=5)
    discover(c, TODAY, Fetchers(w.espn, kalshi), store=RegistryStore(tmp_path), now=NOW)
    settled_calls = [p for p in pages if p[:2] == ("KXNBAGAME", "settled")]
    assert [p[2] for p in settled_calls] == [None, "p2"]                                 # stopped after the first all-old page


def test_default_fetchers_wire_the_clients_without_network(tmp_path):
    from archive_testkit import Clock, resp
    from momento_archive.espn import EspnClient
    from momento_archive.kalshi_public import KalshiPublic
    clk = Clock()
    seen = []

    def transport(url, headers, timeout):
        seen.append((url, headers))
        return resp(load("kalshi_events_empty.json") if "kalshi" in url else load("espn_ncaab_scoreboard_20261006_empty.json"))

    cfg = make_cfg(tmp_path)
    f = default_fetchers(cfg, EspnClient(cfg, transport=transport, sleep=clk.sleep, mono=clk.mono),
                         KalshiPublic(cfg, transport=transport, sleep=clk.sleep, mono=clk.mono))
    assert f.espn_scoreboard("NBA", TODAY) == load("espn_ncaab_scoreboard_20261006_empty.json")
    assert f.kalshi_events("KXNBAGAME", "open", None) == load("kalshi_events_empty.json")
    assert [h["User-Agent"] for _, h in seen] == ["MomentoArchive/0.1 (research data retention)"] * 2
    s = discover(cfg, TODAY, f, store=RegistryStore(tmp_path), now=NOW)
    assert s["ok"] and s["registered"] == 0
    assert all("espn" in u or "kalshi" in u for u, _ in seen)
