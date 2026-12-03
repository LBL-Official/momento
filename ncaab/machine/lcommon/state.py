"""LiveState: the frozen, receipt-stamped game state every live method consumes (home perspective).

margin = home - away; possession +1 home / -1 away / 0 unknown. Time is NCAA time: period 1,2 = halves of 1200 s, 3+ = 300 s overtimes.
`receipt_ns` is when the LAST event in the state was received (PIT key); `pit_basis` says whether that is recorded or reconstructed.
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
import json

HALF_S = 1200.0
OT_S = 300.0
REG_S = 2400.0
FOUL_OUT = 5
POS_HOME, POS_AWAY, POS_UNKNOWN = 1, -1, 0


@dataclass
class LiveState:
    game_id: str
    home_id: str
    away_id: str
    period: int = 1
    clock_s: float = HALF_S                  # seconds left in the current period
    home: int = 0
    away: int = 0
    possession: int = POS_UNKNOWN
    arrow: int = 0                            # alternating-possession arrow holder (+1 home / -1 away / 0 unknown); flips on every use
    team_fouls: tuple = (0, 0)               # (home, away) in the current half (OT carries the 2nd-half count)
    player_fouls: dict = field(default_factory=dict)     # athlete_id -> personal fouls
    athlete_team: dict = field(default_factory=dict)     # athlete_id -> team_id
    dq: tuple = ()                            # athlete ids fouled out / ejected (cannot return)
    on_court: dict = field(default_factory=dict)         # team_id -> tuple(athlete ids) (best effort; unknown teams absent)
    poss_n: tuple = (0, 0)                    # closed possessions (home, away)
    poss_pts: tuple = (0, 0)                  # points on those possessions
    poss_seq: tuple = ()                      # closed possessions in order: ((side 0 home/1 away, points), ...)
    media_timeouts: int = 0                   # official TV timeouts seen so far
    stoppage: str = "LIVE"                    # LIVE | MEDIA_TIMEOUT | TEAM_TIMEOUT | END_PERIOD | FINAL
    event_seq: int = -1                       # seq of the last event included
    receipt_ns: int = 0
    pit_basis: str = "reconstructed"          # recorded | reconstructed

    # ---- derived
    @property
    def margin(self) -> int:
        return self.home - self.away

    @property
    def in_ot(self) -> bool:
        return self.period > 2

    @property
    def elapsed_s(self) -> float:
        if self.period <= 2:
            return (self.period - 1) * HALF_S + (HALF_S - self.clock_s)
        return REG_S + (self.period - 3) * OT_S + (OT_S - self.clock_s)

    @property
    def rem_reg_s(self) -> float:
        """Regulation seconds left (0 in overtime)."""
        return max(REG_S - self.elapsed_s, 0.0) if self.period <= 2 else 0.0

    @property
    def rem_period_s(self) -> float:
        return self.clock_s

    @property
    def is_final(self) -> bool:
        return self.stoppage == "FINAL"

    def canon(self) -> dict:
        d = asdict(self)
        d["player_fouls"] = {k: d["player_fouls"][k] for k in sorted(d["player_fouls"])}
        d["athlete_team"] = {k: d["athlete_team"][k] for k in sorted(d["athlete_team"])}
        d["on_court"] = {k: sorted(v) for k, v in sorted(d["on_court"].items())}
        d["dq"] = sorted(d["dq"])
        for k in ("team_fouls", "poss_n", "poss_pts"):
            d[k] = list(d[k])
        d["poss_seq"] = [list(x) for x in self.poss_seq]
        return d

    def to_json(self) -> str:
        return json.dumps(self.canon(), sort_keys=True, separators=(",", ":"))
