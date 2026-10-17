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
    quality: str | None = None             # data-quality requirement (QUALITY_LEVELS); None = unspecified (box-score metrics), "none" = explicit research override

    def require(self, level: str) -> "Scope":
        """This scope with at least `level` data-quality eligibility (shots < lineups < possessions). An explicit
        quality='none' (research override) is kept; otherwise the stricter of the two levels wins."""
        from dataclasses import replace
        if self.quality == "none":
            return self
        cur = QUALITY_ORDER.get(self.quality or "", 0)
        return self if cur >= QUALITY_ORDER[level] else replace(self, quality=level)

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
        if self.quality and self.quality != "none" and quality_table_present():
            w.append(f"NOT EXISTS (SELECT 1 FROM game_quality gq WHERE gq.gid = {alias}.gid AND ({QUALITY_FAIL[self.quality]}))")
        return " AND ".join(w), p

    def key(self) -> str:
        return "|".join(str(x) for x in (self.season, self.stype, self.as_of, self.exclude_gid, self.team, self.opp, self.home,
                                         self.last_n, self.date_from, self.date_to, tuple(self.gids or []), self.mode, self.quality))


# Data-quality eligibility (readiness.reconstruction writes game_quality). A game FAILS a level when the listed
# invariants do not hold; games never audited (no row) pass and are counted as `not_audited` in the coverage report.
#   shots        the event stream's scoring reconciles with the box (a mismatch means scoring events are missing, which
#                biases make rates and shot counts)                                      -> shot make / zone / geometry
#   lineups      shots + exactly five per side, no duplicate player, no inactive player on court -> on-court shares, usage
#   possessions  lineups + monotonic clock + no possession opened by its own offensive rebound -> possession, origin,
#                stint, lineup-interaction features
QUALITY_ORDER = {"": 0, "shots": 1, "lineups": 2, "possessions": 3}
QUALITY_FAIL = {
    "shots": "NOT gq.final_score_match",
    "lineups": "NOT gq.final_score_match OR NOT gq.five_per_side OR NOT gq.no_duplicate_player OR NOT gq.inactive_never_on_court",
    "possessions": "NOT gq.final_score_match OR NOT gq.five_per_side OR NOT gq.no_duplicate_player OR NOT gq.inactive_never_on_court OR NOT gq.clock_monotonic OR NOT gq.oreb_not_double_counted",
}
_QT: dict = {"checked": None}


def quality_table_present() -> bool:
    """Whether the game_quality audit table exists in the current store (cached per connection path)."""
    from ..store import db
    from .. import config
    key = str(config.DB_PATH)
    if _QT.get("path") != key or _QT.get("checked") is None:
        try:
            _QT["checked"] = bool(db.q("SELECT count(*) n FROM information_schema.tables WHERE table_name = 'game_quality'")[0]["n"])
        except Exception:  # noqa: BLE001
            _QT["checked"] = False
        _QT["path"] = key
    return bool(_QT["checked"])


def parse_as_of(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d
