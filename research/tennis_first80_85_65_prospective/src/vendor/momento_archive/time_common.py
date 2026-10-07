"""Small pure time helpers shared by mapping, registry, discovery and ESPN code."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
UTC = timezone.utc


def parse_utc(raw: str | None) -> datetime | None:
    """Parse ESPN (``2026-10-07T00:00Z``), Kalshi (``...:00.123456Z``) or offset timestamps.

    Returns an aware UTC datetime, or None when unparseable.
    """
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def fmt_utc(dt: datetime | None) -> str | None:
    """``2026-10-06T23:00:00Z`` (seconds precision, trailing Z)."""
    if dt is None:
        return None
    return dt.astimezone(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def et_date(dt: datetime) -> date:
    """The America/New_York calendar date of an instant (the league schedule date)."""
    return dt.astimezone(ET).date()


def utc_now() -> datetime:
    return datetime.now(UTC)


def epoch_ns_to_utc(ns: int) -> datetime:
    return datetime.fromtimestamp(ns / 1e9, UTC)


def daterange(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)
