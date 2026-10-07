"""Batch pipeline: tapes + match metadata -> per-match results -> ledgers / reports.

``process_root`` is the deterministic core: it replays the merged tapes ONCE through one engine per match and returns
the ``MatchResult`` list. Everything it consumes is append-only raw data; it never writes to the archive root.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import config as C
from .match_engine import MatchEngine, MatchResult
from .spec import MatchSpec
from .stream import Dispatcher, merged_records, run_stream


def load_specs(root: str | Path) -> list[MatchSpec]:
    """``<root>/metadata/matches.jsonl`` is append-only (one record per discovery observation); the LAST record per
    event ticker wins for descriptive fields, but ``fee_type`` / ``fee_multiplier`` are taken from the FIRST record at or
    before the match's first observation (a later schedule change must not rewrite history)."""
    p = Path(root) / "metadata" / "matches.jsonl"
    latest: dict[str, MatchSpec] = {}
    if not p.exists():
        return []
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        spec = MatchSpec.from_json(rec["spec"])
        prev = latest.get(spec.event_ticker)
        if prev is not None and prev.fee_type is not None:
            spec.fee_type, spec.fee_multiplier_milli = prev.fee_type, prev.fee_multiplier_milli
        latest[spec.event_ticker] = spec
    return list(latest.values())


def process_root(root: str | Path, specs: list[MatchSpec], study_start_ns: int, *, include_open: bool = False,
                 configs_for=None, trace_events: set | None = None, simulate_ineligible: bool = False,
                 records=None) -> tuple[list[MatchResult], dict]:
    engines = {}
    for s in specs:
        if not s.market_pair_ok:
            continue
        cfgs = configs_for(s) if configs_for else None
        engines[s.event_ticker] = MatchEngine(s, study_start_ns, configs=cfgs,
                                              trace=bool(trace_events and s.event_ticker in trace_events),
                                              simulate_ineligible=simulate_ineligible)
    disp = Dispatcher(engines)
    recs = records if records is not None else merged_records(root, include_open=include_open)
    # materialise only tennis tickers: the lifecycle channel is a wildcard over every Kalshi market, and sequence checking
    # still sees every frame (the replay's contract: ``tickers`` only filters what is emitted)
    tickers = {t for sp in specs for t in sp.tickers}
    stats = run_stream(recs, disp, tickers=tickers)
    t_end = stats.get("last_wall_ns", 0)
    results = disp.finish(t_end)
    stats["unrouted_events"] = disp.n_unrouted
    stats["n_matches"] = len(engines)
    return results, stats
