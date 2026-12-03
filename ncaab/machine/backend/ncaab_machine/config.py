"""MACHINE-NCAAB configuration: ports and data roots (NCAAB_EXPANSION_PLAN.md §2).

API 127.0.0.1:3111. Data: ~/MomentoArchive/ncaab/machine on the Mac, /var/lib/momento/ncaab/machine on momento-hz-1
(override with NCAAB_MACHINE_DATA). Never a path under machine/ (NBA) — the fork shares no mutable state with NBA
production (transfer-matrix §3)."""
from __future__ import annotations

import os
from pathlib import Path

API_HOST = "127.0.0.1"
API_PORT = 3111
LEAGUE = "ncaab"


def data_dir() -> Path:
    d = os.environ.get("NCAAB_MACHINE_DATA")
    if d:
        p = Path(d)
    elif Path("/var/lib/momento").is_dir():
        p = Path("/var/lib/momento/ncaab/machine")
    else:
        p = Path.home() / "MomentoArchive" / "ncaab" / "machine"
    p.mkdir(parents=True, exist_ok=True)
    return p
