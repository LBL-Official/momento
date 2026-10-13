"""One module per site. Each exposes SOURCE, NAME, KIND (dfs | book | exchange | picks), EVERY (minimum seconds
between two polls of that site) and fetch(ctx) -> {"lines": [line_rec...], "picks": [pick_rec...]}.

A site that has nothing returns empty lists; one that breaks raises and the run records the error for that
site only."""
import importlib

MODULES = ["prizepicks", "underdog", "sleeper", "dabble", "fanduel", "pinnacle", "actionnet", "kalshi", "polymarket", "an_picks", "articles"]


def load():
    out = []
    for m in MODULES:
        out.append(importlib.import_module(f"{__name__}.{m}"))
    return out
