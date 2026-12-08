"""Weekly CANDIDATE refit of P(plays | status) on all 2026-27 data to date (never applied automatically: a person copies it over status_table.json after review).
  python -m ncaab.injuries.refit --stryke-db SNAPSHOT.duckdb --db injuries.sqlite --out-dir DIR
Writes DIR/pg.parquet (truth export), DIR/candidate-<UTC date>.json (same shape as calibration_2026-12-03.json). Light: DuckDB capped at 1 GB."""
from __future__ import annotations
import argparse
import datetime as dt
import json
from pathlib import Path


def export_truth(stryke_db: str, out: Path) -> int:
    import duckdb
    c = duckdb.connect(stryke_db, read_only=True)
    c.execute("SET memory_limit='1GB'")
    c.execute(f"""copy (select pg.game_id,pg.team_id,pg.athlete_id,pg.display_name,pg.starter,pg.did_not_play,pg.dnp_reason,pg.minutes,g.date_et,g.date_utc
                         from player_game pg join games g using(game_id) where g.season=(select max(season) from games) and g.completed) to '{out}'""")
    return c.execute(f"select count(*) from '{out}'").fetchone()[0]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stryke-db", required=True)
    ap.add_argument("--db", required=True)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args(argv)
    d = Path(a.out_dir)
    d.mkdir(parents=True, exist_ok=True)
    n = export_truth(a.stryke_db, d / "pg.parquet")
    from . import calibrate as C
    res = C.run(str(d / "pg.parquet"), a.db)
    res["status_table"] = C.status_table(res)
    res["truth_rows"] = n
    p = d / f"candidate-{dt.datetime.now(dt.timezone.utc):%Y%m%d}.json"
    p.write_text(json.dumps(res, indent=1))
    print(p, res["status_table"])


if __name__ == "__main__":
    main()
