"""Pinnodds ingestor: Pinnacle REST board + SSE drops -> hourly gzip JSONL. Stdlib only, runs 24/7.
Sport is chosen by env: default basketball (sport_id 3, NBA/NCAA, folder pinnacle_basketball); NHL: DIVERGENCE_SPORT_ID=4
DIVERGENCE_LEAGUES=^NHL$ DIVERGENCE_FOLDER=pinnacle_hockey (see ../../nhl/ and deploy/hetzner/divergence-ingest-nhl.service).

Output (same row format as the devGroup `odds_recordings` export, so the terminal reads both):
  <data>/pinnacle_basketball/YYYYMMDD-HH.jsonl.gz   {"k":"live"|"pre","rt","ev"} (changed events only; the first
                                                    poll of every UTC hour writes the whole board so each hour file is
                                                    self-contained) + {"k":"health",...} every 60 s
  <data>/pinnodds_drops/YYYYMMDD-HH.jsonl.gz        {"k":"drop","src":"live"|"prematch","rt","d":<SSE payload>}
Each flush appends one gzip member, so a file killed mid-write is still readable.
Key: env PINNODDS_API_KEY or ~/.momento/pinnodds.env (never stored in the repo).
Limits (Pro + SSE): 10 req/s REST (we use ~1.1), ONE SSE connection per endpoint per key (a second client evicts the
first: never run two ingestors on the same key), <=5 SSE connects / 60 s.
Read-only: odds only. Submits nothing.
"""
from __future__ import annotations
import gzip, hashlib, json, os, re, signal, sys, threading, time, urllib.error, urllib.request
from pathlib import Path

BASE = "https://pinnodds.com"
UA = "momento-divergence-ingest/1.0"
DATA = Path(os.environ.get("DIVERGENCE_DATA", Path.home() / "MomentoArchive/divergence")).expanduser()
LEAGUE_RE = re.compile(os.environ.get("DIVERGENCE_LEAGUES", r"^(NBA|NCAA)$"))
SPORT_ID = int(os.environ.get("DIVERGENCE_SPORT_ID", "3"))
FOLDER = os.environ.get("DIVERGENCE_FOLDER", "pinnacle_basketball")
LIVE_EVERY = float(os.environ.get("DIVERGENCE_LIVE_EVERY", "1.0"))
PRE_EVERY = float(os.environ.get("DIVERGENCE_PRE_EVERY", "30"))
STOP = threading.Event()
DROPS_FH = [None]
ML_SECTS = {"Moneyline", "Money Line", "MoneyLine"}


def emit_ml_drops(items, src: str, recv_wall: float, recv_mono: float):
    """Append game-moneyline SSE drops (period 0) to run/drops.jsonl the moment they are received, so the strategy process can trigger on them.
    Fields are the provider's own (price_x = this outcome's new price, price_y = the other side, nvp = provider no-vig price, alerted/dispatched/flushed ms = provider stamps)
    plus OUR receipt clocks (wall + monotonic). The SSE feed only announces price DROPS of one outcome; the other side's rise is implied."""
    try:
        if DROPS_FH[0] is None:
            (DATA / "run").mkdir(parents=True, exist_ok=True)
            DROPS_FH[0] = open(DATA / "run" / "drops.jsonl", "a", buffering=1)
        for x in items:
            if x.get("sect") in ML_SECTS and x.get("period") == 0:
                row = {k: x.get(k) for k in ("id", "home", "away", "league", "outcome", "from_price", "to_price", "price_x", "price_y", "nvp", "alerted_ms", "dispatched_ms",
                                              "flushed_ms", "home_score", "away_score", "starts", "interval")}
                row.update(src=src, recv=round(recv_wall, 4), mono=round(recv_mono, 4))
                DROPS_FH[0].write(json.dumps(row, separators=(",", ":")) + "\n")
    except OSError:
        pass


BOARD_VER = [0]               # bumped after every board poll; the main loop rewrites run/board.json at once (speed: <=0.2 s after a poll)
BOARD: dict[tuple, dict] = {}   # (kind, event_id) -> latest event, dumped to run/board.json for the terminal


def load_key() -> str:
    k = os.environ.get("PINNODDS_API_KEY")
    if k:
        return k.strip()
    p = Path.home() / ".momento/pinnodds.env"
    if p.exists():
        for line in p.read_text().splitlines():
            if line.startswith("PINNODDS_API_KEY="):
                return line.split("=", 1)[1].strip()
    sys.exit("PINNODDS_API_KEY not set (env or ~/.momento/pinnodds.env)")


class HourlyGz:
    """Buffered writer, one file per UTC hour, appends a gzip member per flush."""
    def __init__(self, folder: str):
        self.dir = DATA / "data" / folder
        self.dir.mkdir(parents=True, exist_ok=True)
        self.buf: dict[str, list[str]] = {}
        self.lock = threading.Lock()
        self.last_flush = time.time()
        self.rows = 0

    @staticmethod
    def hour(ts: float) -> str:
        return time.strftime("%Y%m%d-%H", time.gmtime(ts))

    def write(self, ts: float, row: dict):
        with self.lock:
            self.buf.setdefault(self.hour(ts), []).append(json.dumps(row, separators=(",", ":")))
            self.rows += 1

    def flush(self):
        with self.lock:
            buf, self.buf = self.buf, {}
        for h, lines in buf.items():
            blob = gzip.compress(("\n".join(lines) + "\n").encode(), 5)
            with open(self.dir / f"{h}.jsonl.gz", "ab") as f:
                f.write(blob)
        self.last_flush = time.time()


class Status:
    def __init__(self):
        self.d = {"started": time.time(), "pid": os.getpid(), "live_polls": 0, "pre_polls": 0, "live_rows": 0, "pre_rows": 0,
                  "errors": 0, "last_error": None, "sse": {}, "rest_status": {}, "last_live_ts": None, "last_pre_ts": None,
                  "last_drop_ts": None, "drops": 0, "live_events": 0, "pre_events": 0, "live_write_age_ms": None}
        self.lock = threading.Lock()
        self.path = DATA / "run" / "ingest_status.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def set(self, **kw):
        with self.lock:
            self.d.update(kw)

    def inc(self, k, n=1):
        with self.lock:
            self.d[k] = (self.d.get(k) or 0) + n

    def dump(self):
        with self.lock:
            d = dict(self.d, now=time.time())
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d))
        tmp.replace(self.path)


def fingerprint(ev: dict) -> str:
    keep = {k: ev.get(k) for k in ("periods", "state", "live_status_id", "live_mode", "home", "away", "starts", "event_type")}
    return hashlib.md5(json.dumps(keep, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def http_get(key: str, path: str, timeout=20):
    req = urllib.request.Request(BASE + path, headers={"x-portal-apikey": key, "User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read()), r.headers


def board_poller(key: str, kind: str, w: HourlyGz, st: Status):
    every = LIVE_EVERY if kind == "live" else PRE_EVERY
    seen: dict[int, str] = {}
    cur_hour = None
    backoff = 1.0
    while not STOP.is_set():
        t0 = time.time()
        try:
            d, h = http_get(key, f"/kit/v1/markets?sport_id={SPORT_ID}&event_type={'live' if kind == 'live' else 'prematch'}")
            rt = time.time()
            status, age = h.get("X-Data-Status"), h.get("X-Data-Age-Ms")
            st.set(**{f"{kind}_status": status, f"{kind}_age_ms": int(age) if age and age.isdigit() else None,
                      f"last_{kind}_ts": rt})
            hr = w.hour(rt)
            full = hr != cur_hour          # first poll of the hour writes everything
            cur_hour = hr
            n = 0
            evs = [e for e in d.get("events", []) if LEAGUE_RE.match(e.get("league_name") or "")]
            for e in evs:
                BOARD[(kind, e["event_id"])] = dict(e, _rt=round(rt, 3))
            for k in [k for k in BOARD if k[0] == kind and k[1] not in {e["event_id"] for e in evs}]:
                BOARD.pop(k, None)
            for e in evs:
                fp = fingerprint(e)
                if full or seen.get(e["event_id"]) != fp:
                    seen[e["event_id"]] = fp
                    w.write(rt, {"k": kind if kind == "live" else "pre", "rt": round(rt, 3), "ev": e})
                    n += 1
            live_ids = {e["event_id"] for e in evs}
            for gone in [i for i in seen if i not in live_ids]:
                del seen[gone]
            BOARD_VER[0] += 1
            st.inc(f"{kind}_polls"); st.inc(f"{kind}_rows", n); st.set(**{f"{kind}_events": len(evs)})
            backoff = 1.0
        except urllib.error.HTTPError as ex:
            st.inc("errors"); st.set(last_error=f"{kind} HTTP {ex.code}")
            if ex.code == 429:
                time.sleep(float(ex.headers.get("Retry-After", "5")))
            elif ex.code in (401, 403):
                st.set(last_error=f"{kind} AUTH {ex.code}: key rejected; sleeping 60 s"); time.sleep(60)
            else:
                time.sleep(min(30, backoff)); backoff *= 2
        except Exception as ex:  # network blips
            st.inc("errors"); st.set(last_error=f"{kind} {type(ex).__name__}: {ex}")
            time.sleep(min(30, backoff)); backoff *= 2
        STOP.wait(max(0.05, every - (time.time() - t0)))


def sse_consumer(key: str, endpoint: str, src: str, w: HourlyGz, st: Status):
    """One connection per endpoint. 'evicted' means another client took the slot: stop (never fight it)."""
    delay = 1.0
    connects: list[float] = []
    while not STOP.is_set():
        connects = [t for t in connects if time.time() - t < 60]
        if len(connects) >= 4:
            STOP.wait(15); continue
        connects.append(time.time())
        req = urllib.request.Request(BASE + endpoint, headers={"x-api-key": key, "User-Agent": UA, "Accept": "text/event-stream"})
        try:
            st.d["sse"][src] = "connecting"
            with urllib.request.urlopen(req, timeout=75) as r:
                st.d["sse"][src] = "open"; delay = 1.0
                for raw in r:
                    if STOP.is_set():
                        return
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    try:
                        p = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    rt = time.time(); rm = time.monotonic()
                    if isinstance(p, dict) and p.get("type") == "evicted":
                        st.d["sse"][src] = "EVICTED (another client uses this key)"; st.set(last_error=f"{src} SSE evicted")
                        w.write(rt, {"k": "drop", "src": src, "rt": round(rt, 3), "d": p}); return
                    if isinstance(p, dict) and p.get("type") in ("connected", "ping", "heartbeat"):
                        continue
                    if isinstance(p, dict) and p.get("type") == "error":
                        st.set(last_error=f"{src} SSE {p.get('error')}"); w.write(rt, {"k": "drop", "src": src, "rt": round(rt, 3), "d": p}); break
                    items = p if isinstance(p, list) else [p]
                    bb = [x for x in items if isinstance(x, dict) and (LEAGUE_RE.match(str(x.get('league') or '')) or (SPORT_ID != 3 and 'league' not in x))]
                    if bb:
                        emit_ml_drops(bb, src, rt, rm)
                        w.write(rt, {"k": "drop", "src": src, "rt": round(rt, 3), "d": bb}); st.inc("drops", len(bb)); st.set(last_drop_ts=rt)
                    else:
                        st.set(last_drop_ts=rt)
        except urllib.error.HTTPError as ex:
            body = ex.read()[:200].decode("utf-8", "replace")
            st.d["sse"][src] = f"HTTP {ex.code} {body}"; st.set(last_error=f"{src} SSE HTTP {ex.code} {body}")
            if ex.code in (401, 403):
                STOP.wait(300)
            elif ex.code == 429:
                STOP.wait(float(ex.headers.get("Retry-After", "30")))
        except Exception as ex:
            st.d["sse"][src] = f"retry: {type(ex).__name__}"
        STOP.wait(delay); delay = min(30.0, delay * 2)


def main():
    key = load_key()
    (DATA / "run").mkdir(parents=True, exist_ok=True)
    pidf = DATA / "run" / "ingest.pid"
    pidf.write_text(str(os.getpid()))
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    book, drops, st = HourlyGz(FOLDER), HourlyGz("pinnodds_drops"), Status()
    ths = [threading.Thread(target=board_poller, args=(key, "live", book, st), daemon=True),
           threading.Thread(target=board_poller, args=(key, "pre", book, st), daemon=True),
           ] + ([] if os.environ.get("DIVERGENCE_NO_SSE") == "1" else [   # NO_SSE=1: REST only (test runs must never evict the production SSE client)
           threading.Thread(target=sse_consumer, args=(key, "/odds-drop", "live", drops, st), daemon=True),
           threading.Thread(target=sse_consumer, args=(key, "/odds-drop-prematch", "prematch", drops, st), daemon=True)])
    for t in ths:
        t.start()
    print(f"[divergence-ingest] pid {os.getpid()} -> {DATA}", flush=True)
    last_health, last_slow, last_ver = 0.0, 0.0, -1
    while not STOP.is_set():
        STOP.wait(0.2)
        now = time.time()
        if BOARD_VER[0] != last_ver:
            last_ver = BOARD_VER[0]
            tmp = DATA / "run" / "board.tmp"
            tmp.write_text(json.dumps({"now": now, "events": list(BOARD.values())}, separators=(",", ":")))
            tmp.replace(DATA / "run" / "board.json")
        if now - last_slow < 1.0:
            continue
        last_slow = now
        book.flush(); drops.flush()
        if now - last_health >= 60:
            last_health = now
            book.write(now, {"k": "health", "rt": round(now, 3), "live_write_age_ms": st.d.get("live_age_ms"),
                             "live_status": st.d.get("live_status"), "live_events": st.d["live_events"], "errors": st.d["errors"]})
        st.dump()
    book.flush(); drops.flush(); st.dump()
    pidf.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
