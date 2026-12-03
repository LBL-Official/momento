"""MACHINE-NCAAB reproducible benchmark: pregame sim latency, live-update latency, memory, and college-slate
concurrency (10/20/40/60 simultaneous games) against the CLOUD_OPS 105 s media-timeout deadline.

Run locally on the Mac:
    cd ncaab/machine/backend && python bench/bench.py --out ~/MomentoArchive/ncaab/machine/bench

Run ON momento-hz-1 ONLY inside the ~14:30-17:00 UTC window, after `free -m`, via (owner-approved deploy of the
scaffold assumed; never during capture peaks or game windows):
    systemd-run --slice=momento-apps.slice -p MemoryMax=1536M -p RuntimeMaxSec=3600 -p Nice=19 \
      /usr/bin/python3 /opt/momento/ncaab-machine/backend/bench/bench.py --out /var/lib/momento/ncaab/machine/bench --workers 4

Workloads:
  - pregame: one game, 10 000 paths (the standard), with the pace-pilot calibration included (as production would run);
  - live-update: one game from a mid-H2 state, 2 000 paths (the in-game refresh size);
  - slate: G simultaneous games (G = 10/20/40/60) spread over `--workers` processes (default: CPU count, the CPX32 has
    4 vCPU), measuring wall time per slate of pregame runs and of live updates.
The verdict line compares the live-update slate wall time with the 105 s deadline.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import platform
import resource
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

from ncaab_machine import __version__  # noqa: E402
from ncaab_machine.engine import StartState, simulate  # noqa: E402
from ncaab_machine.model import provisional_table  # noqa: E402
from ncaab_machine.pace import calibrate, pilot_seed  # noqa: E402
from ncaab_machine.rules import provisional_2026_27  # noqa: E402

RULES = provisional_2026_27()
LIVE_STATE = dict(period=2, clock=600.0, home_score=38, away_score=35, possession="home", arrow="away",
                  team_fouls={"home": 5, "away": 6}, period_scores={"home": [33], "away": [31]})


def _rss_mb() -> float:
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / 1e6 if platform.system() == "Darwin" else r / 1e3


def one_pregame(args) -> float:
    gid, n_sims, with_pilot = args
    t0 = time.perf_counter()
    table = provisional_table(RULES.max_possession_s(), jitter={"p_make2": 0.01})
    dsc = 1.0
    if with_pilot:
        cal = calibrate(table, RULES, 67.0, pilot_seed(gid, "bench"), n_pilot=1000)
        dsc = cal["dur_scale"]
    blocks = list(range((n_sims + 249) // 250))
    simulate(table, RULES, StartState(), seed=abs(hash(gid)) % 2**31, blocks=blocks, n_total=n_sims, block_size=250, dur_scale=dsc)
    return time.perf_counter() - t0


def one_live(args) -> float:
    gid, n_sims = args
    t0 = time.perf_counter()
    table = provisional_table(RULES.max_possession_s())
    blocks = list(range((n_sims + 249) // 250))
    simulate(table, RULES, StartState(**LIVE_STATE), seed=abs(hash(gid)) % 2**31, blocks=blocks, n_total=n_sims, block_size=250)
    return time.perf_counter() - t0


def slate(fn, games: int, workers: int, payload) -> dict:
    jobs = [(f"g{i:03d}",) + payload for i in range(games)]
    t0 = time.perf_counter()
    if workers <= 1:
        per = [fn(j) for j in jobs]
    else:
        with mp.get_context("spawn").Pool(workers) as pool:
            per = pool.map(fn, jobs)
    wall = time.perf_counter() - t0
    return {"games": games, "workers": workers, "wall_s": round(wall, 2),
            "per_game_s": {"mean": round(float(np.mean(per)), 3), "p95": round(float(np.quantile(per, 0.95)), 3)}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path.home() / "MomentoArchive" / "ncaab" / "machine" / "bench"))
    ap.add_argument("--workers", type=int, default=0, help="0 = cpu count")
    ap.add_argument("--pregame-sims", type=int, default=10_000)
    ap.add_argument("--live-sims", type=int, default=2_000)
    ap.add_argument("--slates", type=int, nargs="*", default=[10, 20, 40, 60])
    args = ap.parse_args()
    workers = args.workers or mp.cpu_count()
    out = {"version": __version__, "host": platform.node(), "machine": platform.machine(),
           "cpus": mp.cpu_count(), "workers": workers, "python": platform.python_version(),
           "numpy": np.__version__, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "note": "PROVISIONAL parameter table; team-level kernel v0; pregame includes the pace pilot"}
    # single-run latencies (warm after one throwaway)
    one_pregame(("warm", 2000, False))
    out["pregame_single"] = {"n_sims": args.pregame_sims, "wall_s": round(one_pregame(("bench", args.pregame_sims, True)), 3)}
    out["live_single"] = {"n_sims": args.live_sims, "wall_s": round(one_live(("bench", args.live_sims)), 3)}
    sims_t = one_pregame(("tput", args.pregame_sims, False))
    out["throughput_paths_per_s_single_core"] = round(args.pregame_sims / sims_t)
    out["peak_rss_mb_single_process"] = round(_rss_mb(), 1)
    # slates
    out["slates_live_update"] = [slate(one_live, g, workers, (args.live_sims,)) for g in args.slates]
    out["slates_pregame"] = [slate(one_pregame, g, workers, (args.pregame_sims, True)) for g in args.slates]
    for s in out["slates_live_update"]:
        s["fits_105s_deadline"] = s["wall_s"] <= 105.0
    d = Path(args.out).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"bench-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.json"
    p.write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    print(f"\nwritten: {p}")


if __name__ == "__main__":
    main()
