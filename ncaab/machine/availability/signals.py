"""Hook for a LISTING source (ESPN injuries, team/conference announcements, news) once one exists for college. Today there is none:
`status_to_p_plays` returns None for every status so no listing ever changes a probability. Mirror of the NBA status table slot
(docs/v1/release/INJURY_PPLAYS_*): fill the table from 2026-27 listing-vs-participation outcomes only, point-in-time (receive_ts_ns < tip)."""
from __future__ import annotations

STATUS_TABLE: dict[str, float] = {}      # status -> P(plays); EMPTY by design (no college listing data to calibrate on)


def status_to_p_plays(status: str | None) -> float | None:
    return STATUS_TABLE.get((status or "").lower())
