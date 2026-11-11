import json, os, sys, tempfile, unittest
from pathlib import Path
d = tempfile.mkdtemp(); os.environ["NHL_DATA"] = d
(Path(d) / "bot/tape").mkdir(parents=True)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analyze

def row(t, hb, ha, ab, aa, p=0.4):
    return {"t": t, "ev": "KXNHLGAME-26NOV11TBBUF", "pre": 0.4, "pin": {"p_home": p, "rt": t}, "k": {"home": {"b": hb, "a": ha, "bs": 10, "as": 10}, "away": {"b": ab, "a": aa, "bs": 10, "as": 10}}}

class T(unittest.TestCase):
    def test_lead_lag(self):
        tape = [row(t, 60, 62, 36, 38) for t in range(100, 110)] + [row(t, 74, 76, 22, 24, 0.7) for t in range(110, 130)]
        (Path(d) / "bot/tape/20261111.jsonl").write_text("\n".join(json.dumps(r) for r in tape))
        dec = [{"ts": 108.0, "kind": "PIN_SHOCK", "game": "KXNHLGAME-26NOV11TBBUF", "side": "BUF", "is_underdog": True, "delta_pp": 30.0, "pin_rt": 108.0, "pin_age_s": 0.3},
               {"ts": 120.0, "kind": "SCORE_CHANGE", "game": "KXNHLGAME-26NOV11TBBUF", "espn_seen_ts": 119.0, "category": "TARGET_DOG_1_TO_2", "from": [1, 0], "to": [2, 0],
                "period": 2, "remaining_s": 400, "underdog": "BUF", "scorer": "BUF", "dog_lead_before": 1, "dog_lead_after": 2}]
        (Path(d) / "bot/decisions.jsonl").write_text("\n".join(json.dumps(r) for r in dec))
        analyze.main()
        import csv
        r = list(csv.DictReader(open(analyze.OUT / "pinnacle_kalshi_lead_lag.csv")))[0]
        self.assertEqual(float(r["kalshi_minus_pin_s"]), 2.0)        # Kalshi mid moved at t=110, Pinnacle received at 108
        self.assertEqual(float(r["espn_minus_pin_s"]), 11.0)         # ESPN saw it 11 s after Pinnacle
        self.assertEqual(r["espn_category"], "TARGET_DOG_1_TO_2")
if __name__ == "__main__": unittest.main()
