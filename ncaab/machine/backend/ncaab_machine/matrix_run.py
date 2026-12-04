"""M x L matrix harness: replay EVERY cell (8 pregame models x 8 live methods = 64) through the supervisor path on the same games.

Per (game, cell): the pregame forecast of M that the supervisor stored (multi.record_forecast: any M's Forecast reaches any L, the live adapter builds
its own contract from it) is replayed with receipt-ordered observations through `LiveRunner.run_cell`. Cells are attempted whether or not the adapter DECLARES
them (`declared` is reported), so the matrix shows what actually runs. Results are append-only JSONL `<data>/matrix/cells.jsonl`, one row per (run, game, cell):
{run_id, gid, cell, m, l, declared, status, n_obs, n_updates, n_emitted, n_forecasts, n_rejected, error, total_s, deadline:{n, max_s, p95_s, mean_s, over_105s}}.
Deadline: the NBA/CLOUD_OPS compute deadline is 105 s per live update; `over_105s` counts adapter.update calls above it.
Cell status (per game): SERVED | SILENT (observations consumed, no forecast published) | NO_OBS | NO_PREGAME (M produced no forecast for the game: its own
cold start / ineligibility) | NOT_REGISTERED | ERROR. Aggregate (aggregate()): per cell, status RUNS (served on every game that had a pregame and observations),
PARTIAL (served on some), SILENT, ERROR, NO_PREGAME, NO_OBS, NOT_REGISTERED, NOT_RUN. `served/total` = games served / games in the run.
Research only; replay uses stored plays (reconstructed receipt times), no network.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from . import registry as REG

DEADLINE_S = 105.0
M_IDS, L_IDS = REG.MODEL_IDS, REG.LIVE_IDS


def deadline_stats(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0, "max_s": None, "p95_s": None, "mean_s": None, "over_105s": 0}
    a = np.array(xs)
    return {"n": len(xs), "max_s": float(a.max()), "p95_s": float(np.quantile(a, 0.95)), "mean_s": float(a.mean()), "over_105s": int((a > DEADLINE_S).sum())}


def matrix_file(data_dir: Path) -> Path:
    d = Path(data_dir) / "matrix"
    d.mkdir(parents=True, exist_ok=True)
    return d / "cells.jsonl"


def run_matrix(live, gids: list[str], now_of, data_dir: Path, run_id: str | None = None, cells: list[tuple[str, str]] | None = None, log=None) -> dict:
    """live: multi.LiveRunner; now_of(gid) -> the clock (tip + replay horizon) for that game; cells default = all 64."""
    run_id = run_id or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    cells = cells or [(m, l) for m in M_IDS for l in L_IDS]
    reg = live.registry
    out = matrix_file(data_dir)
    n = 0
    with out.open("a") as fh:
        for gid in gids:
            live.clock = (lambda t=now_of(gid): t)
            for m, l in cells:
                st = live.run_cell(gid, m, l, now_of(gid))
                declared = bool(l in reg.live and m in reg.live[l].pairs_with)
                row = {"run_id": run_id, "gid": gid, "cell": f"{m}x{l}", "m": m, "l": l, "declared": declared, "status": st["status"], "n_obs": st["n_obs"],
                       "n_updates": st["n_updates"], "n_emitted": st.get("n_emitted", 0), "n_forecasts": st["n_forecasts"], "n_rejected": st.get("n_rejected", 0),
                       "error": st["error"], "total_s": st["total_s"], "deadline": deadline_stats(st["update_s"])}
                fh.write(json.dumps(row) + "\n")
                fh.flush()
                n += 1
                if log:
                    log(row)
    return {"run_id": run_id, "rows": n, "file": str(out)}


def aggregate(data_dir: Path, registry=None, run_id: str | None = None) -> dict:
    f = matrix_file(Path(data_dir))
    rows = [json.loads(x) for x in f.read_text().splitlines() if x.strip()] if f.exists() else []
    if rows and run_id is None:
        run_id = rows[-1]["run_id"]
    rows = [r for r in rows if r["run_id"] == run_id] if run_id else []
    reg = registry or REG.get()
    games = sorted({r["gid"] for r in rows})
    cells = {}
    for m in M_IDS:
        for l in L_IDS:
            k = f"{m}x{l}"
            rs = [r for r in rows if r["cell"] == k]
            declared = bool(l in reg.live and m in reg.live[l].pairs_with)
            if not rs:
                cells[k] = {"m": m, "l": l, "declared": declared, "status": "NOT_RUN", "served": 0, "total": len(games)}
                continue
            c = {x: sum(1 for r in rs if r["status"] == x) for x in ("SERVED", "SILENT", "NO_OBS", "NO_PREGAME", "NOT_REGISTERED", "ERROR")}
            runnable = len(rs) - c["NO_PREGAME"] - c["NO_OBS"]
            if c["NOT_REGISTERED"] == len(rs):
                status = "NOT_REGISTERED"
            elif c["SERVED"] and c["SERVED"] == runnable:
                status = "RUNS"
            elif c["SERVED"]:
                status = "PARTIAL"
            elif c["ERROR"] and not c["SILENT"]:
                status = "ERROR"
            elif c["SILENT"]:
                status = "SILENT"
            elif c["NO_PREGAME"] == len(rs):
                status = "NO_PREGAME"
            else:
                status = "NO_OBS"
            ups = [r["deadline"] for r in rs if r["deadline"]["n"]]
            errs = sorted({r["error"] for r in rs if r["error"]})
            cells[k] = {"m": m, "l": l, "declared": declared, "status": status, "served": c["SERVED"], "total": len(rs), "runnable_games": runnable, "game_status": c,
                        "n_forecasts": sum(r["n_forecasts"] for r in rs), "n_rejected": sum(r["n_rejected"] for r in rs), "errors": errs[:3], "n_errors": c["ERROR"],
                        "deadline": {"n_updates": sum(u["n"] for u in ups), "max_s": max((u["max_s"] for u in ups), default=None),
                                     "p95_s_max_over_games": max((u["p95_s"] for u in ups), default=None), "over_105s": sum(u["over_105s"] for u in ups),
                                     "mean_game_total_s": float(np.mean([r["total_s"] for r in rs]))}}
    summary = {s: sum(1 for c in cells.values() if c["status"] == s) for s in ("RUNS", "PARTIAL", "SILENT", "ERROR", "NO_PREGAME", "NO_OBS", "NOT_REGISTERED", "NOT_RUN")}
    return {"contract": "ncaab-matrix/1.0", "run_id": run_id, "games": games, "n_games": len(games), "deadline_s": DEADLINE_S, "summary": summary,
            "cells_total": 64, "cells_declared": sum(1 for c in cells.values() if c["declared"]),
            "cells_serving": summary["RUNS"] + summary["PARTIAL"], "cells": cells,
            "registry": {"models": sorted(reg.models), "live": sorted(reg.live), "load_errors": list(reg.load_errors)}}
