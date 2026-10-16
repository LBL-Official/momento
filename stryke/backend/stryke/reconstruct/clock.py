from __future__ import annotations

import re

from .. import config

_CLK = re.compile(r"PT(?:(\d+)M)?(?:([\d.]+)S)?")


def clock_s(c: str | None) -> float:
    """'PT11M48.00S' -> 708.0 seconds remaining in the period."""
    if not c:
        return 0.0
    m = _CLK.match(c)
    return (int(m.group(1) or 0) * 60 + float(m.group(2) or 0)) if m else 0.0


def period_len(p: int) -> int:
    return config.REG_PERIOD_S if p <= 4 else config.OT_PERIOD_S


def period_start(p: int) -> int:
    return config.REG_PERIOD_S * min(p - 1, 4) + config.OT_PERIOD_S * max(0, p - 5)


def elapsed(p: int, clock: str | None) -> float:
    return period_start(p) + period_len(p) - clock_s(clock)


def minutes_iso(iso: str | None) -> float:
    return round(clock_s(iso) / 60, 2) if iso else 0.0
