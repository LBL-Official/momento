"""Shared helpers for the FIRST80 V7 bucket/filter study (PREREG.md, commit 0cd208b9).

- Paths, the reused prior engine (research/first80_stops_lead/study.py, STOP_MODE=absolute), cached public GETs
  (ESPN site/core API, Kalshi public market endpoints), and an ESPN play-by-play clock / state reader.
- Network: public GETs only. Every response is cached under cache/ (gzip JSON) and never re-fetched.
"""
from __future__ import annotations

import gzip
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from bisect import bisect_right
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CACHE = HERE / "cache"
OUT = HERE / "data"
CACHE.mkdir(exist_ok=True)
OUT.mkdir(exist_ok=True)

NBA = REPO / "Backtesting Suite/Data/NBA"
WH_DEV = NBA / "2025-2026/warehouse"
WH_HO = NBA / "2026-2027/warehouse"

# ---------------------------------------------------------------- prior engine (reused, not rewritten)
os.environ["STOP_MODE"] = "absolute"  # V6.2 stop: absolute level, read by study.py at import
sys.path.insert(0, str(REPO / "research/first80_stops_lead"))
import study as S  # noqa: E402

S.STOPS = (None, 22)  # hold + the absolute 22 stop (study.simulate reads this module global)
STOP_LEVEL = 22
SIZE_V7 = 700  # live V7 size (~693-705 contracts at 79c, R = 2% HWM); prereg is silent on size
SIZE_PRIOR = 157  # the prior study's size, kept for comparability
WINDOW = ("BREAK_Q1", "Q2", "BREAK_Q2", "Q3", "BREAK_Q3")  # Q1->Q2 break, Q2, halftime, Q3, Q3->Q4 break
TRIGGER, DEAD = 80.0, 86.0

ESPN_TO_KALSHI = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "WSH": "WAS", "UTAH": "UTA"}
KALSHI_TO_ESPN = {v: k for k, v in ESPN_TO_KALSHI.items()}
ESPN_SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
ESPN_CORE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"

_lock = threading.Lock()
_last = {"espn": 0.0, "kalshi": 0.0}
_MIN_GAP = {"espn": 0.05, "kalshi": 0.07}


def k2e(code: str) -> str:
    return KALSHI_TO_ESPN.get(code, code)


def e2k(code: str) -> str:
    return ESPN_TO_KALSHI.get(code, code)


def _throttle(kind):
    with _lock:
        wait = _last[kind] + _MIN_GAP[kind] - time.time()
        if wait > 0:
            time.sleep(wait)
        _last[kind] = time.time()


def http_get(url: str, kind: str, tries: int = 6):
    assert url.startswith(("https://site.api.espn.com/", "https://sports.core.api.espn.com/", "https://api.elections.kalshi.com/trade-api/v2/")), url
    for i in range(tries):
        _throttle(kind)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "momento-research", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {"_http_404": True}
            if i == tries - 1:
                raise
            time.sleep(2.0 * (i + 1) if e.code != 429 else 5.0 * (i + 1))
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(1.5 * (i + 1))


def cached(path: Path, url: str, kind: str):
    """GET once, gzip-cache forever."""
    if path.is_file():
        with gzip.open(path, "rt") as f:
            return json.load(f)
    path.parent.mkdir(parents=True, exist_ok=True)
    d = http_get(url, kind)
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt") as f:
        json.dump(d, f)
    tmp.rename(path)
    return d


def espn_scoreboard(yyyymmdd: str):
    return cached(CACHE / "espn/scoreboard" / f"{yyyymmdd}.json.gz", f"{ESPN_SITE}/scoreboard?dates={yyyymmdd}&limit=100", "espn")


def espn_summary(eid: str):
    return cached(CACHE / "espn/summary" / f"{eid}.json.gz", f"{ESPN_SITE}/summary?event={eid}", "espn")


def espn_odds(eid: str):
    return cached(CACHE / "espn/odds" / f"{eid}.json.gz", f"{ESPN_CORE}/events/{eid}/competitions/{eid}/odds", "espn")


def kalshi_event(ev: str):
    return cached(CACHE / "kalshi/events" / f"{ev}.json.gz", f"{KALSHI}/events/{ev}?with_nested_markets=true", "kalshi")


def kalshi_trades(ticker: str, min_ts: int, max_ts: int):
    """Full public trade tape of a market in [min_ts, max_ts] (paginated), cached as {"trades": [...]} (study.tape_from_json format)."""
    path = CACHE / "kalshi/trades" / f"{ticker}.json.gz"
    if path.is_file():
        with gzip.open(path, "rt") as f:
            return json.load(f)
    out, cur = [], ""
    while True:
        d = http_get(f"{KALSHI}/markets/trades?ticker={ticker}&limit=1000&min_ts={min_ts}&max_ts={max_ts}" + (f"&cursor={cur}" if cur else ""), "kalshi")
        out += d.get("trades", [])
        cur = d.get("cursor") or ""
        if not cur:
            break
    d = {"ticker": ticker, "min_ts": min_ts, "max_ts": max_ts, "fetched_utc": datetime.now(timezone.utc).isoformat(), "trades": out}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt") as f:
        json.dump(d, f)
    tmp.rename(path)
    return d


def kalshi_candles(ticker: str, start: int, end: int):
    path = CACHE / "kalshi/candles" / f"{ticker}.json.gz"
    if path.is_file():
        with gzip.open(path, "rt") as f:
            return json.load(f)
    out, s = [], start
    while s < end:
        e = min(end, s + 4000 * 60)
        d = http_get(f"{KALSHI}/series/KXNBAGAME/markets/{ticker}/candlesticks?start_ts={s}&end_ts={e}&period_interval=1", "kalshi")
        out += d.get("candlesticks", [])
        s = e
    d = {"ticker": ticker, "start": start, "end": end, "candlesticks": out}
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt") as f:
        json.dump(d, f)
    return d


def iso_ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def espn_games_on(yyyymmdd: str):
    """[(espn_id, start_ts, home_kalshi_code, away_kalshi_code, completed)] from the ESPN scoreboard of a US date."""
    sb = espn_scoreboard(yyyymmdd)
    out = []
    for ev in sb.get("events", []):
        c = ev["competitions"][0]
        ab = {x["homeAway"]: e2k(x["team"]["abbreviation"]) for x in c["competitors"]}
        out.append((str(ev["id"]), iso_ts(ev["date"]), ab.get("home"), ab.get("away"), bool(c.get("status", {}).get("type", {}).get("completed"))))
    return out


# ---------------------------------------------------------------- ESPN play-by-play: clock + state, no look-ahead
def _clock_s(txt) -> float:
    txt = str(txt or "0:00")
    if ":" in txt:
        m, s = txt.split(":")
        return int(m) * 60 + float(s)
    return float(txt)


def clean_wallclock(w: np.ndarray, sched_ts):
    """Robust 'known at' time per play (ESPN list order = game order). ESPN wallclocks have defects: whole runs stamped
    +-24 h (date bug), runs shifted by hours, isolated late stamps, and stoppage plays (substitutions during free
    throws) stamped slightly out of order.
      1. day fix: shift each stamp by a whole number of days to lie nearest sched + 1.25 h;
      2. trusted stamps = the longest non-decreasing subsequence of the stamps in game order (outlier runs drop out);
      3. an untrusted play is known at the next trusted stamp after it (it had surely happened by then);
      4. known-at = running max over the game order (a play is never known before an earlier play).
    Returns (avail, info)."""
    w = w.copy()
    if sched_ts is not None:
        ref = sched_ts + 1.25 * 3600
        k = np.round((ref - w) / 86400.0)
        w = w + k * 86400.0
        n_shift = int((k != 0).sum())
    else:
        n_shift = 0
    # longest non-decreasing subsequence (patience sorting with predecessor links)
    n = len(w)
    tails, tails_idx, prev = [], [], np.full(n, -1)
    for i, x in enumerate(w):
        j = bisect_right(tails, x)
        if j > 0:
            prev[i] = tails_idx[j - 1]
        if j == len(tails):
            tails.append(x)
            tails_idx.append(i)
        else:
            tails[j] = x
            tails_idx[j] = i
    trusted = np.zeros(n, bool)
    i = tails_idx[-1] if tails_idx else -1
    while i >= 0:
        trusted[i] = True
        i = prev[i]
    avail = np.empty(n)
    nxt = np.nan
    for i in range(n - 1, -1, -1):
        if trusted[i]:
            nxt = w[i]
        avail[i] = w[i] if trusted[i] else nxt
    last = np.nan
    for i in range(n):  # trailing untrusted plays (no later trusted stamp): known at the last trusted stamp
        if np.isnan(avail[i]):
            avail[i] = last
        else:
            last = avail[i]
    avail = np.maximum.accumulate(np.nan_to_num(avail, nan=np.nanmin(avail)))
    return avail, {"n_day_shifted": n_shift, "n_untrusted": int((~trusted).sum()), "trusted": trusted}


class EspnGame:
    """ESPN summary plays in the order ESPN lists them (game order). A play is known at avail_ts = running max of
    wallclock over that order (a play stamped earlier than a preceding play, e.g. a substitution during free throws, is
    only known once that preceding play happened), so the state at t never uses a later event. label() mirrors the
    prior engine's where_label() phase names."""

    def __init__(self, summary: dict):
        self.ok, self.reason = False, None
        comp = summary.get("header", {}).get("competitions", [{}])[0]
        teams = {x["homeAway"]: x for x in comp.get("competitors", [])}
        if "home" not in teams or "away" not in teams:
            self.reason = "NO_COMPETITORS"
            return
        self.home_id, self.away_id = str(teams["home"]["team"]["id"]), str(teams["away"]["team"]["id"])
        self.home_code, self.away_code = e2k(teams["home"]["team"]["abbreviation"]), e2k(teams["away"]["team"]["abbreviation"])
        self.sched_ts = iso_ts(comp["date"]) if comp.get("date") else None
        self.completed = bool(comp.get("status", {}).get("type", {}).get("completed"))
        plays = summary.get("plays") or []
        rows = []
        for k, p in enumerate(plays):  # ESPN list order = game order (sequenceNumber is NOT: late-inserted plays get high numbers)
            w = p.get("wallclock")
            if not w or p.get("period") is None:
                continue
            rows.append((k, iso_ts(w), p))
        if len(rows) < 50:
            self.reason = "PBP_TOO_SHORT"
            return
        avail, self.clean = clean_wallclock(np.array([r[1] for r in rows], float), self.sched_ts)
        self.avail = avail
        self.tip, self.end = float(avail[0]), float(avail[-1])
        self.period_end = {}
        for i, r in enumerate(rows):
            if ((r[2].get("type") or {}).get("text") or "") == "End Period":
                self.period_end[int(r[2]["period"]["number"])] = float(avail[i])
        # wall-clock structure per regulation period (minutes): start = first play of the period, end = End Period
        pidx = np.array([int(r[2]["period"]["number"]) for r in rows])
        st = {q: float(avail[np.nonzero(pidx == q)[0][0]]) for q in set(pidx.tolist())}
        self.period_wall_min = {q: (self.period_end[q] - st[q]) / 60.0 for q in range(1, 5) if q in st and q in self.period_end}
        self.break_wall_min = {q: (st[q + 1] - self.period_end[q]) / 60.0 for q in range(1, 4) if q + 1 in st and q in self.period_end}
        pw, bw = self.period_wall_min, self.break_wall_min
        self.periods_plausible = (all(q in pw for q in range(1, 5)) and all(15 <= pw[q] <= 52 for q in (1, 2, 3)) and 10 <= pw[4] <= 60
                                  and all(-1 <= bw.get(q, 0) <= 8 for q in (1, 3)) and -1 <= bw.get(2, 0) <= 45)
        self.end_period_untrusted = sum(1 for i, r in enumerate(rows) if ((r[2].get("type") or {}).get("text") or "") == "End Period"
                                        and not self.clean["trusted"][i])
        dur = self.end - self.tip
        if self.sched_ts is not None and not (-1800 <= self.tip - self.sched_ts <= 3 * 3600 and 1.6 * 3600 <= dur <= 4.5 * 3600):
            self.reason = f"IMPLAUSIBLE_CLOCK(tip-sched={self.tip - self.sched_ts:.0f}s,dur={dur:.0f}s)"
            return
        n = len(rows)
        per = np.zeros(n, int)
        rem = np.zeros(n, float)
        hs = np.zeros(n, int)
        as_ = np.zeros(n, int)
        side = np.zeros(n, int)  # +1 home, -1 away, 0 none
        fga = np.zeros((n, 2), int)
        fg3a = np.zeros((n, 2), int)
        fg3m = np.zeros((n, 2), int)
        fta = np.zeros((n, 2), int)
        oreb = np.zeros((n, 2), int)
        reb = np.zeros((n, 2), int)
        tov = np.zeros((n, 2), int)
        self.has_points_attempted = any("pointsAttempted" in r[2] for r in rows)
        for i, (_, _, p) in enumerate(rows):
            per[i] = int(p["period"]["number"])
            rem[i] = _clock_s(p.get("clock", {}).get("displayValue"))
            hs[i] = int(p.get("homeScore") or 0)
            as_[i] = int(p.get("awayScore") or 0)
            tid = str((p.get("team") or {}).get("id") or "")
            k = 0 if tid == self.home_id else (1 if tid == self.away_id else -1)
            side[i] = 1 if k == 0 else (-1 if k == 1 else 0)
            if k < 0:
                continue
            typ = ((p.get("type") or {}).get("text") or "").lower()
            txt = (p.get("text") or "").lower()
            if typ.startswith("free throw"):
                fta[i, k] = 1
            elif p.get("shootingPlay"):
                pa = p.get("pointsAttempted")
                if pa is None:
                    pa = 3 if "three point" in txt else 2
                if pa in (2, 3):
                    fga[i, k] = 1
                    if pa == 3:
                        fg3a[i, k] = 1
                        if p.get("scoringPlay"):
                            fg3m[i, k] = 1
            if "rebound" in typ and "team rebound" not in txt:
                reb[i, k] = 1
                if "offensive" in typ:
                    oreb[i, k] = 1
            if "turnover" in typ:
                tov[i, k] = 1
        self.per, self.rem, self.hs, self.as_ = per, rem, hs, as_
        cs = lambda a: np.cumsum(a, axis=0)
        self.c_fga, self.c_fg3a, self.c_fg3m, self.c_fta, self.c_oreb, self.c_reb, self.c_tov = map(cs, (fga, fg3a, fg3m, fta, oreb, reb, tov))
        # lead changes (analyze.py definition: sign flips between non-zero leads), cumulative per play
        lc = np.zeros(n, int)
        prev, cnt = 0, 0
        for i in range(n):
            s = int(hs[i] > as_[i]) - int(hs[i] < as_[i])
            if s and prev and s != prev:
                cnt += 1
            if s:
                prev = s
            lc[i] = cnt
        self.c_lc = lc
        self.final_home, self.final_away = int(hs[-1]), int(as_[-1])
        self.n = n
        self.ok = True

    def idx_at(self, ts: float) -> int:
        """Index of the last play known at ts (-1 before the first play)."""
        return bisect_right(self.avail, ts) - 1

    def label(self, ts, tip=None, end=None):
        if ts <= self.tip:
            return "PREGAME", None
        if ts > self.end + 60:
            return "POSTGAME", None
        i = self.idx_at(ts)
        if i < 0:
            return "PREGAME", None
        p, rem = int(self.per[i]), float(self.rem[i])
        if p >= 2 and rem >= (720 if p <= 4 else 300):  # a play at a full period clock (substitutions logged during the
            p, rem = p - 1, 0.0  # break) means the period has not started: still the break after period p-1
        sn = {"period": p, "rem": rem, "home": int(self.hs[i]), "away": int(self.as_[i])}
        if p in (2, 3) and 0 < rem <= 720:
            return f"Q{p}", sn
        if p >= 5:
            return "OT", sn
        if rem <= 0:
            return f"BREAK_Q{p}", sn
        return f"Q{p}", sn


def tape_window(tape, t0, t1):
    ts = tape[0]
    return np.searchsorted(ts, t0, side="left"), np.searchsorted(ts, t1, side="right")


def sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
