"""DIVERGENCE NHL core: team table, de-vig, Pinnacle (pinnodds) board reader, Kalshi quotes, NHL game state, signal rule.

Read-only helpers (public GETs + the ingestor's board file). Orders live in bot.py and go to the Kalshi DEMO host only.
Stdlib only, except the signed demo client in kalshi_demo.py (cryptography).
"""
from __future__ import annotations
import json, math, os, re, time, urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HOME = Path.home()
DATA = Path(os.environ.get("NHL_DATA", HOME / "MomentoArchive/divergence/nhl")).expanduser()
RUN = DATA / "run"
RUN.mkdir(parents=True, exist_ok=True)
# the ingestor (hz-1, mirrored by `divergence-nhl sync`) writes run/board.json; the newest of mirror and local wins
BOARD_PATHS = [Path(p) for p in os.environ.get("NHL_BOARD", f"{DATA}/hz/run/board.json:{DATA}/ingest/run/board.json").split(":")]
KALSHI_PROD = "https://api.elections.kalshi.com/trade-api/v2"      # public GETs only
KALSHI_DEMO = "https://demo-api.kalshi.co/trade-api/v2"
SERIES = "KXNHLGAME"
UA = {"User-Agent": "momento-divergence-nhl/1.0", "Accept": "application/json"}

# code = Kalshi ticker code; api = NHL web API abbreviation; names = lowercase tokens that identify the Pinnacle team name
TEAMS = [
    ("ANA", "ANA", ("ducks",)), ("BOS", "BOS", ("bruins",)), ("BUF", "BUF", ("sabres",)), ("CGY", "CGY", ("flames",)),
    ("CAR", "CAR", ("hurricanes",)), ("CHI", "CHI", ("blackhawks",)), ("COL", "COL", ("avalanche",)),
    ("CBJ", "CBJ", ("blue jackets",)), ("DAL", "DAL", ("stars",)), ("DET", "DET", ("red wings",)), ("EDM", "EDM", ("oilers",)),
    ("FLA", "FLA", ("panthers",)), ("LA", "LAK", ("kings",)), ("MIN", "MIN", ("wild",)), ("MTL", "MTL", ("canadiens",)),
    ("NSH", "NSH", ("predators",)), ("NJ", "NJD", ("devils",)), ("NYI", "NYI", ("islanders",)), ("NYR", "NYR", ("rangers",)),
    ("OTT", "OTT", ("senators",)), ("PHI", "PHI", ("flyers",)), ("PIT", "PIT", ("penguins",)), ("SEA", "SEA", ("kraken",)),
    ("SJ", "SJS", ("sharks",)), ("STL", "STL", ("blues",)), ("TB", "TBL", ("lightning",)), ("TOR", "TOR", ("maple leafs",)),
    ("UTA", "UTA", ("mammoth", "utah")), ("VAN", "VAN", ("canucks",)), ("VGK", "VGK", ("golden knights",)),
    ("WPG", "WPG", ("jets",)), ("WSH", "WSH", ("capitals",)),
]
BY_API = {a: c for c, a, _ in TEAMS}
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def team_code(name: str) -> str | None:
    n = re.sub(r"[^a-z ]", "", (name or "").lower().replace("-", " "))
    for code, _, toks in TEAMS:
        if any(re.search(rf"\b{t}\b", n) for t in toks):
            return code
    return None


def devig_power(o1: float, o2: float) -> float | None:
    """Fair probability of side 1 from decimal odds with vig, power method (sum (1/o)^k = 1)."""
    if not o1 or not o2 or o1 <= 1 or o2 <= 1:
        return None
    a, b = 1 / o1, 1 / o2
    if a + b <= 1.0000001:
        return a / (a + b)
    la, lb = math.log(a), math.log(b)
    k = 1.0 + (a + b - 1.0) / (a * -la + b * -lb)
    for _ in range(8):
        ak, bk = math.exp(k * la), math.exp(k * lb)
        f = ak + bk - 1.0
        if abs(f) < 1e-10:
            break
        k -= f / (ak * la + bk * lb)
    return math.exp(k * la)


def _get(url: str, timeout=12):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.loads(r.read())


# ------------------------------------------------------------------ Pinnacle board (ingestor output)
def read_board() -> dict | None:
    c = [p for p in BOARD_PATHS if p.exists()]
    if not c:
        return None
    p = max(c, key=lambda x: x.stat().st_mtime)
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


def pin_games(board: dict | None, now: float | None = None) -> dict:
    """{(home_code, away_code): {...}} for NHL events: Pinnacle de-vigged fair P(home) from the full-game moneyline (num_0).
    The live record wins over the prematch record for the same game. Age is the ingestor's receipt age of that record."""
    now = now or time.time()
    out: dict = {}
    for ev in (board or {}).get("events", []):
        if ev.get("league_name") != "NHL":
            continue
        h, a = team_code(ev.get("home")), team_code(ev.get("away"))
        if not h or not a:
            continue
        p0 = (ev.get("periods") or {}).get("num_0") or {}
        ml = p0.get("money_line") or {}
        p_home = devig_power(ml.get("home"), ml.get("away")) if ml.get("home") and ml.get("away") else None
        row = {"home": h, "away": a, "p_home": p_home, "open": p0.get("status") == "open", "live": ev.get("event_type") == "live",
               "age_s": round(now - ev.get("_rt", 0), 1), "starts": ev.get("starts"), "home_dec": ml.get("home"), "away_dec": ml.get("away"),
               "pin_q": ev.get("quarter"), "pin_clock": ev.get("time_remaining_in_qtr")}
        k = (h, a)
        if k not in out or (row["live"] and not out[k]["live"]):
            out[k] = row
    return out


# ------------------------------------------------------------------ Kalshi quotes (public GET)
_kc: dict = {}


def kalshi_quotes(base: str = KALSHI_PROD, max_age=3.0) -> dict:
    """{event_ticker: {code: {bid, ask, last, mid, bid_sz, status, ticker}}} for open KXNHLGAME markets."""
    c = _kc.get(base)
    if c and time.time() - c[0] < max_age:
        return c[1]
    out: dict = {}
    cur = None
    for _ in range(6):
        d = _get(f"{base}/markets?series_ticker={SERIES}&status=open&limit=200" + (f"&cursor={cur}" if cur else ""))
        for m in d.get("markets", []):
            f = lambda k: float(m.get(k) or 0)
            bid, ask = f("yes_bid_dollars"), f("yes_ask_dollars")
            out.setdefault(m["event_ticker"], {})[m["ticker"].rsplit("-", 1)[-1]] = {
                "ticker": m["ticker"], "bid": bid, "ask": ask, "last": f("last_price_dollars") or None,
                "mid": (bid + ask) / 2 if bid > 0 and ask > 0 else None, "bid_sz": f("yes_bid_size_fp"), "status": m.get("status")}
        cur = d.get("cursor")
        if not cur:
            break
    _kc[base] = (time.time(), out)
    return out


# ------------------------------------------------------------------ NHL game state (ESPN scoreboard, public)
_sc = {"t": 0.0, "d": []}
ESPN_FIX = {"UTAH": "UTA", "WAS": "WSH", "LAK": "LA", "TBL": "TB", "NJD": "NJ", "SJS": "SJ"}


def nhl_games(max_age=4.0) -> list[dict]:
    """Today's NHL games from the ESPN scoreboard. phase: PRE | LIVE | INT (period break, clock 0) | FINAL."""
    if time.time() - _sc["t"] < max_age:
        return _sc["d"]
    d = _get("https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard")
    games = []
    for e in d.get("events", []):
        c0 = e["competitions"][0]
        st = c0["status"]
        side = {x["homeAway"]: x for x in c0["competitors"]}
        code = lambda x: ESPN_FIX.get(x["team"]["abbreviation"].upper(), x["team"]["abbreviation"].upper())
        h, a = code(side["home"]), code(side["away"])
        state = st["type"]["state"]
        per, rem = st.get("period"), st.get("clock") or 0
        phase = {"pre": "PRE", "post": "FINAL"}.get(state, "INT" if rem <= 0 else "LIVE")
        t = datetime.fromisoformat(e["date"].replace("Z", ":00+00:00")).astimezone(ZoneInfo("America/New_York"))
        games.append({"id": e["id"], "home": h, "away": a, "state": state, "period": per, "phase": phase, "clock": st.get("displayClock"),
                      "remaining_s": rem, "hs": int(side["home"].get("score") or 0), "as": int(side["away"].get("score") or 0), "starts": e["date"],
                      "event": f"{SERIES}-{t:%y}{MONTHS[t.month - 1]}{t:%d}{a}{h}"})
    _sc.update(t=time.time(), d=games)
    return games
