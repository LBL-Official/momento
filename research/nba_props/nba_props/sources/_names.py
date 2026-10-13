"""Resolving a name an article / feed writes ("Mitchell", "T.Maxey", "Jose Alvarado (NYK)") to a player of one
game: the registry's full-name match first, then last name (+ first initial) among the two teams' players."""
from __future__ import annotations

import re

from .. import core


def in_game(ctx: core.Ctx, site: str, name: str, g: dict, site_pid=None) -> str:
    name = re.sub(r"\s*\([A-Z]{2,4}\)\s*", " ", name or "").strip()
    reg = ctx.reg
    teams = (g["away"], g["home"])
    for t in teams:
        pid = reg.match(name, t)
        if pid and reg.persons[pid].get("team") in teams:
            return _remember(reg, site, name, site_pid, pid)
    parts = [x for x in re.split(r"[\s.]+", name) if x]
    if parts:
        last = core.norm_name(parts[-1])
        first = core.norm_name(parts[0])[:1] if len(parts) > 1 else ""
        c = [pid for pid in reg.by_last.get(last, []) if reg.persons[pid].get("team") in teams
             and (not first or core.norm_name(reg.persons[pid]["first"])[:1] == first)]
        if len(c) == 1:
            return _remember(reg, site, name, site_pid, c[0])
    return reg.resolve(site, name, None, site_pid)


def _remember(reg, site, name, site_pid, pid) -> str:
    key = f"{site}:{site_pid}" if site_pid not in (None, "") else f"{site}:{core.norm_name(name)}"
    with reg.lock:
        reg.site_map[key] = f"nba:{pid}"
    return f"nba:{pid}"
