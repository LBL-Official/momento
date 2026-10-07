#!/usr/bin/env python3
"""Retain and index the 2025 NBA preseason (43 games) inside the archive.

What exists for 2025: Kalshi 1-minute candles, trades, settlement, and ESPN play-by-play. What does NOT:
any order-book history. Every row therefore carries ``ORDERBOOK_HISTORY_AVAILABLE = NO`` and
``source_class = CANDLES_AND_TRADES_ONLY``. 2025 gives the macro path comparison; 2026-27 live capture
gives the microstructure comparison, and the two are never mixed.

The files for exactly the preseason games are COPIED (with sha256 + source path) from the repo warehouse
(`Backtesting Suite/Data/NBA/2025-2026/warehouse`) into ``<archive>/legacy/2025-26-preseason/``, so the
archive no longer depends on that gitignored tree surviving. Idempotent: identical files are left alone.
FIRST80 touch paths are re-derived from the RETAINED copies (same method as research/preseason_compare).

    ROLLER/.venv/bin/python research/live_microstructure_2026_27/retain_preseason_2025.py [--root R] [--src S]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
from bisect import bisect_right
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq

REPO = Path(__file__).resolve().parents[2]
SRC_DEFAULT = REPO / "Backtesting Suite" / "Data" / "NBA" / "2025-2026" / "warehouse"
T = 80
MAX_SPREAD = 10
FEE_80 = 100 * 0.0175 * T / 100 * (1 - T / 100)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_if_changed(src: Path, dst: Path) -> dict:
    sha = sha256_file(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    action = "KEPT"
    if not dst.exists() or sha256_file(dst) != sha:
        tmp = dst.with_name(f".{dst.name}.tmp.{os.getpid()}")
        shutil.copyfile(src, tmp)
        os.replace(tmp, dst)
        action = "COPIED"
    return {"sha256": sha, "bytes": src.stat().st_size, "action": action}


def parse_clock(txt) -> float:
    txt = str(txt)
    if ":" in txt:
        m, s = txt.split(":")
        return int(m) * 60 + float(s)
    return float(txt)


def load_plays(path: Path):
    s = json.loads(path.read_text())
    rows = []
    for p in s.get("plays", []):
        w = p.get("wallclock")
        if not w:
            continue
        rows.append((int(datetime.fromisoformat(w.replace("Z", "+00:00")).timestamp()), int(p["period"]["number"]),
                     parse_clock(p["clock"]["displayValue"]), int(p.get("homeScore") or 0), int(p.get("awayScore") or 0)))
    rows.sort(key=lambda r: r[0])
    return rows


def read_bars(path: Path) -> dict[int, dict]:
    t = pq.read_table(path, columns=["end_period_ts", "yes_bid_close_e4", "yes_ask_close_e4", "is_valid",
                                     "is_duplicate"]).to_pylist()
    out = {}
    for r in t:
        if not r["is_valid"] or r["is_duplicate"]:
            continue
        bid, ask = r["yes_bid_close_e4"], r["yes_ask_close_e4"]
        if bid is None or ask is None or bid > ask:
            continue
        bid, ask = bid // 100, ask // 100
        if bid < 1 or ask > 99 or ask - bid > MAX_SPREAD:
            continue
        out[int(r["end_period_ts"])] = {"bid": bid, "ask": ask}
    return out


def lane_of(period, rem) -> str:
    return "Q2" if period == 2 and 0 < rem <= 720 else "Q3" if period == 3 and 0 < rem <= 720 else ""


def derive_first80(dst_root: Path, g: dict, plays, res: dict) -> dict:
    home_t, away_t = g["home_market_ticker"], g["away_market_ticker"]
    bars = {}
    for tk in (home_t, away_t):
        files = sorted((dst_root / "candles_1m").rglob(f"{tk}.parquet"))
        bars[tk] = read_bars(files[0]) if files else {}
    if not plays or not bars[home_t] or not bars[away_t]:
        return {"first80_team": "", "lane": "NO_DATA"}
    tip, end = plays[0][0], plays[-1][0]
    ig = sorted(t for t in set(bars[home_t]) | set(bars[away_t]) if tip < t <= end + 60)
    for t in ig:
        for tk in (home_t, away_t):
            x = bars[tk].get(t)
            if x and x["bid"] >= T:
                ts = [p[0] for p in plays]
                i = bisect_right(ts, t) - 1
                period, rem = (plays[i][1], plays[i][2]) if i >= 0 else (None, None)
                won = res.get(tk) == "yes"
                return {"first80_team": tk.rsplit("-", 1)[1], "first80_ts": t,
                        "first80_utc": datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d %H:%M"),
                        "period": period, "clock_s": rem, "lane": lane_of(period, rem) if period else "",
                        "bid_at_touch": x["bid"], "ask_at_touch": x["ask"], "hold_won": int(won),
                        "hold_net_cents": round((100 - T - FEE_80) if won else (-T - FEE_80), 2)}
    return {"first80_team": "", "lane": "NO_TOUCH"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.environ.get("MOMENTO_ARCHIVE_ROOT", str(Path.home() / "MomentoArchive" / "2026-27")))
    ap.add_argument("--src", default=str(SRC_DEFAULT))
    args = ap.parse_args()
    src, root = Path(args.src), Path(args.root)
    dst = root / "legacy" / "2025-26-preseason"
    games = [g for g in json.loads((src / "normalized/nba/games/nba_games.json").read_text())
             if str(g.get("season_phase")).upper() == "PRESEASON" and str(g.get("event_status")).lower() == "finalized"]
    xw = {r["event_id"]: r for r in json.loads((src / "normalized/nba/pbp/espn_game_crosswalk.json").read_text())}
    markets = {r["ticker"]: str(r.get("result") or "").lower()
               for r in pq.read_table(src / "normalized/nba/markets/markets.parquet", columns=["ticker", "result"]).to_pylist()}
    files: dict[str, dict] = {}
    rows = []
    for g in sorted(games, key=lambda g: (g["game_date"], g["event_id"])):
        ev = g["event_id"]
        rec = {"event_id": ev, "game_date": g["game_date"], "away": g["away_team_code"], "home": g["home_team_code"],
               "home_ticker": g["home_market_ticker"], "away_ticker": g["away_market_ticker"],
               "season": g["season"], "season_phase": g["season_phase"],
               "espn_game_id": (xw.get(ev) or {}).get("espn_game_id"),
               "ORDERBOOK_HISTORY_AVAILABLE": "NO", "source_class": "CANDLES_AND_TRADES_ONLY"}
        res = {tk: markets.get(tk, "") for tk in (g["home_market_ticker"], g["away_market_ticker"])}
        rec["settlement_home"], rec["settlement_away"] = res[g["home_market_ticker"]], res[g["away_market_ticker"]]
        for kind in ("candles_1m", "trades"):
            n = 0
            for tk in (g["home_market_ticker"], g["away_market_ticker"]):
                for p in sorted((src / "normalized/nba" / kind).rglob(f"{tk}.parquet")):
                    rel = p.relative_to(src / "normalized/nba")
                    files[f"{kind}/{rel.as_posix()}"] = {**copy_if_changed(p, dst / kind / rel.relative_to(kind)),
                                                         "source": str(p)}
                    n += 1
            rec[f"{kind}_files"] = n
        plays = None
        raw = (xw.get(ev) or {}).get("raw_path")
        if raw and (REPO / raw).exists():
            sp = REPO / raw
            files[f"espn/{sp.name}"] = {**copy_if_changed(sp, dst / "espn" / sp.name), "source": str(sp)}
            plays = load_plays(dst / "espn" / sp.name)
        rec["espn_play_count"] = len(plays) if plays else 0
        rec.update(derive_first80(dst, g, plays, res))
        rows.append(rec)
    (dst / "games").mkdir(parents=True, exist_ok=True)
    cols = ["event_id", "game_date", "away", "home", "espn_game_id", "ORDERBOOK_HISTORY_AVAILABLE", "source_class",
            "settlement_home", "settlement_away", "candles_1m_files", "trades_files", "espn_play_count", "first80_team",
            "first80_utc", "first80_ts", "period", "clock_s", "lane", "bid_at_touch", "ask_at_touch", "hold_won",
            "hold_net_cents", "home_ticker", "away_ticker", "season", "season_phase"]
    with open(dst / "games" / "preseason_2025_index.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    manifest = {"retained_from": str(src), "n_games": len(rows), "orderbook_history_available": "NO",
                "files": dict(sorted(files.items())),
                "total_bytes": sum(f["bytes"] for f in files.values()),
                "copied_this_run": sum(1 for f in files.values() if f["action"] == "COPIED")}
    tmp = dst / "manifest.json.tmp"
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, dst / "manifest.json")
    lane = [r for r in rows if r.get("lane") in ("Q2", "Q3")]
    print(json.dumps({"games": len(rows), "files": len(files), "bytes": manifest["total_bytes"],
                      "copied_this_run": manifest["copied_this_run"],
                      "with_touch": sum(1 for r in rows if r.get("first80_team")), "lane": len(lane),
                      "lane_wins": sum(r["hold_won"] for r in lane),
                      "all_orderbook_no": all(r["ORDERBOOK_HISTORY_AVAILABLE"] == "NO" for r in rows)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
