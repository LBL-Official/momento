"""30-second line / volume poller for today's and tomorrow's NBA games (Pacific day; slates are ET dates).

    python3 -m nba_predictions.lines              # one poll: fetch, append, summarise, merge into latest.json
    python3 -m nba_predictions.lines --summarise  # no fetching: rebuild the summaries from the stored polls

One request per source per poll where the API returns the whole slate (8 GETs a poll):
    ESPN scoreboard (x2 dates)   DraftKings line ESPN shows (close + open), game status
    Action Network (x2 dates)    every book's moneyline / spread / total with prices, the Open line,
                                 public ticket % / money %, number of bets
    Kalshi (x3 series)           KXNBAGAME yes bid / ask / last / volume / open interest; the KXNBASPREAD and
                                 KXNBATOTAL ladders -> the strike where the ladder crosses 50% (the "fair" line)
    Polymarket gamma (x1)        moneyline best bid / ask / last (the CLOB top of book, as gamma reports it),
                                 volume, liquidity; the spread / total line priced nearest 50/50

Storage (DATA = $NBA_PREDICTIONS_DATA):
    lines/<game_date>.jsonl         one row per game when anything changed, plus a full row every 5 minutes
                                    (heartbeat, with the Kalshi ladders); append-only (the time series)
    lines/state.json                last written signature per game + the heartbeat slot
    lines/polls.jsonl               one row per poll: per-source status, request count, timings
    lines/raw/<date>/<HHMMSS>/      every response of the heartbeat polls, gzipped (core.Fetcher)
    lines/summary/<game_date>.json  per-game movement summary (cached for past dates)
    lines_latest.json               the summaries for the page; also merged into latest.json["lines"]

Movement: open -> now (the Action Network "Open" line for books, the first poll for exchanges), steam moves
(within STEAM_WINDOW minutes, pre-tip only: |spread| >= 1 pt, |total| >= 2 pt, Kalshi mid >= 3c, Polymarket
mid >= 3c, Kalshi ladder fair spread / total >= 1.5 / 3 pt), public % drift (first vs latest poll) and volume deltas (15 min / 1 h / since first poll).
Research only: reads public endpoints, places nothing.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import socket
import statistics
import time
import traceback

from . import core, teams
from .core import american_to_prob, devig

ESPN_SB = core.scoreboard_url
AN_URL = "https://api.actionnetwork.com/web/v2/scoreboard/nba?bookIds={books}&date={d:%Y%m%d}&periods=event"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2/markets?series_ticker={s}&status=open&limit=1000"
PM_URL = ("https://gamma-api.polymarket.com/events?series_id=10345&closed=false&limit=100"
          "&end_date_min={lo}&end_date_max={hi}")
PM_SERIES = 10345      # Polymarket "nba-2026" game series

# Action Network book ids -> name. 15 = Action's consensus, 30 = the opening line; 4727 / 4795 are the exchanges
# as Action reports them (kept for cross-checks, excluded from the book consensus).
BOOKS = {15: "Consensus", 30: "Open", 68: "DraftKings", 69: "FanDuel", 75: "BetMGM", 123: "Caesars", 79: "bet365",
         71: "BetRivers", 2396: "Fanatics", 3646: "HardRock", 4601: "theScore", 247: "Unibet", 1903: "Bally Bet",
         74: "Parx", 1240: "BetVictor", 1241: "TonyBet", 4727: "Kalshi (AN)", 4795: "Polymarket (AN)"}
NOT_BOOKS = {"Consensus", "Open", "Kalshi (AN)", "Polymarket (AN)"}
BOOK_FIELDS = ["ml_home", "ml_away", "spread_home", "spread_home_odds", "spread_away_odds", "total", "over_odds",
               "under_odds"]
AN_TEAM = {"WAS": "WSH", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "GSW": "GS", "NOP": "NO"}
KALSHI_CODE = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}

STEAM_WINDOW = 15      # minutes
STEAM = {"spread": 1.0, "total": 2.0, "kalshi": 0.03, "pm": 0.03, "k_spread": 1.5, "k_total": 3.0}
MIN_RUNGS = 4             # a ladder fair line needs this many two-sided rungs (thin preseason ladders jitter)
MAX_LADDER_SPREAD = 0.20   # a ladder rung counts toward the fair line only when its bid / ask are this close
SERIES_MAX = 240           # sparkline points per game on the page


def _f(x):
    try:
        return None if x in (None, "") else float(x)
    except (TypeError, ValueError):
        return None


def _median(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 4) if xs else None


# ---------------------------------------------------------------- parsers (pure: response -> per-game dicts)

def parse_espn(sb: dict) -> dict[str, dict]:
    """event_id -> the DraftKings line on the ESPN scoreboard (close = current, open) and the game state."""
    out = {}
    for e in sb.get("events", []):
        c = e["competitions"][0]
        st = c.get("status", {})
        row = {"status": st.get("type", {}).get("name"), "period": st.get("period"), "clock": st.get("displayClock")}
        od = (c.get("odds") or [None])[0]
        if od:
            ps, tot, ml = od.get("pointSpread") or {}, od.get("total") or {}, od.get("moneyline") or {}

            def ln(d, k="line"):
                v = (d or {}).get(k)
                return _f(re.sub(r"^[ou]", "", v)) if isinstance(v, str) else _f(v)
            row.update(book=(od.get("provider") or {}).get("name"),
                       spread_home=ln(ps.get("home", {}).get("close")) if ps else _f(od.get("spread")),
                       spread_home_open=ln(ps.get("home", {}).get("open")) if ps else None,
                       total=ln(tot.get("over", {}).get("close")) if tot else _f(od.get("overUnder")),
                       total_open=ln(tot.get("over", {}).get("open")) if tot else None,
                       ml_home=ln(ml.get("home", {}).get("close"), "odds"), ml_away=ln(ml.get("away", {}).get("close"), "odds"),
                       ml_home_open=ln(ml.get("home", {}).get("open"), "odds"),
                       ml_away_open=ln(ml.get("away", {}).get("open"), "odds"))
            if row["spread_home"] is None and od.get("spread") is not None:
                row["spread_home"] = _f(od.get("spread"))
        out[e["id"]] = row
    return out


def parse_actionnet(d: dict, games: list[core.Game]) -> dict[str, dict]:
    """event_id -> {books: {name: [BOOK_FIELDS]}, open, public, num_bets, cons}."""
    out = {}
    for ag in d.get("games", []):
        ab = {t["id"]: AN_TEAM.get(t["abbr"], t["abbr"]) for t in ag.get("teams", [])}
        g = core.match_game(games, ab.get(ag.get("away_team_id")), ab.get(ag.get("home_team_id")))
        if not g:
            continue
        books, public = {}, None
        for bid, m in (ag.get("markets") or {}).items():
            name = BOOKS.get(int(bid), f"book{bid}")
            ev = (m or {}).get("event") or {}
            rows = {typ: {x.get("side"): x for x in ev.get(typ, []) or []} for typ in ("moneyline", "spread", "total")}
            ml, sp, to = rows["moneyline"], rows["spread"], rows["total"]
            vals = [_f(ml.get("home", {}).get("odds")), _f(ml.get("away", {}).get("odds")),
                    _f(sp.get("home", {}).get("value")), _f(sp.get("home", {}).get("odds")), _f(sp.get("away", {}).get("odds")),
                    _f((to.get("over") or to.get("under") or {}).get("value")), _f(to.get("over", {}).get("odds")),
                    _f(to.get("under", {}).get("odds"))]
            if any(v is not None for v in vals):
                books[name] = vals
            if public is None:
                pub = {}
                for typ, side, key in (("moneyline", "home", "ml_home"), ("spread", "home", "spread_home"),
                                       ("total", "over", "over")):
                    other = {"home": "away", "away": "home", "over": "under"}[side]
                    pc = lambda sd, k: ((rows[typ].get(sd, {}).get("bet_info") or {}).get(k) or {}).get("percent")  # noqa: E731
                    t, mo = pc(side, "tickets"), pc(side, "money")
                    # splits exist once the two sides' shares add up to something (all-zero = not published yet);
                    # then 0% is a real value, and a share Action leaves out stays None
                    if (t or 0) + (pc(other, "tickets") or 0) + (mo or 0) + (pc(other, "money") or 0) > 0:
                        pub[key + "_tickets"], pub[key + "_money"] = t, mo
                if pub:
                    public = pub
        real = {k: v for k, v in books.items() if k not in NOT_BOOKS}
        mlp = []
        for v in real.values():
            ph, _ = devig(american_to_prob(v[0]), american_to_prob(v[1]))
            if ph is not None:
                mlp.append(ph)
        op = books.get("Open")
        out[g.event_id] = {
            "books": books, "public": public, "num_bets": ag.get("num_bets"),
            "open": dict(zip(BOOK_FIELDS, op)) if op else None,
            "cons": {"spread_home": _median(v[2] for v in real.values()), "total": _median(v[5] for v in real.values()),
                     "ml_prob_home": _median(mlp), "n_books": len(real)},
        }
    return out


def _kalshi_code(abbr, name):
    return KALSHI_CODE.get(abbr, abbr if len(abbr) == 3 else name.split()[-1][:3].upper())


def _kq(m):
    """(bid, ask, mid, last, volume, open interest, 24h volume) of a Kalshi market; mid only when two-sided."""
    bid, ask = _f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars"))
    mid = round((bid + ask) / 2, 4) if bid and ask and 0 < bid <= ask < 1 else None
    return bid, ask, mid, _f(m.get("last_price_dollars")), _f(m.get("volume_fp")), _f(m.get("open_interest_fp")), \
        _f(m.get("volume_24h_fp"))


def fair_line(points: list[tuple[float, float]]) -> float | None:
    """points = [(x, P(value > x))]: the x where the curve crosses 0.5 (linear interpolation), or None.

    Duplicated x are averaged; the curve is made non-increasing from the left (a running min) so one stale rung
    cannot create a second crossing."""
    if not points:
        return None
    by = {}
    for x, p in points:
        by.setdefault(x, []).append(p)
    xs = sorted(by)
    ps, run = [], 1.0
    for x in xs:
        run = min(run, sum(by[x]) / len(by[x]))
        ps.append(run)
    if ps[0] < 0.5 or ps[-1] > 0.5:
        return None
    for i in range(1, len(xs)):
        if ps[i - 1] >= 0.5 >= ps[i]:
            if ps[i - 1] == ps[i]:
                return round((xs[i - 1] + xs[i]) / 2, 2)
            return round(xs[i - 1] + (ps[i - 1] - 0.5) * (xs[i] - xs[i - 1]) / (ps[i - 1] - ps[i]), 2)
    return round(xs[0], 2)


def parse_kalshi(series: dict[str, dict], games: list[core.Game]) -> dict[str, dict]:
    """series id -> markets response. event_id -> {kalshi, kalshi_spread, kalshi_total}."""
    out = {}
    by_event: dict[str, dict[str, list]] = {}
    for s, d in series.items():
        for m in (d or {}).get("markets", []):
            by_event.setdefault(m["event_ticker"].split("-", 1)[-1], {}).setdefault(s, []).append(m)
    for g in games:
        date = dt.date.fromisoformat(g.game_date)
        a, h = _kalshi_code(g.away, g.away_name), _kalshi_code(g.home, g.home_name)
        key = next((k for k in (f"{date:%y%b%d}{a}{h}".upper(), f"{date:%y%b%d}{h}{a}".upper()) if k in by_event), None)
        if not key:
            continue
        ev, row = by_event[key], {}
        for m in ev.get("KXNBAGAME", []):
            if m["ticker"].rsplit("-", 1)[-1] == h:
                bid, ask, mid, last, vol, oi, v24 = _kq(m)
                row["kalshi"] = {"ticker": m["ticker"], "bid": bid, "ask": ask, "mid": mid, "last": last, "vol": vol,
                                 "oi": oi, "vol24": v24}
        lad, pts, vol, oi = [], [], 0.0, 0.0
        for m in ev.get("KXNBASPREAD", []):
            team = re.sub(r"\d+$", "", m["ticker"].rsplit("-", 1)[-1])
            k = _f(m.get("floor_strike"))
            bid, ask, mid, last, v, o, _ = _kq(m)
            vol, oi = vol + (v or 0), oi + (o or 0)
            if k is None or team not in (a, h):
                continue
            if bid or ask or v:
                lad.append([team, k, bid, ask, last, v, o])
            if mid is not None and ask - bid <= MAX_LADDER_SPREAD:
                # P(home margin > x): a home rung "wins by over k" gives x = k; an away rung gives x = -k, 1 - p
                pts.append((k, mid) if team == h else (-k, 1 - mid))
        if lad:
            fm = fair_line(pts) if len(pts) >= MIN_RUNGS else None
            row["kalshi_spread"] = {"fair_home": None if fm is None else -fm, "rungs": len(pts), "vol": vol, "oi": oi,
                                    "ladder": lad}
        lad, pts, vol, oi = [], [], 0.0, 0.0
        for m in ev.get("KXNBATOTAL", []):
            k = _f(m.get("floor_strike"))
            bid, ask, mid, last, v, o, _ = _kq(m)
            vol, oi = vol + (v or 0), oi + (o or 0)
            if k is None:
                continue
            if bid or ask or v:
                lad.append([k, bid, ask, last, v, o])
            if mid is not None and ask - bid <= MAX_LADDER_SPREAD:
                pts.append((k, mid))
        if lad:
            row["kalshi_total"] = {"fair": fair_line(pts) if len(pts) >= MIN_RUNGS else None, "rungs": len(pts), "vol": vol, "oi": oi, "ladder": lad}
        if row:
            out[g.event_id] = row
    return out


def _pm_two(m, idx):
    """bid / ask / last / mid for outcome `idx` of a two-outcome Polymarket market (gamma quotes outcome 0)."""
    bid, ask, last = _f(m.get("bestBid")), _f(m.get("bestAsk")), _f(m.get("lastTradePrice"))
    if idx == 1:
        bid, ask, last = (None if ask is None else round(1 - ask, 4)), (None if bid is None else round(1 - bid, 4)), \
            (None if last is None else round(1 - last, 4))
    mid = round((bid + ask) / 2, 4) if bid is not None and ask is not None and ask - bid <= 0.5 else None
    return bid, ask, last, mid


def parse_polymarket(events: list, games: list[core.Game]) -> dict[str, dict]:
    out = {}
    for e in events or []:
        m = re.match(r"nba-([a-z]+)-([a-z]+)-(\d{4}-\d{2}-\d{2})$", e.get("slug", ""))
        if not m:
            continue
        t1, t2 = teams.resolve(m.group(1)), teams.resolve(m.group(2))
        g = next((g for g in games if g.game_date == m.group(3) and {g.away, g.home} == {t1, t2}), None)
        if not g:
            continue
        row = {"slug": e["slug"], "ev_vol": _f(e.get("volume")), "ev_liq": _f(e.get("liquidity"))}
        best_sp, best_to = None, None
        for mk in e.get("markets", []):
            typ = mk.get("sportsMarketType")
            try:
                names = json.loads(mk.get("outcomes") or "[]")
            except ValueError:
                continue
            if len(names) != 2 or mk.get("closed"):
                continue
            if typ == "moneyline":
                hi = next((i for i, n in enumerate(names) if teams.resolve(n) == g.home), None)
                if hi is None:
                    continue
                bid, ask, last, mid = _pm_two(mk, hi)
                row.update(bid=bid, ask=ask, last=last, mid=mid, vol=_f(mk.get("volumeNum")), liq=_f(mk.get("liquidityNum")))
                try:
                    row["token"] = json.loads(mk.get("clobTokenIds") or "[]")[hi]   # for the CLOB price history
                except (ValueError, IndexError):
                    pass
            elif typ == "spreads" and mk.get("line") is not None:
                fi = 0 if teams.resolve(names[0]) == g.home else 1   # outcome 0 is the team laying the line
                _, _, _, mid0 = _pm_two(mk, 0)
                if mid0 is None:
                    continue
                fav_home = fi == 0
                line_home = _f(mk["line"]) if fav_home else -_f(mk["line"])
                cand = (abs(mid0 - 0.5), line_home, mid0 if fav_home else round(1 - mid0, 4), _f(mk.get("liquidityNum")))
                if best_sp is None or cand[0] < best_sp[0]:
                    best_sp = cand
            elif typ == "totals" and mk.get("line") is not None:
                oi = 0 if str(names[0]).lower() == "over" else 1
                _, _, _, mo = _pm_two(mk, oi)
                if mo is None:
                    continue
                cand = (abs(mo - 0.5), _f(mk["line"]), mo, _f(mk.get("liquidityNum")))
                if best_to is None or cand[0] < best_to[0]:
                    best_to = cand
        if best_sp:
            row["spread"] = {"line_home": best_sp[1], "p_home": best_sp[2], "liq": best_sp[3]}
        if best_to:
            row["total"] = {"line": best_to[1], "p_over": best_to[2], "liq": best_to[3]}
        out[g.event_id] = row
    return out


# ---------------------------------------------------------------- poll

def _append(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        for r in rows:
            fh.write(json.dumps(r, separators=(",", ":")) + "\n")


def _dates(now: dt.datetime) -> list[dt.date]:
    today = now.astimezone(core.PT).date()
    return [today, today + dt.timedelta(days=1)]


def poll(now: dt.datetime | None = None) -> dict:
    now = now or core.now_utc()
    dates = _dates(now)
    pid = now.astimezone(core.ET).strftime("%Y%m%dT%H%M%S")
    f = core.Fetcher(dates[0], "lines")
    f.dir = core.DATA / "lines" / "raw" / dates[0].isoformat() / now.astimezone(core.ET).strftime("%H%M%S")
    st = _state()
    last_ok = st.get("_last_ok")
    gap = last_ok is not None and now.timestamp() - last_ok > GAP_S
    heartbeat = _heartbeat(now) or gap     # after a gap every game gets a full row
    f.timeout = 10
    f.keep = heartbeat       # raw responses only on the 5-minute heartbeat polls (every poll would be ~250 MB / day)
    status, games, espn = {}, [], {}

    def step(name, fn):
        t0 = time.monotonic()
        try:
            r = fn()
            status[name] = {"ok": True, "ms": int((time.monotonic() - t0) * 1000)}
            return r
        except Exception as e:  # noqa: BLE001 - one source failing must not stop the poll
            status[name] = {"ok": False, "ms": int((time.monotonic() - t0) * 1000),
                            "error": f"{type(e).__name__}: {e}"[:300], "trace": traceback.format_exc(limit=2)[-600:]}
            return None

    slate_changed = False
    for d in dates:
        sb = step(f"espn:{d}", lambda d=d: f.json(ESPN_SB(d)))
        if sb:
            gs = core.slate_from(sb, d)
            games += gs
            espn.update(parse_espn(sb))
            slate_changed |= _save_slate(d, gs)
    live = [g for g in games if g.status != "STATUS_FINAL"]
    an = {}
    for d in dates:
        gs = [g for g in live if g.game_date == d.isoformat()]
        if gs:
            books = ",".join(map(str, BOOKS))
            r = step(f"actionnet:{d}", lambda d=d, gs=gs: parse_actionnet(f.json(AN_URL.format(books=books, d=d)), gs))
            an.update(r or {})
    ks = {}
    if live:
        for s in ("KXNBAGAME", "KXNBASPREAD", "KXNBATOTAL"):
            ks[s] = step(f"kalshi:{s}", lambda s=s: f.json(KALSHI.format(s=s)))
    kal = parse_kalshi(ks, live) if live else {}
    pm = {}
    if live:
        lo = (dt.datetime.combine(dates[0], dt.time(0), core.ET)).astimezone(dt.timezone.utc)
        hi = lo + dt.timedelta(days=2, hours=8)
        r = step("polymarket", lambda: f.json(PM_URL.format(lo=lo.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                                            hi=hi.strftime("%Y-%m-%dT%H:%M:%SZ"))))
        pm = parse_polymarket(r, live) if r else {}

    t = now.isoformat(timespec="seconds")
    rows: dict[str, list] = {}
    for g in live:
        r = {"t": t, "poll": pid, "event_id": g.event_id, "game_date": g.game_date, "away": g.away, "home": g.home,
             "tip": g.tip, "status": g.status, "espn": espn.get(g.event_id)}
        r.update(an.get(g.event_id, {}))
        r.update(kal.get(g.event_id, {}))
        if g.event_id in pm:
            r["pm"] = pm[g.event_id]
        rows.setdefault(g.game_date, []).append(r)
    filled = {}
    if gap and games:
        filled = step("backfill", lambda: backfill(f, live, kal, pm, last_ok, now)) or {}
    written = _write_changed(rows, now, heartbeat, ok=bool(games))
    rep = {"poll": pid, "t": t, "dates": [d.isoformat() for d in dates], "games": len(games), "live": len(live),
           "written": written, "heartbeat": heartbeat, "slate_changed": slate_changed,
           "gap": ({"from": dt.datetime.fromtimestamp(last_ok, dt.timezone.utc).isoformat(timespec="seconds"),
                    "minutes": round((now.timestamp() - last_ok) / 60, 1), **filled} if gap and games else None),
           "requests": len(f.log), "bytes": sum(x.get("bytes", 0) for x in f.log), "sources": status,
           "coverage": {"actionnet": len(an), "kalshi": sum("kalshi" in v for v in kal.values()),
                        "kalshi_spread": sum("kalshi_spread" in v for v in kal.values()),
                        "kalshi_total": sum("kalshi_total" in v for v in kal.values()), "polymarket": len(pm),
                        "espn_odds": sum(1 for g in live if (espn.get(g.event_id) or {}).get("book"))}}
    _append(core.DATA / "lines" / "polls.jsonl", [rep])
    return rep


def _save_slate(d: dt.date, games: list[core.Game]) -> bool:
    """Keep games/<date>.json current from the scoreboard this poll already fetched (status, scores, new games),
    so finals are graded and the page moves on to the next slate without waiting for the daily run.
    Returns True when anything the page shows changed. The DraftKings close already stored is kept."""
    from . import run
    p = core.DATA / "games" / f"{d.isoformat()}.json"
    try:
        old = {g["event_id"]: (g["status"], g["away_score"], g["home_score"], g["tip"]) for g in json.loads(p.read_text())}
    except (OSError, ValueError):
        old = {}
    new = {g.event_id: (g.status, g.away_score, g.home_score, g.tip) for g in games}
    if new == old:
        return False
    run._save_games(d, games)
    return True


HEARTBEAT = 300   # seconds: a full row (with the Kalshi ladders) and the raw responses at least this often
STATE = "state.json"


GAP_S = 75        # > 2 poll intervals (30 s, launchd starts them ~32 s apart): the poller was asleep / off / offline
BACKFILL_MAX = 36 * 3600   # never reach further back than this (lines cover today + tomorrow)
NO_HISTORY = ["actionnet", "espn", "kalshi_ladders"]   # books, splits, ESPN line, Kalshi spread / total ladders


def _state() -> dict:
    """lines/state.json: per-game last written signature, "_slot" (heartbeat), "_last_ok" (epoch of the last poll
    that reached ESPN), "_offline_since", "_bad" (failing sources last logged)."""
    try:
        return json.loads((core.DATA / "lines" / STATE).read_text())
    except (OSError, ValueError):
        return {}


def _save_state(st: dict):
    p = core.DATA / "lines" / STATE
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    tmp.replace(p)


def _heartbeat(now: dt.datetime) -> bool:
    """True on the first poll of each 5-minute slot (tracked in lines/state.json so the cadence survives restarts)."""
    return _state().get("_slot") != int(now.timestamp()) // HEARTBEAT


def online(hosts=(("api.elections.kalshi.com", 443), ("site.api.espn.com", 443)), timeout: float = 3) -> bool:
    """Cheap reachability check (DNS + TCP connect) before a poll: Wi-Fi down / no DNS -> False."""
    for h in hosts:
        try:
            socket.create_connection(h, timeout=timeout).close()
            return True
        except OSError:
            continue
    return False


def _last_rows(game_date: str, before: float | None = None) -> dict[str, dict]:
    """event_id -> the last real (not backfilled, not gap) row written for it, at or before `before` (epoch)."""
    p = core.DATA / "lines" / f"{game_date}.jsonl"
    out = {}
    if p.exists():
        for ln in p.read_text().splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if not r.get("backfilled") and not r.get("gap") and (before is None or _ts(r["t"]) <= before + 1):
                out[r["event_id"]] = r
    return out


def backfill(f, live: list[core.Game], kal: dict, pm: dict, last_ok: float, now: dt.datetime) -> dict:
    """The poller was not running from last_ok to now. Rebuild what has history, mark the rest as a gap.

    Kalshi: 1-minute candlesticks of every game's home YES market, one batch request (yes bid / ask close, trade
    price close, volume -> cumulative from the last real row, open interest). Polymarket: the CLOB price history
    of the home token, one request per game. Rows carry backfilled=true. Every game seen before the gap also gets
    a gap row naming the sources that have no history (books, public splits, ESPN, Kalshi ladders), so the page
    shades the hole instead of drawing a straight line through it and steam is never measured across it."""
    t0 = max(int(last_ok), int(now.timestamp()) - BACKFILL_MAX)
    t1 = int(now.timestamp())
    prev: dict[str, dict] = {}
    for d in {g.game_date for g in live}:
        prev.update(_last_rows(d, last_ok))   # the volume the backfilled candles add up from
    games = [g for g in live if g.event_id in prev]
    out: dict[str, list] = {}
    got = {"kalshi": 0, "polymarket": 0}
    ident = lambda g: {"event_id": g.event_id, "game_date": g.game_date, "away": g.away, "home": g.home,  # noqa: E731
                       "tip": g.tip}
    tick = {(kal.get(g.event_id) or {}).get("kalshi", {}).get("ticker"): g for g in games}
    tick.pop(None, None)
    if tick:
        try:
            d = f.json(f"https://api.elections.kalshi.com/trade-api/v2/markets/candlesticks?market_tickers="
                       f"{','.join(tick)}&start_ts={t0}&end_ts={t1}&period_interval=1")
        except Exception:  # noqa: BLE001 - a failed backfill leaves the gap marked, it does not stop the poll
            d = {}
        for m in d.get("markets", []):
            g = tick.get(m.get("market_ticker") or m.get("ticker"))
            if not g:
                continue
            vol = _g(prev[g.event_id], "kalshi", "vol") or 0.0
            for c in m.get("candlesticks", []):
                te = c.get("end_period_ts")
                if not te or te <= t0 or te >= t1:
                    continue
                bid, ask = _f((c.get("yes_bid") or {}).get("close_dollars")), _f((c.get("yes_ask") or {}).get("close_dollars"))
                vol += _f(c.get("volume_fp")) or 0.0
                mid = round((bid + ask) / 2, 4) if bid and ask and 0 < bid <= ask < 1 else None
                out.setdefault(g.game_date, []).append({
                    "t": dt.datetime.fromtimestamp(te, dt.timezone.utc).isoformat(timespec="seconds"), **ident(g),
                    "backfilled": True, "kalshi": {"ticker": m.get("market_ticker") or m.get("ticker"), "bid": bid,
                                                   "ask": ask, "mid": mid,
                                                   "last": _f((c.get("price") or {}).get("close_dollars")),
                                                   "vol": round(vol, 2), "oi": _f(c.get("open_interest_fp"))}})
                got["kalshi"] += 1
    for g in games:
        tok = (pm.get(g.event_id) or {}).get("token")
        if not tok:
            continue
        try:
            h = f.json(f"https://clob.polymarket.com/prices-history?market={tok}&startTs={t0}&endTs={t1}&fidelity=1")
        except Exception:  # noqa: BLE001
            continue
        for x in (h or {}).get("history", []):
            if t0 < x.get("t", 0) < t1:
                out.setdefault(g.game_date, []).append({
                    "t": dt.datetime.fromtimestamp(x["t"], dt.timezone.utc).isoformat(timespec="seconds"), **ident(g),
                    "backfilled": True, "pm": {"mid": _f(x.get("p")), "last": _f(x.get("p"))}})
                got["polymarket"] += 1
    filled = [k for k, v in got.items() if v]
    for g in games:
        out.setdefault(g.game_date, []).append({
            "t": dt.datetime.fromtimestamp(t0, dt.timezone.utc).isoformat(timespec="seconds"), **ident(g),
            "gap": {"from": dt.datetime.fromtimestamp(t0, dt.timezone.utc).isoformat(timespec="seconds"),
                    "to": now.isoformat(timespec="seconds"), "minutes": round((t1 - t0) / 60, 1),
                    "backfilled": filled, "missing": NO_HISTORY + [k for k in got if not got[k]]}})
    for d, rs in out.items():
        _append(core.DATA / "lines" / f"{d}.jsonl", sorted(rs, key=lambda r: r["t"]))
    return {"backfilled": got, "games": len(games), "missing": NO_HISTORY + [k for k in got if not got[k]]}


def _sig(r: dict) -> str:
    """What counts as a change: everything but the poll time, the game clock and the (noisy) ladder rungs."""
    x = {k: v for k, v in r.items() if k not in ("t", "poll")}
    if x.get("espn"):
        x["espn"] = {k: v for k, v in x["espn"].items() if k != "clock"}
    for k in ("kalshi_spread", "kalshi_total"):
        if x.get(k):
            x[k] = {kk: vv for kk, vv in x[k].items() if kk != "ladder"}
    return json.dumps(x, sort_keys=True, separators=(",", ":"))


def _write_changed(rows: dict[str, list], now: dt.datetime, heartbeat: bool, ok: bool = True) -> int:
    """Append a game's row only when it changed since its last written row, or on a heartbeat. Ladders are kept on
    heartbeat rows only. Returns the number of rows written."""
    st = _state()
    n = 0
    for d, rs in rows.items():
        out = []
        for r in rs:
            sig = _sig(r)
            if heartbeat or st.get(r["event_id"]) != sig:
                if not heartbeat:
                    for k in ("kalshi_spread", "kalshi_total"):
                        if r.get(k):
                            r[k] = {kk: vv for kk, vv in r[k].items() if kk != "ladder"}
                out.append(r)
                st[r["event_id"]] = sig
        _append(core.DATA / "lines" / f"{d}.jsonl", out)
        n += len(out)
    if ok:      # only a poll that reached ESPN counts: a failed one must not hide the gap that follows
        st["_slot"] = int(now.timestamp()) // HEARTBEAT
        st["_last_ok"] = now.timestamp()
        live = {r["event_id"] for rs in rows.values() for r in rs}
        st = {k: v for k, v in st.items() if k.startswith("_") or k in live}
    _save_state(st)
    return n


# ---------------------------------------------------------------- summary

def _ts(s: str) -> float:
    return dt.datetime.fromisoformat(s).timestamp()


def steam(points: list[tuple[float, float]], thr: float, window_min: int = STEAM_WINDOW) -> list[dict]:
    """points = [(epoch seconds, value)] in time order. A steam move is flagged at the poll where the value is
    >= thr away from some value in effect during the previous window_min minutes; a flag in the same direction is
    not repeated until the window has passed since the last one.

    Rows are written only when something changes (plus a heartbeat), so a value holds until the next point: the
    last point before the window start counts as in effect at the window start. Linear in the points (a moving
    window start), so 30-second polling over a whole day stays cheap."""
    pts = [(t, v) for t, v in points if v is not None]
    out, last = [], {}
    w = window_min * 60
    lo = 0
    for i, (t, v) in enumerate(pts):
        while lo < i and pts[lo + 1][0] <= t - w:   # pts[lo] = the value in effect at the window start
            lo += 1
        best = None
        for t0, v0 in pts[lo:i]:
            if abs(v - v0) >= thr - 1e-9 and (best is None or abs(v - v0) > abs(v - best[1])):
                best = (max(t0, t - w), v0)
        if best:
            d = 1 if v > best[1] else -1
            if t - last.get(d, -1e18) > w:
                out.append({"t": t, "from": best[1], "to": v, "delta": round(v - best[1], 4),
                            "minutes": max(1, round((t - best[0]) / 60))})
                last[d] = t
    return out


def _first(rows, fn):
    for r in rows:
        v = fn(r)
        if v is not None:
            return v
    return None


def _g(r, *path):
    for p in path:
        if not isinstance(r, dict):
            return None
        r = r.get(p)
    return r


METRICS = {   # name -> value of one poll row
    "kalshi": lambda r: _g(r, "kalshi", "mid"),
    "spread": lambda r: _g(r, "cons", "spread_home"),
    "total": lambda r: _g(r, "cons", "total"),
    "pm": lambda r: _g(r, "pm", "mid"),
    "k_spread": lambda r: _g(r, "kalshi_spread", "fair_home"),
    "k_total": lambda r: _g(r, "kalshi_total", "fair"),
    "book_ml": lambda r: _g(r, "cons", "ml_prob_home"),
}


def _delta_vol(rows, fn, secs, t_now):
    v_now = _first(reversed(rows), fn)
    past = [fn(r) for r in rows if _ts(r["t"]) <= t_now - secs and fn(r) is not None]
    if v_now is None:
        return None
    if not past:
        return None
    return round(v_now - past[-1], 2)


BOOK_COL = {"spread": 2, "total": 5}    # index in BOOK_FIELDS
SOURCE = {"spread": "actionnet", "total": "actionnet", "kalshi": "kalshi", "pm": "polymarket",
          "k_spread": "kalshi_ladders", "k_total": "kalshi_ladders"}


def _segments(pts: list, gaps: list[dict], src: str) -> list[list]:
    """Split a metric's points at every gap its source was not backfilled across: a value seen before the poller
    stopped is not "in effect" after it, so no steam is measured across the hole."""
    cuts = sorted(_ts(g["to"]) for g in gaps if src not in g.get("backfilled", []))
    segs, cur, ci = [], [], 0
    for p in pts:
        while ci < len(cuts) and p[0] >= cuts[ci]:
            if cur:
                segs.append(cur)
            cur, ci = [], ci + 1
        cur.append(p)
    if cur:
        segs.append(cur)
    return segs


def _books_moved(pre: list[dict], flag: dict, col: int, thr: float) -> bool:
    """A consensus steam flag stands only if real books moved their own line: at least half of the books quoted
    at both ends of the move (and at least 2, or the only one) moved >= thr in the flag's direction."""
    t1, t0 = flag["t"], flag["t"] - flag["minutes"] * 60
    at = lambda t: next((r for r in reversed(pre) if _ts(r["t"]) <= t + 1), None)  # noqa: E731
    r1, r0 = at(t1), at(t0)
    if not r1 or not r0:
        return False
    b1 = {k: v[col] for k, v in (r1.get("books") or {}).items() if k not in NOT_BOOKS and v[col] is not None}
    b0 = {k: v[col] for k, v in (r0.get("books") or {}).items() if k not in NOT_BOOKS and v[col] is not None}
    common = b1.keys() & b0.keys()
    sign = 1 if flag["delta"] > 0 else -1
    moved = sum(1 for k in common if (b1[k] - b0[k]) * sign >= thr - 1e-9)
    return bool(common) and moved >= max(min(2, len(common)), len(common) / 2)


def summarise_game(rows: list[dict]) -> dict:
    """Movement summary of one game's polls (rows in time order)."""
    rows = sorted(rows, key=lambda r: r["t"])
    real = [r for r in rows if not r.get("backfilled") and not r.get("gap")] or rows
    gaps = [r["gap"] for r in rows if r.get("gap")]
    last, tip = real[-1], _ts(rows[-1]["tip"].replace("Z", "+00:00"))
    pre = [r for r in rows if _ts(r["t"]) < tip]
    t_now = _ts(last["t"])
    mv = {}
    for k, fn in METRICS.items():
        first, now = _first(rows, fn), _first(reversed(rows), fn)
        mv[k] = {"first": first, "now": now, "chg": None if first is None or now is None else round(now - first, 4)}
    # books' own opening line beats our first poll
    op = last.get("open") or _first(rows, lambda r: r.get("open"))
    if op:
        mv["spread"]["open"] = op.get("spread_home")
        mv["total"]["open"] = op.get("total")
    es = last.get("espn") or {}
    mv["espn"] = {"book": es.get("book"), "spread_open": es.get("spread_home_open"), "spread": es.get("spread_home"),
                  "total_open": es.get("total_open"), "total": es.get("total"),
                  "ml": [es.get("ml_away"), es.get("ml_home")], "ml_open": [es.get("ml_away_open"), es.get("ml_home_open")]}
    flags = []
    for k in ("spread", "total", "kalshi", "pm", "k_spread", "k_total"):
        pts = [(_ts(r["t"]), METRICS[k](r)) for r in pre]
        for s in (x for seg in _segments(pts, gaps, SOURCE[k]) for x in steam(seg, STEAM[k])):
            if k in BOOK_COL and not _books_moved([r for r in pre if r.get("books")], s, BOOK_COL[k], STEAM[k]):
                continue      # the median moved because a book came or went, not because books moved
            flags.append({"metric": k, **s, "t": dt.datetime.fromtimestamp(s["t"], dt.timezone.utc).isoformat(timespec="seconds")})
    pub0, pub1 = _first(rows, lambda r: r.get("public")), last.get("public") or _first(reversed(rows), lambda r: r.get("public"))
    public = None
    if pub1:
        public = {"now": pub1, "first": pub0,
                  "drift": {k: (None if pub0 is None or pub0.get(k) is None or v is None else v - pub0[k]) for k, v in pub1.items()},
                  "num_bets": last.get("num_bets")}
    kv = lambda r: _g(r, "kalshi", "vol")  # noqa: E731
    pv = lambda r: _g(r, "pm", "vol")  # noqa: E731
    vol = {"kalshi": _first(reversed(rows), kv), "kalshi_oi": _first(reversed(rows), lambda r: _g(r, "kalshi", "oi")),
           "kalshi_15m": _delta_vol(rows, kv, 900, t_now), "kalshi_1h": _delta_vol(rows, kv, 3600, t_now),
           "kalshi_first": None, "pm": _first(reversed(rows), pv), "pm_1h": _delta_vol(rows, pv, 3600, t_now),
           "pm_liq": _first(reversed(rows), lambda r: _g(r, "pm", "liq")),
           "k_spread_vol": _first(reversed(rows), lambda r: _g(r, "kalshi_spread", "vol")),
           "k_total_vol": _first(reversed(rows), lambda r: _g(r, "kalshi_total", "vol"))}
    if vol["kalshi"] is not None and _first(rows, kv) is not None:
        vol["kalshi_first"] = round(vol["kalshi"] - _first(rows, kv), 2)
    step = max(1, -(-len(rows) // SERIES_MAX))
    pick = rows[::step] if rows[-1] in rows[::step] else rows[::step] + [rows[-1]]
    series = [[int(_ts(r["t"])), METRICS["kalshi"](r), METRICS["spread"](r), METRICS["total"](r), METRICS["pm"](r),
               kv(r), METRICS["k_spread"](r), METRICS["k_total"](r)] for r in pick]
    return {
        "event_id": last["event_id"], "game_date": last["game_date"], "away": last["away"], "home": last["home"],
        "tip": last["tip"], "status": last.get("status"), "polls": len(real), "pre_tip_polls": len(pre),
        "backfilled_rows": sum(1 for r in rows if r.get("backfilled")),
        "gaps": [{**g, "from_ts": int(_ts(g["from"])), "to_ts": int(_ts(g["to"]))} for g in gaps],
        "first_t": rows[0]["t"], "last_t": last["t"], "move": mv, "steam": flags, "public": public, "volume": vol,
        "books": {k: dict(zip(BOOK_FIELDS, v)) for k, v in (last.get("books") or {}).items()},
        "kalshi": last.get("kalshi"), "pm": last.get("pm"),
        "kalshi_spread": {k: v for k, v in (last.get("kalshi_spread") or {}).items() if k != "ladder"} or None,
        "kalshi_total": {k: v for k, v in (last.get("kalshi_total") or {}).items() if k != "ladder"} or None,
        "series_cols": ["t", "kalshi_mid", "cons_spread_home", "cons_total", "pm_mid", "kalshi_vol", "k_fair_spread_home",
                        "k_fair_total"],
        "series_src": [None, "kalshi", "actionnet", "actionnet", "polymarket", "kalshi", "kalshi_ladders", "kalshi_ladders"],
        "series": series,
    }


def summarise_date(d: str, force: bool = False) -> dict[str, dict]:
    src = core.DATA / "lines" / f"{d}.jsonl"
    cache = core.DATA / "lines" / "summary" / f"{d}.json"
    if not src.exists():
        return {}
    if not force and cache.exists() and cache.stat().st_mtime >= src.stat().st_mtime:
        return json.loads(cache.read_text())
    by: dict[str, list] = {}
    for ln in src.read_text().splitlines():
        if ln.strip():
            try:
                r = json.loads(ln)
            except ValueError:
                continue   # a half-written last line (a poll killed mid-write) is skipped
            by.setdefault(r["event_id"], []).append(r)
    out = {e: summarise_game(rs) for e, rs in by.items()}
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out, separators=(",", ":")))
    return out


def summarise(today: dt.date, past_days: int = 7, force: bool = False) -> dict:
    games = {}
    for i in range(-past_days, 2):
        games.update(summarise_date((today + dt.timedelta(days=i)).isoformat(), force=force))
    polls = core.DATA / "lines" / "polls.jsonl"
    last = None
    if polls.exists():
        tail = polls.read_text().splitlines()[-1:]
        last = json.loads(tail[0]) if tail else None
    out = {"generated": core.now_utc().isoformat(timespec="seconds"), "last_poll": last, "games": games,
           "steam_rules": {**STEAM, "window_min": STEAM_WINDOW}, "book_fields": BOOK_FIELDS}
    tmp = core.DATA / "lines_latest.json.tmp"
    tmp.write_text(json.dumps(out, separators=(",", ":")))
    tmp.replace(core.DATA / "lines_latest.json")
    return out


def load_latest() -> dict | None:
    p = core.DATA / "lines_latest.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--summarise", action="store_true", help="no fetching: rebuild summaries from stored polls")
    a = ap.parse_args(argv)
    core.DATA.mkdir(parents=True, exist_ok=True)
    now = core.now_utc()
    rep = None
    if not a.summarise:
        st = _state()
        if not online():                 # asleep-just-woken / Wi-Fi down / no DNS: log once, exit quietly
            if not st.get("_offline_since"):
                st["_offline_since"] = now.timestamp()
                _save_state(st)
                print(f"{now.astimezone(core.PT):%m-%d %H:%M:%S} offline: no network, polls paused", flush=True)
            return
        if st.get("_offline_since"):
            mins = (now.timestamp() - st.pop("_offline_since")) / 60
            _save_state(st)
            print(f"{now.astimezone(core.PT):%m-%d %H:%M:%S} back online after {mins:.0f} min", flush=True)
        rep = poll(now)
        bad = sorted(k for k, v in rep["sources"].items() if not v["ok"])
        st = _state()
        changed = bad != st.get("_bad", [])
        if changed:
            st["_bad"] = bad
            _save_state(st)
        if rep["heartbeat"] or changed or rep["gap"]:   # one line per 5 min, plus changes in what fails, plus gaps
            print(f"lines poll {rep['poll']}: {rep['live']}/{rep['games']} games, {rep['requests']} requests, "
                  f"{rep['bytes'] // 1024} KB, {rep['written']} rows, coverage {rep['coverage']}"
                  + (f", FAILED {bad}" if bad else "") + (f", GAP {rep['gap']}" if rep["gap"] else ""), flush=True)
        if not (rep["written"] or rep["heartbeat"] or rep["slate_changed"]):
            return                       # nothing moved: latest.json (and so the page) is left as is
    today = now.astimezone(core.PT).date()
    summ = summarise(today, force=a.summarise)
    if rep and (rep["slate_changed"] or rep["heartbeat"]):
        from . import run
        run.rebuild(today)               # a game ended / a new slate appeared: regrade, roll the page's day (~0.1 s)
    else:
        core.merge_latest({"lines": summ})


if __name__ == "__main__":
    main()
