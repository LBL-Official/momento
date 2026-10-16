"""Enumerate every position (token) SwissTony ever held, then fetch Gamma metadata.

Step 1  positions: /v2/positions for status CLOSED, OPEN (+archived) and
        REDEEMABLE_LOST. Each row is Polymarket's own per-token ledger
        (lifetime bought shares, fee-exclusive basis, attributed fees,
        realized PnL) and is the reconciliation target for our fill ledger.
Step 2  events:    Gamma /events?slug= for every event slug in a target league
        (World Cup, NFL, NBA), giving market type, game start, scores,
        neg-risk ids, fee schedule and the OpticOdds fixture link.

Usage: python src/market_discovery.py positions
       python src/market_discovery.py events
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_API, GAMMA_API, RAW, WALLET, RawWriter, get, iter_raw, paginate  # noqa: E402

POS_DIR = RAW / "positions"
EV_DIR = RAW / "gamma_events"

LEAGUE_PREFIX = {"fifwc": "WORLD_CUP", "nfl": "NFL", "nba": "NBA"}


def league_of(event_slug: str | None) -> str | None:
    if not event_slug:
        return None
    return LEAGUE_PREFIX.get(event_slug.split("-", 1)[0])


def fetch_positions() -> None:
    walks = {
        "closed": {"user": WALLET, "status": "CLOSED", "limit": 1000},
        "open": {"user": WALLET, "status": "OPEN", "limit": 1000, "include_archived": "true", "filter_amount": 0},
        "redeemable_lost": {"user": WALLET, "status": "REDEEMABLE_LOST", "limit": 1000, "include_archived": "true",
                            "filter_amount": 0},
    }

    def walk(name):
        out = POS_DIR / f"{name}.jsonl.gz"
        if out.exists():
            return name, "skipped"
        w = RawWriter(out)
        n = 0
        try:
            for page in paginate(f"{DATA_API}/v2/positions", walks[name], writer=w, walk=name):
                n += len(page)
                if w.pages % 50 == 0:
                    print(f"  {name}: {w.pages} pages {n:,} rows", flush=True)
        except BaseException:
            w.abort()
            raise
        w.close()
        return name, n

    with ThreadPoolExecutor(3) as ex:
        for name, n in ex.map(walk, walks):
            print(name, n, flush=True)


def position_rows():
    for f in sorted(POS_DIR.glob("*.jsonl.gz")):
        for rec in iter_raw(f):
            if rec["status"] == 200:
                for r in json.loads(rec["body"])["data"]:
                    r["_walk"] = rec.get("walk")
                    yield r


def scope_event_slugs() -> set[str]:
    """Target-league event slugs from the fill ledger (authoritative) plus positions."""
    import pyarrow.parquet as pq
    from common import NORM
    slugs = set()
    fills = NORM / "wallet_fills.parquet"
    if fills.exists():
        t = pq.read_table(fills, columns=["event_slug", "league"]).to_pydict()
        slugs |= {s for s, lg in zip(t["event_slug"], t["league"]) if lg}
    slugs |= {r["event_slug"] for r in position_rows() if league_of(r.get("event_slug"))}
    return slugs


def fetch_events() -> None:
    slugs = sorted(scope_event_slugs())
    done = set()
    for f in EV_DIR.glob("*.jsonl.gz"):
        for rec in iter_raw(f):
            done.add(rec["slug"])
    todo = [s for s in slugs if s not in done]
    print(f"{len(slugs)} target event slugs, {len(todo)} to fetch", flush=True)
    if not todo:
        return
    part = len(list(EV_DIR.glob("*.jsonl.gz")))
    w = RawWriter(EV_DIR / f"events_{part:03d}.jsonl.gz")

    def one(slug):
        return slug, get(f"{GAMMA_API}/events", {"slug": slug})

    try:
        with ThreadPoolExecutor(8) as ex:
            for i, (slug, (status, final, body)) in enumerate(ex.map(one, todo), 1):
                w.write(final, status, body, slug=slug)
                if i % 200 == 0:
                    print(f"  events {i}/{len(todo)}", flush=True)
    finally:
        w.close()


def fetch_all_markets() -> None:
    """Gamma /markets for EVERY condition the wallet traded (all sports), 100 ids per call.

    Needed for the creator's universe filter (resolved, Gamma volume >= 250k)
    and for resolution payouts outside the three target leagues. Probed
    2026-10-15: `condition_ids` must be repeated (not comma-joined) and
    `closed=true` is required for resolved markets; ids not returned with
    closed=true are retried with closed=false.
    """
    import pyarrow.parquet as pq
    from common import NORM
    out_dir = RAW / "gamma_markets_all"
    out_dir.mkdir(parents=True, exist_ok=True)
    ids = list(dict.fromkeys(pq.read_table(NORM / "wallet_fills.parquet", columns=["condition_id"]).column(0).to_pylist()))
    done = set()
    for f in out_dir.glob("*.jsonl.gz"):
        for rec in iter_raw(f):
            if rec["status"] == 200:
                done |= {m.get("conditionId") for m in json.loads(rec["body"])}
    todo = [i for i in ids if i not in done]
    print(f"{len(ids)} conditions, {len(todo)} to fetch", flush=True)

    def one(args):
        chunk, closed = args
        q = "&".join("condition_ids=" + i for i in chunk) + f"&closed={closed}&limit={len(chunk)}"
        return get(f"{GAMMA_API}/markets?{q}")

    for closed in ("true", "false"):
        if not todo:
            break
        part = len(list(out_dir.glob("*.jsonl.gz")))
        w = RawWriter(out_dir / f"markets_{part:03d}_{closed}.jsonl.gz")
        chunks = [todo[i:i + 100] for i in range(0, len(todo), 100)]
        got = set()
        try:
            with ThreadPoolExecutor(8) as ex:
                for i, (status, final, body) in enumerate(ex.map(one, [(c, closed) for c in chunks]), 1):
                    w.write(final, status, body, closed=closed)
                    if status == 200:
                        got |= {m.get("conditionId") for m in json.loads(body)}
                    if i % 200 == 0:
                        print(f"  closed={closed} {i}/{len(chunks)} calls, {len(got):,} markets", flush=True)
        finally:
            w.close()
        todo = [i for i in todo if i not in got]
        print(f"closed={closed}: got {len(got):,}, remaining {len(todo):,}", flush=True)


if __name__ == "__main__":
    {"positions": fetch_positions, "events": fetch_events, "all-markets": fetch_all_markets}[sys.argv[1]]()
