"""Bridge to ncaab/machine/availability/signals.py. Read-only.

    from ncaab.injuries.hook import p_plays_from_listing, STATUS_TABLE
    p = p_plays_from_listing(athlete_id, tip_ns)       # None = no listing before tip (caller keeps its participation-only M1 probability)

STATUS_TABLE (status -> P(plays)) is loaded from status_table.json (calibrated on 2026-27 only). To wire it in, signals.py can do
`from ncaab.injuries.hook import STATUS_TABLE` (same shape as its own empty STATUS_TABLE). A listing is used only if received STRICTLY before tip."""
from __future__ import annotations
import json
from pathlib import Path

from . import store

_T = json.loads((Path(__file__).with_name("status_table.json")).read_text())
STATUS_TABLE: dict[str, float] = {k: v for k, v in _T["table"].items() if v is not None}


def status_to_p_plays(status: str | None) -> float | None:
    return STATUS_TABLE.get((status or "").lower())


def p_plays_from_listing(athlete_id: str, tip_ns: int, db=None, max_age_h: float = 72.0, con=None) -> float | None:
    con = con or store.connect(db, read_only=True)
    r = store.status_asof(con, athlete_id, tip_ns, max_age_h)
    return None if r is None else status_to_p_plays(r["status"])
