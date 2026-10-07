#!/usr/bin/env python3
"""Reproduce the 2026 NBA preseason FIRST80 record from the ARCHIVE (not from the repo warehouse).

Inputs (all inside the archive root, nothing hard-coded to "8 games"):
  * registry/games/*.json            discovered games (explicit Kalshi + ESPN ids)
  * games/.../venue/venue_candles_1m.parquet    Kalshi 1-minute candles recorded by backfill
  * games/.../espn/espn_plays.parquet            ESPN play-by-play (wall clock, period, clock, score)
  * games/.../backfill|rest/status.parquet       settlement results
  * games/.../manifest.json                      book-availability class

Method = research/preseason_compare/analyze.py: quality bars (two-sided, spread <= 10c), first in-game
bar with bid close >= 80 on EITHER team's YES contract, quarter/clock snapped to the last ESPN play at
or before the bar end, lane = Q2/Q3 with 0 < clock <= 12:00, hold = buy at 80, maker fee only, hold to
settlement. All arithmetic is on integers (e4 prices truncated to whole cents as the original does).

    ROLLER/.venv/bin/python research/live_microstructure_2026_27/reproduce_preseason.py [--root R] [--out D]

PROXY_NOT_EXACT: 1-minute candles, not ticks. Research only; submits nothing.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
from bisect import bisect_right
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq

REPO = Path(__file__).resolve().parents[2]
T = 80
MAX_SPREAD = 10
MAKER_FEE_CENTS_AT_80 = 100 * 0.0175 * T / 100 * (1 - T / 100)      # 0.28c, as in analyze.py
PRESEASON_START = "2026-10-01"


def game_dir(root: Path, g: dict, ds: str) -> Path:
    return root / "games" / g["sport"] / ds / g["game_key"]


def read_plays(gdir: Path):
    p = gdir / "espn" / "espn_plays.parquet"
    if not p.exists():
        return None
    t = pq.read_table(p, columns=["wallclock_ns", "period", "clock_ms", "home_score", "away_score"]).to_pylist()
    rows = [r for r in t if r["wallclock_ns"] and r["period"] is not None and r["clock_ms"] is not None]
    rows.sort(key=lambda r: r["wallclock_ns"])
    ts = [r["wallclock_ns"] // 1_000_000_000 for r in rows]
    return ts, rows


def read_bars(gdir: Path, ticker: str) -> dict[int, dict]:
    p = gdir / "venue" / "venue_candles_1m.parquet"
    out: dict[int, dict] = {}
    if not p.exists():
        return out
    for r in pq.read_table(p).to_pylist():
        if r["ticker"] != ticker:
            continue
        bid, ask = r["yes_bid_close_e4"], r["yes_ask_close_e4"]
        if bid is None or ask is None or bid > ask:
            continue
        bid, ask = bid // 100, ask // 100
        if bid < 1 or ask > 99 or ask - bid > MAX_SPREAD:          # the original quality filter
            continue
        out[int(r["period_end_ts"])] = {"bid": bid, "ask": ask}
    return out


def results(gdir: Path) -> dict[str, str]:
    res: dict[str, str] = {}
    for sub in ("backfill", "rest"):
        p = gdir / sub / "status.parquet"
        if not p.exists():
            continue
        for r in pq.read_table(p, columns=["ticker", "result"]).to_pylist():
            if r["ticker"] and r["result"]:
                res[r["ticker"]] = r["result"].lower()
    return res


def lane_of(period: int, rem: float) -> str:
    if period == 2 and 0 < rem <= 720:
        return "Q2"
    if period == 3 and 0 < rem <= 720:
        return "Q3"
    return ""


def analyze(root: Path, g: dict, ds: str) -> dict | None:
    gdir = game_dir(root, g, ds)
    plays = read_plays(gdir)
    if plays is None or len(plays[0]) < 50:
        return None
    pts, prow = plays
    home_t, away_t = f"{g['game_key']}-{g['home_code']}", f"{g['game_key']}-{g['away_code']}"
    res = results(gdir)
    if "yes" not in {res.get(home_t), res.get(away_t)}:
        return None                                                  # not settled
    H, A = read_bars(gdir, home_t), read_bars(gdir, away_t)
    tip, end = pts[0], pts[-1]
    ig = sorted(t for t in set(H) | set(A) if tip < t <= end + 60)
    bars = {home_t: H, away_t: A}
    touch = None
    for t in ig:
        for tk in (home_t, away_t):                                  # home first at equal timestamps
            x = bars[tk].get(t)
            if x and x["bid"] >= T:
                touch = (t, tk)
                break
        if touch:
            break
    man = {}
    try:
        man = json.loads((gdir / "manifest.json").read_text())
    except (OSError, ValueError):
        pass
    row = {"game": f"{g['away_code']} @ {g['home_code']}", "date": ds, "game_key": g["game_key"],
           "book_availability_class": man.get("book_class"), "manifest_classification": man.get("classification"),
           "final_home": prow[-1]["home_score"], "final_away": prow[-1]["away_score"],
           "winner": (home_t if res.get(home_t) == "yes" else away_t).rsplit("-", 1)[1],
           "n_quality_bars_in_game": len(ig), "first80_team": "", "lane": "NO_TOUCH"}
    if touch:
        t0, tk = touch
        i = bisect_right(pts, t0) - 1
        sn = prow[i] if i >= 0 else None
        period = sn["period"] if sn else None
        rem = sn["clock_ms"] / 1000.0 if sn else None
        won = res.get(tk) == "yes"
        row.update({
            "first80_team": tk.rsplit("-", 1)[1], "first80_ts": t0,
            "first80_utc": datetime.fromtimestamp(t0, tz=timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "period": period, "clock_s": rem, "lane": lane_of(period, rem) if sn else "",
            "bid_at_touch": bars[tk][t0]["bid"], "ask_at_touch": bars[tk][t0]["ask"],
            "settlement": res.get(tk), "hold_won": int(won),
            "hold_net_cents": round((100 - T - MAKER_FEE_CENTS_AT_80) if won else (-T - MAKER_FEE_CENTS_AT_80), 2)})
    return row


def load_registry(root: Path) -> list[tuple[str, dict]]:
    out = []
    for p in sorted((root / "registry" / "games").glob("*.json")):
        d = json.loads(p.read_text())
        for g in d["games"]:
            out.append((d["schedule_date"], g))
    return out


def compare(rows: list[dict], old_csv: Path) -> list[dict]:
    """Field-by-field comparison with research/preseason_compare/games_2026_preseason.csv."""
    if not old_csv.exists():
        return [{"note": f"{old_csv} not found; nothing to compare"}]
    old = {(r["date"], r["away"], r["home"]): r for r in csv.DictReader(open(old_csv))}
    diffs = []
    for r in rows:
        away, home = r["game"].split(" @ ")
        o = old.get((r["date"], away, home))
        if o is None:
            diffs.append({"game": r["game"], "issue": "NOT_IN_PREVIOUS_REPORT"})
            continue
        checks = [("first80_team", r["first80_team"], o["first80_team"]),
                  ("first80_ts", str(r.get("first80_ts", "")), str(o["first80_ts"]).split(".")[0]),
                  ("period", str(r.get("period", "")), str(o["first80_period"]).split(".")[0]),
                  ("lane", r["lane"], o["first80_lane"]),
                  ("bid_at_touch", str(r.get("bid_at_touch", "")), str(o["first80_bid"]).split(".")[0]),
                  ("ask_at_touch", str(r.get("ask_at_touch", "")), str(o["first80_ask"]).split(".")[0]),
                  ("hold_won", str(r.get("hold_won", "")), str(o["first80_team_won"]).split(".")[0])]
        cs = r.get("clock_s")
        oc = o.get("first80_clock_s")
        if cs not in (None, "") and oc not in (None, ""):
            checks.append(("clock_s", f"{float(cs):.1f}", f"{float(oc):.1f}"))
        for name, mine, theirs in checks:
            if mine != theirs:
                diffs.append({"game": r["game"], "field": name, "archive": mine, "previous_report": theirs})
    return diffs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.environ.get("MOMENTO_ARCHIVE_ROOT", str(Path.home() / "MomentoArchive" / "2026-27")))
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "reports"))
    ap.add_argument("--previous", default=str(REPO / "research" / "preseason_compare" / "games_2026_preseason.csv"))
    args = ap.parse_args()
    root, out = Path(args.root), Path(args.out)
    rows = []
    for ds, g in load_registry(root):
        if g.get("sport") != "NBA" or ds < PRESEASON_START:
            continue
        r = analyze(root, g, ds)
        if r:
            rows.append(r)
    rows.sort(key=lambda r: (r["date"], r["game_key"]))
    lane = [r for r in rows if r["lane"] in ("Q2", "Q3")]
    wins = sum(r["hold_won"] for r in lane)
    summary = {"games_settled_with_plays_and_candles": len(rows),
               "games_with_in_game_80_touch": sum(1 for r in rows if r["first80_team"]),
               "q2_q3_lane_candidates": len(lane), "lane_record": f"{wins}-{len(lane) - wins}",
               "lane_net_cents": round(sum(r["hold_net_cents"] for r in lane), 2),
               "book_availability": {c: sum(1 for r in rows if r["book_availability_class"] == c)
                                     for c in sorted({r["book_availability_class"] for r in rows if r["book_availability_class"]})}}
    diffs = compare(rows, Path(args.previous))
    summary["differences_vs_previous_report"] = len(diffs)
    out.mkdir(parents=True, exist_ok=True)
    cols = ["game", "date", "first80_team", "first80_utc", "first80_ts", "period", "clock_s", "lane", "bid_at_touch",
            "ask_at_touch", "settlement", "hold_won", "hold_net_cents", "final_away", "final_home",
            "book_availability_class", "manifest_classification", "game_key"]
    with open(out / "preseason_2026_reproduction.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    (out / "preseason_2026_reproduction.json").write_text(json.dumps(
        {"summary": summary, "games": rows, "differences": diffs}, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=2))
    for r in rows:
        print(f"{r['date']} {r['game']:10} {r['first80_team']:4} P{r.get('period')} {r.get('clock_s')!s:>6} "
              f"lane={r['lane']:8} bid/ask={r.get('bid_at_touch')}/{r.get('ask_at_touch')} won={r.get('hold_won')} "
              f"net={r.get('hold_net_cents')} book={r['book_availability_class']}")
    for d in diffs:
        print("DIFF", d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
