"""Overlay / runtime wiring / API / health tests. Run: uv run --python 3.12 --with numpy --with pandas --with pyarrow --with duckdb --with fastapi --with httpx --with scikit-learn --with pyyaml
   python -m unittest ncaab.injuries.tests.test_overlay   (from the repo root, PYTHONPATH=.:ncaab/machine/backend:ncaab/machine)"""
import datetime as dt
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from ncaab.injuries import overlay as OV, store, health as HL
from ncaab.injuries.hook import STATUS_TABLE

T0 = 1_700_000_000 * 10**9
H = int(3.6e12)


def mkdb(d):
    con = store.connect(Path(d) / "i.sqlite")
    con.execute("INSERT INTO teams VALUES('10','Home U'),('20','Away U')")
    store.add_revision(con, source="covers", skey="/p/1", athlete_id="a1", team_id="10", name="A One", status="OUT", detail="foot", receive_ts_ns=T0)
    store.add_revision(con, source="rotowire_bsky", skey="u2", athlete_id="a2", team_id="20", name="B Two", status="QUESTIONABLE", receive_ts_ns=T0 + H)
    store.add_revision(con, source="rotowire_bsky", skey="u3", athlete_id="a3", team_id="20", name="C Three", status="DOUBTFUL", receive_ts_ns=T0 + H)
    con.commit()
    return con


class Overlay(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.con = mkdb(self.d)

    def test_listings_pit_and_p(self):
        self.assertEqual(OV.listings_at(self.con, ("10", "20"), T0), [])                     # strictly before receipt: nothing
        ls = OV.listings_at(self.con, ("10", "20"), T0 + 2 * H)
        by = {x["athlete_id"]: x for x in ls}
        self.assertEqual(set(by), {"a1", "a2", "a3"})
        self.assertEqual(by["a1"]["p_plays"], STATUS_TABLE["out"])
        self.assertIsNone(by["a3"]["p_plays"])                                               # DOUBTFUL not calibrated: shown, not used
        self.assertEqual(OV.listings_at(self.con, ("10",), T0 + 2 * H)[0]["athlete_id"], "a1")   # team filter
        # events expire (72 h) but the Covers state stands
        late = OV.listings_at(self.con, ("10", "20"), T0 + 80 * H)
        self.assertEqual({x["athlete_id"] for x in late}, {"a1"})

    def test_fp_unchanged_without_listing_and_changes_with_status(self):
        fp, det = OV.merge_availability("base", {"n_signals": 0}, [], T0)
        self.assertEqual(fp, "base")
        l1 = OV.listings_at(self.con, ("10", "20"), T0 + 2 * H)
        fp1, d1 = OV.merge_availability("base", {}, l1, T0)
        self.assertNotEqual(fp1, "base")
        store.add_revision(self.con, source="rotowire_bsky", skey="u9", athlete_id="a2", team_id="20", name="B Two", status="OUT", receive_ts_ns=T0 + 3 * H)
        self.con.commit()
        fp2, _ = OV.merge_availability("base", {}, OV.listings_at(self.con, ("10", "20"), T0 + 4 * H), T0)
        self.assertNotEqual(fp1, fp2)                                                        # a status change = new fingerprint = lineup_change rerun
        # and a listing that arrives AFTER the cutoff does not change the fingerprint of that cutoff
        fp3, _ = OV.merge_availability("base", {}, OV.listings_at(self.con, ("10", "20"), T0 + 2 * H), T0)
        self.assertEqual(fp1, fp3)

    def test_overlay_candidates(self):
        ls = OV.listings_at(self.con, ("10", "20"), T0 + 2 * H)
        cands = [{"athlete": "a1", "p_play": 0.8}, {"athlete": "zz", "p_play": 0.7}, {"athlete": "a3", "p_play": 0.6}]
        out = OV.overlay_candidates(cands, ls)
        self.assertEqual(out[0]["p_play"], STATUS_TABLE["out"]); self.assertEqual(out[0]["p_play_participation"], 0.8)
        self.assertEqual(out[1]["p_play"], 0.7)
        self.assertEqual(out[2]["p_play"], 0.6); self.assertEqual(out[2]["listing"]["status"], "DOUBTFUL")


class Wiring(unittest.TestCase):
    """install() on the REAL classes with their originals replaced by fakes; everything restored afterwards."""
    def setUp(self):
        from ncaab_machine import supervisor as SUP
        from ncaab_machine.mm import avail as AV, dataset as DS, runtime as RT
        self.mods = (SUP, AV, DS, RT)
        self.saved = (SUP.StrykeDbProvider.availability, AV.AvailLayer.game_features, AV.AvailLayer.candidates, DS.Store.avail, RT.game_dict)
        self.d = tempfile.mkdtemp(); self.con = mkdb(self.d)
        os.environ["NCAAB_INJURY_DB"] = str(Path(self.d) / "i.sqlite"); os.environ["NCAAB_MACHINE_DATA"] = self.d
        SUP.StrykeDbProvider.availability = lambda self_, game, as_of: ("basefp", {"n_signals": 0})
        AV.AvailLayer.candidates = lambda self_, team, gid, date_et: [{"athlete": "a1", "p_play": 0.8}] if team == "10" else [{"athlete": "a2", "p_play": 0.9}]
        AV.AvailLayer.game_features = lambda self_, g, date_et=None: {s: {"c": self_.candidates(g[s], g["gid"], "d")} for s in ("home", "away")}
        DS.Store.avail = lambda self_, g: self_.__dict__.setdefault("_avail", {}).setdefault(g["gid"], {"computed_with": g.get("cutoff_ns"), "n": len(self_.layer.game_features(g)["home"]["c"])})
        import ncaab.injuries.runtime_main as RM
        self.RM = RM
        RM.STATE.update({"installed": False, "error": None, "calls": 0})

    def tearDown(self):
        SUP, AV, DS, RT = self.mods
        (SUP.StrykeDbProvider.availability, AV.AvailLayer.game_features, AV.AvailLayer.candidates, DS.Store.avail, RT.game_dict) = self.saved
        os.environ.pop("NCAAB_INJURY_DB", None); os.environ.pop("NCAAB_MACHINE_DATA", None)

    def test_install_and_behaviour(self):
        SUP, AV, DS, RT = self.mods
        self.assertTrue(self.RM.install())
        game = SimpleNamespace(home="10", away="20", gid="g1")
        asof = dt.datetime.fromtimestamp((T0 + 2 * H) / 1e9, dt.timezone.utc)
        fp, det = SUP.StrykeDbProvider.availability(None, game, asof)
        self.assertNotEqual(fp, "basefp"); self.assertEqual(len(det["listings"]), 3)
        fp0, _ = SUP.StrykeDbProvider.availability(None, game, dt.datetime.fromtimestamp(T0 / 1e9 - 1, dt.timezone.utc))
        self.assertEqual(fp0, "basefp")                                                     # before any receipt: base fingerprint untouched
        inp = SimpleNamespace(gid="g1", date_et="2026-12-04", home="10", away="20", neutral=False, cutoff=asof)
        g = RT.game_dict(inp)
        self.assertEqual(g["cutoff_ns"], int(asof.timestamp() * 1e9))
        layer = AV.AvailLayer.__new__(AV.AvailLayer)
        f = AV.AvailLayer.game_features(layer, g)
        self.assertEqual(f["home"]["c"][0]["p_play"], STATUS_TABLE["out"])                  # a1 listed OUT
        self.assertEqual(f["away"]["c"][0]["p_play"], STATUS_TABLE["questionable"])          # a2 listed QUESTIONABLE
        # without cutoff (e.g. historical walk) the candidates are NOT touched
        self.assertEqual(layer.candidates("10", "g1", "d")[0]["p_play"], 0.8)
        # Store cache is keyed per cutoff: a rerun at a later cutoff is recomputed
        st = DS.Store.__new__(DS.Store); st.layer = layer; st._avail = {}
        a1 = DS.Store.avail(st, dict(g)); g2 = dict(g, cutoff_ns=g["cutoff_ns"] + 10**9)
        a2 = DS.Store.avail(st, g2)
        self.assertEqual((a1["computed_with"], a2["computed_with"]), (g["cutoff_ns"], g2["cutoff_ns"]))
        hb = Path(self.d) / "injury_overlay.json"
        self.assertTrue(hb.exists() and '"installed": true' in hb.read_text())

    def test_missing_target_is_loud_not_fatal(self):
        SUP, AV, DS, RT = self.mods
        del_attr = DS.Store.avail
        try:
            delattr(DS.Store, "avail")
            self.assertFalse(self.RM.install())
            self.assertIn("error", (Path(self.d) / "injury_overlay.json").read_text())
        finally:
            DS.Store.avail = del_attr

    def test_passthrough_without_store(self):
        SUP, AV, DS, RT = self.mods
        os.environ["NCAAB_INJURY_DB"] = str(Path(self.d) / "nope.sqlite")
        self.assertTrue(self.RM.install())
        fp, det = SUP.StrykeDbProvider.availability(None, SimpleNamespace(home="10", away="20", gid="g"), dt.datetime.now(dt.timezone.utc))
        self.assertEqual(fp, "basefp")


class Api(unittest.TestCase):
    def test_game_endpoint_and_health(self):
        d = tempfile.mkdtemp(); mkdb(d)
        os.environ["NCAAB_INJURY_DB"] = str(Path(d) / "i.sqlite"); os.environ["NCAAB_MACHINE_DATA"] = d
        sq = sqlite3.connect(Path(d) / "supervisor.sqlite")
        sq.execute("CREATE TABLE triggers(gid TEXT, home TEXT, away TEXT, tip TEXT, created_at TEXT)")
        tip = dt.datetime.fromtimestamp((T0 + 5 * H) / 1e9, dt.timezone.utc).isoformat()
        sq.execute("INSERT INTO triggers VALUES('g1','10','20',?, 'x')", [tip]); sq.commit(); sq.close()
        try:
            from ncaab.injuries import api_router as AR
            r = AR.injuries_game("g1", asof=dt.datetime.fromtimestamp((T0 + 2 * H) / 1e9, dt.timezone.utc).isoformat())
            self.assertTrue(r["available"]); self.assertEqual(r["n_listed"], 3)
            home = r["home"]["listed"][0]
            self.assertEqual((home["player"], home["status"], home["source"], home["body_part"]), ("A One", "OUT", "covers", "foot"))
            self.assertEqual(home["p_plays"], STATUS_TABLE["out"]); self.assertIn("received_at", home)
            self.assertIn("No listing is NOT evidence", r["coverage"]["text"]); self.assertEqual(r["as_of"][:4], "2023")
            self.assertEqual(AR.injuries_game("g1", asof=dt.datetime.fromtimestamp(T0 / 1e9, dt.timezone.utc).isoformat())["n_listed"], 0)   # PIT: nothing before receipt
            with self.assertRaises(Exception):
                AR.injuries_game("nope")
            rep = AR.injuries_health()
            self.assertFalse(rep["healthy"])                                                 # no fetch rows in the fixture: covers/bluesky stale, overlay file missing
        finally:
            os.environ.pop("NCAAB_INJURY_DB"); os.environ.pop("NCAAB_MACHINE_DATA")

    def test_health_ok_path(self):
        d = tempfile.mkdtemp(); con = mkdb(d)
        now = time.time_ns()
        store.log_fetch(con, "covers", "u", now, 200, 10, None, b"x", 120); store.log_fetch(con, "rotowire_bsky", "a", now, 200, 10, None, b"x", 50)
        con.executemany("INSERT INTO athletes VALUES(?,?,?,?)", [("10", str(i), "n", now) for i in range(4500)]); con.commit()
        import json
        (Path(d) / "ov.json").write_text(json.dumps({"installed": True, "error": None, "calls": 3, "listings_last": 1, "heartbeat_utc": dt.datetime.now(dt.timezone.utc).isoformat()}))
        rep = HL.report(str(Path(d) / "i.sqlite"), str(Path(d) / "ov.json"))
        self.assertTrue(rep["healthy"], rep)
        self.assertEqual(HL.main(["--db", str(Path(d) / "i.sqlite"), "--overlay", str(Path(d) / "ov.json")]), 0)


if __name__ == "__main__":
    unittest.main()
