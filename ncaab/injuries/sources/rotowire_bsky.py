"""RotoWire College Basketball player-news headlines as posted on Bluesky (public AppView, no login; uncached, createdAt = publish time).
EVENT source: one post = one revision ("Name: Questionable vs. MSU"). Headline + link only (the post carries no blurb). The post has no team: the
player is resolved by full name across all current ESPN rosters, unique matches only."""
from __future__ import annotations
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime

from .. import store
from ..vocab import classify

SOURCE = "rotowire_bsky"
ACCOUNTS = ["rotowirecbb.bsky.social"]
API = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"


def feed(actor: str, limit: int = 50, cursor: str | None = None, ua: str = "Mozilla/5.0 (compatible; momento-research; polite)") -> tuple[bytes, dict]:
    q = {"actor": actor, "limit": limit, "filter": "posts_no_replies"}
    if cursor:
        q["cursor"] = cursor
    with urllib.request.urlopen(urllib.request.Request(f"{API}?{urllib.parse.urlencode(q)}", headers={"User-Agent": ua}), timeout=30) as r:
        body = r.read()
    return body, json.loads(body)


def parse_post(text: str) -> tuple[str, str, str | None] | None:
    """'Isaac Asuma: Questionable vs. MSU   More Details 👉 https://...' -> (name, headline, link)."""
    t = text.split("More Details")[0].strip()
    link = re.search(r"https?://\S+", text)
    if ":" not in t:
        return None
    name, head = t.split(":", 1)
    if len(name) > 40 or len(name.split()) > 5:
        return None
    return name.strip(), head.strip(), link.group(0) if link else None


def to_ns(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1e9)


def ingest(con, resolver, d: dict, fetch_ts_ns: int, fetch_id: int | None, backfill: int = 0) -> dict:
    new = skipped = unmapped = 0
    for f in d.get("feed", []):
        p = f["post"]
        rec = p["record"]
        pp = parse_post(rec.get("text", ""))
        if not pp:
            continue
        name, head, link = pp
        status, kind = classify(head)
        if kind == "other" and status == "UNKNOWN":
            skipped += 1                      # box-score recap etc.
            continue
        pub = to_ns(rec["createdAt"])
        hit = resolver.global_full(name)
        tid, aid = hit if hit else (None, None)
        unmapped += hit is None
        # receive time: live = our fetch time (never earlier than publish); backfill = publish time (PIT proxy)
        rts = pub if backfill else max(fetch_ts_ns, pub)
        if store.add_revision(con, source=SOURCE, skey=p["uri"], athlete_id=aid, team_id=tid, name=name, status=status, detail=kind, text=head, link=link,
                              publish_ts_ns=pub, receive_ts_ns=rts, fetch_id=fetch_id, backfill=backfill):
            new += 1
    con.commit()
    return dict(new_revisions=new, skipped_non_status=skipped, unmapped=unmapped)
