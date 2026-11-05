"""Build manifest (no outcomes): coverage counts, data sources, deviations from PREREG.md, and sha256 of every output.

Writes data/build_manifest.json.

Run: ROLLER/.venv/bin/python research/first80_bucket_ev_v7/write_manifest.py
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone

import pandas as pd

import v7common as C

DEVIATIONS = [
    "HOLDOUT (a) extension: 2026-27 games that the warehouse lacks (it holds 41 taped games, Oct 3-13 preseason + 3 games of Oct 20) "
    "were replayed on the Kalshi public trade tape (GET /markets/trades, window 25 h before the ESPN start to market close + 1 h, "
    "capped at start + 8 h). Flag in_warehouse=False / tape_source='kalshi_public'. The prereg HOLDOUT (a) set is in_warehouse=True.",
    "The 2026-27 warehouse was ingested before most of its games were played: of 39 two-sided warehouse games, 27 have tapes ending "
    "before the game (last print < ESPN start + 2 h) and 4 more games have one side only. Those were replayed on the Kalshi public tape "
    "(spot check: public and warehouse tapes agree to 1-2 edge prints). The prereg-strict HOLDOUT (a) is therefore 12 complete "
    "warehouse games (2026-10-03..06 preseason), 3 of them without a usable clock, i.e. 7 tradable signals.",
    "HOLDOUT games excluded for an unusable ESPN clock (no CDN exists for 2026-27): 8 games, ESPN wallclock defects (2026-11-01 DST "
    "day x2, the 2026-10-11 Abu Dhabi game, 5 games with impossible quarter/break durations); 1 game (LON@POR exhibition) has no "
    "Kalshi market.",
    "Game clock: ESPN play-by-play observed wallclock for DEV and HOLDOUT (what the live bot reads), cleaned: whole-day stamp shifts "
    "fixed against the schedule, trusted stamps = longest non-decreasing run in ESPN list order, a play is known at the running max of "
    "trusted stamps, a play at a full period clock (break substitutions) still counts as the break. DEV is cross-checked against the "
    "prior engine's NBA CDN modeled clock (tip and period ends within 5 min) and falls back to it on disagreement or unusable ESPN "
    "(6 DEV games). The prior study used the CDN clock for DEV.",
    "Pregame spread/total: ESPN summary pickcenter (prereg source) when present, else the ESPN core API odds endpoint "
    "(sports.core.api.espn.com .../competitions/{id}/odds, closing line, same ESPN feed). Providers named 'Live Odds' (in-play lines) "
    "are never used. Column line_source records which.",
    "Stop exit size (prereg silent): 700 contracts (live V7 size, ~693-705 at 79c) for the taker VWAP walk; 157-contract (prior study) "
    "results kept in *_157 columns.",
    "The live in-window entry spread rule (<= 5c) cannot be checked on a tape (prereg note); not applied.",
    "The pregame 24 h window is anchored at the scheduled start (games json / ESPN competition date), as in the live V6.1 rule; "
    "'pregame' ends at the ESPN tip (first play).",
    "Consumption is print-based (any taker side >= 80) as the prereg says; the live bot consumes on a quoted ask >= 80. "
    "EXPLORATORY candle-quote flags x_pregame_quote80_* / x_q1_quote80_* in games_*.parquet show how many replay signals the "
    "live rule would have consumed.",
    "Signal needs an earlier print < 80 on that contract within the available tape (never binding in DEV).",
    "F8 pace = (both teams' FGA + 0.44 FTA - OREB + TOV) / 2 per 48 game minutes; team rebounds excluded from OREB and F12. "
    "CDN-fallback DEV rows (no ESPN plays) leave F8/F11/F12/F16 missing instead of switching that row to points per minute "
    "(one unit per tertile variable).",
    "F14 = population std of the 10 one-minute changes of the last-print price on the grid t-10min..t; "
    "F15 = max-min of prints in [t-15min, t] plus the level standing at t-15min; F13 uses any earlier print <= 70 on the tape.",
    "Live trades: 3 trades sit in games without a usable ESPN clock (2026-11-01 BOS, BKN; 2026-10-11 DAL): tape features only, "
    "F1/F2/state features missing (join_status CLOCK_UNRELIABLE). One 1-contract trade entered at 22c (2026-10-08 NOP, Q1) is "
    "flagged x_anomalous_entry; test-size trades (< 10 contracts) are flagged x_tiny_size. Neither is dropped here.",
    "Live signals are quote-based (ask >= 80) while the replay is print-based: e.g. 2026-11-04 UTA@NOP, live bought NOP in Q2 when "
    "the tape's last BUY print was 78; the replay's first in-window BUY >= 80 was UTA about an hour later. 72 of 78 live trades "
    "match the replay's team.",
    "Live trades (HOLDOUT b): features at opened_ms (first fill, as the task specifies), not at the live signal; F2 uses the "
    "last taker-BUY print at or before opened_ms as the price at t.",
    "Prior-engine defect found (not used here): the NBA CDN feed leaves scoreHome/scoreAway empty on non-scoring actions, so "
    "study.py's CdnClock snapshot read 0-0 there; its 'lead at trigger' was 0 for about half of NBA signals (47% here), so the "
    "prior report's 'lead >= 13 did nothing in the NBA' rests on a corrupted lead. This study takes the margin from ESPN plays.",
]


def main():
    out = {"built_utc": datetime.now(timezone.utc).isoformat(), "prereg_commit": "0cd208b9", "deviations_from_prereg": DEVIATIONS, "sets": {}}
    for name in ("dev", "holdout"):
        g = pd.read_parquet(C.OUT / f"games_{name}.parquet")
        s = pd.read_parquet(C.OUT / f"signals_{name}.parquet")
        f = pd.read_parquet(C.OUT / f"features_{name}.parquet")
        tr = s[s.tradable]
        d = {"games": int(len(g)), "game_status": dict(Counter(g.status)), "clock_source": dict(Counter(g.clock_source.fillna("none"))),
             "clock_notes": dict(Counter(g.clock_note.dropna())), "signals": int(len(s)), "tradable": int(len(tr)),
             "filled_through": int(tr.filled_through.astype("boolean").fillna(False).sum()),
             "filled_touch": int(tr.filled_touch.astype("boolean").fillna(False).sum()), "segments": dict(Counter(tr.segment)),
             "line_source": dict(Counter(f.line_source.fillna("missing"))), "F1_method": dict(Counter(f.F1_method.fillna("missing"))),
             "feature_missing": {c: int(f[c].isna().sum()) for c in f.columns if c.startswith("F")},
             "x_signal_games_quote_consumed_pregame_hi": int(g[g.status == "SIGNAL"].x_pregame_quote80_hi.astype("boolean").fillna(False).astype(bool).sum()),
             "x_signal_games_quote_consumed_q1_hi": int(g[g.status == "SIGNAL"].x_q1_quote80_hi.astype("boolean").fillna(False).astype(bool).sum())}
        if name == "holdout":
            d["by_tape_source"] = {k: {"games": int(len(gg)), "status": dict(Counter(gg.status))} for k, gg in g.groupby(g.tape.fillna("none"))}
            d["tradable_by_phase"] = dict(Counter(tr.phase.fillna("unknown")))
            d["tradable_in_warehouse"] = int(tr.in_warehouse.sum())
        out["sets"][name] = d
    lv = C.OUT / "live_trades.parquet"
    if lv.is_file():
        L = pd.read_parquet(lv)
        out["live"] = {"trades": int(len(L)), "join_status": dict(Counter(L.join_status)), "era_approx": dict(Counter(L.era_approx)),
                       "segment_at_opened": dict(Counter(L.segment_at_t.fillna("none"))),
                       "replay_same_team": int(L.get("replay_same_team", pd.Series(dtype=bool)).astype("boolean").fillna(False).astype(bool).sum())}
    out["outputs_sha256"] = {p.name: C.sha256(p) for p in sorted(C.OUT.glob("*.parquet"))}
    (C.OUT / "build_manifest.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps({k: v for k, v in out.items() if k not in ("deviations_from_prereg", "outputs_sha256")}, indent=1, default=str))


if __name__ == "__main__":
    main()
