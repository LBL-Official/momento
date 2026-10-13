"""Sporting News NBA betting previews (https://www.sportingnews.com/us/betting/news/...).

Listing: the Google-news sitemap https://www.sportingnews.com/us/news-sitemap.xml (one GET, ~25 KB, the last ~48 h of
all sports with news:title and publication time). robots.txt allows it and the article pages for `User-agent: *`.

Per-game previews (2025-26, named writer, e.g. Alex Payton):

    /us/betting/news/thunder-vs-timberwolves-prediction-odds-best-bets-jan-29/<id>
    /us/betting/news/knicks-vs-clippers-prediction-odds-picks-monday-night-basketball-preview/<id>
    /us/betting/news/spurs-vs-knicks-odds-nba-finals-game-5-best-bets-promos-picks/<id>

The free body states the bet as "Pick: Oklahoma City Thunder -7.5 (-103)" / "Best Bet: New York Knicks -2.5 (-106)";
it is read with common.analyse (a "Player Prop to Watch" is skipped by the parser). Slugs name the date ("jan-29")
or none (then the preview must be published in the 36 h before tip). DFS / prop / parlay / promo-only / futures
articles are skipped; multi-sport daily best-bets roundups are not fetched.
"""
from __future__ import annotations

import re
import urllib.error

from . import common as C

SITE = "sportingnews"
NAME = "Sporting News"
SITEMAP = "https://www.sportingnews.com/us/news-sitemap.xml"
_WANT = re.compile(r"predict|pick|best-bet|odds", re.I)
_SKIP = re.compile(r"dfs|player-prop|props|parlay|sgp|pick-em|futures|win-total|betting-preview-20|promo-code|"
                   r"draft|mvp|awards|champion|schedule|channel|stream", re.I)


def candidates(xml: str, date, games) -> list[tuple[str, object]]:
    """News sitemap -> [(url, game)] per-game NBA previews for `date`."""
    out = []
    for e in C.listing(xml):
        url = e["url"].strip()
        if "/betting/news/" not in url and "/nba/" not in url:
            continue
        slug = url.rstrip("/").split("/")[-2] if re.search(r"/[0-9a-f]{20,}/?$", url) else url.rstrip("/").split("/")[-1]
        if "-vs-" not in slug or not _WANT.search(slug) or _SKIP.search(slug):
            continue
        g = C.game_for(slug, games) or C.game_for(e["title"] or "", games)
        if g and C.for_date(slug + " " + (e["title"] or ""), e["published"], g, date, hours=36):
            if (url, g) not in out:
                out.append((url, g))
    return out


def find(f, date, games):
    if not games:
        return []
    out = []
    for url, g in candidates(f.get(SITEMAP), date, games):
        try:
            a = C.analyse(f, g, SITE, url)
        except (urllib.error.URLError, TimeoutError):   # HTTPError (403/404/429...) is a URLError
            continue
        if a:
            out.append(a)
    return out
