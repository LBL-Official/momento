"""FIRST80 (live rule) x {hold, stop -15, -20, -25} x {any lead, lead >= 13 at the touch}: trade-tape backtest.

Preregistered 2026-10-12 before any result was seen (owner request). Nothing below was tuned on outcomes.

Data: Kalshi trade tape (ms timestamps, price, size, taker side) and ESPN / NBA CDN play-by-play (wall clock, period,
clock, score). Datasets: NBA 2025-26 regular season, NBA 2025 preseason, NBA 2026 preseason (Oct 3-10, public
fetch in research/first80_preseason_replay/data), NCAAB 2025-26, WNBA 2025 + 2026.

Signal (the live trigger on the tape): the first taker BUY print >= 80 on either team after that contract printed < 80,
inside the lane (NBA/WNBA Q2, Q3; NCAAB 1H second 10 min, 2H first 10 min); a trigger print >= 86 is dead (live rule).
One signal per game (the earliest).
Lead filter: the signalled team's score margin at the trigger (play-by-play snapshot) >= 13; otherwise the game is
skipped (first touch only, no re-trigger).
Entry: maker bid at min(trigger - 1, cap), raised (never lowered) at later buy prints to (print - 1); cap 81, 82 once in
Q4 (NBA/WNBA); dead at any print >= 86 before the fill; alive until the game ends. Fill models:
  through = a taker SELL print strictly below our bid (our queue position surely reached)
  touch   = a taker SELL print at or below our bid.
Size: 157 contracts (1.5% of the current $8,351.97 base at 79c).
Stops (realistic, tradable): level = fill - X. Fires at the first print <= level after the fill and before the game
ends. Exit = we sell 157 as taker into the actual taker-SELL prints from 2 s after the fire, walking their sizes (VWAP);
whatever cannot be sold before the game ends is held to settlement. A stop that would fire only after the game ended
(buzzer) does not fire. Fees: maker on entry, taker on the exit, settlement free.
Statistics: per-contract net cents; bootstrap 95% CI per filled trade; per-signal EV (unfilled = 0)."""
from __future__ import annotations

import json, sys, math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PC = REPO / "research/preseason_compare"
sys.path.insert(0, str(PC))
import first78_preseason as f  # noqa: E402
import analyze as pa  # noqa: E402
import entry_order_study as e  # noqa: E402

SIZE = 157
STOPS = (None, 15, 20, 25)
# STOP_MODE "relative": level = fill - X (first run). "absolute": level = X cents (owner 2026-10-12: "20 cents price").
import os
STOP_MODE = os.environ.get("STOP_MODE", "relative")
LEADS = (None, 13)
LANES = {"nba": ("Q2", "Q3"), "wnba": ("Q2", "Q3"), "ncaab": ("H1_2", "H2_1")}
LAT = 2.0


def fee(p, k):
    q = p / 100.0
    return 100.0 * k * q * (1 - q)


def tape_from_parquet(path):
    t = pd.read_parquet(path, columns=["timestamp", "yes_price_e4", "taker_side", "is_duplicate", "quantity_hundredths"])
    t = t[~t.is_duplicate].sort_values("timestamp", kind="stable")
    secs = (t.timestamp - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds().values
    return secs, t.yes_price_e4.values / 100.0, (t.taker_side.values == "yes"), t.quantity_hundredths.values / 100.0


def tape_from_json(path):
    d = json.loads(Path(path).read_text())
    from datetime import datetime
    rows = sorted((datetime.fromisoformat(x["created_time"].replace("Z", "+00:00")).timestamp(), float(x["yes_price_dollars"]) * 100,
                   x["taker_side"] == "yes", float(x["count_fp"])) for x in d["trades"])
    a = np.array(rows, dtype=float) if rows else np.zeros((0, 4))
    return a[:, 0], a[:, 1], a[:, 2].astype(bool), a[:, 3]


def first_trigger(ts, px, buy, clock, lanes):
    """The live V2 trigger: the first taker BUY print >= 80 observed INSIDE the lane. Prints outside the lane never count
    and never consume the game (window-scoped since 2026-10-08). Returns (index, label, snapshot) or None.
    A trigger print >= 86 is dead (the bot abandons at ask 86) and consumes the game."""
    cache = {}
    for i in range(len(px)):
        if not buy[i] or px[i] < 80:
            continue
        k = int(ts[i] // 15)
        if k not in cache:
            cache[k] = label(clock, ts[i])
        lab, sn = cache[k]
        if lab in lanes:
            return i, lab, sn
        if lab == "POSTGAME":
            return None
    return None


def label(clock, t):
    if hasattr(clock, "label"):
        return clock.label(int(t), clock.tip, clock.end)
    return f.where_label(int(t), clock[0][0], clock[0][-1], clock)


def game_end(clock):
    return clock.end if hasattr(clock, "end") else clock[0][-1]


def simulate(sig, tape, clock, sport):
    """Entry fill per model, then each stop. Returns {model: None (unfilled) | {fill, stops: {X: (net, stopped, slip)}}}."""
    ts, px, buy, qty = tape
    i0, t0, trig = sig["i0"], sig["t0"], sig["trigger"]
    end = game_end(clock)
    out = {}
    for model in ("through", "touch"):
        bid = min(trig - 1, 81.0)
        fill_i = None
        for i in range(i0 + 1, len(px)):
            if ts[i] > end:
                break
            if ts[i] < t0 + LAT:
                continue
            if px[i] >= 86:
                break
            if buy[i]:
                cap = 81.0
                if sport != "ncaab":
                    lab, sn = label(clock, ts[i])
                    if sn and sn.get("period", 0) >= 4:
                        cap = 82.0
                bid = max(bid, min(px[i] - 1, cap))
            elif (px[i] < bid) if model == "through" else (px[i] <= bid):
                fill_i = i
                break
        if fill_i is None:
            out[model] = None
            continue
        fp = bid
        res = {"fill": fp, "stops": {}}
        settle = (100 - fp) if sig["yes"] else -fp
        for X in STOPS:
            if X is None:
                res["stops"]["hold"] = (settle - fee(fp, e.MAKER), False, 0.0)
                continue
            lvl = (fp - X) if STOP_MODE == "relative" else float(X)
            fire = None
            for j in range(fill_i + 1, len(px)):
                if ts[j] > end:
                    break
                if px[j] <= lvl:
                    fire = j
                    break
            if fire is None:
                res["stops"][X] = (settle - fee(fp, e.MAKER), False, 0.0)
                continue
            got, proceeds = 0.0, 0.0
            for j in range(fire, len(px)):
                if ts[j] > end:
                    break
                if ts[j] < ts[fire] + LAT or buy[j]:
                    continue
                take = min(qty[j], SIZE - got)
                proceeds += take * (px[j] - fee(px[j], e.TAKER))
                got += take
                if got >= SIZE:
                    break
            held = SIZE - got
            net_total = proceeds - got * fp + held * settle - SIZE * fee(fp, e.MAKER)
            vwap = (proceeds / got) if got else None
            res["stops"][X] = (net_total / SIZE, True, (lvl - vwap) if vwap is not None else None, got / SIZE)
        out[model] = res
    return out


def margin(sn, is_home):
    if not sn:
        return None
    return (sn["home"] - sn["away"]) if is_home else (sn["away"] - sn["home"])


def run_dataset(ds):
    name, sport = ds["name"], ds["sport"]
    rows, skipped = [], {}
    for g in ds["games"]():
        ev, ht, at, yes_t, clock, tapes = g
        cands = []
        for tk, is_home in ((ht, True), (at, False)):
            tape = tapes.get(tk)
            if tape is None or len(tape[0]) == 0:
                continue
            hit = first_trigger(tape[0], tape[1], tape[2], clock, LANES[sport])
            if hit is None:
                continue
            i0, lab, sn = hit
            cands.append((tape[0][i0], tk, is_home, i0, sn, tape))
        if not cands:
            skipped["no in-window signal"] = skipped.get("no in-window signal", 0) + 1
            continue
        t0, tk, is_home, i0, sn, tape = sorted(cands, key=lambda c: (c[0], c[1]))[0]
        if tape[1][i0] >= 86:
            skipped["dead at trigger (ask >= 86)"] = skipped.get("dead at trigger (ask >= 86)", 0) + 1
            continue
        sig = {"i0": i0, "t0": t0, "trigger": float(tape[1][i0]), "yes": tk == yes_t}
        rows.append({"event": ev, "ticker": tk, "lead": margin(sn, is_home), "yes": sig["yes"], "trigger": sig["trigger"],
                     "sim": simulate(sig, tape, clock, sport)})
    return name, rows, skipped


# ---------------------------------------------------------------- datasets
DATA = REPO / "Backtesting Suite/Data"


def warehouse_games(sport, wh, phase, clock_kind, date_filter=lambda d: True, xw_name=None):
    def gen():
        games = json.loads((wh / f"normalized/{sport}/games/{sport}_games.json").read_text())
        mk = pd.read_parquet(wh / f"normalized/{sport}/markets/markets.parquet", columns=["ticker", "result"]).set_index("ticker").result.to_dict()
        trades = {p.stem: p for p in (wh / f"normalized/{sport}/trades").rglob("*.parquet")}
        xw = {}
        if xw_name:
            xw = {r["event_id"]: r for r in json.loads((wh / f"normalized/{sport}/pbp/{xw_name}").read_text())
                  if r.get("match_status", "MATCHED") == "MATCHED" and (r.get("espn_game_id") or r.get("raw_path"))}
        for g in games:
            if g.get("season_phase") != phase or not date_filter(g["game_date"]):
                continue
            ev, ht, at = g["event_id"], g["home_market_ticker"], g["away_market_ticker"]
            if not ht or not at:
                ht, at = f.derive_home_away(ev, g.get("market_tickers") or [])
            if not ht or ht not in trades or at not in trades:
                continue
            res = {ht: str(mk.get(ht) or "").lower(), at: str(mk.get(at) or "").lower()}
            if "yes" not in res.values():
                continue
            yes_t = ht if res[ht] == "yes" else at
            if clock_kind == "cdn":
                ck = f.CdnClock(ev)
                if not ck.ok:
                    continue
            elif clock_kind == "espnflat":
                if ev not in xw:
                    continue
                ck = f.EspnFlatClock(sport, wh, xw[ev]["espn_game_id"])
                if not ck.ok:
                    continue
            else:  # espn raw plays (NBA preseason)
                if ev not in xw:
                    continue
                ck = pa.load_plays(REPO / xw[ev]["raw_path"])
                if len(ck[0]) < 50:
                    continue
            yield ev, ht, at, yes_t, ck, {ht: tape_from_parquet(trades[ht]), at: tape_from_parquet(trades[at])}
    return gen


def preseason_2026():
    d = REPO / "research/first80_preseason_replay/data"
    evs = json.loads((d / "events.json").read_text())
    summaries = {}
    for p in d.glob("espn_summary_*.json"):
        s = json.loads(p.read_text())
        c = s["header"]["competitions"][0]
        ab = {x["homeAway"]: x["team"]["abbreviation"] for x in c["competitors"]}
        summaries[frozenset({ {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "WSH": "WAS", "UTAH": "UTA"}.get(v, v) for v in ab.values()})] = (p, ab)
    for ev in evs:
        code = ev["event_ticker"].split("-")[1][7:]
        a, h = code[:3], code[3:]
        hit = summaries.get(frozenset({a, h}))
        if not hit:
            continue
        p, ab = hit
        ck = pa.load_plays(p)
        if len(ck[0]) < 50:
            continue
        home_abbr = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "WSH": "WAS", "UTAH": "UTA"}.get(ab["home"], ab["home"])
        tk = {m["ticker"]: m for m in ev["markets"]}
        ht = next(t for t in tk if t.endswith("-" + home_abbr))
        at = next(t for t in tk if t != ht)
        yes_t = next((t for t, m in tk.items() if m.get("result") == "yes"), None)
        if not yes_t:
            continue
        yield ev["event_ticker"], ht, at, yes_t, ck, {t: tape_from_json(d / f"{t}.json") for t in (ht, at)}


DATASETS = [
    {"name": "NBA 2025-26 regular", "sport": "nba", "games": warehouse_games("nba", DATA / "NBA/2025-2026/warehouse", "REGULAR_SEASON", "cdn")},
    {"name": "NBA 2025 preseason", "sport": "nba", "games": warehouse_games("nba", DATA / "NBA/2025-2026/warehouse", "PRESEASON", "espn", xw_name="espn_game_crosswalk.json")},
    {"name": "NBA 2026 preseason (Oct 3-10)", "sport": "nba", "games": preseason_2026},
    {"name": "NCAAB 2025-26", "sport": "ncaab", "games": warehouse_games("ncaab", DATA / "NCAAB/2025-2026/warehouse", "REGULAR_SEASON", "espnflat", lambda d: d <= "2026-03-08", "pbp/game_crosswalk.json".split("/")[-1])},
    {"name": "WNBA 2025+2026", "sport": "wnba", "games": warehouse_games("wnba", DATA / "WNBA/2025-2026/warehouse", "REGULAR_SEASON", "espnflat", lambda d: ("2025-05-01" <= d <= "2025-09-11") or ("2026-05-08" <= d <= "2026-12-31"), "game_crosswalk.json")},
]


def run_index(i):
    return run_dataset(DATASETS[i])


def main():
    with ProcessPoolExecutor(5) as ex:
        results = list(ex.map(run_index, range(len(DATASETS))))
    out = {name: {"rows": rows, "skipped": sk} for name, rows, sk in results}
    (HERE / ("rows.json" if STOP_MODE == "relative" else "rows_absolute.json")).write_text(json.dumps(out, default=str))
    print({n: len(v["rows"]) for n, v in out.items()})


if __name__ == "__main__":
    main()
