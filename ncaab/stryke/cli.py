"""STRYKE-NCAAB command line.

    python -m ncaab.stryke.cli ingest-season 2024-25 [--no-summaries] [--max-games N]
    python -m ncaab.stryke.cli ingest-reference         # teams + conferences
    python -m ncaab.stryke.cli ingest-rosters           # every D1 team's current roster
    python -m ncaab.stryke.cli load 2024-25             # raw -> DuckDB
    python -m ncaab.stryke.cli load-reference
    python -m ncaab.stryke.cli identities
    python -m ncaab.stryke.cli availability 2026-27     # ESPN injuries + box DNP signals
    python -m ncaab.stryke.cli export                    # PIT parquet export for the feature store
    python -m ncaab.stryke.cli daily                     # the nightly unit: current season end-to-end
    python -m ncaab.stryke.cli status
"""

from __future__ import annotations

import argparse
import json
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ncaab-stryke")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest-season")
    p.add_argument("season")
    p.add_argument("--no-summaries", action="store_true")
    p.add_argument("--max-games", type=int, default=None)
    sub.add_parser("ingest-reference")
    sub.add_parser("ingest-rosters")
    p = sub.add_parser("load")
    p.add_argument("season")
    sub.add_parser("load-reference")
    sub.add_parser("identities")
    p = sub.add_parser("availability")
    p.add_argument("season")
    sub.add_parser("export")
    sub.add_parser("daily")
    sub.add_parser("status")
    p = sub.add_parser("features-build")          # derive lineups / possessions / shots (copy-on-write, atomic swap)
    p.add_argument("--season", default="2026-27")
    p.add_argument("--full", action="store_true", help="re-derive every game (default: only new games)")
    p.add_argument("--limit", type=int, default=None)
    p = sub.add_parser("features-warm")           # precompute every rotation player's payload for the current data version
    p.add_argument("--season", default="2026-27")
    p.add_argument("--force", action="store_true")
    p.add_argument("--max-players", type=int, default=None)
    p.add_argument("--no-filters", action="store_true")
    sub.add_parser("features-status")
    a = ap.parse_args(argv)

    if a.cmd == "ingest-season":
        from .ingest.season import ingest_season
        out = ingest_season(a.season, summaries=not a.no_summaries, max_games=a.max_games)
    elif a.cmd == "ingest-reference":
        from .ingest.season import ingest_reference
        out = ingest_reference()
    elif a.cmd == "ingest-rosters":
        from .config import db_path
        from .ingest.season import ingest_rosters
        from .store.db import open_db
        con = open_db(db_path(), read_only=True)
        tids = [r[0] for r in con.execute("SELECT DISTINCT team_id FROM teams").fetchall()]
        con.close()
        out = ingest_rosters(tids)
    elif a.cmd == "load":
        from .ingest.load import load_season
        out = load_season(a.season)
    elif a.cmd == "load-reference":
        from .ingest.load import load_reference
        out = load_reference()
    elif a.cmd == "identities":
        from .identities.build import build_identities
        out = build_identities()
    elif a.cmd == "availability":
        from .availability.feed import derive_from_box, ingest_espn_injuries
        from .config import CURRENT_SEASON
        out = {"espn": {"skipped": "past season: the ESPN injuries feed is a current-day snapshot"}}
        if a.season == CURRENT_SEASON:     # never label today's injury report with a past season
            try:
                out["espn"] = ingest_espn_injuries(season=a.season)
            except Exception as e:  # noqa: BLE001 — optional feed (same rule as the nightly)
                print(f"injuries feed failed (non-fatal): {e}")
                out["espn"] = {"error": str(e)[:200]}
        out["box"] = derive_from_box(season=a.season)
    elif a.cmd == "export":
        from .export import export
        out = export()
    elif a.cmd == "daily":
        from .availability.feed import derive_from_box, ingest_espn_injuries
        from .config import CURRENT_SEASON
        from .export import export
        from .identities.build import build_identities
        from .ingest.load import load_reference, load_season
        from .ingest.season import ingest_reference, ingest_season
        ingest_reference()
        ingest_season(CURRENT_SEASON)
        load_season(CURRENT_SEASON)
        load_reference()
        build_identities()
        try:
            ingest_espn_injuries(season=CURRENT_SEASON)
        except Exception as e:  # noqa: BLE001 — injuries feed is optional, never fails the nightly
            print(f"injuries feed failed (non-fatal): {e}")
        derive_from_box(season=CURRENT_SEASON)
        out = export()
    elif a.cmd == "features-build":
        from .features.derive import build
        out = build((a.season,), only_new=not a.full, limit=a.limit)
    elif a.cmd == "features-warm":
        from .features import service as FS
        from .features.scope import Scope
        out = FS.precompute(Scope(season=a.season), force=a.force, max_players=a.max_players, filters=[None] if a.no_filters else None)
    elif a.cmd == "features-status":
        from .features import cache as CA, db as FDB
        out = {"data_version": FDB.derived_version(), "cache": CA.stats()}
    elif a.cmd == "status":
        from .config import data_root, db_path
        from .store.db import open_db
        out = {"data_root": str(data_root())}
        if db_path().exists():
            con = open_db(db_path(), read_only=True)
            for t in ("games", "team_game", "player_game", "plays", "teams", "rosters",
                      "availability_signals", "identity_teams", "identity_players"):
                out[t] = con.execute(
                    f"SELECT count(*) FROM {t}").fetchone()[0]
            out["by_season"] = {s: n for s, n in con.execute(
                "SELECT season, count(*) FROM games GROUP BY season ORDER BY season").fetchall()}
            con.close()
    else:  # pragma: no cover
        ap.error(a.cmd)
        return 2
    json.dump(out, sys.stdout, default=str)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
