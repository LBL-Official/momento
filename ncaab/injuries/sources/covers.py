"""Covers.com college-basketball injuries page: ONE public HTML page listing every Division I team (365) with each player's status, body part,
status date and a one-line blurb. STATE source: each poll is the full set; we diff against the store (new listing, status change, removal -> CLEARED).
robots.txt allows it. Not an ESPN id source: players are mapped by (team, initial + last name) onto the ESPN roster."""
from __future__ import annotations
import html
import re
import urllib.request

from .. import store
from ..vocab import covers_status

SOURCE = "covers"
URL = "https://www.covers.com/sport/basketball/ncaab/injuries"
_ROW = re.compile(r"<tr>\s*<td>\s*<a href='([^']+)' class='player-link'[^>]*>\s*(.*?)\s*</a>\s*</td>\s*<td>(.*?)</td>\s*<td><b>(.*?)</b><br>\(\s*(.*?)\)</td>.*?injuryCopy\">\s*(.*?)\s*</div>", re.S)
_TEAM = re.compile(r'teamName">\s*<a[^>]*href="([^"]+)"[^>]*>\s*(.*?)<br><span>(.*?)</span>', re.S)


def parse(page: str) -> list[dict]:
    out = []
    for sec in page.split("<a id=")[1:]:
        m = _TEAM.search(sec)
        if not m:
            continue
        team, mascot = html.unescape(m.group(2).strip()), html.unescape(m.group(3).strip())
        for r in _ROW.finditer(sec):
            out.append(dict(team=team, mascot=mascot, link=r.group(1), name=re.sub(r"\s+", " ", html.unescape(r.group(2))).strip(), pos=r.group(3).strip(),
                            status_raw=html.unescape(r.group(4)).strip(), date_text=r.group(5).strip(),
                            blurb=re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", r.group(6)))).strip()))
    return out


def fetch(etag: str | None = None, ua: str = "Mozilla/5.0 (compatible; momento-research; polite)") -> tuple[int, bytes | None, str | None]:
    req = urllib.request.Request(URL, headers={"User-Agent": ua, "Accept-Encoding": "gzip", **({"If-None-Match": etag} if etag else {})})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            body = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                import gzip
                body = gzip.decompress(body)
            return r.status, body, r.headers.get("ETag")
    except urllib.error.HTTPError as e:
        if e.code == 304:
            return 304, None, etag
        raise


def ingest(con, resolver, body: bytes, fetch_ts_ns: int, fetch_id: int | None, backfill: int = 0, receive_ts_ns: int | None = None) -> dict:
    """Diff a full page against the newest stored revision per listing. `receive_ts_ns` overrides for Wayback backfill (capture time)."""
    rts = receive_ts_ns or fetch_ts_ns
    items = parse(body.decode("utf-8", "replace"))
    prev = store.latest_by_key(con, SOURCE)
    seen, new, cleared, unmapped = set(), 0, 0, 0
    for it in items:
        tid = resolver.team_id(it["team"], it["mascot"])
        aid = resolver.in_team(tid, it["name"]) if tid else None
        unmapped += aid is None
        st, detail = covers_status(it["status_raw"])
        skey = it["link"]
        seen.add(skey)
        if store.add_revision(con, source=SOURCE, skey=skey, athlete_id=aid, team_id=tid, name=it["name"], team_text=f'{it["team"]} {it["mascot"]}', status=st, detail=detail,
                              text=it["blurb"], link="https://www.covers.com" + it["link"], publish_ts_ns=None, receive_ts_ns=rts, fetch_id=fetch_id, backfill=backfill):
            new += 1
    for skey, r in prev.items():
        if skey not in seen and r["status"] != "CLEARED":
            if store.add_revision(con, source=SOURCE, skey=skey, athlete_id=r["athlete_id"], team_id=r["team_id"], name=r["name"], team_text=r["team_text"], status="CLEARED",
                                  detail="removed from listing", text="", receive_ts_ns=rts, fetch_id=fetch_id, backfill=backfill):
                cleared += 1
    con.commit()
    return dict(items=len(items), new_revisions=new, cleared=cleared, unmapped=unmapped)
