"""Social sources: Bluesky reporter accounts (public AppView, no auth) and an X / Twitter stub.

Bluesky: every reporter in sources.json "reporters" with platform "bluesky" and enabled is polled with
app.bsky.feed.getAuthorFeed (posts, no replies, no reposts) on its tier's cadence ("bluesky.tier_cadence_s").
A post is kept when it names a player or a team, or classifies as non-general news, or the reporter is tier 1.
published_at is the post's createdAt; for a mirror account (kind "mirror") that is when the mirror reposted the X post.

X: disabled unless an API bearer token is configured (env X_BEARER_TOKEN, or the file named by "token_file").
The poll is written against the v2 user-timeline endpoint but has never run against the live API.
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import os
import time
import urllib.parse
from pathlib import Path

from .. import core, net
from .base import Source

BSKY = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"


class Bluesky(Source):
    TYPE = "bluesky"
    DEFAULT_CADENCE = 15.0      # the runner's tick for this source; each account has its own tier cadence

    def accounts(self) -> list[dict]:
        return [r for r in self.ctx.reporters if r.get("platform") == "bluesky" and r.get("enabled", True)]

    def poll(self) -> list[dict]:
        cad = {int(k): float(v) for k, v in self.cfg.get("tier_cadence_s", {"1": 45, "2": 90, "3": 180}).items()}
        last = self.state.setdefault("last_poll", {})
        now = time.time()
        due = [r for r in self.accounts() if now - last.get(r["handle"], 0) >= cad.get(int(r.get("tier", 3)), 180)]
        out, errors, fails = [], {}, []
        with cf.ThreadPoolExecutor(int(self.cfg.get("workers", 4))) as ex:
            futs = {ex.submit(self._one, r): r for r in due}
            for f in cf.as_completed(futs):
                r = futs[f]
                try:
                    out += f.result()
                    last[r["handle"]] = now
                except Exception as e:  # noqa: BLE001 - one account failing must not stop the rest
                    errors[r["handle"]] = f"{type(e).__name__}: {e}"[:200]
                    if net.is_network_error(e):
                        fails.append(e)
                    last[r["handle"]] = now
        self.state["errors"] = errors
        self.state["accounts"] = len(self.accounts())
        if due and len(fails) == len(due):    # every account failed on the network: let the runner's watchdog see it
            raise fails[-1]
        return out

    def _one(self, r: dict) -> list[dict]:
        h = r["handle"]
        first = h not in self.state.setdefault("seen", {})
        self.state["seen"].setdefault(h, [])
        fresh = dt.timedelta(minutes=float(self.cfg.get("fresh_min", 120)))
        now = self.ctx.now()
        out = []
        for f in self._feed(h, first):
            if f.get("reason"):           # a repost: the original author's own feed carries it
                continue
            p = f["post"]
            rec = p.get("record", {})
            if p.get("author", {}).get("handle", h) != h and not r.get("allow_others"):
                continue
            uri = p["uri"]
            if self.seen(h, uri, keep=300):
                continue
            created = core.parse_time(rec.get("createdAt"))
            indexed = core.parse_time(p.get("indexedAt"))
            if first and not (created and now - created < fresh):
                continue
            text = rec.get("text", "")
            emb = (p.get("embed") or {})
            ext = (emb.get("external") or (emb.get("media") or {}).get("external") or {})
            quoted = ((emb.get("record") or {}).get("value") or {}).get("text") or ""
            excerpt = text if not ext else f"{text} [{ext.get('title', '')}]"
            if quoted:
                excerpt += f" (quoting: {quoted})"
            self.ctx.raw(self.id, f"{h}.jsonl", (core.json_dumps(p) + "\n").encode())
            rkey = uri.rsplit("/", 1)[-1]
            out.append(self.item(f"{h}:{rkey}", text.split("\n", 1)[0] or ext.get("title", ""), excerpt=excerpt,
                                 url=f"https://bsky.app/profile/{h}/post/{rkey}", published=created,
                                 author=r.get("name", h), tier=int(r.get("tier", 3)),
                                 team_hint=list(r.get("teams", [])), text_for_match=f"{text} {quoted} {ext.get('title', '')}",
                                 keep_rule="social",
                                 extra={"handle": h, "kind": r.get("kind", "reporter"), "indexed_at": core.iso(indexed),
                                        **({"backfill": True} if first else {}),
                                        "link": ext.get("uri")}))
        self.state.setdefault("last_ok", {})[h] = core.iso(now)
        return out

    def _feed(self, h: str, first: bool) -> list[dict]:
        """Newest posts, paged back with the cursor until a page reaches a post we already have or a post older
        than this account's last successful poll (minus 10 min of slack). After a sleep / outage that recovers
        everything posted meanwhile; a normal poll stops after one page. A first-ever poll never pages."""
        last_ok = core.parse_time(self.state.get("last_ok", {}).get(h))
        seen = set(self.state["seen"].get(h, []))
        feed, cursor = [], None
        for _ in range(1 if first else int(self.cfg.get("max_pages", 8))):
            q = {"actor": h, "limit": 25, "filter": "posts_no_replies", **({"cursor": cursor} if cursor else {})}
            d = self.ctx.http.json(f"{BSKY}?{urllib.parse.urlencode(q)}", timeout=15)
            page = d.get("feed", [])
            feed += page
            cursor = d.get("cursor")
            times = [core.parse_time(f["post"].get("record", {}).get("createdAt")) for f in page]
            times = [t for t in times if t]
            if (not page or not cursor or any(f["post"]["uri"] in seen for f in page)
                    or last_ok is None or (times and min(times) < last_ok - dt.timedelta(minutes=10))):
                break
        return feed


class XTwitter(Source):
    """Drop-in X source for later. Disabled without a bearer token; never scrapes x.com."""
    TYPE = "x"
    DEFAULT_CADENCE = 60.0
    API = "https://api.twitter.com/2"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        tok = os.environ.get("X_BEARER_TOKEN")
        tf = self.cfg.get("token_file")
        if not tok and tf and Path(os.path.expanduser(tf)).exists():
            tok = Path(os.path.expanduser(tf)).read_text().strip()
        self.token = tok
        if not tok:
            self.disabled_reason = "no X API bearer token (set X_BEARER_TOKEN or token_file)"

    def poll(self) -> list[dict]:
        if not self.token:
            return []
        hdr = {"Authorization": f"Bearer {self.token}"}
        out = []
        ids = self.state.setdefault("user_ids", {})
        for r in [r for r in self.ctx.reporters if r.get("platform") == "x" and r.get("enabled", True)]:
            h = r["handle"].lstrip("@")
            if h not in ids:
                ids[h] = self.ctx.http.json(f"{self.API}/users/by/username/{h}", hdr)["data"]["id"]
            q = urllib.parse.urlencode({"max_results": 10, "exclude": "retweets,replies", "tweet.fields": "created_at",
                                        **({"since_id": self.state.get("since", {}).get(h)} if self.state.get("since", {}).get(h) else {})})
            d = self.ctx.http.json(f"{self.API}/users/{ids[h]}/tweets?{q}", hdr)
            for t in d.get("data", []):
                self.state.setdefault("since", {})[h] = max(t["id"], self.state["since"].get(h, "0"), key=int)
                out.append(self.item(f"{h}:{t['id']}", t["text"].split("\n", 1)[0], excerpt=t["text"],
                                     url=f"https://x.com/{h}/status/{t['id']}", published=core.parse_time(t.get("created_at")),
                                     author=r.get("name", h), tier=int(r.get("tier", 3)), team_hint=list(r.get("teams", [])),
                                     text_for_match=t["text"], keep_rule="social", extra={"handle": h, "kind": "x"}))
        return out


def keep_social(item: dict) -> bool:
    """Beat writers post plenty that is not news: keep a post when it is about someone or is news-shaped."""
    if item.get("players"):
        return True
    if item.get("category") not in (None, "general"):
        return bool(item.get("teams")) or item.get("tier", 3) <= 1
    return item.get("tier", 3) <= 1 and bool(item.get("teams"))

