"""Point-in-time knowledge rules (Phase II historical expansion).

A cutoff T and a replay integrity mode define which stored observations are eligible:
    completed_game   games whose last event wallclock (final_at; tip when the feed has no wallclocks) is before T and
                     that are final in the store (the default everywhere); "a completed historical game is training
                     evidence after a defensible finalization cutoff" — the game is assumed known the moment it ended.
                     A game still in progress at T is NOT eligible (same-day pregame cutoffs). NOT a certified
                     publication-time claim.
    strict           games whose finalization time is known (final_at = last event wallclock from the feed) and
                     final_at + FINAL_BUFFER <= T; games without final_at are EXCLUDED (availability unknown).
    reconstructed_intragame   as strict for completed games, plus events of the in-progress game with wallclock
                     (timeActual) + LATENCY <= T; labelled reconstructed, never certified.
    retrospective    no cutoff on data (modern corrected data, modern bundle) — diagnostic only, labelled.
Every answer carries the mode, the max eligible observation time and the assumptions.
"""
from __future__ import annotations

import datetime as dt

FINAL_BUFFER = dt.timedelta(minutes=30)     # after the last event's wallclock the final box is assumed published
LATENCY = dt.timedelta(seconds=45)          # documented live-feed delay assumption for reconstructed intragame replay
MODES = ("completed_game", "strict", "reconstructed_intragame", "retrospective")


def game_clause(mode: str, alias: str = "g") -> tuple[str, int]:
    """SQL fragment restricting games by cutoff parameter ? (one bind) for the mode; returns (sql, n_binds)."""
    if mode in ("strict", "reconstructed_intragame"):
        return f"({alias}.final_at IS NOT NULL AND {alias}.final_at + INTERVAL {int(FINAL_BUFFER.total_seconds())} SECOND <= ?)", 1
    if mode == "retrospective":
        return "TRUE", 0
    return f"coalesce({alias}.final_at, {alias}.tip) < ?", 1


def describe(mode: str, cutoff: dt.datetime | None) -> dict:
    return {"mode": mode, "cutoff": cutoff.isoformat() if cutoff else None,
            "assumptions": {"completed_game": "a game is eligible once its last event wallclock (tip when unknown) is before the cutoff and it is final in the store; games in progress at the cutoff are excluded",
                             "strict": f"a game is eligible once its last event wallclock + {int(FINAL_BUFFER.total_seconds() // 60)} min <= cutoff; games without a wallclock are excluded",
                             "reconstructed_intragame": f"in-progress events eligible when wallclock + {int(LATENCY.total_seconds())} s <= cutoff (documented latency), never certified",
                             "retrospective": "no cutoff; modern corrected data and a modern bundle; diagnostic only"}[mode],
            "certified_zero_leakage": False,
            "limitation": "publication logs for historical feeds do not exist; eligibility is derived from event wallclocks in the archived feeds"}
