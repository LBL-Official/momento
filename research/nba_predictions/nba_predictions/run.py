"""Daily run: scrape every source for today's (and tomorrow's) NBA slate (Pacific day; slates are ET dates), refresh finals, grade, rebuild.

    python3 -m nba_predictions.run                       # today + tomorrow (Pacific day), grade the last 7 days
    python3 -m nba_predictions.run --date 2026-10-12     # one slate (a past date = retroactive, post-tip)
    python3 -m nba_predictions.run --only kalshi,dratings
    python3 -m nba_predictions.run --rebuild             # regrade + rewrite latest.json, no scraping

Data (outside ~/Desktop so launchd can run it): $NBA_PREDICTIONS_DATA, default ~/MomentoArchive/predictions/data
    picks.jsonl        every capture, append-only (the history the benchmarks come from)
    games/<date>.json  the ESPN slate with finals and the DraftKings close
    runs.jsonl         one line per run: per-source status, counts, errors
    raw/<date>/<run>/  every fetched page, gzipped (parsers can be re-run offline)
    latest.json        what the desk's Predictions page reads
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
import traceback
import uuid
from dataclasses import asdict

from . import core, grade, lines
from .articles.common import parse_time
from .sources import load

RECENT_DAYS = 14       # past slates the page can page back through
REFRESH_DAYS = 7       # past slates re-fetched each run so late finals are picked up


def _today() -> dt.date:
    """The owner's day (Pacific): at 9 PM PT the evening's games are still "today" though ET has rolled over."""
    return dt.datetime.now(core.PT).date()


def _games_path(d: dt.date):
    return core.DATA / "games" / f"{d.isoformat()}.json"


def _save_games(d: dt.date, games: list[core.Game]):
    p = _games_path(d)
    old = {}
    if p.exists():
        old = {g["event_id"]: g for g in json.loads(p.read_text())}
    rows = []
    for g in games:
        r = asdict(g)
        if not r["close"] and old.get(g.event_id, {}).get("close"):
            r["close"] = old[g.event_id]["close"]   # keep the close once seen
        rows.append(r)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rows, indent=1))


def _append(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as fh:
        for r in rows:
            fh.write(json.dumps(r, separators=(",", ":")) + "\n")


def _read_jsonl(path):
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def scrape(dates: list[dt.date], only: set[str] | None, run_id: str) -> dict:
    mods = [m for m in load() if not only or m.SOURCE in only]
    report = {"run_id": run_id, "started": core.now_utc().isoformat(timespec="seconds"), "dates": [], "sources": []}
    for d in dates:
        f = core.Fetcher(d, run_id)
        games = core.slate(f, d)
        report["dates"].append({"date": d.isoformat(), "games": len(games)})
        if not games:
            _save_games(d, games)
            continue
        for m in mods:
            t0 = time.monotonic()
            st = {"source": m.SOURCE, "name": getattr(m, "NAME", m.SOURCE), "date": d.isoformat()}
            try:
                ps = m.fetch(f, d, games)
                ps = [p for p in ps if p["event_id"] in {g.event_id for g in games}]
                _append(core.DATA / "picks.jsonl", [{**p, "run_id": run_id} for p in ps])
                st.update(ok=True, picks=len(ps), authors=len({p["author"] for p in ps}),
                          games=len({p["event_id"] for p in ps}))
            except Exception as e:  # noqa: BLE001 - one broken site must not stop the run
                st.update(ok=False, picks=0, error=f"{type(e).__name__}: {e}"[:300],
                          trace=traceback.format_exc(limit=3)[-800:])
            st["ms"] = int((time.monotonic() - t0) * 1000)
            report["sources"].append(st)
            print(f"  {d} {m.SOURCE:14s} {'ok ' if st['ok'] else 'ERR'} {st['picks']:4d} picks"
                  f"{'' if st['ok'] else '  ' + st['error']}", flush=True)
        _save_games(d, games)   # after the sources: espn fills the DraftKings close into the games
    report["finished"] = core.now_utc().isoformat(timespec="seconds")
    _append(core.DATA / "runs.jsonl", [report])
    return report


def refresh_finals(dates: list[dt.date], run_id: str):
    """Re-pull past slates (finals arrive after the evening run) and their closing line."""
    from .sources import espn
    for d in dates:
        f = core.Fetcher(d, run_id)
        try:
            games = core.slate(f, d)
            if games and any(g.final for g in games):
                espn.fetch(f, d, [g for g in games if g.final])   # fills g.close only; picks discarded
            _save_games(d, games)
        except Exception as e:  # noqa: BLE001
            print(f"  refresh {d}: {e}", file=sys.stderr)


def rebuild(today: dt.date) -> dict:
    picks = _read_jsonl(core.DATA / "picks.jsonl")
    games = {}
    for p in sorted((core.DATA / "games").glob("*.json")):
        for g in json.loads(p.read_text()):
            games[g["event_id"]] = g
    rows = grade.graded(picks, games)
    bench = grade.benchmarks(rows)
    skill = grade.skill_lookup(bench)
    by_game: dict[str, list] = {}
    for r in rows:
        by_game.setdefault(r["event_id"], []).append(r)
    lo = (today - dt.timedelta(days=RECENT_DAYS)).isoformat()
    hi = (today + dt.timedelta(days=1)).isoformat()
    out_games = []
    for g in sorted(games.values(), key=lambda g: g["tip"]):
        if not (lo <= g["game_date"] <= hi):
            continue
        ps = by_game.get(g["event_id"], [])   # every game in the window, picks or not: the page pages through dates
        for p in ps:
            b = skill.get((p["source"], p["author"], p["market"]))
            p["skill"] = b
        out_games.append({**g, "picks": sorted(ps, key=lambda p: (p["market"], p["kind"], p["source"], p["author"])),
                          "consensus": grade.consensus(ps, skill)})
    runs = _read_jsonl(core.DATA / "runs.jsonl")
    last_status = {}
    for r in runs:
        for s in r.get("sources", []):
            last_status[s["source"]] = {**s, "run": r["run_id"], "at": r.get("finished")}
    latest = {
        "generated": core.now_utc().isoformat(timespec="seconds"),
        "today": today.isoformat(),
        "n_picks": len(picks),
        "n_graded": sum(r["result"] is not None for r in rows),
        "games": out_games,
        "benchmarks": bench,
        "sources": sorted(last_status.values(), key=lambda s: s["source"]),
        "last_run": runs[-1]["finished"] if runs else None,
        "prior": grade.PRIOR,
    }
    latest["articles"], latest["article_sites"] = articles_view({g["event_id"] for g in out_games})
    (core.DATA / "benchmarks.json").write_text(json.dumps(bench, indent=1))
    with core.latest_lock():
        latest["lines"] = lines.load_latest()   # the 30-second poller's summary (it also merges itself in)
        core.write_latest(latest)
    return latest


def articles_view(event_ids: set[str]) -> tuple[list[dict], list[dict]]:
    """Latest capture per (article URL, game) for the games on the page, newest first; last status per site."""
    best = {}
    for a in _read_jsonl(core.DATA / "articles.jsonl"):
        if a.get("event_id") in event_ids:
            best[(a["url"], a["event_id"])] = a
    def when(a):   # sort on real time: the stored strings mix zones (older captures) and so do not sort as text
        d = parse_time(a.get("published")) or parse_time(a["captured_at"])
        return d.timestamp() if d else 0
    arts = sorted(best.values(), key=when, reverse=True)
    last = {}
    for s in _read_jsonl(core.DATA / "article_runs.jsonl"):
        last[s["site"]] = s
    return arts, sorted(last.values(), key=lambda s: s["site"])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="one ET slate date YYYY-MM-DD (default: today and tomorrow)")
    ap.add_argument("--days-ahead", type=int, default=1)
    ap.add_argument("--only", help="comma-separated source ids")
    ap.add_argument("--rebuild", action="store_true", help="no scraping: regrade and rewrite latest.json")
    a = ap.parse_args(argv)
    core.DATA.mkdir(parents=True, exist_ok=True)
    today = _today()
    run_id = dt.datetime.now(core.ET).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    if not a.rebuild:
        dates = ([dt.date.fromisoformat(a.date)] if a.date else
                 [today + dt.timedelta(days=i) for i in range(a.days_ahead + 1)])
        print(f"run {run_id}: scraping {', '.join(map(str, dates))} -> {core.DATA}", flush=True)
        if a.only and not lines.online():
            print(f"run {run_id}: offline, nothing scraped", flush=True)   # the next run (30 min / on wake) catches up
            return
        scrape(dates, set(a.only.split(",")) if a.only else None, run_id)
        if not a.only:     # a partial run (the 30-minute article job) leaves the 7-day finals refresh to the daily run
            refresh_finals([today - dt.timedelta(days=i) for i in range(1, REFRESH_DAYS + 1)
                            if (today - dt.timedelta(days=i)) not in dates], run_id)
    latest = rebuild(today)
    print(f"latest.json: {len(latest['games'])} games, {latest['n_picks']} captures, {latest['n_graded']} graded, "
          f"{len(latest['benchmarks'])} author-markets")


if __name__ == "__main__":
    main()
