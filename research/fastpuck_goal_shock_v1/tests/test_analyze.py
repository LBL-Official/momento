import csv, json, os, sys, tempfile, unittest
from pathlib import Path
d = tempfile.mkdtemp(); os.environ["NHL_DATA"] = d
(Path(d) / "bot/tape").mkdir(parents=True)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analyze
analyze.OUT = Path(d) / "out"            # never write synthetic results into the real out/

def row(t, hb, ha, ab, aa, p=0.4):
    return {"t": t, "ev": "KXNHLGAME-26NOV11TBBUF", "pre": 0.4, "pin": {"p_home": p, "rt": t}, "k": {"home": {"b": hb, "a": ha, "bs": 10, "as": 10}, "away": {"b": ab, "a": aa, "bs": 10, "as": 10}}}

class T(unittest.TestCase):
    def test_groups_lead_lag_and_detector(self):
        tape = [row(t, 60, 62, 36, 38) for t in range(100, 110)] + [row(t, 74, 76, 22, 24, 0.7) for t in range(110, 130)]
        (Path(d) / "bot/tape/20261111.jsonl").write_text("\n".join(json.dumps(r) for r in tape))
        dec = [{"ts": 108.0, "kind": "PIN_SHOCK", "game": "KXNHLGAME-26NOV11TBBUF", "side": "BUF", "is_underdog": True, "delta_pp": 30.0, "pin_rt": 108.0, "pin_age_s": 0.3, "ge5": True, "ge7": True, "period": 2, "remaining_s": 400},
               {"ts": 120.0, "kind": "SCORE_CHANGE", "game": "KXNHLGAME-26NOV11TBBUF", "espn_seen_ts": 119.0, "category": "TARGET_DOG_1_TO_2", "from": [1, 0], "to": [2, 0],
                "period": 2, "remaining_s": 400, "underdog": "BUF", "scorer": "BUF", "dog_lead_before": 1, "dog_lead_after": 2}]
        (Path(d) / "bot/decisions.jsonl").write_text("\n".join(json.dumps(r) for r in dec))
        analyze.main()
        ll = list(csv.DictReader(open(analyze.OUT / "pinnacle_kalshi_lead_lag.csv")))[0]
        self.assertEqual(float(ll["kalshi_minus_pin_s"]), 2.0)       # Kalshi moved at 110, Pinnacle received at 108: Pinnacle first by 2 s
        self.assertEqual(float(ll["espn_minus_pin_s"]), 11.0)        # ESPN 11 s after Pinnacle
        self.assertEqual(ll["group"], "A_TARGET")
        gd = list(csv.DictReader(open(analyze.OUT / "goal_detector_metrics.csv")))
        self.assertEqual(gd[1]["threshold_pp"], "5"); self.assertEqual(gd[1]["true_positive"], "1"); self.assertEqual(gd[1]["precision"], "1.0")
    def test_false_positive_is_kept(self):
        (Path(d) / "bot/tape/20261111.jsonl").write_text("\n".join(json.dumps(row(t, 60, 62, 36, 38)) for t in range(40, 80)))
        dec = [{"ts": 50.0, "kind": "PIN_SHOCK", "game": "KXNHLGAME-26NOV11TBBUF", "side": "BUF", "is_underdog": True, "delta_pp": 8.0, "pin_rt": 50.0, "pin_age_s": 0.3, "ge5": True, "ge7": True, "period": 2, "remaining_s": 400}]
        (Path(d) / "bot/decisions.jsonl").write_text("\n".join(json.dumps(r) for r in dec))
        analyze.main()
        mc = list(csv.DictReader(open(analyze.OUT / "matched_control_comparison.csv")))
        self.assertTrue(any(r["group"] == "B_NO_GOAL" for r in mc))
if __name__ == "__main__": unittest.main()
