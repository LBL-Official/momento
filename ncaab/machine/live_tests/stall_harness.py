"""Many-game live-path harness for the 2026-12-07 runtime stall (docs/live/RUNTIME_STALL_FIX.md). NOT a pytest module (research tool, local only).

Builds a scratch runtime (nothing under ~/MomentoArchive runtime/, no network, no hz-1): N finished 2026-27 games from the STRYKE-NCAAB DuckDB (read only,
memory-capped) become N live games whose plays are re-stamped on a synthetic receipt timeline and APPENDED to <scratch>/live_obs/<gid>.jsonl cycle by cycle (the
poller's format), the real registry (M1..M8 x L1..L8), the real Supervisor + LiveRunner (+ CheckpointHook), a fake clock. One row per cycle: RSS (psutil),
cycle seconds, live games, cells run, observations consumed, deferred, cache sizes, tracemalloc.

  python live_tests/stall_harness.py --games 60 --cycles 150 --step 60 --scratch SCRATCH [--tracemalloc] [--checkpoints] [--no-live-cap]
Works against the pre-fix runner (wraps run_cell) and the fixed one (reads LiveRunner.last_cycle when present).
"""
from __future__ import annotations
import argparse, datetime as dt, gc, json, os, pathlib, shutil, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "backend", ROOT / "backend" / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
UTC = dt.timezone.utc
NS = 10 ** 9
DB = pathlib.Path(os.environ.get("HARNESS_DB", pathlib.Path.home() / "MomentoArchive/ncaab/machine/v1/db/ncaab_stryke.duckdb"))


def pick_games(n: int, date_et: str | None):
    import duckdb
    con = duckdb.connect(str(DB), read_only=True)
    con.execute("PRAGMA memory_limit='1GB'")
    try:
        if date_et is None:
            date_et = con.execute("SELECT date_et FROM games WHERE season='2026-27' AND completed GROUP BY 1 HAVING count(*) >= ? ORDER BY 1 LIMIT 1", [n]).fetchone()
            date_et = str(date_et[0]) if date_et else str(con.execute("SELECT date_et FROM games WHERE season='2026-27' AND completed GROUP BY 1 ORDER BY count(*) DESC LIMIT 1").fetchone()[0])
        gs = con.execute("SELECT g.game_id, g.home_team_id, g.away_team_id, g.neutral_site, g.venue_state FROM games g WHERE g.season='2026-27' AND g.completed AND g.date_et = CAST(? AS DATE) "
                         "AND g.home_team_id IS NOT NULL AND g.away_team_id IS NOT NULL AND EXISTS (SELECT 1 FROM plays p WHERE p.game_id = g.game_id AND p.wallclock_ns IS NOT NULL) "
                         "ORDER BY g.game_id LIMIT ?", [date_et, n]).fetchall()
        out = {}
        for gid, h, a, neu, vs in gs:
            pl = con.execute("SELECT seq, play_id, period, clock_seconds, type_text, text, team_id, athlete_id_1, scoring, score_value, home_score, away_score, wallclock_ns FROM plays "
                             "WHERE game_id = ? AND wallclock_ns IS NOT NULL ORDER BY wallclock_ns, seq", [gid]).fetchall()
            out[str(gid)] = {"home": str(h), "away": str(a), "neutral": bool(neu), "venue_state": vs, "plays": pl}
        return date_et, out
    finally:
        con.close()


def elapsed_game_s(period, clock):
    p = int(period or 1)
    base = 1200.0 * min(p - 1, 2) + 300.0 * max(p - 3, 0)
    length = 1200.0 if p <= 2 else 300.0
    return base + (length - float(clock if clock is not None else 0.0))


def build_rows(gid, plays, tip_ns, stretch=3.2):
    """Poller-format rows with a synthetic receipt timeline: tip + elapsed game time x stretch (a 40-minute game spans ~2 h of wall time)."""
    rows, prev = [], 0
    for seq, pid, per, clk, tt, tx, tm, a1, sc, sv, hs, as_, w in plays:
        r = int(tip_ns + elapsed_game_s(per, clk) * stretch * NS + seq * 1000)
        rows.append({"row": "play", "play_id": str(pid), "seq": int(seq), "period": per, "clock_seconds": clk, "type_text": tt, "text": tx, "team_id": tm, "athlete_id_1": a1, "athlete_id_2": None,
                     "scoring": bool(sc), "score_value": int(sv or 0), "home_score": hs, "away_score": as_, "wallclock_ns": w, "raw": {}, "request_sent_ns": r - 100_000_000,
                     "receipt_ns": r, "first_receipt_ns": r, "provider_event_ns": w, "prev_poll_ns": prev})
        prev = r
    rows.sort(key=lambda x: (x["receipt_ns"], x["seq"]))
    return rows


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", type=int, default=10)
    ap.add_argument("--cycles", type=int, default=60)
    ap.add_argument("--step", type=float, default=60.0, help="fake seconds between live cycles")
    ap.add_argument("--scratch", required=True)
    ap.add_argument("--date", default=None)
    ap.add_argument("--n-sims", type=int, default=300)
    ap.add_argument("--tracemalloc", action="store_true")
    ap.add_argument("--checkpoints", action="store_true")
    ap.add_argument("--stagger-min", type=float, default=5.0, help="tips are spread over this many minutes per game index modulo 6")
    ap.add_argument("--start-offset-min", type=float, default=0.0, help="fake minutes after the first tip when the live loop starts")
    ap.add_argument("--pairs", default=None, help="comma list MxL to keep (default all active)")
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args(argv)
    import psutil
    scratch = pathlib.Path(a.scratch)
    if scratch.exists() and not a.keep:
        shutil.rmtree(scratch)
    live_dir, rt = scratch / "live_obs", scratch / "runtime"
    live_dir.mkdir(parents=True, exist_ok=True)
    rt.mkdir(parents=True, exist_ok=True)
    os.environ["NCAAB_LIVE_OBS"] = str(live_dir)
    os.environ["NCAAB_STRYKE_DATA"] = str(DB.parents[1])
    os.environ["NCAAB_MACHINE_DATA"] = str(rt)
    os.environ.setdefault("NCAAB_CELL_TIMEOUT_S", "0")
    date_et, games = pick_games(a.games, a.date)
    print(f"harness: {len(games)} games of {date_et}; plays/game median {sorted(len(g['plays']) for g in games.values())[len(games) // 2]}", flush=True)
    from ncaab_machine import supervisor as SUP, registry as REG, multi
    from live_poller.poller import LiveObsProvider
    t0 = dt.datetime(2026, 12, 12, 18, 0, tzinfo=UTC)

    class HProvider(SUP.StrykeDbProvider):
        def slate(self, now, horizon_days):
            return [SUP.Game(gid, g["home"], g["away"], t0 + dt.timedelta(minutes=a.stagger_min * (i % 6)), g["neutral"], date_et, g["venue_state"])
                    for i, (gid, g) in enumerate(sorted(games.items())) if now <= t0 + dt.timedelta(minutes=a.stagger_min * (i % 6)) <= now + dt.timedelta(days=horizon_days, hours=6)]
    prov = LiveObsProvider(live_dir, HProvider(DB))
    clock = Clock(t0 - dt.timedelta(hours=11, minutes=30))     # every game's T-12 h trigger is already due
    reg = REG.get(True)
    pairs = reg.active_pairings()
    print("registry pairings:", len(pairs), "models", sorted(reg.models), "live", sorted(reg.live), "load_errors", list(reg.load_errors)[:5], flush=True)
    sup = SUP.Supervisor(prov, rt, clock=clock, settings={"n_sims": a.n_sims, "horizon_days": 2, "max_per_cycle": 10 ** 6, "lineup_watch": False}, registry=reg)
    tp = time.time()
    for k in range(6):
        r = sup.cycle()
        if r["error"]:
            print("pregame cycle error", r["error"][:300])
        left = sup.db.execute("SELECT count(*) FROM triggers WHERE status NOT IN ('done','skipped','failed')").fetchone()[0]
        if not left:
            break
        clock.t += dt.timedelta(seconds=1)
    done = sup.db.execute("SELECT model_id, count(*) FROM forecasts GROUP BY 1 ORDER BY 1").fetchall()
    print(f"pregame: {time.time() - tp:.0f}s; forecasts per model {[tuple(x) for x in done]}; triggers {[tuple(x) for x in sup.db.execute('select status,count(*) from triggers group by 1').fetchall()]}", flush=True)
    if a.pairs:
        keep = set(a.pairs.split(","))
        reg.pairings = {(m, l) for (m, l) in reg.pairings if f"{m}x{l}" in keep}
    rows = {gid: build_rows(gid, g["plays"], int((t0 + dt.timedelta(minutes=a.stagger_min * (i % 6))).timestamp() * NS)) for i, (gid, g) in enumerate(sorted(games.items()))}
    written = {gid: 0 for gid in rows}
    live = multi.LiveRunner(sup, reg, clock)
    hook = None
    if a.checkpoints:
        from lcommon.live_checkpoints import install
        hook = install(live, thread=False)
        live.cycle = live.cycle        # wrapped by install(): hook.cycle() runs first in each cycle (single thread, deterministic)
    proc = psutil.Process()
    if a.tracemalloc:
        import tracemalloc
        tracemalloc.start(15)
        snap0 = None
    log = []
    clock.t = t0 + dt.timedelta(minutes=a.start_offset_min)
    cell_stats = []
    orig_run_cell = live.run_cell

    def run_cell(*aa, **kw):
        st = orig_run_cell(*aa, **kw)
        cell_stats.append(st)
        return st
    live.run_cell = run_cell
    for c in range(a.cycles):
        clock.t += dt.timedelta(seconds=a.step)
        now_ns = int(clock.t.timestamp() * NS)
        for gid, rs in rows.items():
            k = written[gid]
            n = k
            while n < len(rs) and rs[n]["receipt_ns"] <= now_ns:
                n += 1
            if n > k:
                with (live_dir / f"{gid}.jsonl").open("a") as fh:
                    fh.write("".join(json.dumps(r, sort_keys=True) + "\n" for r in rs[k:n]))
                written[gid] = n
        cell_stats.clear()
        t1 = time.time()
        out = live.cycle()
        dtc = time.time() - t1
        n_live = sum(1 for gid in rows if 0 < written[gid] and not (gid in live.done_games))
        rec = {"cycle": c, "fake_min": round((clock.t - t0).total_seconds() / 60, 1), "rss_mb": round(proc.memory_info().rss / 1e6, 1), "cycle_s": round(dtc, 2), "games_with_obs": n_live,
               "obs_total": sum(written.values()), "cells": len(cell_stats), "cell_obs": sum(s.get("n_obs", 0) for s in cell_stats), "cell_updates": sum(s.get("n_updates", 0) for s in cell_stats),
               "emitted": out.get("live_forecasts"), "errors": sum(1 for s in cell_stats if s.get("status") == "ERROR"), "done_games": len(live.done_games)}
        for key in ("deferred", "cache_sizes"):
            if key in out:
                rec[key] = out[key]
        rec["fit_cache"] = len(SUP._FIT_CACHE)
        if hook is not None:
            rec["hook"] = {"prior": len(hook.engine._prior_cache), "tilt": len(hook.engine._tilt_cache), "sig": len(hook._sig), "done": len(hook.done)}
        if a.tracemalloc:
            import tracemalloc
            cur, peak = tracemalloc.get_traced_memory()
            rec["tm_mb"], rec["tm_peak_mb"] = round(cur / 1e6, 1), round(peak / 1e6, 1)
            if c == 5:
                gc.collect()
                snap0 = tracemalloc.take_snapshot()
            if snap0 is not None and (c == a.cycles - 1):
                gc.collect()
                s1 = tracemalloc.take_snapshot()
                print("TRACEMALLOC top growth since cycle 5:")
                for st in s1.compare_to(snap0, "lineno")[:15]:
                    print("  ", st)
        log.append(rec)
        print(json.dumps(rec), flush=True)
    (scratch / "harness_log.json").write_text(json.dumps(log))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
