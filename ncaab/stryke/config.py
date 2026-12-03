"""Data roots and runtime configuration for STRYKE-NCAAB.

NCAAB_STRYKE_DATA overrides the root. Defaults: ~/MomentoArchive/ncaab/stryke on the Mac (Darwin),
/var/lib/momento/ncaab/stryke on the server (Linux). Never under ~/Desktop (launchd exit-126 rule).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

API_PORT = 3011                      # NCAAB_EXPANSION_PLAN.md §2 (NBA STRYKE is :3001; never shared)
USER_AGENT = "momento-ncaab-stryke/0.1"   # plain product token; ESPN 403s parenthesized UA comments
MIN_REQUEST_INTERVAL_S = 0.45        # polite ESPN polling: ~2.2 req/s ceiling, shared across the process
BACKFILL_PIT_DELAY_S = 3 * 3600     # reconstructed knowledge time for backfilled finals: end wallclock + 3 h

# D1 men's seasons: ESPN season year Y labels the season (Y-1)-Y, e.g. 2025 -> 2024-25.
VALIDATION_SEASONS = ("2024-25", "2025-26")   # pipeline-validation samples (plan §4); 10-season history is
CURRENT_SEASON = "2026-27"                     # an owner disk decision, not taken here.


def season_year(season: str) -> int:
    """'2024-25' -> 2025 (the ESPN season year, the calendar year the season ends in)."""
    a, b = season.split("-")
    return int(a[:2] + b)


def season_dates(season: str) -> tuple[str, str]:
    """Inclusive YYYYMMDD date range that covers a D1 season (early November - mid April)."""
    y = season_year(season)
    return f"{y - 1}1101", f"{y}0410"


def data_root() -> Path:
    env = os.environ.get("NCAAB_STRYKE_DATA")
    if env:
        return Path(env)
    if sys.platform == "darwin":
        return Path.home() / "MomentoArchive" / "ncaab" / "stryke"
    return Path("/var/lib/momento/ncaab/stryke")


def raw_dir() -> Path:
    return data_root() / "raw"


def db_path() -> Path:
    return data_root() / "db" / "ncaab_stryke.duckdb"


def exports_dir() -> Path:
    return data_root() / "exports"
