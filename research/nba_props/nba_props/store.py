"""Append-only line time series, the current board, cross-board consensus and discrepancies.

    series/<game_id>.jsonl   one row per CHANGE of a (player, stat, site, variant) line: ev = open | move |
                             price | pulled | back | gap | resume | backfill. A poll that sees the same line
                             and prices writes nothing, so open -> now movement is the file itself. A `gap`
                             row (t = last good poll, until = the next one) marks time the poller was asleep /
                             off / offline: charts break there instead of interpolating.
    state/current.json       the latest value per series key, with first_seen / last_seen / open line
"""
from __future__ import annotations

import json
import statistics
from collections import defaultdict

from . import core

PRICE_FIELDS = ("over", "under", "p_over")


def _skey(r: dict) -> str:
    return "|".join(str(x) for x in core.series_key(r))


class Store:
    def __init__(self):
        self.path = core.DATA / "state" / "current.json"
        self.cur: dict[str, dict] = json.loads(self.path.read_text()) if self.path.exists() else {}

    def apply(self, source: str, lines: list[dict], t: str, game_ids: set[str], gap_from: str | None = None) -> dict:
        """Merge one successful poll of `source` (one source may carry several sites, e.g. every book on Action
        Network). Keys from this source (for games in the window) that the poll no longer shows are marked
        pulled. Returns counts.

        gap_from: the source's previous successful poll, when it was too long ago (sleep, power-off, network
        drop). Every line this source had live then gets a `gap` row at gap_from (until = t) and, if the poll
        shows it unchanged, a `resume` row at t: the board has no history, so the hole is recorded, never
        interpolated."""
        seen = set()
        rows_by_game: dict[str, list] = defaultdict(list)
        n = {"open": 0, "move": 0, "price": 0, "pulled": 0, "back": 0, "gap": 0}
        gap_keys = []
        if gap_from:
            for k, c in self.cur.items():
                if c.get("src") == source and not c.get("pulled_at") and c["game_id"] in game_ids:
                    gap_keys.append(k)
                    rows_by_game[c["game_id"]].append({"t": gap_from, "ev": "gap", "until": t, **{f: c.get(f) for f in (
                        "site", "kind", "pkey", "stat", "variant", "line", "p_over")}})
                    n["gap"] += 1
        changed = set()
        for r in lines:
            k = _skey(r)
            if k in seen:
                continue
            seen.add(k)
            c = self.cur.get(k)
            ev = None
            if c is None:
                ev = "open"
                c = self.cur[k] = {**r, "src": source, "first_seen": t, "open_line": r["line"], "open_over": r["over"],
                                   "open_under": r["under"], "open_p_over": r["p_over"], "n_moves": 0,
                                   "last_change": t}
            elif c.get("pulled_at"):
                ev = "back"
                c.pop("pulled_at", None)
            elif r["line"] != c["line"]:
                ev = "move"
                c["n_moves"] += 1
            elif any(r[f] != c.get(f) for f in PRICE_FIELDS):
                ev = "price"
            if ev:
                changed.add(k)
                for f in ("line", "name", "team", "site_pid", "note", *PRICE_FIELDS):
                    c[f] = r[f]
                c["last_change"] = t
                rows_by_game[r["game_id"]].append({"t": t, "ev": ev, **{f: r[f] for f in (
                    "site", "kind", "pkey", "stat", "variant", "line", "over", "under", "p_over")}})
                n[ev] += 1
            c["last_seen"] = t
        for k, c in self.cur.items():
            if c.get("src") == source and k not in seen and not c.get("pulled_at") and c["game_id"] in game_ids:
                c["pulled_at"] = t
                rows_by_game[c["game_id"]].append({"t": t, "ev": "pulled", "site": c["site"], "kind": c["kind"],
                                                   "pkey": c["pkey"], "stat": c["stat"], "variant": c["variant"],
                                                   "line": c["line"]})
                n["pulled"] += 1
        for k in gap_keys:
            c = self.cur[k]
            if k in seen and k not in changed:
                rows_by_game[c["game_id"]].append({"t": t, "ev": "resume", **{f: c.get(f) for f in (
                    "site", "kind", "pkey", "stat", "variant", "line", "over", "under", "p_over")}})
        self.gap_keys = gap_keys
        self.add_rows(rows_by_game)
        return n

    @staticmethod
    def add_rows(rows_by_game: dict[str, list]):
        for gid, rows in rows_by_game.items():
            p = core.DATA / "series" / f"{gid}.jsonl"
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a") as fh:
                for r in rows:
                    fh.write(json.dumps(r, separators=(",", ":")) + "\n")

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cur, separators=(",", ":")))
        tmp.replace(self.path)

    def for_game(self, gid: str) -> list[dict]:
        return [c for c in self.cur.values() if c["game_id"] == gid]


def read_series(gid: str) -> list[dict]:
    p = core.DATA / "series" / f"{gid}.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def line_at(series: list[dict], tip: str) -> dict[tuple, dict]:
    """Each (pkey, stat, site, variant)'s last line strictly before tip (the closing pre-tip line)."""
    out = {}
    for r in series:
        if r["t"] >= tip:
            continue
        k = (r["pkey"], r["stat"], r["site"], r["variant"])
        if r["ev"] == "pulled":
            out.pop(k, None)
        elif r["ev"] != "gap":          # a gap is a hole in our record, not a change of line
            out[k] = r
    return out


def threshold(ref: float) -> float:
    """How far a board must sit from the reference to be flagged: 1 point on big stats, half on small ones."""
    return 1.0 if ref >= 10 else 0.5


def consensus(lines: list[dict]) -> dict:
    """lines = the current main lines (one per site) for one player stat."""
    by_kind = defaultdict(list)
    for r in lines:
        if r["line"] is not None:
            by_kind[r["kind"]].append(r)
    allv = [r["line"] for r in lines if r["line"] is not None]
    books = [r["line"] for r in by_kind["book"]]
    dfs = [r["line"] for r in by_kind["dfs"]]
    out = {"n_sites": len(allv), "consensus": statistics.median(allv) if allv else None,
           "book_median": statistics.median(books) if books else None, "n_books": len(books),
           "dfs_median": statistics.median(dfs) if dfs else None, "n_dfs": len(dfs),
           "lo": min(allv) if allv else None, "hi": max(allv) if allv else None}
    # fair over probability at the book median: mean de-vigged p_over of the books sitting at that line
    at = [r["p_over"] for r in by_kind["book"] if r["line"] == out["book_median"] and r.get("p_over") is not None]
    out["book_p_over"] = round(sum(at) / len(at), 4) if at else None
    flags = []
    for r in lines:
        if r["line"] is None:
            continue
        if r["kind"] == "book":           # a book against the other books (needs two others to call it an outlier)
            others = [x["line"] for x in by_kind["book"] if x is not r]
            if len(others) < 2:
                continue
            ref, basis = statistics.median(others), "books"
        elif books:                        # a board / exchange against the book median
            ref, basis = out["book_median"], "books"
        else:                              # no books: against the other boards
            others = [x["line"] for x in lines if x is not r and x["line"] is not None]
            if len(others) < 2:
                continue
            ref, basis = statistics.median(others), "boards"
        d = r["line"] - ref
        if abs(d) >= threshold(ref):
            flags.append({"site": r["site"], "line": r["line"], "ref": ref, "basis": basis, "diff": round(d, 2),
                          "soft_side": "over" if d < 0 else "under"})
    out["flags"] = flags
    return out
