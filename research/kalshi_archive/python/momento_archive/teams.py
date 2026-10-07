"""Team catalogs and alias tables for the Kalshi <-> ESPN join.

NBA: ``data/nba_teams.json`` is a verbatim copy of
``research/vital/bots/nba-001/strategy/nba_teams_v1.json`` (Kalshi abbreviation + ESPN team
id). The NBA join is by ESPN team id (EXACT) or by an explicit abbreviation alias (ALIAS).
Never fuzzy-by-name.

NCAAB: there is no stable id catalog, so the join may use (a) ESPN abbreviation identity or
an explicit alias table (ALIAS) and (b) a normalised school-name crosswalk (NAME_CROSSWALK).
The P5 list and alias tables are ported from ``apps/ncaab-data/scripts/ncaab_pbp_espn_ingest.py``
(logic only; its browser-style request headers are not used).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"

# ESPN abbreviation -> Kalshi abbreviation (NBA). Kalshi tickers use NYK/GSW/SAS/NOP/UTA/WAS.
ESPN_NBA_ALIASES = {"NY": "NYK", "GS": "GSW", "SA": "SAS", "NO": "NOP", "UTAH": "UTA",
                    "WSH": "WAS", "PHO": "PHX"}


@dataclass(frozen=True)
class TeamRow:
    momento_id: str
    espn_id: str
    kalshi_abbrev: str


class NbaCatalog:
    def __init__(self, rows: list[TeamRow]):
        self.rows = tuple(rows)
        self.by_abbrev = {r.kalshi_abbrev: r for r in rows}
        self.by_espn_id = {r.espn_id: r for r in rows}
        if len(self.by_abbrev) != len(rows) or len(self.by_espn_id) != len(rows):
            raise ValueError("duplicate abbreviation or ESPN id in NBA catalog")

    @classmethod
    def parse(cls, raw: str) -> "NbaCatalog":
        obj = json.loads(raw)
        return cls([TeamRow(t["momento_id"], str(t["espn_id"]), t["kalshi_abbrev"]) for t in obj["teams"]])

    def from_kalshi(self, abbrev: str | None) -> TeamRow | None:
        return self.by_abbrev.get((abbrev or "").upper())

    def from_espn_id(self, espn_id: str | int | None) -> TeamRow | None:
        return self.by_espn_id.get(str(espn_id)) if espn_id is not None else None

    def from_espn_abbrev(self, abbr: str | None) -> TeamRow | None:
        """ESPN abbreviation -> catalog row through the explicit alias table only."""
        a = (abbr or "").upper()
        if not a:
            return None
        return self.by_abbrev.get(ESPN_NBA_ALIASES.get(a, a))

    def __len__(self) -> int:
        return len(self.rows)


@cache
def nba_catalog() -> NbaCatalog:
    return NbaCatalog.parse((DATA_DIR / "nba_teams.json").read_text())


# ---------------------------------------------------------------- NCAAB

# Kalshi P5 codes (ported). A game is ``p5_vs_p5`` when both Kalshi codes are in this set.
P5_CODES = frozenset({
    "ALA", "ARIZ", "ARK", "ASU", "AUB", "BAY", "BC", "BYU", "CAL", "CIN", "CLEM", "COLO",
    "DUKE", "FLA", "FSU", "GT", "HOU", "ILL", "IND", "IOWA", "ISU", "KSU", "KU", "LOU", "LSU",
    "MD", "MIA", "MICH", "MINN", "MISS", "MIZZ", "MSST", "MSU", "NCST", "ND", "NEB", "NW",
    "OKLA", "OKST", "ORE", "ORST", "OSU", "PITT", "PSU", "PUR", "RUTG", "SCAR", "SMU", "STAN",
    "SYR", "TCU", "TENN", "TEX", "TTU", "TXAM", "UCF", "UCLA", "UGA", "UK", "UNC", "USC",
    "UTAH", "UVA", "VAN", "VT", "WAKE", "WASH", "WIS", "WSU", "WVU",
})

# ESPN abbreviation -> Kalshi code. Identity first, explicit overrides after.
ESPN_ABBR_TO_KALSHI: dict[str, str] = {c: c for c in P5_CODES}
ESPN_ABBR_TO_KALSHI.update({
    "SC": "SCAR", "OU": "OKLA", "TA&M": "TXAM", "TAMU": "TXAM", "MIZ": "MIZZ",
    "MSU": "MSU", "MICHST": "MSU", "PITT": "PITT", "NCST": "NCST", "NCSU": "NCST",
})

NAME_ALIASES = {
    "pitt": "pittsburgh", "nc st": "north carolina st", "n carolina": "north carolina",
    "va tech": "virginia tech", "boston coll": "boston college", "miami": "miami fl",
    "miami fl": "miami fl", "ole miss": "ole miss",
}


def norm_name(s: str | None) -> str:
    """Normalise a school name for the crosswalk (lowercase, punctuation stripped, state -> st)."""
    if not s:
        return ""
    t = str(s).lower().replace("&", " and ")
    words = "".join(ch if ch.isalnum() else " " for ch in t).split()
    words = ["st" if w == "state" else w for w in words]
    if words[-2:] == ["miami", "fl"]:
        return "miami fl"
    if words[:1] == ["miami"] and "oh" not in words and "ohio" not in words:
        return "miami fl"
    return " ".join(words)


def name_key(s: str | None) -> str:
    n = norm_name(s)
    return NAME_ALIASES.get(n, n)


def ncaab_code_from_espn_abbr(abbr: str | None) -> str | None:
    """ESPN abbreviation -> Kalshi code via the explicit table only (identity for P5)."""
    return ESPN_ABBR_TO_KALSHI.get((abbr or "").upper())


def is_p5(code: str | None) -> bool:
    return (code or "").upper() in P5_CODES
