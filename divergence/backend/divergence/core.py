"""Divergence core: de-vig, team matching, recording readers (Pinnacle via pinnodds, FanDuel fair probs), Kalshi."""
from __future__ import annotations
import array, bisect, math, glob, gzip, json, os, pickle, re, subprocess, threading, time, urllib.request
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(os.environ.get("DIVERGENCE_DATA", Path.home() / "MomentoArchive/divergence")).expanduser()
LIVE_DIR = ROOT / "data"
HZ_DIR = ROOT / "hz"        # mirror of the momento-hz-1 ingestor (bin/divergence sync); the Mac ingestor is retired

def run_file(name: str) -> Path:
    """Newest of the hz mirror and the local run dir."""
    c = [p for p in (HZ_DIR / "run" / name, ROOT / "run" / name) if p.exists()]
    return max(c, key=lambda p: p.stat().st_mtime) if c else ROOT / "run" / name
def rec_dirs() -> list[Path]:
    """Recording drops: our copies under ~/MomentoArchive/divergence/recordings and any odds_recordings_* folder in ~/Downloads
    (read in place; the same hour in two drops is merged and de-duplicated)."""
    ds = glob.glob(str(ROOT / "recordings/*")) + glob.glob(str(Path.home() / "Downloads/odds_recordings_*"))
    return sorted({Path(p) for p in ds if Path(p).is_dir()})
CACHE = ROOT / "cache"
CACHE.mkdir(parents=True, exist_ok=True)
S3 = "s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27"
PERIOD = {"num_0": "fg", "num_1": "fh", "num_2": "sh", "num_3": "q1", "num_4": "q2", "num_5": "q3", "num_6": "q4"}

# ---------------------------------------------------------------- de-vig
def devig_power(o1: float, o2: float) -> float | None:
    """Fair prob of side 1 from decimal odds with vig, power method (sum (1/o)^k = 1), Newton on k."""
    if not o1 or not o2 or o1 <= 1 or o2 <= 1:
        return None
    a, b = 1 / o1, 1 / o2
    if a + b <= 1.0000001:
        return a / (a + b)
    la, lb = math.log(a), math.log(b)
    k = 1.0 + (a + b - 1.0) / (a * -la + b * -lb)      # first-order start
    for _ in range(8):
        ak, bk = math.exp(k * la), math.exp(k * lb)
        f = ak + bk - 1.0
        if abs(f) < 1e-10:
            break
        k -= f / (ak * la + bk * lb)
    return math.exp(k * la)

# ---------------------------------------------------------------- names
NBA = {"ATL": "atlanta hawks", "BOS": "boston celtics", "BKN": "brooklyn nets", "CHA": "charlotte hornets", "CHI": "chicago bulls",
       "CLE": "cleveland cavaliers", "DAL": "dallas mavericks", "DEN": "denver nuggets", "DET": "detroit pistons",
       "GSW": "golden state warriors", "HOU": "houston rockets", "IND": "indiana pacers", "LAC": "la clippers",
       "LAL": "los angeles lakers", "MEM": "memphis grizzlies", "MIA": "miami heat", "MIL": "milwaukee bucks",
       "MIN": "minnesota timberwolves", "NOP": "new orleans pelicans", "NYK": "new york knicks", "OKC": "oklahoma city thunder",
       "ORL": "orlando magic", "PHI": "philadelphia 76ers", "PHX": "phoenix suns", "POR": "portland trail blazers",
       "SAC": "sacramento kings", "SAS": "san antonio spurs", "TOR": "toronto raptors", "UTA": "utah jazz", "WAS": "washington wizards"}
NBA_CODE = {v: k for k, v in NBA.items()}
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]

def norm(name: str) -> str:
    n = re.sub(r"[^a-z0-9 ]", "", name.lower().replace("&", " ").replace("-", " ")).strip()
    n = n.replace("los angeles clippers", "la clippers")
    return re.sub(r"\s+", " ", n)

def toks(n: str) -> set:
    return {t for t in norm(n).split() if t not in ("the", "university", "of", "state", "st")}

def same_team(a: str, b: str) -> bool:
    na, nb = norm(a), norm(b)
    if na == nb:
        return True
    ta, tb = toks(a), toks(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= 0.5 or ta <= tb or tb <= ta

def kalshi_event(league: str, home: str, away: str, starts_iso: str) -> str | None:
    """KXNBAGAME-26NOV10BOSPHI = ET date + away + home. NBA only."""
    if league != "NBA":
        return None
    h, a = NBA_CODE.get(norm(home)), NBA_CODE.get(norm(away))
    if not h or not a:
        return None
    from datetime import datetime, timezone
    t = datetime.fromisoformat(starts_iso.replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
    return f"KXNBAGAME-{t:%y}{MONTHS[t.month - 1]}{t:%d}{a}{h}"

# ---------------------------------------------------------------- recording readers
def read_gz_lines(path: Path):
    try:
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except (EOFError, OSError):
        return  # truncated member / still being written

def files_for(folder: str) -> list[Path]:
    out = {}
    for base in [LIVE_DIR, HZ_DIR / "data", *[d / "data" if (d / "data").exists() else d for d in rec_dirs()]]:
        for p in glob.glob(str(base / folder / "*.jsonl.gz")):
            out.setdefault(Path(p).name, []).append(Path(p))   # same hour in several dirs -> read all, dedupe by (rt, event)
    return [p for n in sorted(out) for p in out[n]]

def _arr(d: dict) -> tuple:
    ks = sorted(d)
    return array.array("f", ks), array.array("f", [d[k] for k in ks])

def pack(ml, sp: dict, tot: dict, susp=False) -> tuple:
    """Compact per-period ladder: (ml, sp_lines, sp_p, tot_lines, tot_p, susp)."""
    return (ml, *_arr(sp), *_arr(tot), susp)

def unpack(t: tuple) -> dict:
    ml, sh, sp, th, tp, susp = t
    return {"ml": ml, "sp": {round(h, 2): round(p, 5) for h, p in zip(sh, sp)},
            "tot": {round(h, 2): round(p, 5) for h, p in zip(th, tp)}, "susp": susp}

def pin_ladder(ev: dict) -> dict:
    """{period: packed ladder} de-vigged with the power method. sp key h: P(home + h > away); tot key N: P(total > N)."""
    out = {}
    for pk, p in (ev.get("periods") or {}).items():
        lab = PERIOD.get(pk)
        if not lab:
            continue
        ml = p.get("money_line") or {}
        mlp = devig_power(ml.get("home"), ml.get("away")) if ml.get("home") else None
        sp, tot = {}, {}
        for k, v in (p.get("spreads") or {}).items():
            q = devig_power(v.get("home"), v.get("away"))
            if q is not None:
                sp[float(v.get("hdp", k))] = q
        for k, v in (p.get("totals") or {}).items():
            q = devig_power(v.get("over"), v.get("under"))
            if q is not None:
                tot[float(v.get("points", k))] = q
        out[lab] = pack(mlp, sp, tot, p.get("status") != "open")
    return out

class Game:
    __slots__ = ("key", "league", "home", "away", "starts", "pin", "fd", "pin_ids", "fd_eid", "kalshi", "state", "drops")
    def __init__(self, key, league, home, away, starts):
        self.key, self.league, self.home, self.away, self.starts = key, league, home, away, starts
        self.pin: list[tuple[float, dict]] = []     # (rt, ladder)
        self.fd: list[tuple[float, dict]] = []      # (content_ts, ladder)   p already {period: {ml, sp, tot}}
        self.pin_ids, self.fd_eid, self.state, self.drops = set(), None, [], []
        self.kalshi = kalshi_event(league, home, away, starts)

    def summary(self) -> dict:
        return {"key": self.key, "league": self.league, "home": self.home, "away": self.away, "starts": self.starts,
                "pin_n": len(self.pin), "fd_n": len(self.fd), "kalshi": self.kalshi,
                "pin_first": self.pin[0][0] if self.pin else None, "pin_last": self.pin[-1][0] if self.pin else None,
                "fd_first": self.fd[0][0] if self.fd else None, "fd_last": self.fd[-1][0] if self.fd else None,
                "last_state": self.state[-1][1] if self.state else None}

class Index:
    """All Pinnacle + FanDuel timelines from the recordings and the live ingest, keyed by game."""
    def __init__(self):
        self.games: dict[str, Game] = {}
        self.parent: dict[int, str] = {}      # pin event_id / parent id -> game key
        self.lock = threading.RLock()
        self.sizes: dict[str, int] = {}       # file -> size at last read (re-read when it grows)
        self.seen: set = set()
        self.fd_sig = None
        self.built_at = 0.0

    def _game_for_pin(self, ev: dict) -> Game | None:
        eid, pid = ev.get("event_id"), ev.get("parent_id")
        for i in (eid, pid):
            if i in self.parent:
                return self.games[self.parent[i]]
        league = ev.get("league_name")
        if league not in ("NBA", "NCAA"):
            return None
        home, away, starts = ev["home"], ev["away"], ev["starts"]
        key = f"{league}|{norm(home)}|{norm(away)}|{starts[:10]}"
        g = self.games.get(key)
        if g is None:
            g = self.games[key] = Game(key, league, home, away, starts)
        for i in (eid, pid):
            if i:
                self.parent[i] = key; g.pin_ids.add(i)
        return g

    def add_pin_row(self, r: dict):
        if r.get("k") not in ("live", "pre"):
            return
        ev = r["ev"]
        key = (r["rt"], ev.get("event_id"))
        if key in self.seen:
            return
        self.seen.add(key)
        g = self._game_for_pin(ev)
        if g is None:
            return
        if g.pin and r["rt"] - g.pin[-1][0] < 2.0 and r["rt"] >= g.pin[-1][0]:
            return      # downsample to >= 2 s
        lad = pin_ladder(ev)
        if not lad:
            return
        g.pin.append((r["rt"], lad))
        st = ev.get("state")
        if st and r["k"] == "live":
            g.state.append((r["rt"], {"q": (st.get("match") or {}).get("quarter"), "clk": (st.get("match") or {}).get("timeRemainingInQtr"),
                                      "h": (st.get("home") or {}).get("score"), "a": (st.get("away") or {}).get("score")}))

    def refresh(self, include_fd=False):
        """Process new / grown pinnacle files (skips rows already seen). Cheap to call repeatedly."""
        with self.lock:
            changed = False
            for p in files_for("pinnacle_basketball"):
                sz = p.stat().st_size
                if self.sizes.get(str(p)) == sz:
                    continue
                for r in read_gz_lines(p):
                    self.add_pin_row(r)
                self.sizes[str(p)] = sz
                changed = True
            if changed:
                for g in self.games.values():
                    g.pin.sort(key=lambda x: x[0]); g.state.sort(key=lambda x: x[0])
            fdsig = tuple(sorted((str(p), p.stat().st_size) for f in ("fanduel_nba", "fanduel_cbb") for p in files_for(f)))
            if include_fd and fdsig != self.fd_sig:      # new / grown FanDuel recordings -> rebuild the FanDuel side
                for g in self.games.values():
                    g.fd, g.fd_eid = [], None
                self._build_fd(); self.fd_sig = fdsig; changed = True
            self.built_at = time.time()
            return changed

    def build(self):
        self.refresh(include_fd=True)

    def _build_fd(self):
        by_eid: dict[str, dict] = {}
        for folder, lg in (("fanduel_nba", "NBA"), ("fanduel_cbb", "NCAA")):
            for p in files_for(folder):
                for r in read_gz_lines(p):
                    if r.get("k") != "fd":
                        continue
                    e = by_eid.setdefault(r["eid"], {"league": lg, "home": r["home"], "away": r["away"], "rows": {}})
                    ct = r["ts"] - (r.get("age_s") or 0)
                    lad = {}
                    for per, kinds in r["p"].items():
                        ml = (kinds.get("ml") or {}).get("lines", {}).get("home")
                        sp = {float(k): v for k, v in ((kinds.get("spreads") or {}).get("lines") or {}).items()}
                        tot = {float(k): v for k, v in ((kinds.get("totals") or {}).get("lines") or {}).items()}
                        lad[per] = (ml, sp, tot, any(k.get("susp") for k in kinds.values()))
                    e["rows"][(ct, r["tab"])] = lad
        from datetime import datetime
        for eid, e in by_eid.items():
            first = min(k[0] for k in e["rows"])
            best = None
            for g in self.games.values():
                if g.league != e["league"] or g.fd_eid not in (None, eid):
                    continue
                if same_team(g.home, e["home"]) and same_team(g.away, e["away"]):
                    sw = False
                elif same_team(g.home, e["away"]) and same_team(g.away, e["home"]):
                    sw = True
                else:
                    continue
                t0 = datetime.fromisoformat(g.starts.replace("Z", "+00:00")).timestamp()
                dist = abs(t0 - first) if first < t0 else max(0, first - t0 - 4 * 3600)
                if dist < 3 * 86400 and (best is None or dist < best[0]):
                    best = (dist, g, sw)
            if not best:
                continue
            _, g, sw = best
            g.fd_eid = eid
            cur: dict = {}
            for (ct, tab), lad in sorted(e["rows"].items()):
                for per, (ml, sp, tot, susp) in lad.items():
                    c = cur.setdefault(per, {"ml": None, "sp": {}, "tot": {}, "susp": False})
                    if ml is not None:
                        c["ml"] = (1 - ml) if sw else ml
                    if sp:
                        c["sp"] = {(-h if sw else h): ((1 - v) if sw else v) for h, v in sp.items()}
                    if tot:
                        c["tot"] = dict(tot)
                    c["susp"] = susp
                if g.fd and ct - g.fd[-1][0] < 2.0:
                    continue
                g.fd.append((ct, {per: pack(c["ml"], c["sp"], c["tot"], c["susp"]) for per, c in cur.items()}))
            g.fd.sort(key=lambda x: x[0])

    @staticmethod
    def at(series, t):
        i = bisect.bisect_right(series, t, key=lambda x: x[0]) - 1 if series else -1
        return series[i] if i >= 0 else None

    def save(self):
        tmp = CACHE / "index.pkl.tmp"
        with self.lock, open(tmp, "wb") as f:
            lk, self.lock = self.lock, None
            try:
                pickle.dump(self, f, protocol=5)
            finally:
                self.lock = lk
        tmp.replace(CACHE / "index.pkl")

    @staticmethod
    def load() -> "Index":
        p = CACHE / "index.pkl"
        if p.exists():
            try:
                ix = pickle.load(open(p, "rb"))
                ix.lock = threading.RLock()
                return ix
            except Exception:
                pass
        return Index()

# ---------------------------------------------------------------- Kalshi
UA = {"User-Agent": "momento-divergence/1.0", "Accept": "application/json"}

def _kget(path: str):
    req = urllib.request.Request("https://api.elections.kalshi.com/trade-api/v2" + path, headers=UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())

_kcache = {"t": 0.0, "d": {}}

def kalshi_live_quotes(max_age=4.0) -> dict:
    """{event_ticker: {team_code: {bid, ask, last, mid, vol}}} for open KXNBAGAME markets (public GET)."""
    if time.time() - _kcache["t"] < max_age:
        return _kcache["d"]
    out, cur = defaultdict(dict), None
    for _ in range(8):
        d = _kget("/markets?series_ticker=KXNBAGAME&status=open&limit=200" + (f"&cursor={cur}" if cur else ""))
        for m in d.get("markets", []):
            code = m["ticker"].rsplit("-", 1)[-1]
            f = lambda k: float(m.get(k) or 0)
            bid, ask, last = f("yes_bid_dollars"), f("yes_ask_dollars"), f("last_price_dollars")
            out[m["event_ticker"]][code] = {"bid": bid, "ask": ask, "last": last or None,
                                           "mid": (bid + ask) / 2 if bid and ask else None, "vol": f("volume_fp")}
        cur = d.get("cursor")
        if not cur:
            break
    _kcache.update(t=time.time(), d=dict(out))
    return _kcache["d"]

def s3_trade_parts(hours: list[tuple[str, str]]) -> list[Path]:
    """Download (once) the normalized trade parquet parts for (date, hour) pairs; returns local paths."""
    paths = []
    for date, hh in hours:
        d = CACHE / "trades" / f"date={date}" / f"hour={hh}"
        marker = d / ".complete"
        stale = marker.exists() and (time.time() - marker.stat().st_mtime) < 600 and date >= time.strftime("%Y-%m-%d", time.gmtime(time.time() - 3600))
        if not marker.exists() or stale or (date == time.strftime("%Y-%m-%d", time.gmtime()) and time.time() - marker.stat().st_mtime > 600):
            d.mkdir(parents=True, exist_ok=True)
            subprocess.run(["aws", "s3", "sync", f"{S3}/normalized/trades/date={date}/hour={hh}/", str(d), "--only-show-errors"],
                           check=False, timeout=300)
            marker.touch()
        paths += sorted(d.glob("*.parquet"))
    return paths

def kalshi_trades(event: str, t0: float, t1: float) -> list[dict]:
    import duckdb
    hours, t = [], t0 - (t0 % 3600)
    while t <= t1:
        g = time.gmtime(t); hours.append((time.strftime("%Y-%m-%d", g), time.strftime("%H", g))); t += 3600
    files = [str(p) for p in s3_trade_parts(hours)]
    if not files:
        return []
    q = ("select src_ts_ms, ticker, yes_price_e4, count_h, taker_side, trade_id from read_parquet(?) "
         "where ticker like ? and src_ts_ms between ? and ? order by src_ts_ms, rec_idx")
    rows = duckdb.connect().execute(q, [files, event + "-%", int(t0 * 1000), int(t1 * 1000)]).fetchall()
    return [{"t": r[0] / 1000, "team": r[1].rsplit("-", 1)[-1], "yes": r[2] / 1e4, "n": r[3] / 100, "taker": r[4], "id": r[5]} for r in rows]
