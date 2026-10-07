"""Per-game ``manifest.json``. See schemas/manifest_v1.md for every field and the rules below.

Classification (``classification`` + ``classification_reasons``), evaluated in this order:

1. **HISTORICAL_UNAVAILABLE**: nothing was captured for the game *and* the game predates capture
   (no kalshi tape existed before the game ended, i.e. the first kalshi segment was created more than
   4 h after the scheduled tip, or no tape exists at all and the game is in the past).
2. **FAILED**: the tapes are corrupt (a segment is unreadable/torn when sealed) or any *integrity*
   validation check failed (tape chain, rec_idx hole, source immutability, parquet/hash stability,
   legal books, table-vs-replay consistency, replay determinism, unexplained sequence anomalies,
   timestamps, mapping/side identification). A FAILED game is never COMPLETE.
3. **PARTIAL**: integrity is fine but coverage is missing or uncertain: a market has no book,
   settlement is missing, compaction is stale, an input segment is still open or torn, derived data is
   stale, no game start is known to prove pre-game coverage, there is no trade/close evidence to bound
   the in-game window, or a gap lies between book generations without an explaining quality row.
4. **COMPLETE** only when every validation check passes (warnings aside), settlement is present for
   both markets, there is no unexplained rec_idx hole, and **each market has a single EXACT_COMPLETE
   generation that started with its first snapshot before the scheduled tip and whose verified
   frontier reaches the last in-game WS trade** (minus a 2 s slack; the market close/determined event
   is used instead only for a game with no WS trade).
5. **COMPLETE_WITH_REPAIRED_GAPS**: same as COMPLETE except that, for at least one market, continuous
   coverage is provided by a chain of generations in which every fault (gap, reorder, corruption,
   disconnect, restart) is followed by a RESYNC snapshot generation and each such boundary has an
   explaining quality row (no unexplained hole). Data inside a repaired gap is lost, never invented.

``book_class``: LIVE_FULL_BOOK when both markets have WS book coverage satisfying the COMPLETE or
repaired-chain rule above (settlement/validation not required), LIVE_PARTIAL_BOOK for any other
WS book data; otherwise FULL_BOOK_BACKFILL / PARTIAL_BOOK_BACKFILL (backfill info or REST books only),
CANDLES_AND_TRADES_ONLY, or UNAVAILABLE.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pyarrow as pa

from momento_archive import compact as C
from momento_archive import derive as D
from momento_archive import tables as TB
from momento_archive import tape as T
from momento_archive import validate as V
from momento_archive.parquet_io import atomic_write_json, canonical_json, read_parquet, sha256_file

MANIFEST_VERSION = "manifest-v1.0.0"
CLASSES = ("COMPLETE", "COMPLETE_WITH_REPAIRED_GAPS", "PARTIAL", "FAILED", "HISTORICAL_UNAVAILABLE")
BOOK_CLASSES = ("LIVE_FULL_BOOK", "LIVE_PARTIAL_BOOK", "FULL_BOOK_BACKFILL", "PARTIAL_BOOK_BACKFILL",
                "CANDLES_AND_TRADES_ONLY", "UNAVAILABLE")
GAME_MAX_DURATION_NS = 4 * 3600 * 10**9
COVERAGE_SLACK_NS = 2 * 10**9
CLOSE_EVENT_TYPES = frozenset({"closed", "close", "determined", "settled", "finalized"})
CLOSE_STATUSES = frozenset({"closed", "determined", "settled", "finalized"})
BOUNDARY_EXPLAINERS = V.END_EXPLAINERS | {"SNAPSHOT_MISMATCH"}
CORRUPTION_EVS = frozenset({"NEGATIVE_QTY", "MALFORMED_FRAME", "SNAPSHOT_MISMATCH"})
TB_NAMES = TB.REPLAY_TABLE_NAMES


def manifest_path(archive_root, game: dict) -> Path:
    return C.game_dir(archive_root, game) / "manifest.json"


def read_manifest(archive_root, game: dict) -> dict | None:
    p = manifest_path(archive_root, game)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def _first_capture_ns(root: Path) -> int | None:
    stream = root / "tape" / "kalshi"
    if not stream.exists():
        return None
    firsts = []
    for p in T.list_segments(stream, include_open=True):
        try:
            with open(p, "rb") as fh:
                firsts.append(T.parse_header(fh.read(T.HEADER_LEN)).created_wall_ns)
        except (OSError, T.TapeError):
            continue
    return min(firsts) if firsts else None


_NOT_ARCHIVE_BYTES = frozenset({"manifest.json", "validation.json", ".compact.lock"})


def _dir_bytes(gdir: Path) -> int:
    """Bytes of the game's archive files; the two derived reports (manifest, validation) and the lock are not counted."""
    total = 0
    for p in gdir.rglob("*"):
        if p.is_file() and p.name not in _NOT_ARCHIVE_BYTES and ".tmp." not in p.name:
            total += p.stat().st_size
    return total


# ------------------------------------------------------------------ coverage analysis


def coverage_analysis(tabs: dict[str, pa.Table], tickers: list[str], tip_ns: int | None,
                      slack_ns: int = COVERAGE_SLACK_NS) -> dict:
    """Per-market book coverage against the in-game window. Pure function of the compacted tables."""
    gens: dict[str, list[dict]] = {t: [] for t in tickers}
    for g in tabs["book_generations"].to_pylist():
        if g["ticker"] in gens:
            gens[g["ticker"]].append(g)
    for lst in gens.values():
        lst.sort(key=lambda g: g["gen"])
    ws_trades = [r["wall_ns"] for r in tabs["trades"].select(["source", "ticker", "wall_ns"]).to_pylist()
                 if r["source"] == "ws" and r["ticker"] in gens]
    close_wall: dict[str, int] = {}
    for r in tabs["status"].to_pylist():
        t = r["ticker"]
        if t not in gens:
            continue
        if ((r["event_type"] or "").lower() in CLOSE_EVENT_TYPES or (r["status"] or "").lower() in CLOSE_STATUSES
                or (r["result"] or "").strip()):
            close_wall[t] = min(close_wall.get(t, r["wall_ns"]), r["wall_ns"])
    # In-game window end: the last WS trade of either market. Book frames arrive on the same sid as
    # that trade's book update, so the sid-level verified frontier can be compared with it. The close /
    # determined event lives on another sid and may follow by many seconds; it is used only when the
    # game has no WS trade at all.
    if ws_trades:
        t_end = max(ws_trades)
    else:
        t_end = max(close_wall.values()) if close_wall else None
    quality = [(r["rec_idx"], r["ticker"], r["ev"]) for r in tabs["quality_events"].to_pylist()]
    out = {"t_end_ns": t_end, "tip_ns": tip_ns, "per_ticker": {}, "complete": False, "repaired": False,
           "reasons": []}
    all_single, all_chain = True, True
    for t in tickers:
        info = {"generations": len(gens[t]), "single": False, "chain": False, "reasons": []}
        out["per_ticker"][t] = info
        gl = gens[t]
        if not gl:
            info["reasons"].append(f"MARKET_NO_BOOK:{t}")
            out["reasons"].extend(info["reasons"])
            all_single = all_chain = False
            continue
        if t_end is None:
            info["reasons"].append(f"NO_TRADE_OR_CLOSE_EVIDENCE:{t}")
        if tip_ns is None:
            info["reasons"].append(f"PREGAME_COVERAGE_UNVERIFIABLE:{t}")
        elif gl[0]["start_wall_ns"] > tip_ns:
            info["reasons"].append(f"PREGAME_COVERAGE_MISSING:{t}")
        need = None if t_end is None else t_end - slack_ns
        k = None
        if need is not None:
            for i, g in enumerate(gl):
                if g["verified_wall_ns"] >= need:
                    k = i
                    break
            if k is None:
                info["reasons"].append(f"COVERAGE_ENDS_BEFORE_LAST_TRADE_OR_CLOSE:{t}")
        pregame_ok = tip_ns is not None and gl[0]["start_wall_ns"] <= tip_ns
        if need is not None and k is not None and pregame_ok:
            g0 = gl[0]
            info["single"] = (k == 0 and g0["completeness"] == "EXACT_COMPLETE" and g0["start_reason"] == "SUBSCRIBE")
            chain_ok = True
            for a, b in zip(gl[:k], gl[1:k + 1]):
                clean = a["end_reason"] == "NEW_SNAPSHOT" and a["completeness"] != "GAP_CONTAINING"
                lo, hi = a["verified_rec_idx"], b["start_rec_idx"]
                explained = any(lo <= rec <= hi and tk in (None, t) and ev in BOUNDARY_EXPLAINERS
                                for rec, tk, ev in quality)
                if not (clean or explained):
                    chain_ok = False
                    info["reasons"].append(f"UNEXPLAINED_GAP:{t}@rec{lo}-{hi}")
                if b["start_reason"] not in ("RESYNC", "SUBSCRIBE"):
                    chain_ok = False
            info["chain"] = chain_ok
        all_single &= info["single"]
        all_chain &= info["chain"]
        out["reasons"].extend(info["reasons"])
    out["complete"] = all_single
    out["repaired"] = all_chain and not all_single
    return out


# ------------------------------------------------------------------ the manifest


def build_manifest(archive_root, game: dict, *, validation: V.ValidationReport | None = None,
                   now_ns: int | None = None, backfill: dict | None = None, write: bool = True,
                   replay_check: bool = True) -> dict:
    """Build (and by default write) ``<game_dir>/manifest.json``.

    ``validation`` may be passed to avoid re-validating; otherwise ``validate_game`` runs (with the
    determinism re-replay when ``replay_check``). ``backfill`` is optional external evidence used
    only for ``book_class`` when there is no live book, e.g. ``{"candles": True, "trades": True,
    "orderbook": None | "FULL" | "PARTIAL"}``. ``now_ns`` makes the predates-capture test deterministic.
    """
    root = Path(archive_root)
    now_ns = time.time_ns() if now_ns is None else now_ns
    gdir = C.game_dir(root, game)
    tickers = C.game_tickers(game)
    tip_ns = C.parse_iso_ns(game.get("scheduled_start_utc"))
    cj = C.read_compact_json(root, game)
    reasons: list[str] = []
    m: dict = {
        "manifest_version": MANIFEST_VERSION, "season": game.get("season"), "sport": game.get("sport"),
        "game_id": game.get("game_key"), "espn_game_id": game.get("espn_game_id"),
        "kalshi_event_id": game.get("kalshi_event") or game.get("game_key"), "market_tickers": tickers,
        "scheduled_tip": game.get("scheduled_start_utc"), "actual_start": game.get("actual_start_utc"),
        "markets_expected": len(tickers),
        "espn_play_count": None, "espn_state_coverage": None,
    }
    first_capture = _first_capture_ns(root)
    predates = (tip_ns is not None and (first_capture is None and tip_ns < now_ns
                                         or first_capture is not None and first_capture > tip_ns + GAME_MAX_DURATION_NS))
    empty = {"capture_start": None, "capture_end": None, "markets_found": 0, "snapshot_count": 0,
             "snapshot_level_rows": 0, "delta_count": 0, "delta_applied_count": 0, "delta_rejected_count": 0,
             "trade_count": 0, "trade_count_ws": 0, "trade_count_rest": 0, "status_count": 0,
             "first_book_ts": None, "last_book_ts": None, "sequence_gap_count": 0, "sequence_reorder_count": 0,
             "duplicate_frame_count": 0, "sequence_gap_explained_by_drop_count": 0, "rec_idx_hole_count": 0, "resync_count": 0, "corruption_count": 0,
             "disconnect_count": 0, "settlement_present": False, "raw_checksum": {"segments": [], "sha256": _sha_list([])},
             "archive_checksum": hashlib.sha256(b"").hexdigest(), "replay_status": "NOT_COMPACTED",
             "derived_status": "NOT_DERIVED", "tables": {}, "replay_hash": None, "replay_algo_version": None,
             "validation": None}
    m.update(empty)

    def finish(cls: str, why: list[str], book_class: str, book_reason: str) -> dict:
        m["classification"], m["classification_reasons"] = cls, why
        m["book_class"], m["book_class_reason"] = book_class, book_reason
        m["archive_bytes"] = _dir_bytes(gdir) if gdir.exists() else 0
        m["generated_at"] = C.utc_iso_ns(int(now_ns // 10**9) * 10**9)
        if write:
            atomic_write_json(manifest_path(root, game), m)
        return m

    bf = backfill or {}

    def no_live_book_class() -> tuple[str, str]:
        ob = bf.get("orderbook")
        if ob == "FULL":
            return "FULL_BOOK_BACKFILL", "backfill evidence: full order book history"
        if ob == "PARTIAL":
            return "PARTIAL_BOOK_BACKFILL", "backfill evidence: partial order book history"
        if bf.get("candles") or bf.get("trades"):
            return "CANDLES_AND_TRADES_ONLY", "candles/trades available, no order book history"
        return "UNAVAILABLE", "no book, candle or trade data"

    if cj is None or cj.get("no_data"):
        # No WebSocket book. Classify from the REST-capture and backfill evidence instead of
        # pretending nothing exists: REST sampled books, trades, settlement and venue candles.
        from momento_archive import backfill as BF
        m["replay_status"] = "NOT_COMPACTED" if cj is None else "NO_DATA"
        if cj is not None:
            m["raw_checksum"] = {"segments": [], "sha256": _sha_list([])}
        ev = BF.evidence(root, game, tip_ns=tip_ns)
        m["non_ws_evidence"] = ev
        m["trade_count"] = m["trade_count_rest"] = ev["trades"]
        m["status_count"] = ev["status_rows"]
        m["rest_book_samples"] = ev["rest_books_total"]
        m["rest_book_samples_in_game"] = ev["rest_books_in_game"]
        m["venue_candle_count"] = ev["candles"]
        m["settlement_by_market"] = {t: bool(ev["settled"].get(t)) for t in tickers}
        m["settlement_present"] = bool(tickers) and all(m["settlement_by_market"].values())
        bf = {**bf, "trades": bf.get("trades", ev["trades"] > 0), "candles": bf.get("candles", ev["candles"] > 0)}
        why_data = [w for w, ok in (("TRADES_AVAILABLE", ev["trades"] > 0), ("CANDLES_AVAILABLE", ev["candles"] > 0),
                                    ("REST_BOOK_SAMPLES", ev["rest_books_total"] > 0)) if ok]
        has_evidence = bool(why_data or ev["status_rows"])
        miss = [] if (m["settlement_present"] or not has_evidence) else ["SETTLEMENT_MISSING"]
        if ev["rest_books_in_game"] > 0:
            return finish("PARTIAL", ["NO_WS_BOOK", "REST_SAMPLED_BOOK_ONLY"] + miss + why_data,
                          "LIVE_PARTIAL_BOOK",
                          f"REST order-book snapshots only ({ev['rest_books_in_game']} non-empty in-game samples); no WS book")
        bc, br = no_live_book_class()
        if predates:
            return finish("HISTORICAL_UNAVAILABLE", ["GAME_PREDATES_CAPTURE", "NO_KALSHI_DATA"] + why_data, bc, br)
        return finish("PARTIAL", [("NOT_COMPACTED" if cj is None else "NO_MARKET_DATA_CAPTURED")] + miss + why_data, bc, br)

    # ---- compacted data
    unreadable = []
    tabs: dict[str, pa.Table] = {}
    for n in TB_NAMES:
        p = gdir / "kalshi" / f"{n}.parquet"
        try:
            tabs[n] = read_parquet(p) if p.exists() else TB.empty_table(n)
        except Exception as exc:  # noqa: BLE001
            tabs[n] = TB.empty_table(n)
            unreadable.append(f"{n}: {exc}")
    rep = validation if validation is not None else V.validate_game(root, game, replay=replay_check)
    if write and validation is None:
        V.write_report(root, game, rep)
    cnt = _counts(tabs)
    m.update(cnt)
    walls = cj.get("window", {})
    m["capture_start"], m["capture_end"] = C.utc_iso_ns(walls.get("first_wall_ns")), C.utc_iso_ns(walls.get("last_wall_ns"))
    m["capture_start_wall_ns"], m["capture_end_wall_ns"] = walls.get("first_wall_ns"), walls.get("last_wall_ns")
    gens = tabs["book_generations"].to_pylist()
    m["markets_found"] = len({g["ticker"] for g in gens})
    m["resync_count"] = sum(1 for g in gens if g["start_reason"] == "RESYNC")
    m["disconnect_count"] = sum(1 for g in gens if g["end_reason"] == "DISCONNECT")
    segs = cj["source_segments"]
    triples = [[s["sha256"], s["first_rec_idx"], s["last_rec_idx"]] for s in segs]
    m["raw_checksum"] = {"segments": [{"path": s["path"], "sha256": s["sha256"], "first_rec_idx": s["first_rec_idx"],
                                       "last_rec_idx": s["last_rec_idx"], "sealed": s["sealed"]} for s in segs],
                         "sha256": _sha_list(triples)}
    files = {n: gdir / "kalshi" / i["file"] for n, i in cj["tables"].items()}
    m["archive_checksum"] = hashlib.sha256("\n".join(sorted(
        sha256_file(p) for p in files.values() if p.exists())).encode()).hexdigest()
    m["tables"] = {n: {"rows": i["rows"], "content_hash": i["content_hash"], "sha256": i["sha256"], "bytes": i["bytes"]}
                   for n, i in cj["tables"].items()}
    m["replay_hash"], m["replay_algo_version"] = cj["replay_hash"], cj["algo_version"]
    m["pyarrow_version"] = cj.get("pyarrow_version")
    settled = V.settlement_by_ticker(tabs["status"], tickers)
    m["settlement_present"] = all(settled.values())
    m["settlement_by_market"] = settled
    m["validation"] = {"version": rep.version, "passed": rep.passed, "integrity_passed": rep.integrity_passed,
                       "failed_checks": [c.id for c in rep.failed() if c.severity != "warning"],
                       "warning_checks": [c.id for c in rep.warnings],
                       "na_checks": [c.id for c in rep.checks if c.status == "NA"]}
    der = D.read_derive_json(root, game)
    v18 = rep.get("V18_DERIVED_CANDLES_RECONCILE")
    m["derived_status"] = "NOT_DERIVED" if der is None else ("CURRENT" if v18.status == "PASS" else "STALE")
    cov = coverage_analysis(tabs, tickers, tip_ns)
    m["coverage"] = {"t_end": C.utc_iso_ns(cov["t_end_ns"]), "per_market": cov["per_ticker"]}

    # ---- replay status
    tape_bad = list(cj.get("errors", [])) + unreadable
    integrity_fail = [c.id for c in rep.failed("integrity")]
    if tape_bad or integrity_fail:
        m["replay_status"] = "FAILED"
    else:
        m["replay_status"] = "OK_WITH_WARNINGS" if cj.get("warnings") else "OK"

    # ---- book class
    has_ws = bool(gens)
    if has_ws:
        full = (cov["complete"] or cov["repaired"])
        bc = "LIVE_FULL_BOOK" if full else "LIVE_PARTIAL_BOOK"
        br = "both markets covered pre-game through the last trade/close" if full else \
            "; ".join(cov["reasons"]) or "coverage not proven for both markets"
    elif m["tables"].get("rest_books"):
        bc, br = "PARTIAL_BOOK_BACKFILL", "REST order book samples only (no WS book)"
    else:
        bc, br = no_live_book_class()

    # ---- classification
    if tape_bad or integrity_fail:
        why = [f"TAPE_OR_TABLE_DEFECT:{e}" for e in tape_bad] + [f"VALIDATION_FAILED:{i}" for i in integrity_fail]
        return finish("FAILED", why, bc, br)
    partial = [f"VALIDATION_FAILED:{c.id}" for c in rep.failed("coverage")]
    for s in segs:
        if not s["sealed"]:
            partial.append(f"UNSEALED_INPUT:{s['path']}")
        if s["status"] == "TORN_TAIL":
            partial.append(f"TORN_TAIL_UNRECOVERED:{s['path']}")
    if m["markets_found"] < len(tickers):
        partial.append("MARKET_NO_BOOK")
    if not m["settlement_present"]:
        partial.append("SETTLEMENT_MISSING")
    partial.extend(cov["reasons"])
    warn = [f"WARNING:{c.id}" for c in rep.warnings]
    if partial:
        return finish("PARTIAL", sorted(set(partial)) + warn, bc, br)
    if cov["complete"]:
        return finish("COMPLETE", ["VALIDATION_PASSED", "EXACT_COMPLETE_GENERATION_BOTH_MARKETS",
                                   "SETTLEMENT_PRESENT"] + warn, bc, br)
    if cov["repaired"]:
        return finish("COMPLETE_WITH_REPAIRED_GAPS", ["VALIDATION_PASSED", "FAULTS_REPAIRED_BY_RESYNC_GENERATIONS",
                                                      "NO_UNEXPLAINED_HOLE", "SETTLEMENT_PRESENT"] + warn, bc, br)
    return finish("PARTIAL", ["COVERAGE_NOT_PROVEN"] + warn, bc, br)


def _sha_list(triples: list) -> str:
    return hashlib.sha256(canonical_json(triples).encode()).hexdigest()


def _counts(tabs: dict[str, pa.Table]) -> dict:
    deltas = tabs["deltas"]
    applied = sum(1 for v in deltas.column("applied").to_pylist() if v)
    q = tabs["quality_events"].to_pylist()
    trades = tabs["trades"].column("source").to_pylist()
    walls = [g["start_wall_ns"] for g in tabs["book_generations"].to_pylist()]
    last = walls[:]
    last += [r["wall_ns"] for r in deltas.select(["applied", "wall_ns"]).to_pylist() if r["applied"]]
    return {
        "snapshot_count": tabs["book_generations"].num_rows, "snapshot_level_rows": tabs["snapshots"].num_rows,
        "delta_count": deltas.num_rows, "delta_applied_count": applied, "delta_rejected_count": deltas.num_rows - applied,
        "trade_count": len(trades), "trade_count_ws": trades.count("ws"), "trade_count_rest": trades.count("rest"),
        "status_count": tabs["status"].num_rows,
        "first_book_ts": C.utc_iso_ns(min(walls)) if walls else None,
        "last_book_ts": C.utc_iso_ns(max(last)) if last else None,
        "sequence_gap_count": len({r["rec_idx"] for r in q if r["ev"] == "SEQ_GAP" and r["source"] == "replay"}),
        "sequence_reorder_count": len({r["rec_idx"] for r in q if r["ev"] == "SEQ_REORDER" and r["source"] == "replay"}),
        "duplicate_frame_count": len({r["rec_idx"] for r in q if r["ev"] == "DUPLICATE_FRAME" and r["source"] == "replay"}),
        "sequence_gap_explained_by_drop_count": len({
            r["rec_idx"] for r in q if r["ev"] == "SEQ_GAP" and r["source"] == "replay"
            and '"explained_by":"DROPPED_BACKPRESSURE"' in r["detail_json"]}),
        "rec_idx_hole_count": sum(1 for r in q if r["ev"] == "REC_IDX_HOLE"),
        "corruption_count": sum(1 for r in q if r["source"] == "replay" and r["ev"] in CORRUPTION_EVS),
    }
