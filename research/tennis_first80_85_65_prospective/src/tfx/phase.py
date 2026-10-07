"""In-play phase of a match from the captured Kalshi ``live_data`` polls.

Why this exists: Kalshi's ``occurrence_datetime`` is NOT a usable start time (in a 16-match calibration sample
several matches had their last trade before the stated time; ITF matches traded for hours before it). The gate for
"in play" is therefore the live feed's own status, recorded verbatim on the tape (``rest`` stream, HTTP_RESP).

Normalised states (``state_of``):

    PRE        status == not_started                         (match not begun)
    LIVE       status in {live, started, inprogress, in_progress}   (play in progress)
    INTERRUPT  status in {interrupted, suspended, postponed, delayed, paused}   (play halted)
    FINISHED   status == closed or widget_status == finished
    CANCELLED  status == cancelled
    UNKNOWN    anything else

``classify_time`` labels an instant t with the eligibility class used by the canonical-signal rule (frozen in
PREREGISTRATION.md section 4). It looks at the last poll at or before t AND the first poll after t, because a poll
only samples the state: a crossing between a PRE poll and the next LIVE poll cannot be placed on either side of the
first point and is INPLAY_BOUNDARY_UNCERTAIN. The look at the NEXT poll only labels a candidate; no trading
decision ever depends on it.
"""
from __future__ import annotations

import json
from bisect import bisect_right
from dataclasses import dataclass, field

from . import config as C

PRE, LIVE, INTERRUPT, FINISHED, CANCELLED, UNKNOWN = "PRE", "LIVE", "INTERRUPT", "FINISHED", "CANCELLED", "UNKNOWN"

# eligibility classes
INPLAY_CONFIRMED = "INPLAY_CONFIRMED"
PREMATCH = "PREMATCH"
INPLAY_BOUNDARY_UNCERTAIN = "INPLAY_BOUNDARY_UNCERTAIN"
INTERRUPTED = "INTERRUPTED"
POST_MATCH = "POST_MATCH_OR_CANCELLED"
LIVE_STATE_STALE = "LIVE_STATE_STALE"
LIVE_STATE_UNAVAILABLE = "LIVE_STATE_UNAVAILABLE"


# Observed live on 2026-10-06 (public ``/live_data/batch``, 358 matches, 3 cycles): not_started, started, interrupted,
# suspended, postponed, closed (widget_status none / live / finished). The vocabulary is EXPLICIT and fails closed: a status
# that is not listed is UNKNOWN (the in-play gate then reports LIVE_STATE_UNAVAILABLE), never assumed live.
LIVE_STATUSES = frozenset({"live", "started", "inprogress", "in_progress"})
INTERRUPT_STATUSES = frozenset({"interrupted", "suspended", "postponed", "delayed", "paused"})
CANCELLED_STATUSES = frozenset({"cancelled", "canceled"})


def state_of(status: str | None, widget_status: str | None) -> str:
    s = (status or "").strip().lower()
    w = (widget_status or "").strip().lower()
    if s in CANCELLED_STATUSES:
        return CANCELLED
    if s in INTERRUPT_STATUSES:
        return INTERRUPT
    if s == "not_started":
        return PRE
    if s in LIVE_STATUSES:
        return LIVE
    if s == "closed" or w == "finished":
        return FINISHED
    return UNKNOWN


@dataclass(slots=True)
class Poll:
    t: int
    state: str
    status: str = ""
    widget_status: str = ""
    req_start_ns: int | None = None
    details: dict = field(default_factory=dict)


class PhaseTimeline:
    def __init__(self) -> None:
        self.polls: list[Poll] = []
        self._ts: list[int] = []

    def add(self, poll: Poll) -> None:
        # polls arrive in time order from the merged stream; keep sorted regardless
        i = bisect_right(self._ts, poll.t)
        self._ts.insert(i, poll.t)
        self.polls.insert(i, poll)

    def last_at(self, t: int) -> Poll | None:
        i = bisect_right(self._ts, t) - 1
        return self.polls[i] if i >= 0 else None

    def next_after(self, t: int) -> Poll | None:
        i = bisect_right(self._ts, t)
        return self.polls[i] if i < len(self.polls) else None

    def first_state_time(self, state: str) -> int | None:
        for p in self.polls:
            if p.state == state:
                return p.t
        return None

    def classify_time(self, t: int, max_age_s: float = C.LIVE_STATE_MAX_AGE_S) -> str:
        prev = self.last_at(t)
        if prev is None or prev.state == UNKNOWN:
            return LIVE_STATE_UNAVAILABLE
        if (t - prev.t) > max_age_s * C.NS_PER_S:
            return LIVE_STATE_STALE
        nxt = self.next_after(t)
        if prev.state == LIVE:
            return INPLAY_CONFIRMED
        if prev.state == PRE:
            if nxt is not None and nxt.state in (LIVE, INTERRUPT, FINISHED):
                return INPLAY_BOUNDARY_UNCERTAIN
            return PREMATCH
        if prev.state == INTERRUPT:
            return INTERRUPTED
        return POST_MATCH


def parse_live_data_body(body: bytes) -> list[dict]:
    """``/live_data/batch`` -> ``{"live_datas":[{milestone_id, type, details}]}``; ``/live_data/milestone/{id}`` ->
    ``{"live_data": {milestone_id, type, details}}``. Returns a list of ``{milestone_id, details}`` (malformed ->
    empty list, never raises)."""
    try:
        obj = json.loads(body.decode("utf-8")) if body else None
    except (ValueError, UnicodeDecodeError):
        return []
    out: list[dict] = []
    if isinstance(obj, dict):
        items = obj.get("live_datas")
        if isinstance(items, list):
            cand = items
        elif isinstance(obj.get("live_data"), dict):
            cand = [obj["live_data"]]
        else:
            cand = []
        for it in cand:
            if isinstance(it, dict) and isinstance(it.get("milestone_id"), str):
                d = it.get("details")
                out.append({"milestone_id": it["milestone_id"], "details": d if isinstance(d, dict) else {}})
    return out
