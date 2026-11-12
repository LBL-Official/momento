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
    def test_evidence_table_cohorts_and_execution(self):
        g = "KXNHLGAME-26NOV11TBBUF"
        dec = [{"ts": 10 + i, "kind": "SHOCK_RESOLVED", "game": g, "team": "TB", "is_underdog": True, "delta_pp": dp, "kalshi_moved": mv, "kalshi_minus_pin_ms": ms, "div_pp_at_detect": 2.5,
                "postonly_policy_c_cents": 58, "traded": False} for i, (dp, mv, ms) in enumerate([(4.0, True, 800.0), (6.0, True, 1500.0), (8.0, False, None), (9.0, True, -200.0)])]
        dec += [{"ts": 30, "kind": "BUY_NO_SENT", "game": g, "ack_ms": 150, "signal_to_send_ms": 40}, {"ts": 31, "kind": "MARKOUT", "game": g, "h": 10.0, "no_mid": 0.60, "bid_c": 58}]
        (Path(d) / "bot/decisions.jsonl").write_text("\n".join(json.dumps(r) for r in dec))
        (Path(d) / "bot/ledger.jsonl").write_text(json.dumps({"game": g, "entry_no_c": 58, "sim_filled": 10, "ordered": 12, "cancel": None, "demo_fill": 0, "underdog_won": True, "final": [1, 2], "hold_net_pnl_c": 100.0, "markouts": [], "policies": {"GAIN_2C": {"net_pnl_c": 12.5}}}) + "\n")
        analyze.main()
        rows = {r["cohort"]: r for r in csv.DictReader(open(analyze.OUT / "evidence_table.csv"))}
        self.assertEqual(rows["shock>=3pp"]["shocks"], "4"); self.assertEqual(rows["shock>=5pp"]["shocks"], "3"); self.assertEqual(rows["shock>=7pp"]["shocks"], "2")   # cohorts nest, none dropped
        self.assertEqual(rows["shock>=3pp"]["kalshi_moved_pct"], "75.0"); self.assertEqual(rows["shock>=3pp"]["pinnacle_first_pct"], "66.7")                            # 2 of 3 moved leads are >= 0
        ex = json.load(open(analyze.OUT / "evidence_execution.json"))
        self.assertEqual(ex["order_ack_ms_median"], 150.0); self.assertEqual(ex["markout_10s_c_median"], 2.0); self.assertEqual(ex["net_pnl_c_GAIN_2C_mean"], 12.5); self.assertEqual(ex["sim_fill_rate_pct"], 100.0)
    def test_false_positive_is_kept(self):
        (Path(d) / "bot/tape/20261111.jsonl").write_text("\n".join(json.dumps(row(t, 60, 62, 36, 38)) for t in range(40, 80)))
        dec = [{"ts": 50.0, "kind": "PIN_SHOCK", "game": "KXNHLGAME-26NOV11TBBUF", "side": "BUF", "is_underdog": True, "delta_pp": 8.0, "pin_rt": 50.0, "pin_age_s": 0.3, "ge5": True, "ge7": True, "period": 2, "remaining_s": 400}]
        (Path(d) / "bot/decisions.jsonl").write_text("\n".join(json.dumps(r) for r in dec))
        analyze.main()
        mc = list(csv.DictReader(open(analyze.OUT / "matched_control_comparison.csv")))
        self.assertTrue(any(r["group"] == "B_NO_GOAL" for r in mc))
if __name__ == "__main__": unittest.main()
