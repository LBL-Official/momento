"""Offline tests: PDF injury report, classification, dedupe / urgency, parsers, lineup diffs."""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nba_news import classify, core, players, rank  # noqa: E402
from nba_news.sources import feeds, nba  # noqa: E402
from nba_news.sources.base import Ctx, Source  # noqa: E402
from nba_news.sources.social import keep_social  # noqa: E402

FIX = ROOT / "tests" / "fixtures"
NOW = dt.datetime(2026, 10, 21, 22, 0, tzinfo=dt.timezone.utc)


# ---------------------------------------------------------------- official injury report PDF

def test_injury_report_pdf_rows():
    rows = nba.parse_report((FIX / "Injury-Report_2026-04-12_05_00PM.pdf").read_bytes())
    assert len(rows) == 230
    first = rows[0]
    assert first == {"date": "04/12/2026", "time": "06:00 (ET)", "matchup": "ATL@MIA", "team": "Atlanta Hawks",
                     "player": "Nickeil Alexander-Walker", "status": "Out",
                     "reason": "Injury/Illness - Right Great Toe; Sprain"}
    lebron = next(r for r in rows if r["player"] == "LeBron James")
    assert (lebron["team"], lebron["matchup"], lebron["status"]) == ("Los Angeles Lakers", "UTA@LAL", "Questionable")
    # team carries down within a game: every MIA row after the switch is Miami
    herro = next(r for r in rows if r["player"] == "Tyler Herro")
    assert herro["team"] == "Miami Heat" and herro["status"] == "Available"
    assert {r["status"] for r in rows} == {"Out", "Questionable", "Available", "Probable", "Doubtful"}


def test_slot_url():
    t = dt.datetime(2026, 10, 21, 17, 15, tzinfo=core.ET)
    assert nba.slot_url(t).endswith("Injury-Report_2026-10-21_05_15PM.pdf")
    assert nba.slot_url(t.replace(hour=0, minute=0)).endswith("_12_00AM.pdf")
    assert nba.slot_url(t.replace(hour=12, minute=30)).endswith("_12_30PM.pdf")


# ---------------------------------------------------------------- classification

def test_status_words():
    s = classify.status_of
    assert s("LeBron James (foot) is out for Tuesday's game against Utah") == "OUT"
    assert s("Brunson will not play tonight") == "OUT"
    assert s("Curry is questionable with a sprained ankle") == "QUESTIONABLE"
    assert s("Embiid is a game-time decision") == "QUESTIONABLE"
    assert s("Giannis has been upgraded to available") == "AVAILABLE"
    assert s("Tatum will return tonight after missing three games") == "AVAILABLE"
    assert s("Trae Young: Hands out 11 assists") is None
    assert s("Young finished with 11 points ... across 28 minutes") is None
    assert classify.norm_status("Day-To-Day") == "QUESTIONABLE"
    assert classify.norm_status("Ques") == "QUESTIONABLE"
    assert classify.norm_status("Out") == "OUT"
    assert classify.norm_status("Available") == "AVAILABLE"


def test_categories():
    c = classify.classify
    assert c("Jalen Brunson (ankle) is out tonight", starter=True) == ("starter_out", "OUT")
    assert c("Jalen Brunson (ankle) is out tonight") == ("injury_status", "OUT")
    assert c("Kawhi Leonard will be on a minutes restriction vs. Denver")[0] == "minutes_restriction"
    assert c("Jokic will sit out tonight for rest on the back-to-back")[0] == "rest"
    assert c("Josh Hart will start in place of Mikal Bridges")[0] == "starter_in"
    assert c("The Clippers have waived Yuki Kawamura.")[0] == "trade_signing"
    assert c("Michael Jordan jersey sells for $14 million")[0] == "general"


# ---------------------------------------------------------------- players / teams

def _index():
    ps = [players.Player("Jalen Brunson", "NY", "3934672", 1628973, mpg=35.4, usg=24.0, imp=players.importance(35.4, 24)),
          players.Player("Josh Hart", "NY", "3062679", mpg=33.0, usg=10.0, imp=players.importance(33, 10)),
          players.Player("Keshon Gilbert", "ATL", "4585618", imp=0.15),
          players.Player("Jaren Jackson Jr.", "MEM", "4277961", mpg=30.0, usg=18.0, imp=players.importance(30, 18))]
    return players.Index(ps)


def test_player_resolution():
    ix = _index()
    assert [p.name for p in ix.find("Knicks say Jalen Brunson and Josh Hart are questionable")] == ["Jalen Brunson", "Josh Hart"]
    assert ix.find("Jaren Jackson (knee) is out")[0].team == "MEM"
    assert ix.find("Gilbert (knee) won't play Monday", ["ATL"])[0].name == "Keshon Gilbert"
    assert ix.find("Gilbert (knee) won't play Monday") == []
    assert ix.get("Brunson, Jalen").espn_id == "3934672"
    assert players.importance(None, None) == 0.15
    assert players.importance(40, 30) == 1.0


def test_teams_in():
    assert players.teams_in("The Los Angeles Clippers have waived Yuki Kawamura") == ["LAC"]
    assert players.teams_in("Knicks at Celtics: Boston rules out Tatum") == ["NY", "BOS"]
    assert players.teams_in("he had a hot night, and some magic") == []


# ---------------------------------------------------------------- dedupe / urgency

def item(i, src, head, *, cat, status=None, tier=1, secs=0, player=("Jalen Brunson", "3934672", 1.0), event="e1"):
    return {"id": f"{src}:{i}", "source": src, "author": src, "tier": tier, "url": None,
            "published_at": core.iso(NOW - dt.timedelta(seconds=30)), "first_seen": core.iso(NOW + dt.timedelta(seconds=secs)),
            "headline": head, "excerpt": "", "category": cat, "status": status,
            "players": [{"name": player[0], "espn_id": player[1], "imp": player[2]}] if player else [],
            "teams": ["NY"], "event_id": event, "extra": {}}


GAMES = {"e1": {"event_id": "e1", "tip": core.iso(NOW + dt.timedelta(minutes=45)), "state": "pre"},
         "e2": {"event_id": "e2", "tip": core.iso(NOW + dt.timedelta(hours=30)), "state": "pre"}}


def test_dedupe_first_seen_wins_and_corroborations():
    cl = rank.Clusters()
    a = cl.add(item(1, "bluesky", "Brunson is out tonight", cat="starter_out", status="OUT", secs=0))
    b = cl.add(item(2, "espn_injuries", "Jalen Brunson now Out", cat="starter_out", status="OUT", tier=2, secs=40))
    c = cl.add(item(3, "nba_injury_report", "Jalen Brunson (NY) Out", cat="injury_status", status="OUT", secs=-20))
    d = cl.add(item(4, "bluesky", "Brunson is questionable", cat="injury_status", status="QUESTIONABLE", secs=-600))
    assert a == b == c != d
    v = rank.view(cl.items[a], GAMES, NOW)
    assert v["source"] == "nba_injury_report"             # earliest first_seen is the headline
    assert v["n_sources"] == 3 and [x["source"] for x in v["corroborations"]] == ["bluesky", "espn_injuries"]
    assert v["corroborations"][0]["lag_s"] == 20
    assert cl.add(item(1, "bluesky", "dup", cat="general")) == a   # a re-poll of the same id is ignored


def test_text_clusters_need_overlap():
    cl = rank.Clusters()
    x = cl.add(item(1, "a", "Lakers sign veteran guard to one-year deal", cat="general", player=None))
    y = cl.add(item(2, "b", "Lakers sign veteran guard to a one-year deal, per source", cat="general", player=None))
    z = cl.add(item(3, "c", "Heat practice report: everyone participated", cat="general", player=None))
    assert x == y != z


def test_urgency_orders_what_matters():
    def u(**kw):
        cl = rank.Clusters()
        cid = cl.add(item(1, "s", "h", **kw))
        return rank.urgency(cl.items[cid], GAMES, NOW)
    star_out_soon = u(cat="starter_out", status="OUT")
    star_out_tomorrow = u(cat="starter_out", status="OUT", event="e2")
    bench_q = u(cat="injury_status", status="QUESTIONABLE", player=("Bench Guy", "9", 0.15))
    beat_writer = u(cat="starter_out", status="OUT", tier=2)
    general = u(cat="general", player=None, event=None)
    assert star_out_soon == 100
    assert star_out_soon > star_out_tomorrow > bench_q > general
    assert star_out_soon > beat_writer
    views = [rank.view(c, GAMES, NOW) for c in _two_clusters().items.values()]
    assert [v["headline"] for v in rank.order(views, NOW)] == ["hot", "new but minor"]


def _two_clusters():
    cl = rank.Clusters()
    cl.add(item(1, "s", "hot", cat="starter_out", status="OUT", secs=-60))
    cl.add(item(2, "s", "new but minor", cat="general", player=None, secs=0))
    return cl


# ---------------------------------------------------------------- feeds

def test_rss_and_times():
    body = b"""<?xml version="1.0"?><rss><channel><item><guid>nba1</guid><title>Trae Young: Hands out 11 assists</title>
    <link>https://www.rotowire.com/x</link><description>Young finished with 11 points. Visit RotoWire.com for more.</description>
    <pubDate>Mon, 12 Oct 2026 8:34:00 PM PDT</pubDate></item></channel></rss>"""
    e = feeds.parse_rss(body)[0]
    assert e["title"].startswith("Trae Young") and e["published"] == dt.datetime(2026, 10, 13, 3, 34, tzinfo=dt.timezone.utc)
    assert core.parse_time("2026-10-12T21:36Z") == dt.datetime(2026, 10, 12, 21, 36, tzinfo=dt.timezone.utc)


ROTO = """<div class="lineup is-nba" data-lnum="1"><div class="lineup__time">7:00 PM ET</div>
<div class="lineup__abbr">NYK</div><div class="lineup__abbr">BOS</div>
<ul class="lineup__list is-visit"><li class="lineup__status is-confirmed">Confirmed Lineup</li>
%s<li class="lineup__title is-middle">MAY NOT PLAY</li>
<li class="lineup__player"><div class="lineup__pos">G</div><a title="Josh Hart" href="#">J. Hart</a>
<span class="lineup__inj">Out</span></li></ul>
<ul class="lineup__list is-home"><li class="lineup__status is-expected">Expected Lineup</li>
<li class="lineup__player" title="x"><div class="lineup__pos">PG</div><a title="Jayson Tatum" href="#">J. Tatum</a></li></ul></div>
<div class="lineup is-nba is-tools"></div>"""


def _li(n):
    return f'<li class="lineup__player is-pct-play-100" title="Very Likely"><div class="lineup__pos">G</div><a title="{n}" href="#">{n}</a></li>'


def test_rotowire_lineups_parse():
    d = feeds.parse_rotowire_lineups(ROTO % "".join(_li(n) for n in ["Jalen Brunson", "Mikal Bridges"]))
    assert d["NY"]["status"] == "Confirmed" and d["NY"]["starters"] == ["Jalen Brunson", "Mikal Bridges"]
    assert d["NY"]["out"] == {"Josh Hart": "Out"} and d["NY"]["out_names"] == ["Josh Hart"]
    assert d["BOS"]["status"] == "Expected" and d["BOS"]["starters"] == ["Jayson Tatum"]


class _Src(Source):
    TYPE = ""

    def poll(self):
        return []


def test_lineup_diff():
    ctx = Ctx(http=None, players=_index(), games=lambda: [], raw=lambda *a: None, now=lambda: NOW)
    s = _Src("rotowire_lineups", {}, ctx, {})
    a = {"NY": {"status": "Expected", "starters": ["Jalen Brunson", "Josh Hart"], "out": {}}}
    b = {"NY": {"status": "Expected", "starters": ["Jalen Brunson", "Miles McBride"], "out": {}}}
    c = {"NY": {"status": "Confirmed", "starters": ["Jalen Brunson", "Miles McBride"], "out": {}}}
    assert nba.lineup_diff(s, None, a, NOW.date(), "RW") == []           # first sight of the day: baseline
    assert nba.lineup_diff(s, a, a, NOW.date(), "RW") == []
    ch = nba.lineup_diff(s, a, b, NOW.date(), "RW")
    assert len(ch) == 1 and ch[0]["extra"]["in"] == ["Miles McBride"] and ch[0]["extra"]["out"] == ["Josh Hart"]
    conf = nba.lineup_diff(s, b, c, NOW.date(), "RW")
    assert conf[0]["extra"]["confirmed_only"] and "confirmed" in conf[0]["headline"]


def test_keep_social():
    assert keep_social({"players": [{"name": "x"}], "category": "general", "tier": 2})
    assert keep_social({"players": [], "teams": ["NY"], "category": "injury_status", "tier": 2})
    assert not keep_social({"players": [], "teams": ["NY"], "category": "general", "tier": 2})
    assert not keep_social({"players": [], "teams": [], "category": "general", "tier": 1})


def test_cited():
    from nba_news.sources.espn import cited
    assert cited("He won't play Tuesday for rest purposes, Stefan Bondy of The New York Post reports.") == "Stefan Bondy"
    assert cited("Gilbert won't play, per Brad Rowland of the Locked On Podcast Network.") == "Brad Rowland"
