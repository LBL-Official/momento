"""Offline / sleep resume: the connectivity watchdog, Bluesky cursor paging, injury-report slot catch-up, heartbeat."""
from __future__ import annotations

import datetime as dt
import json
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nba_news import core, net, players, run  # noqa: E402
from nba_news.sources import nba, social  # noqa: E402
from nba_news.sources.base import Ctx  # noqa: E402

FIX = ROOT / "tests" / "fixtures"


# ---------------------------------------------------------------- watchdog

class Probe:
    def __init__(self):
        self.up, self.calls = True, 0

    def __call__(self):
        self.calls += 1
        return self.up


def test_healthy_loop_never_probes():
    p = Probe()
    c = net.Connectivity(p)
    assert [c.tick(t) for t in range(5)] == ["ok"] * 5 and p.calls == 0


def test_offline_backoff_and_back_online():
    p = Probe()
    c = net.Connectivity(p, recheck_s=15)
    c.tick(0)
    p.up = False
    c.suspect()                                   # a source hit a network error
    assert c.tick(1) == "went_offline" and not c.online
    calls = p.calls
    assert [c.tick(t) for t in range(2, 16)] == ["offline"] * 14 and p.calls == calls   # no probe until 15 s later
    assert c.tick(16) == "offline" and p.calls == calls + 1                             # still down
    p.up = True
    assert c.tick(31) == "back_online" and c.online and c.last_outage_s == 30
    assert c.tick(32) == "ok"


def test_sleep_is_detected():
    p = Probe()
    c = net.Connectivity(p, sleep_gap_s=20)
    c.tick(0)
    assert c.tick(3600) == "resumed" and c.last_gap_s == 3600
    p.up = False                                   # woke before Wi-Fi
    assert c.tick(9000) == "went_offline"
    p.up = True
    assert c.tick(9016) == "back_online"


def test_network_error_classification():
    assert net.is_network_error(urllib.error.URLError("nodename nor servname provided"))
    assert net.is_network_error(TimeoutError())
    assert not net.is_network_error(urllib.error.HTTPError("u", 403, "Forbidden", {}, None))


# ---------------------------------------------------------------- Bluesky cursor paging

NOW = dt.datetime(2026, 10, 21, 22, 0, tzinfo=dt.timezone.utc)


def post(i, minutes_ago):
    t = NOW - dt.timedelta(minutes=minutes_ago)
    return {"post": {"uri": f"at://did/app.bsky.feed.post/p{i}", "author": {"handle": "rep.bsky.social"},
                     "record": {"text": f"post {i}", "createdAt": core.iso(t)}, "indexedAt": core.iso(t)}}


class FakeBsky:
    """Pages of 25 posts, newest first, one post every 5 minutes; p0 is the newest."""

    def __init__(self, n=200):
        self.posts = [post(i, 5 * i) for i in range(n)]
        self.urls = []

    def json(self, url, headers=None, timeout=20):
        self.urls.append(url)
        cur = int(url.split("cursor=")[1]) if "cursor=" in url else 0
        return {"feed": self.posts[cur:cur + 25], "cursor": str(cur + 25)}


def bsky(http, state):
    ctx = Ctx(http=http, players=None, games=lambda: [], raw=lambda *a: None, now=lambda: NOW,
              reporters=[{"name": "Rep", "handle": "rep.bsky.social", "platform": "bluesky", "tier": 1}])
    return social.Bluesky("bluesky", {}, ctx, state)


def test_bluesky_pages_back_to_last_poll_after_outage():
    http = FakeBsky()
    # last good poll 6 h ago; we had seen the posts from before that (p72 = 6 h ago and older)
    st = {"seen": {"rep.bsky.social": [f"at://did/app.bsky.feed.post/p{i}" for i in range(72, 90)]},
          "last_ok": {"rep.bsky.social": core.iso(NOW - dt.timedelta(hours=6))}}
    out = bsky(http, st)._one({"handle": "rep.bsky.social", "tier": 1, "name": "Rep"})
    assert len(http.urls) == 3                          # pages 0-24, 25-49, 50-74 (the last one reaches a seen post)
    assert sorted(int(i["id"].rsplit("p", 1)[1]) for i in out) == list(range(72))   # everything posted meanwhile
    assert st["last_ok"]["rep.bsky.social"] == core.iso(NOW)
    p71 = next(i for i in out if i["id"].endswith(":p71"))
    assert p71["published_at"] == core.iso(NOW - dt.timedelta(minutes=355))         # the source's own time


def test_bluesky_normal_poll_is_one_page():
    http = FakeBsky()
    st = {"seen": {"rep.bsky.social": [f"at://did/app.bsky.feed.post/p{i}" for i in range(1, 40)]},
          "last_ok": {"rep.bsky.social": core.iso(NOW - dt.timedelta(seconds=20))}}
    out = bsky(http, st)._one({"handle": "rep.bsky.social", "tier": 1, "name": "Rep"})
    assert len(http.urls) == 1 and [i["id"].rsplit(":", 1)[1] for i in out] == ["p0"]


def test_bluesky_first_poll_never_pages():
    http = FakeBsky()
    bsky(http, {})._one({"handle": "rep.bsky.social", "tier": 1, "name": "Rep"})
    assert len(http.urls) == 1


def test_bluesky_all_accounts_offline_raises_for_the_watchdog():
    class Down:
        def json(self, *a, **k):
            raise urllib.error.URLError("no network")
    s = bsky(Down(), {})
    try:
        s.poll()
        raise AssertionError("expected the network error to surface")
    except urllib.error.URLError:
        pass


# ---------------------------------------------------------------- injury report catch-up

class FakeIR:
    def __init__(self, exist):
        self.exist, self.urls = exist, []

    def get(self, url, headers=None, timeout=20, conditional=True):
        self.urls.append(url.rsplit("_", 2)[-2] + "_" + url.rsplit("_", 1)[-1][:-4])
        if any(url.endswith(e) for e in self.exist):
            return 200, (FIX / "Injury-Report_2026-04-12_05_00PM.pdf").read_bytes(), {}
        raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)


def ir(http, state, now):
    ctx = Ctx(http=http, players=players.Index([]), games=lambda: [], raw=lambda *a: None, now=lambda: now)
    return nba.NbaInjuryReport("nba_injury_report", {}, ctx, state)


def et(h, m):
    return dt.datetime(2026, 10, 21, h, m, tzinfo=core.ET)


def test_injury_report_normal_poll_newest_first():
    s = ir(FakeIR([]), {"last_slot": core.iso(et(16, 0)), "checked_until": core.iso(et(17, 0))}, et(17, 20))
    slots, catch = s._slots(et(17, 20))
    assert not catch and slots == [et(17, 15), et(17, 0), et(16, 45)]


def test_injury_report_walks_missed_slots_in_order():
    http = FakeIR(["_05_00PM.pdf", "_06_30PM.pdf"])
    st = {"last_slot": core.iso(et(13, 0)), "checked_until": core.iso(et(13, 0)), "rows": {}, "games": []}
    s = ir(http, st, et(19, 5))
    s.poll()
    assert http.urls[0] == "01_15PM" and http.urls[-1] == "07_00PM" and len(http.urls) == 24   # 13:15 .. 19:00
    assert st["last_slot"] == core.iso(et(18, 30)) and st["checked_until"] == core.iso(et(19, 0))
    # back to normal on the next poll
    assert ir(FakeIR([]), st, et(19, 10))._slots(et(19, 10))[1] is False


def test_injury_report_catchup_is_capped():
    st = {"last_slot": core.iso(et(13, 0) - dt.timedelta(days=5)), "checked_until": core.iso(et(13, 0) - dt.timedelta(days=5))}
    slots, catch = ir(FakeIR([]), st, et(13, 0))._slots(et(13, 0))
    assert catch and len(slots) == 96 and slots[-1] == et(13, 0) and slots == sorted(slots)


# ---------------------------------------------------------------- runner: catch-up flags + heartbeat

class Stub:
    def __init__(self):
        self.catchup, self.next_at, self.running, self.disabled_reason = False, 999.0, False, None


def test_start_catchup_and_heartbeat(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DATA", tmp_path)
    r = run.Runner.__new__(run.Runner)
    r.sources = {"a": Stub(), "b": Stub()}
    r.conn = net.Connectivity(lambda: True)
    r.slate = type("S", (), {"t": 123.0})()
    r.cycle, r.last_item_at, r.last_resume = 7, None, None
    r.start_catchup("resumed from sleep", 3600)
    assert all(s.catchup and s.next_at == 0 for s in r.sources.values()) and r.slate.t == 0
    r.heartbeat("online")
    hb = json.loads((tmp_path / "state" / "heartbeat.json").read_text())
    assert hb["state"] == "online" and hb["online"] and hb["cycle"] == 7
    assert hb["catchup_pending"] == ["a", "b"] and hb["last_resume"]["gap_s"] == 3600
