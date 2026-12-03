"""Kalshi archive reader: registry mapping orientation, topbook sampling, PIT (no future rows), idempotent state."""
from __future__ import annotations

import datetime as dt
import json

import duckdb
import pytest

from ncaab_machine import kalshi_archive as KA

NOW = dt.datetime(2026, 12, 5, 15, 40, tzinfo=dt.timezone.utc)
NS = lambda m, s=0: int((dt.datetime(2026, 12, 5, 15, 0, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=m, seconds=s)).timestamp() * 1e9)  # noqa: E731


def game(gid, code_h, code_a, start="2026-12-05T17:00:00Z", event="KXNCAAMBGAME-26DEC05ARIZSJU"):
    return {"game_key": event, "sport": "NCAAB", "tickers": [f"{event}-{code_a}", f"{event}-{code_h}"], "home_code": code_h, "away_code": code_a,
            "espn_game_id": gid, "scheduled_start_utc": start, "mapping_authority": "ESPN_SCOREBOARD_ABBREV_ALIAS_DATE", "mapping_confidence": "ALIAS", "p5_vs_p5": False}


@pytest.fixture()
def arch(tmp_path):
    reg = tmp_path / "registry" / "games"
    reg.mkdir(parents=True)
    (reg / "2026-12-05.json").write_text(json.dumps({"schedule_date": "2026-12-05", "games": [
        game("401", "SJU", "ARIZ"), {**game("402", "XXX", "YYY", event="KXNCAAMBGAME-26DEC05YYYXXX"), "home_code": "ZZZ"},   # unorientable: skipped
        {**game("9", "A", "B"), "sport": "NBA"}]}))
    part = tmp_path / "normalized" / "topbook" / "date=2026-12-05" / "hour=15"
    part.mkdir(parents=True)
    E = "KXNCAAMBGAME-26DEC05ARIZSJU"
    rows = [(f"{E}-SJU", NS(1), 4000, 4200, 500, 400, "TRUSTED"), (f"{E}-ARIZ", NS(1, 1), 5700, 5900, 100, 100, "TRUSTED"),
            (f"{E}-SJU", NS(1, 20), 4100, 4300, 500, 400, "TRUSTED"),       # < 60 s after the previous emission: sampled out
            (f"{E}-SJU", NS(3), 4400, 4600, 500, 400, "TRUSTED"), (f"{E}-SJU", NS(5), 9000, 9100, 1, 1, "UNCERTAIN"),
            (f"{E}-SJU", NS(80), 5000, 5200, 1, 1, "TRUSTED")]              # future: after NOW
    con = duckdb.connect()
    con.execute("CREATE TABLE t (ticker VARCHAR, wall_ns BIGINT, best_bid_e4 INT, best_ask_e4 INT, bid_qty_h BIGINT, ask_qty_h BIGINT, trust VARCHAR)")
    con.executemany("INSERT INTO t VALUES (?,?,?,?,?,?,?)", rows)
    con.execute(f"COPY t TO '{part}/part-1.parquet' (FORMAT PARQUET)")
    con.close()
    return tmp_path


def test_mapping_orients_home_and_skips_unorientable(arch):
    m = KA.load_mapping(arch)
    assert set(m) == {"401"} and m["401"]["home_ticker"].endswith("-SJU") and m["401"]["away_ticker"].endswith("-ARIZ")


def test_quotes_sampled_normalised_and_pit(arch, tmp_path):
    src = KA.ArchiveQuoteSource(arch, state_path=tmp_path / "st.json", min_interval_s=60)
    rows = src.fetch(NOW)
    assert [r["captured_at_ns"] for r in rows] == [NS(1), NS(3)]               # 15:01 (home only so far), 15:03; sampled, UNCERTAIN and future dropped
    r0, r1 = rows
    assert r0["gid"] == "401" and r0["source"] == "kalshi" and r0["p_home_mid_raw"] == pytest.approx(0.41)
    assert r0["p_home"] == pytest.approx(0.41) and r0["away_mid"] is None  # away not quoted yet: raw home mid
    assert r1["p_home"] == pytest.approx(0.45 / (0.45 + 0.58))  # normalised with the away mid (< 120 s old) and all(r["captured_at_ns"] <= int(NOW.timestamp() * 1e9) for r in rows)
    assert src.fetch(NOW) == []                                              # idempotent through the state file
    # a later fetch sees the (now past) 16:20 row
    later = dt.datetime(2026, 12, 5, 16, 30, tzinfo=dt.timezone.utc)
    assert [r["p_home"] for r in KA.ArchiveQuoteSource(arch, state_path=tmp_path / "st.json").fetch(later)] != []


def test_no_archive_means_no_rows(tmp_path):
    assert KA.ArchiveQuoteSource(tmp_path / "nope", state_path=tmp_path / "s.json").fetch(NOW) == []
