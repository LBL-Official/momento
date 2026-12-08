"""Query scope for the NCAAB feature engine (fork of the NBA metrics.scope): which games count.

Season is mandatory; as_of restricts to games whose knowledge time (final_at: the PIT-known time recorded for the row,
else end-of-game wallclock + delay) is before the cutoff, so a pregame analysis of game G uses as_of = G.tip.
Quality eligibility (game_quality) quarantines games whose reconstructed floor is not five-a-side, etc.
There is one competition type in this store (D-I men's regular season + postseason as ESPN lists it), stype='regular'.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field, replace

QUALITY_ORDER = {"": 0, "shots": 1, "lineups": 2, "possessions": 3}
QUALITY_FAIL = {
    "shots": "NOT gq.final_score_match",
    "lineups": "NOT gq.final_score_match OR NOT gq.five_per_side OR NOT gq.no_duplicate_player OR NOT gq.inactive_never_on_court",
    "possessions": "NOT gq.final_score_match OR NOT gq.five_per_side OR NOT gq.no_duplicate_player OR NOT gq.inactive_never_on_court OR NOT gq.clock_monotonic OR NOT gq.oreb_not_double_counted",
}


@dataclass
class Scope:
    season: str
    stype: str = "regular"
    as_of: dt.datetime | None = None
    exclude_gid: str | None = None
    team: str | None = None
    opp: str | None = None
    home: bool | None = None
    last_n: int | None = None
    date_from: str | None = None
    date_to: str | None = None
    gids: list[str] | None = None
    extra: dict = field(default_factory=dict)
    mode: str = "completed_game"
    quality: str | None = None

    def require(self, level: str) -> "Scope":
        if self.quality == "none":
            return self
        cur = QUALITY_ORDER.get(self.quality or "", 0)
        return self if cur >= QUALITY_ORDER[level] else replace(self, quality=level)

    def game_where(self, alias: str = "g") -> tuple[str, list]:
        w = [f"{alias}.season = ?", f"{alias}.final"]
        p: list = [self.season]
        if self.as_of is not None:
            w.append(f"coalesce({alias}.final_at, {alias}.tip) < ?")
            p.append(self.as_of.astimezone(dt.timezone.utc).replace(tzinfo=None) if self.as_of.tzinfo else self.as_of)
        if self.exclude_gid:
            w.append(f"{alias}.gid <> ?"); p.append(self.exclude_gid)
        if self.date_from:
            w.append(f"{alias}.date >= ?"); p.append(dt.date.fromisoformat(self.date_from))
        if self.date_to:
            w.append(f"{alias}.date <= ?"); p.append(dt.date.fromisoformat(self.date_to))
        if self.gids is not None:
            w.append(f"{alias}.gid IN (SELECT UNNEST(?::VARCHAR[]))"); p.append(list(self.gids))
        if self.quality and self.quality != "none":
            w.append(f"NOT EXISTS (SELECT 1 FROM game_quality gq WHERE gq.gid = {alias}.gid AND ({QUALITY_FAIL[self.quality]}))")
        return " AND ".join(w), p

    def key(self) -> str:
        return "|".join(str(x) for x in (self.season, self.stype, self.as_of, self.exclude_gid, self.team, self.opp, self.home, self.last_n,
                                         self.date_from, self.date_to, tuple(self.gids or []), self.mode, self.quality))


def parse_as_of(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d
