"""Query scope: which games count. Season + competition are mandatory; as_of restricts to games that tipped off
before the cutoff (pregame analysis of game G uses as_of = G.tip; a live game is excluded from "season before this
game" and included separately as "current game"). last_n limits to a player's / team's most recent n games inside
the scope."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field


@dataclass
class Scope:
    season: str
    stype: str
    as_of: dt.datetime | None = None       # UTC; games with tip < as_of
    exclude_gid: str | None = None
    team: str | None = None
    opp: str | None = None
    home: bool | None = None
    last_n: int | None = None
    date_from: str | None = None
    date_to: str | None = None
    gids: list[str] | None = None
    extra: dict = field(default_factory=dict)
    mode: str = "completed_game"           # point-in-time knowledge mode (see metrics/pit.py)

    def game_where(self, alias: str = "g") -> tuple[str, list]:
        from . import pit
        w = [f"{alias}.season = ?", f"{alias}.stype = ?", f"{alias}.final"]
        p: list = [self.season, self.stype]
        if self.as_of is not None:
            clause, nb = pit.game_clause(self.mode, alias)
            w.append(clause)
            p.extend([self.as_of] * nb)
        if self.exclude_gid:
            w.append(f"{alias}.gid <> ?")
            p.append(self.exclude_gid)
        if self.date_from:
            w.append(f"{alias}.date >= ?")
            p.append(dt.date.fromisoformat(self.date_from))
        if self.date_to:
            w.append(f"{alias}.date <= ?")
            p.append(dt.date.fromisoformat(self.date_to))
        if self.gids is not None:
            w.append(f"{alias}.gid IN (SELECT UNNEST(?::VARCHAR[]))")
            p.append(list(self.gids))
        return " AND ".join(w), p

    def key(self) -> str:
        return "|".join(str(x) for x in (self.season, self.stype, self.as_of, self.exclude_gid, self.team, self.opp, self.home,
                                         self.last_n, self.date_from, self.date_to, tuple(self.gids or []), self.mode))


def parse_as_of(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d
