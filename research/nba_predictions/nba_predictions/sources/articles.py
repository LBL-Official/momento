"""Prediction / preview articles from every site in nba_predictions.articles (metadata + short excerpt + picks).

The article records go to DATA/articles.jsonl (append-only; latest.json shows the latest capture per URL and game)
and the per-site status to DATA/article_runs.jsonl. The picks parsed from them are returned like any source's
(source = "<site>.art", kind = expert, author = the byline) so those authors are graded and benchmarked.
"""
from __future__ import annotations

import json
import os

from .. import articles as A
from .. import core

SOURCE = "articles"
NAME = "Prediction articles (all sites)"


def _append(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        for r in rows:
            fh.write(json.dumps(r, separators=(",", ":")) + "\n")


def fetch(f, date, games):
    only = set(os.environ["NBA_ARTICLE_SITES"].split(",")) if os.environ.get("NBA_ARTICLE_SITES") else None
    arts, status = A.run(f, date, games, only)
    _append(core.DATA / "articles.jsonl", arts)
    _append(core.DATA / "article_runs.jsonl", [{"at": core.now_utc().isoformat(timespec="seconds"), **s} for s in status])
    return [p for a in arts for p in a["picks"]]
