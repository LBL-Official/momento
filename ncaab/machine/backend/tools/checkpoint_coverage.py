"""Coverage + reconciliation of the three checkpoints by season (spec §2). Writes docs/SM_V1_CHECKPOINT_COVERAGE.{json,md}.
  python tools/checkpoint_coverage.py --store ~/MomentoArchive/ncaab/machine/v1 --seasons 2026-27 2025-26 2024-25 --out-dir ../docs [--limit N]"""
import argparse, json, sys, time  # noqa: E401
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ncaab_machine import checkpoints as CP  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--store", required=True)
ap.add_argument("--seasons", nargs="+", default=["2026-27"])
ap.add_argument("--out-dir", required=True)
ap.add_argument("--limit", type=int)
a = ap.parse_args()
db = Path(a.store) / "db" / "ncaab_stryke.duckdb"
rep = {"contract": "ncaab-checkpoint-coverage/1.0", "generated": time.strftime("%Y-%m-%d"), "basis": "event_time (corrected archive; receipt time is reconstructed only)", "seasons": {}}


def pct(k, n):
    return None if not n else round(100.0 * k / n, 2)


for season in a.seasons:
    t0 = time.time()
    rows = list(CP.reconcile(db, season, a.limit))
    n = len(rows)
    blk = {"games_with_plays": n, "seconds": round(time.time() - t0)}
    for cls in ("ALL", "D1_VS_D1", "D1_VS_NONDI", "NONDI_VS_NONDI"):
        rs = [r for r in rows if cls == "ALL" or r["game_class"] == cls]
        m = len(rs)
        c = {"n": m, "pregame": m, "halftime": sum(r["halftime"] for r in rs), "media_2h_observed": sum(r["media_2h"] for r in rs),
             "media_inferred_only": sum(r["media_inferred_only"] for r in rs), "neutral": sum(r["neutral"] for r in rs),
             "overtime": sum(1 for r in rs if (r["periods"] or 2) > 2), "dups_games": sum(1 for r in rs if r["dups"]), "clock_viol_games": sum(1 for r in rs if r["clock_viol"]),
             "score_viol_games": sum(1 for r in rs if r["score_viol"]), "games_with_null_wallclock": sum(1 for r in rs if r["null_wallclock"])}
        c["halftime_pct"], c["media_2h_pct"] = pct(c["halftime"], m), pct(c["media_2h_observed"], m)
        rec = {}
        for key in ("final_replay_vs_games", "last_play_score_vs_games", "box_points_vs_games", "scoring_play_sum_vs_games", "halftime_consistent"):
            vs = [r[key] for r in rs if key in r]
            rec[key] = {"n": len(vs), "match": sum(vs), "pct": pct(sum(vs), len(vs))}
        pp = [(r["poss_replay"], r["poss_box"]) for r in rs if "poss_box" in r]
        if pp:
            d = [x - y for x, y in pp]
            rec["possessions"] = {"n": len(pp), "mean_replay_minus_box": sum(d) / len(d), "mae": sum(abs(x) for x in d) / len(d), "within_3": pct(sum(abs(x) <= 3 for x in d), len(d))}
        pc = [(r["poss_conv"], r["poss_box"]) for r in rs if "poss_conv" in r]
        if pc:
            d2 = [x - y for x, y in pc]
            rec["possessions_box_convention_from_plays"] = {"n": len(pc), "mean_minus_box": sum(d2) / len(d2), "mae": sum(abs(x) for x in d2) / len(d2), "within_1": pct(sum(abs(x) <= 1 for x in d2), len(d2)),
                                                           "note": "same formula on plays vs on box counts: differences are play/box count mismatches only"}
        pr = [(r["pf_rows"], r["pf_box"]) for r in rs if "pf_box" in r]
        if pr:
            rec["fouls_personal_plus_technical_rows"] = {"n": len(pr), "exact": pct(sum(x == y for x, y in pr), len(pr)), "mae": sum(abs(x - y) for x, y in pr) / len(pr)}
        ff = [(r["pf_replay"], r["pf_box"]) for r in rs if "pf_box" in r]
        if ff:
            rec["fouls"] = {"n": len(ff), "exact": pct(sum(x == y for x, y in ff), len(ff)), "mae": sum(abs(x - y) for x, y in ff) / len(ff)}
        mm = [r for r in rs if "minutes_box" in r]
        if mm:
            ok = sum(all(abs(x - r["minutes_expected"]) <= 1.0 for x in r["minutes_box"]) for r in mm)
            rec["minutes_box_200_rule"] = {"n": len(mm), "both_teams_within_1_min": ok, "pct": pct(ok, len(mm))}
        blk[cls] = {"coverage": c, "reconciliation": rec}
    rep["seasons"][season] = blk
    print(season, n, "games", f"{blk['seconds']}s", flush=True)
out = Path(a.out_dir)
(out / "SM_V1_CHECKPOINT_COVERAGE.json").write_text(json.dumps(rep, indent=1))
L = ["# SM V1 checkpoint coverage and reconciliation (spec §2)", "", "Basis: **event-time replay of the stored (corrected) archive**; the store holds no recorded first-receipt times for backfilled games, so receipt-time replay is a reconstruction (wallclock + lag) and is labelled as such. Non-D-I = a team with no D-I conference in the store; reported separately.", ""]
for s, b in rep["seasons"].items():
    L += [f"## {s} — {b['games_with_plays']} completed games with plays", "", "| class | n | pregame | halftime (reliable) | media_2h observed | media inferred-only | OT | neutral |", "|---|---|---|---|---|---|---|---|"]
    for cls in ("ALL", "D1_VS_D1", "D1_VS_NONDI", "NONDI_VS_NONDI"):
        c = b[cls]["coverage"]
        L.append(f"| {cls} | {c['n']} | {c['pregame']} | {c['halftime']} ({c['halftime_pct']}%) | {c['media_2h_observed']} ({c['media_2h_pct']}%) | {c['media_inferred_only']} | {c['overtime']} | {c['neutral']} |")
    L += ["", "Reconciliation (ALL games):", ""]
    for k, v in b["ALL"]["reconciliation"].items():
        L.append(f"- {k}: {json.dumps(v)}")
    c = b["ALL"]["coverage"]
    L += ["", f"Event quality: games with duplicate plays {c['dups_games']}, clock-order violations {c['clock_viol_games']}, score-order violations {c['score_viol_games']}, games with plays lacking wallclock {c['games_with_null_wallclock']} (they cannot be receipt-replayed).", ""]
(out / "SM_V1_CHECKPOINT_COVERAGE.md").write_text("\n".join(L) + "\n")
print("wrote", out / "SM_V1_CHECKPOINT_COVERAGE.md")
