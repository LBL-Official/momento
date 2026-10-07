"""Read-only data interface for the FUTURE 2026-27 capital-allocation study (robust Kelly / Monte Carlo /
drawdown-constrained sizing). This module only reads archive tables; it sizes nothing, changes no production
sizing policy and deploys nothing.

``load_candidates`` returns one row per (game, ticker, threshold, definition, latency) for first touches that
LATCHED and were verified in-game, joining the touch (``first_touch_events``) to its virtual maker outcome
(``virtual_maker``) and the game's manifest. The study can then apply its own fill haircuts and sizing, using:

  * the signal outcome of holding to settlement (``settle_result``, ``pnl_nominal_cc``: a fill at T is assumed),
  * the exact fill classification and the three fill bounds (``fill_class``, ``fill_qty_*_h``, ``pnl_*_cc``),
  * temporal blocks (``schedule_date``, ``touch_wall_ns``) and the book coverage certainty
    (``first_touch_certainty``) for filtering.

Everything is integer-valued (centicents, e4 prices, hundredths of a contract). Games without a WebSocket book
have no shadow tables and contribute no rows.
"""

from __future__ import annotations

from pathlib import Path

from . import compact as C
from . import manifest as M
from . import parquet_io as P
from . import shadow_tables as ST
from .registry import RegistryStore

KEY = ("game_key", "ticker", "threshold", "definition", "touch_rec_idx")


def _read(gdir: Path, name: str) -> list[dict]:
    p = gdir / ST.SHADOW_SUBDIR / f"{name}.parquet"
    return P.read_parquet(p).to_pylist() if p.exists() else []


def load_candidates(archive_root, *, thresholds=None, definitions=None, certain_only: bool = False,
                    games: list[dict] | None = None) -> list[dict]:
    root = Path(archive_root)
    pool = games
    if pool is None:
        pool = [dict(g, schedule_date=g.get("schedule_date") or ds) for ds, g in RegistryStore(root).all_games()]
    out: list[dict] = []
    for g in pool:
        gdir = C.game_dir(root, g)
        touches = [t for t in _read(gdir, "first_touch_events")
                   if t["consumed_latch"] and t["state_verified"]
                   and (thresholds is None or t["threshold"] in thresholds)
                   and (definitions is None or t["definition"] in definitions)
                   and (not certain_only or t["first_touch_certainty"] == "CERTAIN")]
        if not touches:
            continue
        maker = {}
        for r in _read(gdir, "virtual_maker"):
            maker.setdefault(tuple(r[k] for k in KEY), []).append(r)
        man = M.read_manifest(root, g) or {}
        for t in touches:
            key = tuple(t[k] for k in KEY)
            for vm in sorted(maker.get(key, [None]), key=lambda r: -1 if r is None else r["latency_ms"]):
                row = {"schedule_date": C.game_schedule_date(g), "sport": g.get("sport"),
                       "manifest_classification": man.get("classification"), "book_class": man.get("book_class"),
                       "settlement_present": man.get("settlement_present")}
                row.update({f"touch_{k}": v for k, v in t.items() if k not in KEY})
                row.update({k: t[k] for k in KEY})
                if vm is not None:
                    row.update({k: v for k, v in vm.items() if k not in KEY})
                out.append(row)
    out.sort(key=lambda r: (r["schedule_date"], r["touch_wall_ns"], r["game_key"], r["threshold"],
                            r["definition"], r.get("latency_ms", -1)))
    return out
