"""FIRST80 live V7 rules replayed on the Kalshi trade tape (PREREG.md section "Strategy replicated").

Signal (strict V6/V7): scan both team contracts' prints in time order from 24 h before the scheduled tip.
  - a print >= 80 (either taker side) pregame (ts <= tip) or in Q1 while the clock runs CONSUMES the game;
  - inside the window (Q1->Q2 break, Q2, halftime, Q3, Q3->Q4 break) the first taker BUY print >= 80 of a contract
    that has printed < 80 before is the signal; one signal per game (the earliest);
  - a trigger >= 86 is dead (no order). Q4/OT prints are never a signal.
  - the live in-window spread rule (<= 5c) cannot be checked on a tape (recorded, not applied).
Entry / fills / stop / fees: the prior engine research/first80_stops_lead/study.py `simulate` (reused unchanged),
STOP_MODE=absolute, STOPS=(hold, 22): maker bid min(trigger-1, 81), raised at later buy prints (cap 82 once period >= 4),
dead at any print >= 86 before the fill, alive to game end; through (sell print < bid) and touch (<= bid); the stop fires
at the first print <= 22 after the fill before the game ends and sells as taker into taker-SELL prints from 2 s later
(VWAP), remainder held to settlement; maker fee 0.0175 on entry, taker 0.07 on the exit, settlement free.
Size for the stop exit walk: 700 contracts (live V7) primary; 157 (prior study) kept for comparison.

Clock: ESPN play-by-play observed wall clock (common.EspnGame; what the live bot reads) for every game; the NBA CDN
modeled clock (prior engine's CdnClock) is the fallback for DEV games without usable ESPN plays and is recorded as a
diagnostic label at the DEV trigger.

Outputs: data/signals_{dev,holdout}.parquet (one row per signal) and data/games_{dev,holdout}.parquet (every game with
its status). No outcome statistics are printed here.

Run: ROLLER/.venv/bin/python research/first80_bucket_ev_v7/build_signals.py
"""
from __future__ import annotations

import gzip
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import v7common as C

S = C.S
LAT = S.LAT


def tape_from_cache(ticker: str):
    """study.tape_from_json on the gzip cache (same fields, same sort)."""
    with gzip.open(C.CACHE / "kalshi/trades" / f"{ticker}.json.gz", "rt") as f:
        d = json.load(f)
    rows = sorted((datetime.fromisoformat(x["created_time"].replace("Z", "+00:00")).timestamp(), float(x["yes_price_dollars"]) * 100,
                   x["taker_side"] == "yes", float(x["count_fp"])) for x in d["trades"])
    a = np.array(rows, dtype=float) if rows else np.zeros((0, 4))
    return a[:, 0], np.round(a[:, 1], 4), a[:, 2].astype(bool), a[:, 3]


def wh_files(wh):
    return {p.stem: p for p in (wh / "normalized/nba/trades").rglob("*.parquet")}


def wh_results(wh):
    return pd.read_parquet(wh / "normalized/nba/markets/markets.parquet", columns=["ticker", "result"]).set_index("ticker").result.to_dict()


_CTX = {}


def ctx():
    if not _CTX:
        _CTX["dev_files"], _CTX["ho_files"] = wh_files(C.WH_DEV), wh_files(C.WH_HO)
        _CTX["dev_res"], _CTX["ho_res"] = wh_results(C.WH_DEV), wh_results(C.WH_HO)
    return _CTX


def sched_of(g):
    """Scheduled tip = the ESPN competition date (the live V6.1 anchor). The 2026-27 warehouse 'scheduled_start' is the
    Kalshi expected expiration (~3 h after tip) and DEV has none, so it is used only without an ESPN match."""
    if g.get("espn_start_ts"):
        return float(g["espn_start_ts"])
    return C.iso_ts(g["scheduled_start"]) if g.get("scheduled_start") else None


def espn_cdn_agree(eg, ck, tol=300):
    if abs(eg.tip - ck.tip) > tol:
        return False
    b = ck.mod.period_bounds(ck.actions)
    for p, t in eg.period_end.items():
        e = (b.get(p) or {}).get("end")
        if p <= 4 and e and abs(t - e) > tol:
            return False
    return True


def load_clock(g):
    """(clock, source, note). ESPN observed clock (cleaned) first. DEV: cross-checked against the NBA CDN clock (tip and
    period ends within 5 min); on disagreement the clock whose tip is 0-30 min after the schedule wins, CDN by default
    (ESPN stamps were seen 1 h off on 2026-03-08). HOLDOUT (no CDN): the ESPN tip must be -10..+40 min from the schedule
    and the quarter / break wall durations must be plausible, else the game has no clock (excluded, recorded)."""
    note = None
    sched = sched_of(g)
    eg = None
    if g.get("espn_id"):
        eg = C.EspnGame(C.espn_summary(g["espn_id"]))
        if not (eg.ok and eg.completed and eg.home_code == g["home"] and eg.away_code == g["away"]):
            note = eg.reason or ("NOT_COMPLETED" if eg.ok and not eg.completed else "TEAM_MISMATCH")
            eg = None
    else:
        note = "NO_ESPN_ID"
    if g["set"] == "DEV":
        ck = S.f.CdnClock(g["event_id"])
        if eg is not None and ck.ok:
            if espn_cdn_agree(eg, ck):
                return eg, "espn", None
            e_ok = sched is not None and 0 <= eg.tip - sched <= 1800
            c_ok = sched is not None and 0 <= ck.tip - sched <= 1800
            if e_ok and not c_ok:
                return eg, "espn", "ESPN_CDN_DISAGREE:espn_kept"
            return ck, "cdn", "ESPN_CDN_DISAGREE:cdn_used"
        if eg is not None:
            return eg, "espn", "CDN_UNAVAILABLE"
        if ck.ok:
            return ck, "cdn", note
        return None, None, f"{note}|CDN_{ck.reason}"
    if eg is None:
        return None, None, note
    if sched is not None and not (-600 <= eg.tip - sched <= 2400):
        return None, None, f"TIP_FAR_FROM_SCHEDULE({eg.tip - sched:.0f}s)"
    if not eg.periods_plausible:  # quarter 15-52 min (Q4 10-60), Q1/Q3 breaks <= 8 min, halftime <= 45 min (DEV range)
        return None, None, "IMPLAUSIBLE_PERIODS(" + ",".join(f"q{q}={v:.0f}" for q, v in eg.period_wall_min.items()) + "|" + \
            ",".join(f"b{q}={v:.0f}" for q, v in eg.break_wall_min.items()) + ")"
    return eg, "espn", None


def quote_touch80(ticker, wh, t0, t1):
    """EXPLORATORY diagnostic (not used for signals): did a 1-min candle ending in (t0, t1] show a valid YES ask >= 80
    (80 <= ask <= 99, bid >= 1)? The live bot consumes a game on such a quote; the tape replay only sees prints.
    Returns (by ask high, by ask close) or (None, None) without candles."""
    path = None
    if wh is not None:
        path = next((p for p in (wh / "normalized/nba/candles_1m").glob(f"*/{ticker}.parquet")), None)
    if path is not None:
        d = pd.read_parquet(path, columns=["end_period_ts", "yes_bid_high_e4", "yes_bid_close_e4", "yes_ask_high_e4", "yes_ask_close_e4",
                                           "is_valid", "is_duplicate"])
        d = d[d.is_valid & ~d.is_duplicate & (d.end_period_ts > t0) & (d.end_period_ts <= t1)]
        ah, ac, bh, bc = d.yes_ask_high_e4 / 100, d.yes_ask_close_e4 / 100, d.yes_bid_high_e4 / 100, d.yes_bid_close_e4 / 100
    else:
        p = C.CACHE / "kalshi/candles" / f"{ticker}.json.gz"
        if not p.is_file():
            return None, None
        with gzip.open(p, "rt") as f:
            cs = [c for c in json.load(f).get("candlesticks", []) if t0 < c["end_period_ts"] <= t1]
        g = lambda c, k, f: float((c.get(k) or {}).get(f) or "nan") * 100
        ah = pd.Series([g(c, "yes_ask", "high_dollars") for c in cs], dtype=float)
        ac = pd.Series([g(c, "yes_ask", "close_dollars") for c in cs], dtype=float)
        bh = pd.Series([g(c, "yes_bid", "high_dollars") for c in cs], dtype=float)
        bc = pd.Series([g(c, "yes_bid", "close_dollars") for c in cs], dtype=float)
    hi = bool(((ah >= 80) & (ah <= 99) & (bh >= 1)).any())
    cl = bool(((ac >= 80) & (ac <= 99) & (bc >= 1)).any())
    return hi, cl


def strict_signal(g, tapes, clock, sched_ts):
    """Returns (status, signal dict or None, diagnostics)."""
    lo = sched_ts - 24 * 3600
    ev = []
    below = {}
    for tk, (ts, px, buy, qty) in tapes.items():
        pre = ts < lo
        below[tk] = bool(np.any(px[pre] < C.TRIGGER))
        k = np.nonzero(~pre)[0]
        ev.append(pd.DataFrame({"ts": ts[k], "px": px[k], "buy": buy[k], "i": k, "tk": tk}))
    ev = pd.concat(ev).sort_values(["ts", "tk"], kind="stable")
    diag = {"window_sell_ge80_before_signal": 0, "unaligned_ge80_prints": 0, "no_prior_below80_skips": 0}
    memo = {}
    for ts, px, buy, i, tk in zip(ev.ts.values, ev.px.values, ev.buy.values, ev.i.values, ev.tk.values):
        if px < C.TRIGGER:
            below[tk] = True
            continue
        key = int(ts)
        if key not in memo:
            memo[key] = S.label(clock, ts)
        lab, sn = memo[key]
        if lab == "PREGAME":
            return "CONSUMED_PREGAME_80", None, {**diag, "consume_ts": float(ts), "consume_tk": tk, "consume_px": float(px)}
        if lab == "Q1":
            return "CONSUMED_Q1_80", None, {**diag, "consume_ts": float(ts), "consume_tk": tk, "consume_px": float(px)}
        if lab == "POSTGAME":
            return "NO_SIGNAL", None, diag
        if lab in C.WINDOW:
            if not buy:
                diag["window_sell_ge80_before_signal"] += 1
                continue
            if not below[tk]:
                diag["no_prior_below80_skips"] += 1
                continue
            sig = {"tk": tk, "i0": int(i), "t0": float(ts), "trigger": float(px), "label": lab, "sn": sn}
            if px >= C.DEAD:
                return "DEAD_86", sig, diag
            return "SIGNAL", sig, diag
        if lab == "UNALIGNED":
            diag["unaligned_ge80_prints"] += 1
        # Q4, BREAK_Q4, OT, UNALIGNED: never a signal, never consumes
    return "NO_SIGNAL", None, diag


def cdn_score_at(ck, ts):
    """Score at the CDN snapshot, carried forward from the last action that reports one (the CDN feed leaves
    scoreHome/scoreAway empty on non-scoring actions, which the prior engine's snapshot read as 0-0)."""
    snap = ck.mod.snap_to_entry(ck.actions, int(ts))
    idx = snap.get("snap_idx")
    if idx is None:
        return None, None
    for r in reversed(ck.actions[: idx + 1]):
        if r["score_home"] or r["score_away"]:
            return r["score_home"], r["score_away"]
    return 0, 0


def fill_details(sig, tape, clock, model, fill_price):
    """Recover the fill index/time of study.simulate's entry loop (same loop), checked against its fill price."""
    ts, px, buy, qty = tape
    i0, t0, trig = sig["i0"], sig["t0"], sig["trigger"]
    end = S.game_end(clock)
    bid = min(trig - 1, 81.0)
    for i in range(i0 + 1, len(px)):
        if ts[i] > end:
            break
        if ts[i] < t0 + LAT:
            continue
        if px[i] >= 86:
            break
        if buy[i]:
            cap = 81.0
            lab, sn = S.label(clock, ts[i])
            if sn and sn.get("period", 0) >= 4:
                cap = 82.0
            bid = max(bid, min(px[i] - 1, cap))
        elif (px[i] < bid) if model == "through" else (px[i] <= bid):
            assert abs(bid - fill_price) < 1e-9, (bid, fill_price)
            fire = None
            for j in range(i + 1, len(px)):
                if ts[j] > end:
                    break
                if px[j] <= C.STOP_LEVEL:
                    fire = j
                    break
            return i, float(ts[i]), (None if fire is None else float(ts[fire]))
    raise AssertionError("fill not reproduced")


def unfilled_reason(sig, tape, clock):
    ts, px = tape[0], tape[1]
    end = S.game_end(clock)
    for i in range(sig["i0"] + 1, len(px)):
        if ts[i] > end:
            return "GAME_END"
        if ts[i] < sig["t0"] + LAT:
            continue
        if px[i] >= 86:
            return "ASK_86"
    return "TAPE_END"


ESPN_SEASON_TYPE = {1: "PRESEASON", 2: "REGULAR_SEASON", 3: "PLAYOFFS", 5: "PLAY_IN"}


def run_game(g):
    c = ctx()
    if not g.get("phase") and g.get("espn_id"):  # HOLDOUT games outside the warehouse: phase from the ESPN season type
        g = dict(g, phase=ESPN_SEASON_TYPE.get((C.espn_summary(g["espn_id"]).get("header", {}).get("season") or {}).get("type")))
    out = {"game": {k: g.get(k) for k in ("set", "event_id", "game_date", "phase", "espn_id", "home", "away", "home_ticker", "away_ticker", "tape")}}
    G = out["game"]
    ht, at = g["home_ticker"], g["away_ticker"]
    if g["set"] == "DEV":
        files, res = c["dev_files"], c["dev_res"]
        results = {t: str(res.get(t) or "").lower() for t in (ht, at)}
    else:
        files = c["ho_files"]
        results = {t: str((g.get("results") or {}).get(t) or c["ho_res"].get(t) or "").lower() for t in (ht, at)}
    G["in_warehouse"] = g.get("tape") == "warehouse"
    if not g.get("tape"):
        G["status"] = "NO_TAPE"
        return out
    if "yes" not in results.values():
        G["status"] = "UNSETTLED"
        return out
    yes_t = ht if results[ht] == "yes" else at
    clock, src, why = load_clock(g)
    G["clock_source"], G["clock_note"] = src, why
    if clock is None:
        G["status"] = "NO_CLOCK"
        return out
    if g.get("tape") == "warehouse":
        tapes = {t: S.tape_from_parquet(files[t]) for t in (ht, at)}
    else:
        tapes = {t: tape_from_cache(t) for t in (ht, at)}
    if min(len(tapes[t][0]) for t in tapes) == 0:
        G["status"] = "EMPTY_TAPE"
        return out
    sched_ts = sched_of(g)
    G["sched_ts"] = sched_ts
    G["tip_ts"], G["end_ts"] = float(clock.tip), float(S.game_end(clock))
    G["tape_last_ts"] = float(max(tapes[t][0][-1] for t in tapes))
    if G["tape_last_ts"] < G["end_ts"]:
        G["tape_note"] = "TAPE_ENDS_BEFORE_GAME_END"
    status, sig, diag = strict_signal(g, tapes, clock, sched_ts)
    G["status"] = status
    G.update(diag)
    # EXPLORATORY: would the live bot (quote-based) have consumed the game pregame / in Q1? (candle proxy)
    wh = (C.WH_DEV if g["set"] == "DEV" else C.WH_HO) if g.get("tape") == "warehouse" else None
    q1_end = getattr(clock, "period_end", {}).get(1) if src == "espn" else None
    if q1_end is None and src == "cdn":
        q1_end = (clock.mod.period_bounds(clock.actions).get(1) or {}).get("end")
    pre = [quote_touch80(t, wh, sched_ts - 24 * 3600, G["tip_ts"]) for t in (ht, at)]
    G["x_pregame_quote80_hi"] = None if any(x[0] is None for x in pre) else any(x[0] for x in pre)
    G["x_pregame_quote80_close"] = None if any(x[1] is None for x in pre) else any(x[1] for x in pre)
    if q1_end:
        q1 = [quote_touch80(t, wh, G["tip_ts"] + 60, q1_end) for t in (ht, at)]
        G["x_q1_quote80_hi"] = None if any(x[0] is None for x in q1) else any(x[0] for x in q1)
        G["x_q1_quote80_close"] = None if any(x[1] is None for x in q1) else any(x[1] for x in q1)
    if sig is None:
        return out
    tk = sig["tk"]
    is_home = tk == ht
    sn = sig["sn"] or {}
    row = {"set": g["set"], "event_id": g["event_id"], "game_date": g["game_date"], "phase": g.get("phase"), "espn_id": g.get("espn_id"),
           "in_warehouse": G["in_warehouse"], "tape_source": g["tape"], "clock_source": src,
           "home": g["home"], "away": g["away"], "ticker": tk, "team": tk.rsplit("-", 1)[1], "opp": (at if is_home else ht).rsplit("-", 1)[1],
           "side": "YES", "is_home": is_home, "team_won": tk == yes_t, "sched_ts": sched_ts, "tip_ts": G["tip_ts"], "end_ts": G["end_ts"],
           "trigger_ts": sig["t0"], "trigger_utc": datetime.fromtimestamp(sig["t0"], timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
           "trigger_price": sig["trigger"], "trigger_index": sig["i0"], "segment": sig["label"],
           "period_at_trigger": sn.get("period"), "clock_rem_at_trigger": sn.get("rem"),
           "margin_clock": (None if not sn else ((sn["home"] - sn["away"]) if is_home else (sn["away"] - sn["home"]))),
           "status": status, "tradable": status == "SIGNAL", "spread_rule_checked": False}
    row["total_clock"] = None if not sn else sn["home"] + sn["away"]
    if src == "cdn":  # CDN snapshot rows carry 0-0 on non-scoring actions: use the carried-forward score instead
        h, a = cdn_score_at(clock, sig["t0"])
        row["margin_clock"] = None if h is None else ((h - a) if is_home else (a - h))
        row["total_clock"] = None if h is None else h + a
    if src == "espn" and g["set"] == "DEV":
        ck = S.f.CdnClock(g["event_id"])
        if ck.ok:
            lab, csn = ck.label(int(sig["t0"]), ck.tip, ck.end)
            row["cdn_label_at_trigger"] = lab
            row["cdn_raw_margin_at_trigger"] = None if not csn else ((csn["home"] - csn["away"]) if is_home else (csn["away"] - csn["home"]))
            h, a = cdn_score_at(ck, sig["t0"])
            row["cdn_margin_at_trigger"] = None if h is None else ((h - a) if is_home else (a - h))
    if status != "SIGNAL":
        out["signal"] = row
        return out
    tape = tapes[tk]
    s_in = {"i0": sig["i0"], "t0": sig["t0"], "trigger": sig["trigger"], "yes": tk == yes_t}
    sims = {}
    for size in (C.SIZE_V7, C.SIZE_PRIOR):
        S.SIZE = size
        sims[size] = S.simulate(s_in, tape, clock, "nba")
    for model in ("through", "touch"):
        r7, r1 = sims[C.SIZE_V7][model], sims[C.SIZE_PRIOR][model]
        p = model
        row[f"filled_{p}"] = r7 is not None
        if r7 is None:
            row[f"unfilled_reason_{p}"] = unfilled_reason(s_in, tape, clock)
            continue
        fi, fts, fire_ts = fill_details(s_in, tape, clock, model, r7["fill"])
        hold = r7["stops"]["hold"][0]
        st = r7["stops"][22]
        row.update({f"fill_price_{p}": r7["fill"], f"fill_ts_{p}": fts, f"fill_delay_s_{p}": fts - sig["t0"],
                    f"net_hold_{p}": hold, f"win_hold_{p}": hold > 0,
                    f"stop_fired_{p}": bool(st[1]), f"stop_fire_ts_{p}": fire_ts if st[1] else None,
                    f"net_stop_{p}": st[0], f"win_stop_{p}": st[0] > 0})
        assert (fire_ts is not None) == bool(st[1])
        if st[1]:
            slip, frac = st[2], st[3]
            row[f"stop_exit_vwap_{p}"] = None if slip is None else C.STOP_LEVEL - slip
            row[f"stop_frac_sold_{p}"] = frac
        st1 = r1["stops"][22]
        row[f"net_stop157_{p}"] = st1[0]
        if st1[1] and st1[2] is not None:
            row[f"stop_exit_vwap157_{p}"] = C.STOP_LEVEL - st1[2]
    out["signal"] = row
    return out


def build(name, rows):
    with ProcessPoolExecutor(8) as ex:
        res = list(ex.map(run_game, rows, chunksize=4))
    games = pd.DataFrame([r["game"] for r in res])
    sigs = pd.DataFrame([r["signal"] for r in res if r.get("signal")])
    sigs.insert(0, "signal_id", [f"{e}|{t}" for e, t in zip(sigs.event_id, sigs.ticker)])
    games.to_parquet(C.OUT / f"games_{name}.parquet", index=False)
    sigs.to_parquet(C.OUT / f"signals_{name}.parquet", index=False)
    print(name, "games", len(games), dict(Counter(games.status)), "| clock", dict(Counter(games.clock_source.fillna("none"))), flush=True)
    tr = sigs[sigs.tradable]
    print(name, "signals", len(sigs), "tradable", len(tr), "filled through", int(tr.filled_through.sum()), "touch", int(tr.filled_touch.sum()),
          "| segments", dict(Counter(tr.segment)), flush=True)


def main(sets=("dev", "holdout")):
    idx = json.loads((C.CACHE / "game_index.json").read_text())
    for name in sets:
        build(name, [g for g in idx if g["set"] == name.upper()])


if __name__ == "__main__":
    import sys

    main(tuple(sys.argv[1].split(",")) if len(sys.argv) > 1 else ("dev", "holdout"))
