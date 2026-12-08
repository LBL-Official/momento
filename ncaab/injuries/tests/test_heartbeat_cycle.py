"""2026-12-07: the injury-overlay heartbeat (<NCAAB_MACHINE_DATA>/injury_overlay.json) is written on EVERY supervisor cycle, not only when `availability` runs."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path


class HeartbeatEveryCycle(unittest.TestCase):
    def test_cycle_updates_heartbeat(self):
        from ncaab_machine import supervisor as SUP
        from ncaab_machine.mm import avail as AV, dataset as DS, runtime as RT
        import ncaab.injuries.runtime_main as RM
        saved = (SUP.StrykeDbProvider.availability, AV.AvailLayer.game_features, AV.AvailLayer.candidates, DS.Store.avail, RT.game_dict, SUP.Supervisor.cycle)
        d = tempfile.mkdtemp()
        os.environ["NCAAB_MACHINE_DATA"] = d
        os.environ["NCAAB_INJURY_DB"] = str(Path(d) / "none.sqlite")
        calls = []
        try:
            SUP.Supervisor.cycle = lambda self_, *a, **k: calls.append(1) or {"ok": True}
            RM.STATE.update({"installed": False, "error": None, "calls": 0, "cycles": 0, "_hb": 0})
            self.assertTrue(RM.install())
            hb = Path(d) / "injury_overlay.json"
            t0 = json.loads(hb.read_text())["heartbeat_utc"]
            for k in range(3):
                RM.STATE["_hb"] = 0                      # the 30 s throttle: a real cycle is >= 60 s apart
                self.assertEqual(SUP.Supervisor.cycle(object()), {"ok": True})
                doc = json.loads(hb.read_text())
                self.assertEqual(doc["cycles"], k + 1)
                time.sleep(0.01)
            self.assertGreater(doc["heartbeat_utc"], t0)
            self.assertEqual(doc["calls"], 0)           # no availability call happened: the old heartbeat would not have moved
            self.assertEqual(len(calls), 3)
        finally:
            (SUP.StrykeDbProvider.availability, AV.AvailLayer.game_features, AV.AvailLayer.candidates, DS.Store.avail, RT.game_dict, SUP.Supervisor.cycle) = saved
            os.environ.pop("NCAAB_INJURY_DB", None)
            os.environ.pop("NCAAB_MACHINE_DATA", None)


if __name__ == "__main__":
    unittest.main()
