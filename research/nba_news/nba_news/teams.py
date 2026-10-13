"""NBA team identity. Canonical id = ESPN abbreviation (the slate and the finals come from ESPN).

resolve(text) maps any site's spelling (abbr, city, nickname, full name, slug) to the canonical abbr.
"""
from __future__ import annotations

import re

# canonical abbr: (city, nickname, extra aliases)
TEAMS = {
    "ATL": ("Atlanta", "Hawks", []),
    "BOS": ("Boston", "Celtics", []),
    "BKN": ("Brooklyn", "Nets", ["BRK", "BKO", "NJ"]),
    "CHA": ("Charlotte", "Hornets", ["CHO", "CHH"]),
    "CHI": ("Chicago", "Bulls", []),
    "CLE": ("Cleveland", "Cavaliers", ["Cavs"]),
    "DAL": ("Dallas", "Mavericks", ["Mavs"]),
    "DEN": ("Denver", "Nuggets", []),
    "DET": ("Detroit", "Pistons", []),
    "GS": ("Golden State", "Warriors", ["GSW", "GOS"]),
    "HOU": ("Houston", "Rockets", []),
    "IND": ("Indiana", "Pacers", []),
    "LAC": ("LA Clippers", "Clippers", ["Los Angeles Clippers", "L.A. Clippers"]),
    "LAL": ("LA Lakers", "Lakers", ["Los Angeles Lakers", "L.A. Lakers"]),
    "MEM": ("Memphis", "Grizzlies", []),
    "MIA": ("Miami", "Heat", []),
    "MIL": ("Milwaukee", "Bucks", []),
    "MIN": ("Minnesota", "Timberwolves", ["Wolves", "T-Wolves"]),
    "NO": ("New Orleans", "Pelicans", ["NOP", "NOR", "Pels"]),
    "NY": ("New York", "Knicks", ["NYK"]),
    "OKC": ("Oklahoma City", "Thunder", ["OKL"]),
    "ORL": ("Orlando", "Magic", []),
    "PHI": ("Philadelphia", "76ers", ["Sixers", "PHL"]),
    "PHX": ("Phoenix", "Suns", ["PHO"]),
    "POR": ("Portland", "Trail Blazers", ["Blazers", "Trailblazers"]),
    "SAC": ("Sacramento", "Kings", []),
    "SA": ("San Antonio", "Spurs", ["SAS"]),
    "TOR": ("Toronto", "Raptors", []),
    "UTAH": ("Utah", "Jazz", ["UTA"]),
    "WSH": ("Washington", "Wizards", ["WAS"]),
}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


_ALIAS: dict[str, str] = {}
for _abbr, (_city, _nick, _extra) in TEAMS.items():
    for _a in [_abbr, _nick, f"{_city} {_nick}", *_extra]:
        _ALIAS[_norm(_a)] = _abbr
    # "LA" cities are ambiguous; only the full name maps
    if not _city.startswith("LA ") and _city not in ("New York", "Los Angeles"):
        _ALIAS.setdefault(_norm(_city), _abbr)
_ALIAS[_norm("Los Angeles Clippers")] = "LAC"
_ALIAS[_norm("Los Angeles Lakers")] = "LAL"


def resolve(text: str | None, extra: dict[str, str] | None = None) -> str | None:
    """Canonical abbr for a team spelling, or None. `extra` maps non-NBA exhibition opponents (from the slate)."""
    if not text:
        return None
    n = _norm(text)
    if extra and n in extra:
        return extra[n]
    if n in _ALIAS:
        return _ALIAS[n]
    # "Oklahoma City Thunder (-4.5)" style: longest alias contained in the text
    best = None
    for a, abbr in _ALIAS.items():
        if len(a) >= 4 and a in n and (best is None or len(a) > len(best[0])):
            best = (a, abbr)
    if best:
        return best[1]
    if extra:
        for a, abbr in extra.items():
            if len(a) >= 4 and a in n:
                return abbr
    return None


def nickname(abbr: str) -> str:
    return TEAMS[abbr][1] if abbr in TEAMS else abbr
