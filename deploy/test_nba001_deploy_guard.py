import importlib.util, json, os, tempfile, unittest

spec = importlib.util.spec_from_file_location("g", os.path.join(os.path.dirname(__file__), "nba001-deploy-guard.py"))
g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
NOW = 1_000_000


def mk(status=None, room=None, wal=False):
    d = tempfile.mkdtemp()
    if status is not None:
        json.dump(status, open(os.path.join(d, "status.json"), "w"))
    if room is not None:
        json.dump(room, open(os.path.join(d, "v1_control_room.json"), "w"))
    if wal:
        os.mkdir(os.path.join(d, "wal"))
    return d


def room(positions=(), resting=0, unknown=0, age=1000, ok=True):
    return {"account": {"last_reconciliation": {"positions": list(positions), "resting_orders": resting, "ok": ok},
                        "last_reconciliation_age_ms": age},
            "execution": {"outbox": {"unknown_in_outbox": unknown}}}


class T(unittest.TestCase):
    def v(self, d):
        return g.verdict(d, NOW)

    def test_fresh_install_allowed(self):
        self.assertTrue(self.v(mk())[0])

    def test_wal_without_status_aborts(self):
        ok, why = self.v(mk(wal=True))
        self.assertFalse(ok); self.assertIn("DEPLOY_ABORT_LIVE_EXPOSURE", why)

    def test_stale_heartbeat_aborts(self):
        self.assertFalse(self.v(mk({"heartbeat_at": NOW - 500}))[0])

    def test_guard_flat_allows_exposed_and_unknown_abort(self):
        hb = {"heartbeat_at": NOW}
        self.assertTrue(self.v(mk({**hb, "deploy_guard": {"state": "FLAT"}}))[0])
        for st in ("EXPOSED", "UNKNOWN", None, "flat"):
            ok, why = self.v(mk({**hb, "deploy_guard": {"state": st}}))
            self.assertFalse(ok); self.assertIn("DEPLOY_ABORT_LIVE_EXPOSURE", why)

    def test_legacy_requires_fresh_flat_exchange_evidence(self):
        hb = {"heartbeat_at": NOW}
        self.assertTrue(self.v(mk(hb, room()))[0])
        self.assertFalse(self.v(mk(hb, room(positions=[["T", 400]])))[0])
        self.assertFalse(self.v(mk(hb, room(resting=1)))[0])
        self.assertFalse(self.v(mk(hb, room(unknown=1)))[0])
        self.assertFalse(self.v(mk(hb, room(age=120_000)))[0])
        self.assertFalse(self.v(mk(hb, room(ok=False)))[0])
        self.assertFalse(self.v(mk(hb))[0], "no evidence at all")

    def test_a_fresh_migration_record_with_no_new_log_proves_flat_even_with_a_stale_heartbeat(self):
        d = mk({"heartbeat_at": NOW - 5000, "deploy_guard": {"state": "FLAT"}})
        rec = {"schema": "first79_migration_v1", "migrated_at_ms": NOW * 1000 - 30_000}
        json.dump(rec, open(os.path.join(d, "wal_migration.json"), "w"))
        self.assertEqual(self.v(d), (True, "MIGRATED_FROM_PROVEN_FLAT_STATE"))
        # a stale record, a new log, or a wrong schema is not proof
        json.dump({**rec, "migrated_at_ms": NOW * 1000 - 700_000}, open(os.path.join(d, "wal_migration.json"), "w"))
        self.assertFalse(self.v(d)[0])
        json.dump(rec, open(os.path.join(d, "wal_migration.json"), "w"))
        open(os.path.join(d, "replay.jsonl"), "w").write("{}\n")
        self.assertFalse(self.v(d)[0])
        os.remove(os.path.join(d, "replay.jsonl"))
        json.dump({**rec, "schema": "other"}, open(os.path.join(d, "wal_migration.json"), "w"))
        self.assertFalse(self.v(d)[0])

    def test_malformed_status_aborts(self):
        d = tempfile.mkdtemp(); open(os.path.join(d, "status.json"), "w").write("{nope")
        self.assertFalse(self.v(d)[0])


if __name__ == "__main__":
    unittest.main()
