"""RSS sources (RotoWire player news, RealGM wiretap, CBS, any reporter RSS) and the RotoWire lineups page.

RSS: one source entry per feed. Items are keyed by guid/link; the first poll is a silent baseline except entries
published in the last `fresh_min` minutes. Only title + a <=300 char excerpt + link are kept.

RotoWire lineups (https://www.rotowire.com/basketball/nba-lineups.php, robots allows it): per team, the projected /
confirmed starters and the MAY NOT PLAY list with RotoWire's tag (Ques / Out / GTD / Prob / Doubt / OFS). Starter
swaps and Expected -> Confirmed go through nba.lineup_diff; tag changes are injury_status items.
"""
from __future__ import annotations

import datetime as dt
import html
import re
import xml.etree.ElementTree as ET

from .. import classify, core
from .base import Source
from .espn import cited
from .nba import lineup_diff


def parse_rss(body: bytes) -> list[dict]:
    root = ET.fromstring(body)
    out = []
    atom = "{http://www.w3.org/2005/Atom}"
    for it in root.iter("item"):
        g = lambda tag: (it.findtext(tag) or "").strip()  # noqa: E731
        out.append({"id": g("guid") or g("link"), "title": html.unescape(g("title")), "link": g("link"),
                    "desc": core.strip_html(g("description")), "published": core.parse_time(g("pubDate")),
                    "author": g("author") or g("{http://purl.org/dc/elements/1.1/}creator")})
    for it in root.iter(f"{atom}entry"):
        link = it.find(f"{atom}link")
        out.append({"id": it.findtext(f"{atom}id") or "", "title": html.unescape(it.findtext(f"{atom}title") or ""),
                    "link": link.get("href") if link is not None else "",
                    "desc": core.strip_html(it.findtext(f"{atom}summary") or it.findtext(f"{atom}content") or ""),
                    "published": core.parse_time(it.findtext(f"{atom}published") or it.findtext(f"{atom}updated")),
                    "author": it.findtext(f"{atom}author/{atom}name") or ""})
    return out


class Rss(Source):
    TYPE = "rss"
    DEFAULT_CADENCE = 300.0

    def poll(self) -> list[dict]:
        st, body, _ = self.ctx.http.get(self.cfg["url"], timeout=20)
        if st == 304:
            return []
        first = "seen" not in self.state
        fresh = dt.timedelta(minutes=float(self.cfg.get("fresh_min", 120)))
        now = self.ctx.now()
        out, new_raw = [], False
        for e in parse_rss(body):
            nid = core.sha(e["id"] or e["link"] or e["title"])[:16]
            if self.seen("rss", nid):
                continue
            new_raw = True
            if first and not (e["published"] and now - e["published"] < fresh):
                continue
            head = e["title"]
            team_hint = list(self.cfg.get("teams", []))
            player_hint = None
            if self.cfg.get("player_titles"):        # RotoWire: "Trae Young: Hands out 11 assists"
                name, _, rest = head.partition(":")
                if rest:
                    player_hint = {"name": name.strip()}
            out.append(self.item(nid, head, excerpt=re.sub(r"\s*Visit RotoWire\.com.*$", "", e["desc"]), url=e["link"],
                                 published=e["published"], author=self.cfg.get("author") or e["author"] or self.id,
                                 player_hint=player_hint, team_hint=team_hint,
                                 extra={"cited": cited(e["desc"]) or cited(head)}))
        if new_raw:
            self.ctx.raw(self.id, "feed.xml", body)
        return out


_GAME = re.compile(r'<div class="lineup is-nba(?![^"]*is-tools)([^"]*)"[^>]*>(.*?)(?=<div class="lineup is-nba|$)', re.S)


def parse_rotowire_lineups(page: str) -> dict[str, dict]:
    """team abbr -> {status: Confirmed|Expected, starters: [names], out: {name: tag}, time}"""
    out = {}
    for cls, g in _GAME.findall(page):
        if "has-started" in cls:              # tipped off: the lineup is history, not news
            continue
        abbrs = re.findall(r'<div class="lineup__abbr">([A-Z]{2,4})</div>', g)
        lists = re.findall(r'<ul class="lineup__list is-(visit|home)">(.*?)</ul>', g, re.S)
        tm = re.search(r'<div class="lineup__time">([^<]+)</div>', g)
        for side, ul in lists:
            if len(abbrs) < 2:
                continue
            abbr = _rw_team(abbrs[0] if side == "visit" else abbrs[1])
            status = "Confirmed" if "is-confirmed" in ul.split("</li>", 1)[0] else "Expected"
            parts = re.split(r'<li class="lineup__title[^"]*">\s*MAY NOT PLAY\s*</li>', ul)
            starters = re.findall(r'<li class="lineup__player[^"]*"[^>]*>.*?<a title="([^"]+)"', parts[0], re.S)
            outs = {}
            if len(parts) > 1:
                for name, tag in re.findall(r'<a title="([^"]+)"[^>]*>.*?</a>\s*<span class="lineup__inj">([^<]+)</span>',
                                            parts[1], re.S):
                    outs[html.unescape(name)] = tag.strip()
            out[abbr] = {"status": status, "starters": [html.unescape(s) for s in starters[:5]], "out": outs,
                         "out_names": sorted(n for n, t in outs.items() if classify.norm_status(t) == "OUT"),
                         "time": tm.group(1).strip() if tm else ""}
    return out


def _rw_team(a: str) -> str:
    from .. import teams
    return teams.resolve(a) or a


class RotowireLineups(Source):
    TYPE = "rotowire_lineups"
    DEFAULT_CADENCE = 120.0
    URL = "https://www.rotowire.com/basketball/nba-lineups.php"

    def poll(self) -> list[dict]:
        st, body, _ = self.ctx.http.get(self.cfg.get("url", self.URL), timeout=30)
        snap = parse_rotowire_lineups(body.decode("utf-8", "replace"))
        if not snap and "lineup__abbr" not in body.decode("utf-8", "replace") and b"Starting lineups for" not in body:
            raise ValueError("lineups page parsed to nothing (layout change?)")
        day = self.ctx.now().astimezone(core.ET).date()
        h = core.sha(repr(sorted(snap.items())))
        if h != self.state.get("sha"):
            self.ctx.raw(self.id, "lineups.html", body)
        self.state["sha"] = h
        prev = self.state.get("snap")
        if self.state.get("day") != day.isoformat():
            prev = None              # a new slate: the page now shows another day's games
        out = lineup_diff(self, prev, snap, day, "RotoWire")
        if prev:
            for team, c in snap.items():
                p = prev.get(team)
                if not p:
                    continue
                for name, tag in c["out"].items():
                    old = p["out"].get(name)
                    if old == tag:
                        continue
                    s = classify.norm_status(tag)
                    out.append(self.item(f"{day:%Y%m%d}:{team}:{core.sha(name)[:8]}:{tag}",
                                         f"{name} ({team}) {tag}" + (f", was {old}" if old else ""),
                                         excerpt=f"RotoWire lineups: {name} tagged {tag}", url=self.URL,
                                         published=None, status=s,
                                         player_hint={"name": name, "team": team}, team_hint=[team],
                                         extra={"prev_status": classify.norm_status(old), "rw_tag": tag}))
                for name, old in p["out"].items():
                    if name not in c["out"] and name in c["starters"]:
                        out.append(self.item(f"{day:%Y%m%d}:{team}:{core.sha(name)[:8]}:cleared",
                                             f"{name} ({team}) cleared, in projected lineup (was {old})",
                                             url=self.URL, published=None, status="AVAILABLE",
                                             player_hint={"name": name, "team": team}, team_hint=[team],
                                             extra={"prev_status": classify.norm_status(old)}))
        self.state["snap"] = snap
        self.state["day"] = day.isoformat()
        return out
