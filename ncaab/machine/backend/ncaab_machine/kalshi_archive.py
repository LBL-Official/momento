"""Read-only Kalshi NCAAB quote reader on the Momento archive (research/kalshi_archive) + Kalshi ticker -> ESPN game mapping.

Where the data is (verified read-only on momento-hz-1, 2026-12-03):
  <archive>/registry/games/<schedule_date>.json   discovered games; one entry per Kalshi event:
        {"sport": "NCAAB", "game_key": "KXNCAAMBGAME-26DEC05ARIZSJU", "kalshi_event": ..., "tickers": ["<event>-ARIZ", "<event>-SJU"],
         "home_code": "SJU", "away_code": "ARIZ", "espn_game_id": "401909745", "scheduled_start_utc": "...Z",
         "mapping_authority": "ESPN_SCOREBOARD_ABBREV_ALIAS_DATE", "mapping_confidence": "ALIAS"|..., "p5_vs_p5": bool}
      => the Kalshi -> ESPN mapping already exists (agent-built from the ESPN scoreboard by abbreviation alias + date); we only read it.
         A ticker's team is its suffix after the last '-'; the HOME contract is the ticker whose suffix == home_code.
  <archive>/normalized/topbook/date=YYYY-MM-DD/hour=HH/part-*.parquet   top of book after every change (tables_v1.md `topbook`;
         prices in e4 (USD x 10 000), `wall_ns` = collector CLOCK_REALTIME at receipt, `trust` TRUSTED/UNCERTAIN, best_bid/best_ask YES)
  (also `trades`, `book_checkpoints`, `deltas`; not used here)
  <archive> on hz-1 today: /var/lib/momento/archive-scratch/2026-27 (momento-tape-scratch / momento-archive-agent-scratch, 4 781 markets, capture
  live; normalizer lags: hourly parquet files appear after the hour closes). Storage Box holds the history (rsync/SFTP; not read here).
  Run the reader ON hz-1 (the files are ~60 MB per hour for ALL markets; a ticker filter keeps the read small). On the Mac, point
  NCAAB_ARCHIVE_ROOT at a copy of registry/ + normalized/topbook/ (ssh read-only pulls); nothing here writes to the archive.

`ArchiveQuoteSource` is a shadow.MarketSource: `fetch(now)` returns rows in the FileLinesSource format
  {"captured_at_ns", "gid" (ESPN game id), "source": "kalshi", "p_home", ...extras}
sampled at most once per `min_interval_s` per game, never from the future, and only from `trust == 'TRUSTED'` rows with both a best bid and ask.
p_home = home YES mid, normalised with the away YES mid when that is quoted too (p = h / (h + a)); `p_home_mid_raw` keeps the unnormalised
mid. Winner market only: Kalshi NCAAB spreads/totals are not in the archive universe yet (universe_sports was NBA-only, see
docs/operations/DATA_PLATFORM_PLAN.md 2.4), so `spread_home` / `total` are absent.
Research only; read-only; submits nothing.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

from . import config

SOURCE = "kalshi"


def archive_root() -> Path | None:
    env = os.environ.get("NCAAB_ARCHIVE_ROOT")
    if env:
        return Path(env)
    for p in (Path("/var/lib/momento/archive-scratch/2026-27"), Path("/var/lib/momento/MomentoArchive/2026-27"), Path.home() / "MomentoArchive" / "2026-27"):
        if (p / "registry" / "games").is_dir():
            return p
    return None


def load_mapping(root: Path, dates: list[str] | None = None) -> dict[str, dict]:
    """espn_game_id -> mapping record for NCAAB games (optionally only the given schedule dates)."""
    out: dict[str, dict] = {}
    d = Path(root) / "registry" / "games"
    files = [d / f"{x}.json" for x in dates] if dates else sorted(d.glob("*.json"))
    for f in files:
        if not f.exists():
            continue
        try:
            doc = json.loads(f.read_text())
        except ValueError:
            continue
        for g in doc.get("games", []):
            if g.get("sport") != "NCAAB" or not g.get("espn_game_id") or len(g.get("tickers") or []) < 2:
                continue
            sfx = lambda t: t.rsplit("-", 1)[-1]  # noqa: E731
            home_t = [t for t in g["tickers"] if sfx(t) == g.get("home_code")]
            away_t = [t for t in g["tickers"] if sfx(t) == g.get("away_code")]
            if len(home_t) != 1 or len(away_t) != 1:
                continue                                   # a mapping we cannot orient is never guessed
            out[str(g["espn_game_id"])] = {"gid": str(g["espn_game_id"]), "game_key": g["game_key"], "home_ticker": home_t[0], "away_ticker": away_t[0],
                                           "home_code": g["home_code"], "away_code": g["away_code"], "start": g.get("scheduled_start_utc"),
                                           "mapping_authority": g.get("mapping_authority"), "mapping_confidence": g.get("mapping_confidence"),
                                           "p5_vs_p5": g.get("p5_vs_p5"), "schedule_date": doc.get("schedule_date")}
    return out


def _ns(t: dt.datetime) -> int:
    return int(t.timestamp() * 1e9)


def _hours(lo_ns: int, hi_ns: int) -> list[tuple[str, str]]:
    t = dt.datetime.fromtimestamp(lo_ns / 1e9, dt.timezone.utc).replace(minute=0, second=0, microsecond=0)
    end = dt.datetime.fromtimestamp(hi_ns / 1e9, dt.timezone.utc)
    out = []
    while t <= end:
        out.append((t.strftime("%Y-%m-%d"), t.strftime("%H")))
        t += dt.timedelta(hours=1)
    return out


class ArchiveQuoteSource:
    """shadow.MarketSource over the archive's topbook parquet (read-only DuckDB)."""

    def __init__(self, root: Path | None = None, state_path: Path | None = None, min_interval_s: int = 60, lookback_h: float = 3.0, ahead_h: float = 20.0,
                 memory_limit: str = "768MB"):
        self.root = Path(root) if root else archive_root()
        self.state_path = Path(state_path or (config.data_dir() / "shadow" / "archive_quote_state.json"))
        self.min_interval_s, self.lookback_h, self.ahead_h, self.mem = min_interval_s, lookback_h, ahead_h, memory_limit
        self.state: dict = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}

    def mapping_window(self, now: dt.datetime) -> dict[str, dict]:
        dates = sorted({(now + dt.timedelta(days=k)).strftime("%Y-%m-%d") for k in (-1, 0, 1, 2)})
        m = load_mapping(self.root, dates)
        lo, hi = now - dt.timedelta(hours=self.lookback_h + 5), now + dt.timedelta(hours=self.ahead_h)
        keep = {}
        for g, r in m.items():
            if r["start"]:
                st = dt.datetime.fromisoformat(r["start"].replace("Z", "+00:00"))
                if lo <= st <= hi:
                    keep[g] = r
        return keep

    def fetch(self, now: dt.datetime) -> list[dict]:
        if self.root is None or not (self.root / "normalized" / "topbook").is_dir():
            return []
        import duckdb
        games = self.mapping_window(now)
        if not games:
            return []
        now_ns = _ns(now)
        since = min([self.state.get(g, now_ns - int(self.lookback_h * 3.6e12)) for g in games])
        tick = {}
        for g, r in games.items():
            tick[r["home_ticker"]] = (g, "home")
            tick[r["away_ticker"]] = (g, "away")
        files = []
        for d, h in _hours(since, now_ns):
            files += sorted((self.root / "normalized" / "topbook" / f"date={d}" / f"hour={h}").glob("*.parquet"))
        if not files:
            return []
        con = duckdb.connect(":memory:")
        con.execute(f"SET memory_limit='{self.mem}'")
        con.execute("SET threads=2")
        try:
            rows = con.execute(
                "SELECT ticker, wall_ns, best_bid_e4, best_ask_e4, bid_qty_h, ask_qty_h FROM read_parquet(?) "
                "WHERE ticker IN (SELECT unnest(?)) AND wall_ns > ? AND wall_ns <= ? AND trust = 'TRUSTED' ORDER BY wall_ns",
                [[str(f) for f in files], list(tick), int(since), int(now_ns)]).fetchall()
        finally:
            con.close()
        last: dict[str, dict] = {}        # per game: latest quote per side
        emitted: dict[str, int] = {}
        out = []
        for t, w, bid, ask, bq, aq in rows:
            g, side = tick[t]
            if w <= self.state.get(g, 0):
                continue
            last.setdefault(g, {})[side] = (w, bid, ask, bq, aq)
            q = last[g]
            if "home" not in q or q["home"][1] is None or q["home"][2] is None:
                continue
            if w - emitted.get(g, 0) < self.min_interval_s * 1e9:
                continue
            hb, ha = q["home"][1], q["home"][2]
            hm = (hb + ha) / 2e4
            ab = q.get("away")
            am = (ab[1] + ab[2]) / 2e4 if ab and ab[1] is not None and ab[2] is not None and w - ab[0] < 120e9 else None
            p = hm / (hm + am) if am is not None and (hm + am) > 0 else hm
            if not (0.0 < p < 1.0):
                continue
            emitted[g] = w
            out.append({"captured_at_ns": int(w), "gid": g, "source": SOURCE, "p_home": float(p), "p_home_mid_raw": float(hm), "home_bid": hb / 1e4,
                        "home_ask": ha / 1e4, "away_mid": am, "home_bid_qty": q["home"][3] / 100.0 if q["home"][3] is not None else None,
                        "home_ask_qty": q["home"][4] / 100.0 if q["home"][4] is not None else None, "ticker": games[g]["home_ticker"],
                        "mapping_confidence": games[g]["mapping_confidence"], "spread_home": None, "total": None, "n_books": None})
        for g, w in emitted.items():
            self.state[g] = w
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state))
        return out
