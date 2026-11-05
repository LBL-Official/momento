"""HOLDOUT (b): the live bot's NBA FIRST80 trades (PORTFOLIO ledger, owner=bot_1, KXNBAGAME, 2026-10-05..2026-11-04),
joined to their game, with the same features F1-F16 measured at the trade's opened_ms.

- Ledger: GET http://127.0.0.1:3401/api/v1/ledger?kind=trades (local PORTFOLIO API, read-only), paginated.
- Game: the HOLDOUT game index (ESPN scoreboard by date, Kalshi codes from the ticker); tape from the 2026-27 warehouse
  or the cached Kalshi public trade tape; ESPN plays from the cached summary.
- Price at t for F2: the last taker-BUY print of the ticker at or before opened_ms (on a replay signal this equals the
  trigger print).
- Outcome: net / max_count * 100 (c/contract); win = net > 0.

Writes data/live_trades.parquet.

Run: ROLLER/.venv/bin/python research/first80_bucket_ev_v7/build_live.py
"""
from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import v7common as C
from build_features import features_at, load_eg, team_tape
from features_lib import last_buy_at

API = "http://127.0.0.1:3401/api/v1/ledger?kind=trades&limit=500&offset={}"
FIRST_MS = int(datetime(2026, 10, 5, 7, 0, tzinfo=timezone.utc).timestamp() * 1000)  # 2026-10-05 00:00 PDT
LAST_MS = int(datetime(2026, 11, 5, 8, 0, tzinfo=timezone.utc).timestamp() * 1000)  # end of 2026-11-04 PST
# Owner decision dates (deploy times only known for V6.3+, from research/first80_v7_lossday_2026_11/README.md): approximate eras
ERAS = [("2026-10-14", "V2_window"), ("2026-10-17", "V6_strict"), ("2026-10-23", "V6.1"), ("2026-11-04T09:01:00", "V6.2-V6.4_stop22"), ("9999", "V7")]


def pull_ledger():
    rows, off = [], 0
    while True:
        with urllib.request.urlopen(API.format(off), timeout=30) as r:
            d = json.load(r)
        rows += d["rows"]
        off += len(d["rows"])
        if not d["rows"] or off >= d["total"]:
            break
    snap = C.CACHE / f"ledger_trades_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    snap.write_text(json.dumps({"total": d["total"], "rows": rows}))
    return rows, snap


def era(opened_ms):
    iso = datetime.fromtimestamp(opened_ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    return next(name for lim, name in ERAS if iso < lim)


def main():
    rows, snap = pull_ledger()
    live = [r for r in rows if r["owner"] == "bot_1" and r["ticker"].startswith("KXNBAGAME-") and FIRST_MS <= r["opened_ms"] < LAST_MS]
    idx = {g["event_id"]: g for g in json.loads((C.CACHE / "game_index.json").read_text()) if g["set"] == "HOLDOUT"}
    sig = pd.read_parquet(C.OUT / "signals_holdout.parquet")
    games = pd.read_parquet(C.OUT / "games_holdout.parquet").set_index("event_id")
    out = []
    for r in sorted(live, key=lambda r: r["opened_ms"]):
        ev, team = r["ticker"].rsplit("-", 1)
        t = r["opened_ms"] / 1000.0
        row = {"trade_key": f"{r['ticker']}|{r['opened_ms']}", "ticker": r["ticker"], "event_id": ev, "team": team, "strategy": r["strategy"],
               "side": r["side"], "opened_ms": r["opened_ms"], "closed_ms": r["closed_ms"],
               "opened_utc": datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), "era_approx": era(r["opened_ms"]),
               "entry_cost": r["entry_cost"], "entry_fees": r["entry_fees"], "max_count": r["max_count"], "net": r["net"], "how": r["how"],
               "n_fills": r.get("n_fills"), "entry_price_avg_c": 100.0 * r["entry_cost"] / r["max_count"],
               "outcome_c": 100.0 * r["net"] / r["max_count"], "win": r["net"] > 0,
               "x_anomalous_entry": 100.0 * r["entry_cost"] / r["max_count"] < 70, "x_tiny_size": r["max_count"] < 10}
        g = idx.get(ev)
        if g is None:
            row["join_status"] = "NO_GAME"
            out.append(row)
            continue
        is_home = team == g["home"]
        row.update({"espn_id": g.get("espn_id"), "home": g["home"], "away": g["away"], "is_home": is_home, "tape_source": g.get("tape"),
                    "game_date": g["game_date"]})
        gs = games.loc[ev] if ev in games.index else None
        row["replay_game_status"] = None if gs is None else gs["status"]
        row["replay_clock_note"] = None if gs is None else gs.get("clock_note")
        row["clock_ok"] = gs is not None and gs["status"] not in ("NO_CLOCK", "NO_TAPE", "UNSETTLED")
        eg = load_eg(g.get("espn_id"))
        use_eg = eg if (eg is not None and row["clock_ok"]) else None  # an unreliable ESPN clock gives no state features
        if not g.get("tape"):
            row["join_status"] = "NO_TAPE"
            out.append(row)
            continue
        rr = {"set": "HOLDOUT", "ticker": r["ticker"], "team": team, "is_home": is_home, "tip_ts": use_eg.tip if use_eg else None,
              "espn_id": g.get("espn_id"), "tape_source": g["tape"]}
        tape = team_tape(rr)
        px_t, ts_t = last_buy_at(tape, t) if len(tape[0]) else (np.nan, np.nan)
        row.update({"price_at_t": px_t, "price_at_t_age_s": t - ts_t if not np.isnan(ts_t) else np.nan,
                    "tape_covers_t": bool(len(tape[0]) and tape[0][0] <= t <= tape[0][-1])})
        lab = use_eg.label(t)[0] if use_eg else None
        row["segment_at_t"] = lab
        f = features_at(rr, t, px_t, tape, use_eg)
        f["F4_segment"] = lab
        row.update(f)
        # replay agreement (HOLDOUT a / a+ engine on the same game)
        s = sig[sig.event_id == ev]
        if len(s):
            s = s.iloc[0]
            row.update({"replay_ticker": s.ticker, "replay_trigger_ts": s.trigger_ts, "replay_trigger_price": s.trigger_price,
                        "replay_same_team": s.ticker == r["ticker"], "replay_trigger_minus_opened_s": s.trigger_ts - t,
                        "replay_filled_through": bool(s.get("filled_through")) if s.tradable else False})
        row["join_status"] = "OK" if use_eg else "CLOCK_UNRELIABLE"
        out.append(row)
    df = pd.DataFrame(out)
    df.to_parquet(C.OUT / "live_trades.parquet", index=False)
    print("ledger rows", len(rows), "snapshot", snap.name, "| bot_1 NBA in window", len(live), "| join", df.join_status.value_counts().to_dict(), flush=True)
    print("segments at opened_ms", df.segment_at_t.value_counts(dropna=False).to_dict(), "| replay status",
          df.replay_game_status.value_counts(dropna=False).to_dict(), flush=True)


if __name__ == "__main__":
    main()
