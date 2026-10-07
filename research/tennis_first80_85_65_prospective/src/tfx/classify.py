"""Descriptive tournament classification (tour / tier / round / surface / best-of).

NEVER used by the strategy, the signal definition or any eligibility rule. It runs at REPORT time on the raw
metadata stored with each match (``tournament_name`` / ``tour`` / ``round`` as Kalshi published them), so a
mapping correction can never change a signal, a fill or a P&L. Names that match no rule are ``OTHER_UNKNOWN``
and are listed in the tier audit so the table can be extended without touching any result.

``MAPPING_VERSION`` is recorded in every report.
"""
from __future__ import annotations

import re

MAPPING_VERSION = "tier-map-1"

_GRAND_SLAMS = ("australian open", "roland garros", "french open", "wimbledon", "us open")

# Masters 1000 (ATP) -- keyword in the lower-cased tournament name
_ATP_1000 = ("indian wells", "miami", "monte carlo", "monte-carlo", "madrid", "rome", "italian open", "canad",
             "toronto", "montreal", "cincinnati", "shanghai", "paris")
_ATP_500 = ("rotterdam", "dubai", "acapulco", "mexican open", "barcelona", "hamburg", "queen", "london", "halle",
            "washington", "beijing", "china open", "tokyo", "japan open", "vienna", "basel", "rio", "doha", "qatar")
_WTA_1000 = ("doha", "dubai", "indian wells", "miami", "madrid", "rome", "italian open", "canad", "toronto",
             "montreal", "cincinnati", "beijing", "wuhan", "guadalajara")
_WTA_500 = ("brisbane", "adelaide", "abu dhabi", "linz", "charleston", "stuttgart", "berlin", "eastbourne",
            "bad homburg", "washington", "san diego", "tokyo", "ningbo")
_ATP_OTHER = ("atp finals", "next gen", "laver cup", "davis cup", "united cup", "hopman")
_SURFACE = {
    "australian open": "HARD", "us open": "HARD", "indian wells": "HARD", "miami": "HARD", "shanghai": "HARD",
    "cincinnati": "HARD", "canad": "HARD", "toronto": "HARD", "montreal": "HARD", "beijing": "HARD",
    "wuhan": "HARD", "tokyo": "HARD", "vienna": "HARD", "basel": "HARD", "paris": "HARD",
    "roland garros": "CLAY", "french open": "CLAY", "monte carlo": "CLAY", "monte-carlo": "CLAY",
    "madrid": "CLAY", "rome": "CLAY", "italian open": "CLAY", "barcelona": "CLAY", "hamburg": "CLAY",
    "wimbledon": "GRASS", "queen": "GRASS", "halle": "GRASS", "eastbourne": "GRASS",
}


def _has(name: str, keys) -> bool:
    return any(k in name for k in keys)


def itf_level(name: str) -> str | None:
    """``M25 Falun`` -> ``M25``; ``W50 Nanao`` -> ``W50``."""
    m = re.match(r"^\s*([MW]\d{2,3})\b", name or "", flags=re.I)
    return m.group(1).upper() if m else None


def classify_tier(tour: str | None, tournament_name: str | None, series: str | None = None) -> tuple[str, str]:
    """-> (tier, detail). ``tour`` is Kalshi's milestone ``tour`` string (ATP / WTA / ATP Challenger /
    WTA Challenger / ITF / Davis Cup / EXHIBITION); ``series`` (the Kalshi series ticker) is the fallback."""
    t = (tour or "").strip().lower()
    n = (tournament_name or "").strip().lower()
    s = (series or "").upper()
    if not t:
        t = {"KXATPMATCH": "atp", "KXWTAMATCH": "wta", "KXATPCHALLENGERMATCH": "atp challenger",
             "KXCHALLENGERMATCH": "atp challenger", "KXWTACHALLENGERMATCH": "wta challenger",
             "KXITFMATCH": "itf", "KXITFWMATCH": "itf"}.get(s, "")
    if t == "atp":
        if _has(n, _GRAND_SLAMS) and "next" not in n:
            return "GRAND_SLAM", "atp_grand_slam"
        if _has(n, _ATP_OTHER):
            return "ATP_OTHER", "atp_other"
        if _has(n, _ATP_1000):
            return "ATP_1000", "atp_masters"
        if _has(n, _ATP_500):
            return "ATP_500", "atp_500"
        if n:
            return "ATP_250", "atp_250_by_elimination"
        return "ATP_OTHER", "atp_no_name"
    if t == "wta":
        if _has(n, _GRAND_SLAMS):
            return "GRAND_SLAM", "wta_grand_slam"
        if "finals" in n:
            return "WTA_OTHER", "wta_finals"
        if _has(n, _WTA_1000):
            return "WTA_1000", "wta_1000"
        if _has(n, _WTA_500):
            return "WTA_500", "wta_500"
        if n:
            return "WTA_250", "wta_250_by_elimination"
        return "WTA_OTHER", "wta_no_name"
    if t == "atp challenger":
        return "ATP_CHALLENGER", "atp_challenger"
    if t == "wta challenger":
        return "WTA_125", "wta_125"
    if t == "itf":
        lv = itf_level(tournament_name or "")
        if lv:
            return "ITF", f"itf_{lv}"
        return "OTHER_UNKNOWN", "itf_team_or_unparsed"
    if "grand slam" in t or _has(n, _GRAND_SLAMS):
        return "GRAND_SLAM", "by_name"
    return "OTHER_UNKNOWN", f"unmapped_tour={t or 'none'}"


def tour_group(tier: str, tour: str | None) -> str:
    """Report grouping: ATP/WTA are split; Challenger and ITF stay their own groups."""
    if tier in ("ATP_1000", "ATP_500", "ATP_250", "ATP_OTHER"):
        return "ATP"
    if tier in ("WTA_1000", "WTA_500", "WTA_250", "WTA_OTHER"):
        return "WTA"
    if tier == "GRAND_SLAM":
        return "GRAND_SLAM_" + ("WTA" if (tour or "").strip().lower() == "wta" else "ATP")
    return tier


def parse_round(text: str | None) -> str | None:
    """Round from a Kalshi milestone ``round`` or the rules text ('... Round Of 128 ...')."""
    if not text:
        return None
    m = re.search(r"\b(round of \d+|quarterfinals?|semifinals?|finals?|qualifying[\w ]*|round robin|group[\w ]*)\b",
                  text, flags=re.I)
    return m.group(1).strip().title() if m else text.strip()


def surface_for(tournament_name: str | None) -> str:
    n = (tournament_name or "").lower()
    for k, v in _SURFACE.items():
        if k in n:
            return v
    return "UNKNOWN"
