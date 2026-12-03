"""Raw store (append-only revisions) and DuckDB single-writer tests."""

import json

import pytest

from ncaab.stryke.store.db import open_db, writer_lock
from ncaab.stryke.store.raw import RawStore


def test_raw_revisions_append_only(tmp_path):
    rs = RawStore(tmp_path)
    p1, stored1 = rs.put("k", "key1", b'{"a":1}', url="u", status=200,
                         request_sent_at_ns=1, received_at_ns=2)
    assert stored1 and p1 is not None
    # identical content: not stored again, but the poll is logged
    p2, stored2 = rs.put("k", "key1", b'{"a":1}', url="u", status=200,
                         request_sent_at_ns=3, received_at_ns=4)
    assert not stored2 and p2 is None
    # changed content: new revision, previous kept
    p3, stored3 = rs.put("k", "key1", b'{"a":2}', url="u", status=200,
                         request_sent_at_ns=5, received_at_ns=6)
    assert stored3
    revs = rs.revisions("k", "key1")
    assert len(revs) == 2 and rs.latest("k", "key1") == p3
    assert rs.read(revs[0]) == {"a": 1} and rs.read(revs[1]) == {"a": 2}
    meta = rs.latest_meta("k", "key1")
    assert meta["received_at_ns"] == 6 and meta["prev_received_at_ns"] == 2
    polls = [json.loads(line) for line in (tmp_path / "polls").glob("*.jsonl").__iter__().__next__().read_text().splitlines()]
    assert len(polls) == 3 and [p["stored"] for p in polls] == [True, False, True]


def test_single_writer_lock(tmp_path):
    db = tmp_path / "x.duckdb"
    with writer_lock(db):
        con = open_db(db, read_only=False)
        con.close()
        with pytest.raises(RuntimeError, match="second DuckDB writer"):
            with writer_lock(db):
                pass  # pragma: no cover


def test_schema_tables(tmp_path):
    db = tmp_path / "x.duckdb"
    with writer_lock(db):
        con = open_db(db, read_only=False)
        tables = {r[0] for r in con.execute("SHOW TABLES").fetchall()}
        con.close()
    assert {"games", "team_game", "player_game", "plays", "teams", "conferences", "team_conference",
            "rosters", "identity_teams", "identity_players", "availability_signals"} <= tables
