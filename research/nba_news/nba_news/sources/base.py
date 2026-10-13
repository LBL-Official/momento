"""The pluggable source interface.

A source is configured by one entry in sources.json ("sources": {id: {...}}) and implemented by a class registered
under its "type". The runner calls poll() whenever cadence_s has elapsed; poll() returns new items (dicts with the
core.py item fields it knows; the runner fills in id prefix, first_seen, player / team / game resolution, category
when missing). Persistent memory (seen ids, the previous snapshot for diff sources) lives in self.state, which the
runner saves to DATA/state/<id>.json after every successful poll, so a restart neither floods nor forgets.

To add a source: subclass Source, set TYPE, implement poll(), import the module in sources/__init__.py, add an
entry to sources.json. A source that cannot run (no key, robots disallow) sets self.disabled_reason.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Callable

from .. import core

REGISTRY: dict[str, type["Source"]] = {}


@dataclass
class Ctx:
    http: core.Http
    players: object                       # players.Index
    games: Callable[[], list[dict]]       # today's + tomorrow's slate (run.Slate.games)
    raw: Callable[[str, str, bytes], None]  # raw(source_id, name, body): append-only raw archive
    reporters: list[dict] = field(default_factory=list)
    now: Callable[[], dt.datetime] = core.now_utc


class Source:
    TYPE = ""
    DEFAULT_CADENCE = 300.0

    def __init__(self, sid: str, cfg: dict, ctx: Ctx, state: dict):
        self.id = sid
        self.cfg = cfg
        self.ctx = ctx
        self.state = state
        self.cadence_s = float(cfg.get("cadence_s", self.DEFAULT_CADENCE))
        self.tier = int(cfg.get("tier", 3))
        self.author = cfg.get("author", sid)
        self.disabled_reason: str | None = None

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        if cls.TYPE:
            REGISTRY[cls.TYPE] = cls

    def poll(self) -> list[dict]:
        raise NotImplementedError

    # helpers -----------------------------------------------------------------
    def item(self, native_id: str, headline: str, *, excerpt: str = "", url: str | None = None,
             published: dt.datetime | None = None, author: str | None = None, tier: int | None = None, **kw) -> dict:
        return {"id": f"{self.id}:{native_id}", "source": self.id, "author": author or self.author,
                "tier": self.tier if tier is None else tier, "url": url, "published_at": core.iso(published),
                "headline": core.clip(headline, 200), "excerpt": core.clip(excerpt, 300), **kw}

    def seen(self, key: str, native_id: str, keep: int = 500) -> bool:
        """True if native_id was already emitted under key; records it otherwise."""
        lst = self.state.setdefault("seen", {}).setdefault(key, [])
        if native_id in lst:
            return True
        lst.append(native_id)
        del lst[:-keep]
        return False
