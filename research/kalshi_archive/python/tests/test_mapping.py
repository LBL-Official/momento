"""Ticker parsing, exact/alias/name mapping, ET-date rule, phase, pairing. Offline, real fixtures."""

from __future__ import annotations

import copy
from datetime import date, datetime, timezone

import pytest
from archive_testkit import load

from momento_archive import mapping as M
from momento_archive.espn import StateRow, normalize_scoreboard, registry_state
from momento_archive.teams import ESPN_NBA_ALIASES, P5_CODES, nba_catalog, norm_name
from momento_archive.time_common import ET, et_date, parse_utc


def board(*names, sport="NBA") -> list[StateRow]:
    rows = []
    for n in names:
        rows += normalize_scoreboard(load(n), sport=sport)
    return rows


# ------------------------------------------------------------------ catalog / tickers


def test_catalog_has_30_unique_teams_and_aliases_resolve():
    cat = nba_catalog()
    assert len(cat) == 30
    assert len({r.espn_id for r in cat.rows}) == 30
    for espn_abbr, kalshi in ESPN_NBA_ALIASES.items():
        row = cat.from_espn_abbrev(espn_abbr)
        assert row is not None and row.kalshi_abbrev == kalshi
    assert cat.from_espn_abbrev("NY").espn_id == "18"
    assert cat.from_espn_abbrev("UTAH").kalshi_abbrev == "UTA"
    assert cat.from_espn_id(28).kalshi_abbrev == "TOR"
    assert cat.from_espn_abbrev("ZZZ") is None


def test_every_nba_team_parses_as_away_and_as_home():
    codes = [r.kalshi_abbrev for r in nba_catalog().rows]
    assert len(codes) == 30
    for i, away in enumerate(codes):
        home = codes[(i + 7) % 30]
        for a, h in ((away, home), (home, away)):
            t = f"KXNBAGAME-26OCT06{a}{h}"
            p = M.parse_event_ticker(t, [f"{t}-{a}", f"{t}-{h}"])
            assert (p.sport, p.away_code, p.home_code, p.date) == ("NBA", a, h, date(2026, 10, 6))
            assert M.parse_event_ticker(t).away_code == a      # fixed 3+3 needs no markets


def test_ticker_date_months_and_rejections():
    assert M.parse_event_ticker("KXNBAGAME-26JUN13NYKSAS").date == date(2026, 6, 13)
    assert M.parse_event_ticker("KXNBAGAME-27APR04BOSDET").date == date(2027, 4, 4)
    for bad, why in [("KXNBAGAME-26OCT06MIA", "TICKER_SHAPE"), ("KXNBAGAME-26XYZ06MIATOR", "TICKER_MONTH"),
                     ("KXNBAGAME-26FEB30MIATOR", "TICKER_DATE"), ("KXNBAGAME-26OCT06MIAMIA", "TICKER_SAME_TEAM"),
                     ("KXMLBGAME-26OCT06MIATOR", "TICKER_SHAPE"), ("garbage", "TICKER_SHAPE")]:
        with pytest.raises(M.TickerError, match=why):
            M.parse_event_ticker(bad)
    with pytest.raises(M.TickerError, match="TICKER_SUFFIX_MISMATCH"):
        M.parse_event_ticker("KXNBAGAME-26OCT06MIATOR", ["KXNBAGAME-26OCT06MIATOR-MIA", "KXNBAGAME-26OCT06MIATOR-BOS"])


def test_ncaab_ticker_split_comes_from_market_suffixes():
    t = "KXNCAAMBGAME-26APR04MICHARIZ"
    p = M.parse_event_ticker(t, [t + "-MICH", t + "-ARIZ"])
    assert (p.away_code, p.home_code, p.split_method) == ("MICH", "ARIZ", "MARKET_SUFFIXES")
    p = M.parse_event_ticker(t, [t + "-ARIZ", t + "-MICH"])            # market order must not matter
    assert (p.away_code, p.home_code) == ("MICH", "ARIZ")
    u = M.parse_event_ticker(t)                                         # no markets: unresolved, never guessed
    assert not u.resolved and u.teams_blob == "MICHARIZ"
    p = M.parse_event_ticker("KXNCAAMBGAME-26APR02ILSTAUB", ["KXNCAAMBGAME-26APR02ILSTAUB-ILST",
                                                              "KXNCAAMBGAME-26APR02ILSTAUB-AUB"])
    assert (p.away_code, p.home_code) == ("ILST", "AUB")
    assert not M.parse_event_ticker(t, [t + "-FOO", t + "-BAR"]).resolved   # suffixes that do not reproduce the blob


def test_live_ticker_convention_is_away_then_home_in_real_events():
    """Verified 2026-10-06: ticker order == ESPN away, home for every real event we hold."""
    b = board("espn_nba_scoreboard_20261006.json", "espn_nba_scoreboard_20261005.json")
    for fx in ("kalshi_events_nba_open.json", "kalshi_events_nba_settled.json"):
        for ev in load(fx)["events"]:
            if len(ev["markets"]) != 2:
                continue
            p = M.parse_event_ticker(ev["event_ticker"], [m["ticker"] for m in ev["markets"]])
            m = M.propose_mapping(p, b, start_hint=M.estimate_start(ev["markets"]))
            if m.mapped:
                assert m.evidence["ticker_order_matches_espn"] is True, ev["event_ticker"]


# ------------------------------------------------------------------ NBA mapping


def _event(fx, key):
    return next(e for e in load(fx)["events"] if e["event_ticker"] == key)


def _map(event, b):
    tickers = [m["ticker"] for m in event["markets"]]
    return M.propose_mapping(M.parse_event_ticker(event["event_ticker"], tickers), b,
                             start_hint=M.estimate_start(event["markets"]))


def test_exact_mapping_by_team_id_and_et_date_for_the_four_real_games():
    b = board("espn_nba_scoreboard_20261006.json")
    want = {"KXNBAGAME-26OCT06BKNCHA": ("401901820", "BKN", "CHA", "2026-10-06T23:00:00Z"),
            "KXNBAGAME-26OCT06NOPOKC": ("401898389", "NOP", "OKC", "2026-10-07T00:00:00Z"),
            "KXNBAGAME-26OCT06DENUTA": ("401914128", "DEN", "UTA", "2026-10-07T01:00:00Z"),
            "KXNBAGAME-26OCT06LALGSW": ("401898390", "LAL", "GSW", "2026-10-07T02:00:00Z")}
    for key, (gid, away, home, start) in want.items():
        m = _map(_event("kalshi_events_nba_open.json", key), b)
        assert (m.confidence, m.authority, m.espn_game_id) == (M.EXACT, M.AUTH_EXACT, gid)
        assert (m.away_code, m.home_code, m.scheduled_start_utc) == (away, home, start)
        assert m.evidence["date_delta_days"] == 0 and m.espn_state == "scheduled" and m.espn_season_type == 1
    # neutral site (Tulsa) is carried through
    assert _map(_event("kalshi_events_nba_open.json", "KXNBAGAME-26OCT06NOPOKC"), b).neutral_site is True


def test_et_date_rule_for_a_game_that_crosses_utc_midnight():
    """LAL@SAC tips 02:00Z on Oct 6 = 10 PM ET Oct 5. The ticker says 26OCT05 and must match exactly."""
    b = board("espn_nba_scoreboard_20261005.json")
    g = next(r for r in b if r.espn_game_id == "401898716")
    assert g.start_time_utc == "2026-10-06T02:00:00Z"
    assert et_date(parse_utc(g.start_time_utc)) == date(2026, 10, 5)
    ev = _event("kalshi_events_nba_settled.json", "KXNBAGAME-26OCT05LALSAC")
    m = _map(ev, b)
    assert (m.confidence, m.espn_game_id, m.evidence["date_delta_days"]) == (M.EXACT, "401898716", 0)
    assert m.espn_state == "final"
    # a ticker that used the UTC date (06) still maps through the explicit +/-1 rule, recorded as -1
    t = "KXNBAGAME-26OCT06LALSAC"
    p = M.parse_event_ticker(t, [t + "-LAL", t + "-SAC"])
    m = M.propose_mapping(p, b)
    assert (m.confidence, m.espn_game_id, m.evidence["date_delta_days"]) == (M.EXACT, "401898716", -1)
    # three days off is never matched
    t = "KXNBAGAME-26OCT08LALSAC"
    p = M.parse_event_ticker(t, [t + "-LAL", t + "-SAC"])
    m = M.propose_mapping(p, b)
    assert m.confidence == M.UNMAPPED and m.evidence["reason"] == "NO_ESPN_CANDIDATE"


def test_alias_fallback_when_the_espn_team_id_is_not_in_the_catalog():
    b = board("espn_nba_scoreboard_20261005.json")
    knicks = next(r for r in b if r.espn_game_id == "401914101")            # NY at PHI (ESPN abbr "NY")
    assert knicks.away_abbr == "NY" and knicks.away_code == "NYK"
    ev = _event("kalshi_events_nba_settled.json", "KXNBAGAME-26OCT05NYKPHI")
    assert _map(ev, b).confidence == M.EXACT                                  # normal: by id
    changed = copy.deepcopy(b)
    for r in changed:
        if r.espn_game_id == "401914101":
            r.away_team_id = "99999"                                          # ESPN renumbered the team
    m = _map(ev, changed)
    assert (m.confidence, m.authority, m.espn_game_id) == (M.ALIAS, M.AUTH_ALIAS, "401914101")
    assert m.evidence["via"] == "ABBREV_ALIAS"


def test_unmapped_unknown_abbrev_and_missing_game():
    b = board("espn_nba_scoreboard_20261006.json")
    t = "KXNBAGAME-26OCT06ZZZQQQ"
    m = M.propose_mapping(M.parse_event_ticker(t, [t + "-ZZZ", t + "-QQQ"]), b)
    assert (m.confidence, m.evidence["reason"], m.espn_game_id) == (M.UNMAPPED, "UNKNOWN_KALSHI_ABBREV", None)
    assert m.authority == M.AUTH_NONE
    ev = _event("kalshi_events_nba_open.json", "KXNBAGAME-26OCT07MININD")       # no ESPN board for Oct 7
    m = _map(ev, b)
    assert (m.confidence, m.evidence["reason"]) == (M.UNMAPPED, "NO_ESPN_CANDIDATE")
    assert (m.away_code, m.home_code) == ("MIN", "IND")                         # codes come from the ticker


def test_two_games_same_teams_same_day_is_ambiguous_unless_the_start_hint_separates_them():
    b = board("espn_nba_scoreboard_20261006.json")
    base = next(r for r in b if r.espn_game_id == "401901820")                 # BKN at CHA 23:00Z
    twin = copy.deepcopy(base)
    twin.espn_game_id, twin.start_time_utc = "999", "2026-10-06T18:00:00Z"
    ev = _event("kalshi_events_nba_open.json", "KXNBAGAME-26OCT06BKNCHA")
    t = [m["ticker"] for m in ev["markets"]]
    p = M.parse_event_ticker(ev["event_ticker"], t)
    m = M.propose_mapping(p, [base, twin])                                      # no hint
    assert (m.confidence, m.evidence["reason"], m.espn_game_id) == (M.AMBIGUOUS, "MULTIPLE_ESPN_CANDIDATES", None)
    assert m.authority == M.AUTH_AMBIGUOUS and m.evidence["candidates"] == ["401901820", "999"]
    m = M.propose_mapping(p, [base, twin], start_hint=parse_utc("2026-10-06T23:30:00Z"))
    assert (m.confidence, m.espn_game_id) == (M.EXACT, "401901820")


def test_postponed_status_maps_to_registry_state_and_keeps_the_mapping():
    rows = normalize_scoreboard(load("espn_nba_scoreboard_postponed_synth.json"), sport="NBA")
    assert rows[0].status_name == "STATUS_POSTPONED" and rows[0].registry_state == "postponed"
    ev = _event("kalshi_events_nba_open.json", "KXNBAGAME-26OCT06BKNCHA")
    m = _map(ev, rows)
    assert (m.confidence, m.espn_state) == (M.EXACT, "postponed")
    for name, state, completed, want in [("STATUS_SCHEDULED", "pre", False, "scheduled"),
                                         ("STATUS_IN_PROGRESS", "in", False, "live"),
                                         ("STATUS_HALFTIME", "in", False, "live"),
                                         ("STATUS_END_PERIOD", "in", False, "live"),
                                         ("STATUS_FINAL", "post", True, "final"),
                                         ("STATUS_CANCELED", "post", False, "cancelled"),
                                         ("STATUS_DELAYED", "pre", False, "scheduled"),
                                         ("STATUS_DELAYED", "in", False, "live")]:
        assert registry_state(name, state, completed) == want


# ------------------------------------------------------------------ NCAAB mapping


def _ncaab_event(away, home, date_s, a_name, h_name):
    t = f"KXNCAAMBGAME-{date_s}{away}{home}"
    return {"event_ticker": t, "title": f"{a_name} at {h_name}", "mutually_exclusive": True,
            "product_metadata": {"competition": "CBB", "competition_scope": "Game"},
            "markets": [{"ticker": f"{t}-{away}", "exchange_index": 0, "yes_sub_title": a_name, "status": "active"},
                        {"ticker": f"{t}-{home}", "exchange_index": 0, "yes_sub_title": h_name, "status": "active"}]}


def _ncaab_map(ev, b):
    tickers = [m["ticker"] for m in ev["markets"]]
    p = M.parse_event_ticker(ev["event_ticker"], tickers)
    return M.propose_mapping(p, b, names=M.event_names(ev, p)), p


def test_ncaab_abbreviation_identity_is_alias_never_exact_and_flags_p5():
    b = board("espn_ncaab_scoreboard_20260110.json", sport="NCAAB")
    assert len(b) == 6
    m, _ = _ncaab_map(_ncaab_event("ARIZ", "TCU", "26JAN10", "Arizona", "TCU"), b)
    assert (m.confidence, m.authority, m.espn_game_id) == (M.ALIAS, M.AUTH_ALIAS, "401827612")
    assert m.p5_vs_p5 is True and m.evidence["orientation"] == "STRAIGHT"
    m, _ = _ncaab_map(_ncaab_event("DEP", "CONN", "26JAN10", "DePaul", "UConn"), b)
    assert (m.confidence, m.espn_game_id, m.p5_vs_p5) == (M.ALIAS, "401822893", False)    # CONN/DEP are not in the P5 list
    assert {"ARIZ", "TCU", "MICH", "WIS", "DUKE", "SMU"} <= P5_CODES


def test_ncaab_name_crosswalk_when_codes_differ_and_neutral_swap():
    b = board("espn_ncaab_scoreboard_20260110.json", sport="NCAAB")
    ev = _ncaab_event("DEPAUL", "UCONN", "26JAN10", "DePaul", "UConn")                  # Kalshi codes differ from ESPN's
    m, _ = _ncaab_map(ev, b)
    assert (m.confidence, m.authority, m.espn_game_id) == (M.NAME_CROSSWALK, M.AUTH_NAME, "401822893")
    assert m.evidence["via"] == "NAME_CROSSWALK"
    swapped = _ncaab_event("TCU", "ARIZ", "26JAN10", "TCU", "Arizona")                  # neutral site: ESPN orientation differs
    m, _ = _ncaab_map(swapped, b)
    assert m.espn_game_id == "401827612" and m.evidence["orientation"] == "SWAPPED"
    assert (m.away_code, m.home_code) == ("ARIZ", "TCU")                                 # codes follow ESPN's orientation
    assert m.evidence["ticker_order_matches_espn"] is False


def test_ncaab_ambiguous_and_unresolved():
    b = board("espn_ncaab_scoreboard_20260110.json", sport="NCAAB")
    twin = copy.deepcopy(next(r for r in b if r.espn_game_id == "401827612"))
    twin.espn_game_id = "777"
    m, _ = _ncaab_map(_ncaab_event("ARIZ", "TCU", "26JAN10", "Arizona", "TCU"), b + [twin])
    assert (m.confidence, m.evidence["reason"]) == (M.AMBIGUOUS, "MULTIPLE_ESPN_CANDIDATES")
    m, _ = _ncaab_map(_ncaab_event("ZZZ", "YYY", "26JAN10", "Nowhere", "Noplace"), b)
    assert (m.confidence, m.evidence["reason"]) == (M.UNMAPPED, "NO_ESPN_CANDIDATE")
    t = "KXNCAAMBGAME-26JAN10ARIZTCU"
    m = M.propose_mapping(M.parse_event_ticker(t), b)
    assert (m.confidence, m.evidence["reason"]) == (M.UNMAPPED, "TICKER_SPLIT_UNRESOLVED")


def test_name_normalisation_matches_the_ported_crosswalk():
    assert norm_name("Illinois State") == norm_name("Illinois St.") == "illinois st"
    assert norm_name("Miami") == "miami fl" and norm_name("Miami (OH)") == "miami oh"
    assert norm_name("Texas A&M") == "texas a and m"


# ------------------------------------------------------------------ phase / pairing / window


def test_season_phase_priorities():
    cal = {"NBA": {"preseason_end": "2026-10-19", "regular_end": "2027-04-13", "season_end": "2027-06-30"},
           "NCAAB": {"preseason_end": "2026-11-01", "regular_end": "2027-03-14", "season_end": "2027-04-10"}}
    f = M.season_phase
    assert f("NBA", date(2026, 10, 6), espn_season_type=1, calendar=cal) == "PRESEASON"
    assert f("NBA", date(2026, 10, 25), espn_season_type=2, calendar=cal) == "REGULAR"
    assert f("NBA", date(2027, 5, 1), espn_season_type=3, calendar=cal) == "POSTSEASON"
    assert f("NBA", date(2026, 10, 6), competition="Pro Basketball (M) Preseason", calendar=cal) == "PRESEASON"
    assert f("NBA", date(2026, 10, 12), calendar=cal) == "PRESEASON"
    assert f("NBA", date(2026, 10, 20), calendar=cal) == "REGULAR"
    assert f("NBA", date(2027, 4, 20), calendar=cal) == "POSTSEASON"
    assert f("NBA", date(2027, 8, 1), calendar=cal) == "UNKNOWN"
    assert f("NCAAB", date(2026, 10, 25), calendar=cal) == "PRESEASON"
    # ESPN already calls the NCAAB league season "Regular Season" in October: the calendar wins before the opener
    assert f("NCAAB", date(2026, 10, 25), espn_season_type=2, calendar=cal) == "PRESEASON"
    assert f("NCAAB", date(2026, 11, 20), espn_season_type=2, calendar=cal) == "REGULAR"
    assert f("NCAAB", date(2027, 4, 4), competition="CBB Tournament", calendar=cal) == "POSTSEASON"


def test_pair_validation_matches_the_rust_rules():
    ok = {"event_ticker": "E", "mutually_exclusive": True,
          "markets": [{"ticker": "A", "exchange_index": 3}, {"ticker": "B", "exchange_index": 3}]}
    p = M.pair_from_event(ok)
    assert p.complement_ok and p.tickers == ("A", "B") and p.exchange_index == 3
    three = dict(ok, markets=ok["markets"] + [{"ticker": "C", "exchange_index": 3}])
    assert M.pair_from_event(three).reason == "NOT_EXACTLY_TWO_MARKETS"
    mism = dict(ok, markets=[{"ticker": "A", "exchange_index": 3}, {"ticker": "B", "exchange_index": 0}])
    assert M.pair_from_event(mism).reason == "ROUTE_PAIR_MISMATCH"
    assert M.pair_from_event(dict(ok, mutually_exclusive=False)).reason == "NOT_MUTUALLY_EXCLUSIVE"
    assert M.pair_from_event(dict(ok, markets=[{"ticker": "A"}, {"ticker": "A"}])).reason == "TICKER_INVALID"
    assert M.pair_from_event({"event_ticker": "E"}).reason == "MARKETS_MISSING"
    assert M.pair_from_event({}).reason == "EVENT_TICKER_MISSING"


def test_estimate_start_is_occurrence_minus_three_hours_and_matches_espn_for_real_games():
    b = {r.espn_game_id: r for r in board("espn_nba_scoreboard_20261006.json")}
    ev = _event("kalshi_events_nba_open.json", "KXNBAGAME-26OCT06NOPOKC")
    est = M.estimate_start(ev["markets"])
    assert est == parse_utc(b["401898389"].start_time_utc)
    assert M.estimate_start([]) is None


def test_ticker_order_is_deterministic():
    ev = _event("kalshi_events_nba_open.json", "KXNBAGAME-26OCT06LALGSW")
    t = tuple(m["ticker"] for m in ev["markets"])
    p = M.parse_event_ticker(ev["event_ticker"], list(t))
    assert M.order_tickers(p, t) == M.order_tickers(p, t[::-1]) == [t[0], t[1]]
    assert M.order_tickers(M.parse_event_ticker("KXNCAAMBGAME-26JAN10ARIZTCU"), ("b", "a")) == ["a", "b"]
