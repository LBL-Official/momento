"""Prediction / preview articles from every site in nba_predictions.articles (metadata + short excerpt + picks).

The article records go to DATA/articles.jsonl (append-only; latest.json shows the latest capture per URL and game)
and the per-site status to DATA/article_runs.jsonl. The picks parsed from them are returned like any source's
(source = "<site>.art", kind = expert, author = the byline) so those authors are graded and benchmarked.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import time

from .. import articles as A
from .. import core

SOURCE = "articles"
NAME = "Prediction articles (all sites)"


def _append(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        for r in rows:
            fh.write(json.dumps(r, separators=(",", ":")) + "\n")


# listings are always fetched fresh; an article page fetched in the last CACHE_TTL is read from the cache, so the
# 30-minute article job costs ~1 listing request per site plus only the articles that are new
LISTING = re.compile(r"sitemap|news-current\.xml|/rss/?$|/feed/?$|free-picks/nba/?(\?|$)|oddsshark\.com/nba/picks")
CACHE_TTL = 2 * 3600


class CachedFetcher:
    """Wraps core.Fetcher for the article sites: article pages are cached for CACHE_TTL seconds
    (DATA/article_cache/), listings never. Everything else is the wrapped fetcher's."""

    def __init__(self, f, now: float | None = None):
        self.f = f
        self.now = now or time.time()
        self.dir = core.DATA / "article_cache"
        self.hits = 0

    def __getattr__(self, k):
        return getattr(self.f, k)

    def get(self, url: str, headers: dict | None = None, timeout: float | None = None) -> str:
        if LISTING.search(url):
            return self.f.get(url, headers, timeout)
        p = self.dir / (hashlib.sha1(url.encode()).hexdigest() + ".gz")
        if p.exists() and self.now - p.stat().st_mtime < CACHE_TTL:
            self.hits += 1
            return gzip.decompress(p.read_bytes()).decode("utf-8", "replace")
        body = self.f.get(url, headers, timeout)
        self.dir.mkdir(parents=True, exist_ok=True)
        p.write_bytes(gzip.compress(body.encode("utf-8")))
        return body

    def json(self, url: str, headers: dict | None = None):
        return json.loads(self.get(url, {"Accept": "application/json", **(headers or {})}))


def fetch(f, date, games):
    only = set(os.environ["NBA_ARTICLE_SITES"].split(",")) if os.environ.get("NBA_ARTICLE_SITES") else None
    arts, status = A.run(CachedFetcher(f), date, games, only)
    _append(core.DATA / "articles.jsonl", arts)
    _append(core.DATA / "article_runs.jsonl", [{"at": core.now_utc().isoformat(timespec="seconds"), **s} for s in status])
    return [p for a in arts for p in a["picks"]]
