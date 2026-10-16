"""Shot taxonomy. Two independent dimensions, both documented in metrics/registry.py:

PRIMARY ZONE (mutually exclusive, shares sum to 100% of FGA). Classified from the feed's own `area` label
(Restricted Area / In The Paint (Non-RA) / Mid-Range / Left|Right Corner 3 / Above the Break 3) and the legacy
coordinates (tenths of feet, basket at the origin, y toward half court):
    ra          restricted area (feed area; the 4 ft arc)
    paint       paint outside the restricted area
    mid_short   two-pointer outside the paint, < 16 ft
    mid_long    two-pointer, >= 16 ft ("long two")
    corner3     corner three (feed area)
    atb3        above-the-break three (includes heaves / backcourt)
The 11-region HOT-ZONE GEOMETRY used by the court map splits those by side (left / right / center, from the
shooter's perspective; x < 0 is the feed's "left") and is a pure function of the same coordinates (zone11()).

MECHANICS (overlapping attributes, only from the feed's own sub-type / descriptor / qualifiers, never inferred
from coordinates):
    dunk, layup, hook, jump     feed subType
    floater                     descriptor contains 'floating' or 'running' with a Layup/Jump subtype? no: ONLY
                                'floating' (runners are 'running' + subtype, kept as `running`)
    pullup, stepback, turnaround, fadeaway, driving, cutting, alley_oop, tip, putback, bank, reverse
    fastbreak, second_chance, from_turnover, paint (feed qualifiers)
    assisted                    assistPersonId present on a made shot (misses carry no assist in NBA data)
Catch-and-shoot vs off-the-dribble and contestedness are NOT in public play-by-play and are not labeled.
"""
from __future__ import annotations

import math

PRIMARY_ZONES = ("ra", "paint", "mid_short", "mid_long", "corner3", "atb3")
ZONE11 = ("ra", "paint_l", "paint_r", "mid_short", "mid_l", "mid_r", "mid_long", "corner3_l", "corner3_r",
          "wing3_l", "wing3_r", "atb3_c")
ZONE11_LABEL = {"ra": "Restricted area", "paint_l": "Left paint", "paint_r": "Right paint", "mid_short": "Short midrange",
                "mid_l": "Left midrange", "mid_r": "Right midrange", "mid_long": "Long midrange",
                "corner3_l": "Left corner 3", "corner3_r": "Right corner 3", "wing3_l": "Left wing 3",
                "wing3_r": "Right wing 3", "atb3_c": "Above the break 3"}
ZONE11_PRIMARY = {"ra": "ra", "paint_l": "paint", "paint_r": "paint", "mid_short": "mid_short", "mid_l": "mid_long",
                  "mid_r": "mid_long", "mid_long": "mid_long", "corner3_l": "corner3", "corner3_r": "corner3",
                  "wing3_l": "atb3", "wing3_r": "atb3", "atb3_c": "atb3"}
MECH_KEYS = ("dunk", "layup", "hook", "jump", "floater", "running", "pullup", "stepback", "turnaround", "fadeaway",
             "driving", "cutting", "alley_oop", "tip", "putback", "bank", "reverse", "fastbreak", "second_chance",
             "from_turnover", "assisted")
WING_DEG = 27.0      # |angle| above this on an above-the-break three is a wing three
MID_SIDE_DEG = 30.0  # |angle| above this on a 16+ ft two is a side midrange


def coords(a: dict) -> tuple[float | None, float | None, float | None]:
    """(x_ft, y_ft, dist_ft) from legacy coordinates; None when the feed has no location."""
    xl, yl = a.get("xLegacy"), a.get("yLegacy")
    if xl is None or yl is None:
        return None, None, a.get("shotDistance")
    x, y = xl / 10.0, yl / 10.0
    d = a.get("shotDistance")
    if d is None:
        d = math.hypot(x, y)
    return x, y, float(d)


def angle_deg(x: float, y: float) -> float:
    """0 = straight on, negative = shooter's left, +/-90 = baseline."""
    return math.degrees(math.atan2(x, max(y, 0.0)))


def primary_zone(a: dict, x: float | None, y: float | None, dist: float | None) -> str:
    area = a.get("area") or ""
    is3 = a.get("actionType") == "3pt"
    if is3:
        return "corner3" if "Corner 3" in area else "atb3"
    if area == "Restricted Area":
        return "ra"
    if area == "In The Paint (Non-RA)":
        return "paint"
    if area == "Mid-Range":
        return "mid_long" if (dist or 0) >= 16 else "mid_short"
    # No area label (rare): fall back to geometry.
    if dist is None:
        return "mid_short"
    if dist <= 4:
        return "ra"
    if x is not None and abs(x) <= 8 and (y or 0) <= 19:
        return "paint"
    return "mid_long" if dist >= 16 else "mid_short"


def zone11(primary: str, x: float | None, y: float | None, dist: float | None) -> str:
    side = None
    if x is not None and y is not None:
        ang = angle_deg(x, y)
        side = "l" if x < 0 else "r"
    if primary == "ra":
        return "ra"
    if primary == "paint":
        return "paint_l" if (side or "l") == "l" else "paint_r"
    if primary == "mid_short":
        return "mid_short"
    if primary == "mid_long":
        if x is None:
            return "mid_long"
        ang = angle_deg(x, y)
        return "mid_long" if abs(ang) < MID_SIDE_DEG else ("mid_l" if ang < 0 else "mid_r")
    if primary == "corner3":
        return "corner3_l" if (side or "l") == "l" else "corner3_r"
    if x is None:
        return "atb3_c"
    ang = angle_deg(x, y)
    return "atb3_c" if abs(ang) < WING_DEG else ("wing3_l" if ang < 0 else "wing3_r")


def mechanics(a: dict) -> dict:
    sub = (a.get("subType") or "").lower()
    desc = (a.get("descriptor") or "").lower()
    q = set(a.get("qualifiers") or [])
    m = {k: False for k in MECH_KEYS}
    m["dunk"] = sub == "dunk"
    m["layup"] = sub == "layup"
    m["hook"] = sub == "hook"
    m["jump"] = sub == "jump shot"
    m["floater"] = "floating" in desc
    m["running"] = "running" in desc
    m["pullup"] = "pullup" in desc
    m["stepback"] = "step back" in desc
    m["turnaround"] = "turnaround" in desc
    m["fadeaway"] = "fadeaway" in desc
    m["driving"] = "driving" in desc
    m["cutting"] = "cutting" in desc
    m["alley_oop"] = "alley" in desc
    m["tip"] = "tip" in desc
    m["putback"] = "putback" in desc
    m["bank"] = "bank" in desc
    m["reverse"] = "reverse" in desc
    m["fastbreak"] = "fastbreak" in q
    m["second_chance"] = "2ndchance" in q
    m["from_turnover"] = "fromturnover" in q
    m["assisted"] = bool(a.get("assistPersonId"))
    return m


def mech_class(m: dict) -> str:
    """One display label per shot from the mechanics flags (overlaps resolved in this order)."""
    for k in ("dunk", "alley_oop", "putback", "tip", "floater", "layup", "hook"):
        if m.get(k):
            return k
    if m.get("running"):
        return "runner"
    for k in ("stepback", "pullup", "fadeaway", "turnaround"):
        if m.get(k):
            return k
    return "jump"
