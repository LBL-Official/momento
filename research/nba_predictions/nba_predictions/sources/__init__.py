"""Source registry. Each module exposes SOURCE (id), NAME, KIND_HINT and fetch(fetcher, date, games) -> [pick].

A source that raises is recorded as failed for that run; the others still run.
"""
from __future__ import annotations

import importlib

MODULES = [
    "espn", "actionnet", "actionnet_experts",  # market + public splits; Action Network named experts
    "covers", "scoresandodds", "teamrankings",  # consensus / model
    "cbs", "pickswise", "dimers",               # experts / model
    "dratings", "oddsshark", "docsports", "oddstrader",
    "polymarket", "kalshi",                    # exchanges
    "articles",                                # prediction articles, every site (articles/)
]


def load():
    out = []
    for m in MODULES:
        try:
            out.append(importlib.import_module(f"{__name__}.{m}"))
        except ModuleNotFoundError as e:
            if e.name != f"{__name__}.{m}":
                raise
    return out
