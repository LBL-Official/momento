"""Shared helpers for the independent SM V1 verification (spec §8). Does not import the supervisor's reconcile(); it recomputes everything from the store.

Real-game cases are FIXED game ids chosen on 2026-12-03 from the 2026-27 store; `assert_case` re-checks the property that made each game a case so a changed
store fails loudly instead of silently testing something else. DuckDB is opened read-only with memory_limit 2GB."""
from __future__ import annotations

import datetime as dt
import os
from pathlib import Path

import pytest

STORE = Path(os.environ.get("NCAAB_STRYKE_DATA", Path.home() / "MomentoArchive/ncaab/machine/v1"))
DB = STORE / "db" / "ncaab_stryke.duckdb"
SEASON = "2026-27"
needs_store = pytest.mark.skipif(not DB.exists(), reason=f"store not present: {DB}")

# case -> game id; test_case_properties re-checks the property that made it a case
CASES = {
    "overtime_3ot": "401921098",        # periods = 5 (three overtimes), final 118-115
    "overtime_2ot": "401919001",        # periods = 4, final 100-98
    "overtime_1ot": "401927398",        # periods = 3, final 72-70
    "low_half": "401920949",            # first-half total 37
    "foul_heavy": "401928388",          # 66 personal fouls, most in 2026-27
    "neutral": "401920982",             # neutral_site
    "no_media_2h": "401928796",         # no OfficialTVTimeOut in period 2
    "thin_starters": "401920765",       # box score lists < 10 starters, 35 DNP rows with null minutes
    "same_clock_media": "401920124",    # fouls/subs listed after the media timeout at the same clock
    "same_clock_ft": "401929282",       # made/missed free throws listed both before and after the media timeout at the same clock
}


def con():
    import duckdb
    c = duckdb.connect(str(DB), read_only=True)
    c.execute("SET memory_limit='2GB'")
    c.execute("SET threads=2")
    return c


def load(gid):
    from ncaab_machine import checkpoints as CP
    return CP.load_game(DB, gid)


def plays_of(gid):
    return load(gid)[1]


def synth_game(plays, gid="S1", home="H", away="A", tip=None, neutral=False):
    tip = tip or dt.datetime(2026, 12, 1, 0, 0, tzinfo=dt.timezone.utc)
    return {"gid": gid, "home": home, "away": away, "tip": tip, "neutral": neutral, "date_et": "2026-11-30", "game_class": "D1_VS_D1"}


class PB:
    """Synthetic play-by-play builder. Every row has the store's columns; scores are carried automatically."""
    def __init__(self, home="H", away="A", t0=1_800_000_000_000_000_000):
        self.rows, self.h, self.a, self.seq, self.home, self.away, self.t0 = [], 0, 0, 0, home, away, t0

    def add(self, typ, period, clock, team=None, athlete=None, text="", scoring=False, pts=0, wall_s=None, play_id=None, home_score=None, away_score=None):
        if scoring:
            if team == self.home:
                self.h += pts
            else:
                self.a += pts
        r = {"season": SEASON, "game_id": "S1", "seq": self.seq, "play_id": play_id or f"S1-{self.seq}", "period": period, "clock_seconds": clock, "type_text": typ,
             "text": text, "team_id": team, "athlete_id_1": athlete, "scoring": scoring, "score_value": pts if scoring else None,
             "home_score": self.h if home_score is None else home_score, "away_score": self.a if away_score is None else away_score,
             "wallclock_ns": self.t0 + int((wall_s if wall_s is not None else self.seq * 5) * 1e9)}
        self.seq += 1
        self.rows.append(r)
        return r
