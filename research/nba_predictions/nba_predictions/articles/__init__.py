"""Pregame prediction / preview articles: one module per site, each exposing

    SITE   site id (article picks use source = f"{SITE}.art")
    NAME   display name
    find(fetcher, date, games) -> [article record]   (see articles/common.py for the record)

A site lists its NBA preview / prediction articles (sitemap, RSS, listing page or JSON API), keeps the ones
about a game on `date`, fetches each once and parses metadata + picks with common.analyse(). A site that raises
is recorded as failed for that run; the others still run. Paywalled / login / bot-walled pages are skipped.
"""
from __future__ import annotations

import importlib
import time
import traceback

SITES = [
    "covers", "oddsshark", "pickswise", "docsports", "actionnet", "cbs", "si", "yahoo", "fanduel", "dimers",
    "bettingpros", "sportingnews", "picksandparlays", "pickdawgz", "thelines", "nbcsports",
    "wagertalk", "sportschatplace", "winnerswhiners", "vsin", "sbr",
    # sportsbookwire.py exists but is not registered: the site answers automated clients with a 402
    # "Access Restricted" page (it only works with a browser UA), which counts as a bot wall here
]


def load(only: set[str] | None = None):
    out = []
    for s in SITES:
        if only and s not in only:
            continue
        try:
            out.append(importlib.import_module(f"{__name__}.{s}"))
        except ModuleNotFoundError as e:
            if e.name != f"{__name__}.{s}":
                raise
    return out


def run(f, date, games, only: set[str] | None = None) -> tuple[list[dict], list[dict]]:
    """Every site for one slate -> (articles, per-site status)."""
    arts, status = [], []
    ids = {g.event_id for g in games}
    for m in load(only):
        t0 = time.monotonic()
        st = {"site": m.SITE, "name": getattr(m, "NAME", m.SITE), "date": date.isoformat()}
        try:
            got = [a for a in m.find(f, date, games) if a and a["event_id"] in ids]
            seen, uniq = set(), []
            for a in got:
                k = (a["url"], a["event_id"])
                if k not in seen:
                    seen.add(k)
                    uniq.append(a)
            arts += uniq
            st.update(ok=True, articles=len(uniq), picks=sum(len(a["picks"]) for a in uniq),
                      games=len({a["event_id"] for a in uniq}), authors=len({a["author"] for a in uniq if a["author"]}))
        except Exception as e:  # noqa: BLE001 - one broken site must not stop the others
            st.update(ok=False, articles=0, picks=0, error=f"{type(e).__name__}: {e}"[:300],
                      trace=traceback.format_exc(limit=3)[-800:])
        st["ms"] = int((time.monotonic() - t0) * 1000)
        status.append(st)
        print(f"    articles {m.SITE:12s} {'ok ' if st['ok'] else 'ERR'} {st['articles']:3d} art {st['picks']:3d} picks"
              f"{'' if st['ok'] else '  ' + st['error']}", flush=True)
    return arts, status
