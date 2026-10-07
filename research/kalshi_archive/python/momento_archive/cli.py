"""``momento-data``: operator CLI for the Kalshi microstructure archive.

    momento-data archive status [--json]
    momento-data archive install-runtime [--no-build] [--allow-network]
    momento-data archive install-launchd [--apply] [--agent-only]
    momento-data archive uninstall-launchd [--apply]
    momento-data archive launchd-status
    momento-data archive discover-once
    momento-data archive run-jobs [--no-backfill] [--force]
    momento-data archive missing | storage | replay --game K | validate --game K
    momento-data nba backfill [--season 2026-27] [--date D] [--days N] [--force]
    momento-data nba verify [--season 2026-27] [--date D] [--deep]

Research and data retention only. Nothing here submits an order or touches the
production NBA Bot 001. Commands that change the host (``--apply``) are explicit.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import health as H
from . import launchd as L
from . import runtime as R
from .config import load_config


def _layout(args) -> L.Layout:
    lo = L.default_layout()
    if getattr(args, "root", None):
        lo = L.Layout(lo.runtime, Path(args.root).expanduser(), lo.logs, lo.secret)
    return lo


def cmd_status(args) -> int:
    cfg = load_config(root=args.root)
    st = H.collect_status(cfg.archive_root)
    print(json.dumps(st, indent=2, sort_keys=True, default=str) if args.json else H.render_status(st))
    return 0 if st["ARCHIVER_RUNNING"] else 2


def cmd_install_runtime(args) -> int:
    rep = R.install_runtime(_layout(args), build=not args.no_build, allow_network=args.allow_network)
    print(json.dumps(rep, indent=2, default=str))
    return 0


def cmd_install_launchd(args) -> int:
    labels = (L.LABEL_AGENT,) if args.agent_only else L.LABELS
    out = L.install(_layout(args), apply=args.apply, labels=labels,
                    recovery_start=args.recovery_start, subscription_mode=args.subscription_mode)
    print(json.dumps(out, indent=2, default=str))
    if not args.apply:
        print("\nDRY RUN: plists written, nothing loaded. Re-run with --apply to load them.")
    return 0 if all(r["ok"] for r in out["results"]) else 1


def cmd_uninstall_launchd(args) -> int:
    print(json.dumps(L.uninstall(apply=args.apply), indent=2, default=str))
    return 0


def cmd_launchd_status(args) -> int:
    print(json.dumps(L.status(), indent=2))
    return 0


def _cfg_and_games(args):
    from .registry import RegistryStore
    cfg = load_config(root=args.root)
    games = []
    for ds, g in RegistryStore(cfg.root).all_games():
        g = dict(g, schedule_date=g.get("schedule_date") or ds)
        if getattr(args, "date", None) and ds != args.date:
            continue
        if getattr(args, "game", None) and g["game_key"] != args.game:
            continue
        games.append(g)
    return cfg, games


def cmd_run_jobs(args) -> int:
    from . import jobs
    cfg = load_config(root=args.root)
    out = jobs.run_jobs(cfg, do_backfill=not args.no_backfill, force=args.force)
    brief = {k: v for k, v in out.items() if k != "games"}
    brief["games"] = {r["game_key"]: (r.get("classification"), r["steps"].get("manifest"), r["errors"][:1])
                      for r in out.get("games", [])}
    print(json.dumps(brief, indent=2, default=str))
    return 0 if out["status"] in ("OK", "BUSY") else 1


def cmd_nba_backfill(args) -> int:
    """Register history, backfill finished games lacking a WebSocket book, then process them."""
    import time
    from . import backfill as BF
    from . import jobs
    cfg = load_config(root=args.root)
    now = time.time()
    reg = jobs.register_history(cfg, days=args.days, now=now)
    if args.date:
        games = [g for g in jobs.pending_backfill(cfg, now) if g["schedule_date"] == args.date]
        if args.force:
            games = [g for g in _cfg_and_games(args)[1]]
    else:
        games = jobs.pending_backfill(cfg, now)
    fetched = BF.backfill_games(cfg, games, force=args.force) if games else {"fetched": [], "skipped": [], "failed": {}}
    out = jobs.run_jobs(cfg, do_backfill=False, history=False, games=None, force=False)
    print(json.dumps({"registered_days": reg.get("days_written"), "backfill": fetched,
                      "games_processed": len(out.get("games", [])), "status": out["status"]}, indent=2, default=str))
    return 0 if not fetched["failed"] and out["status"] == "OK" else 1


def cmd_nba_verify(args) -> int:
    from . import verify
    cfg = load_config(root=args.root)
    import time
    rep = verify.verify_archive(cfg.root, date=args.date, deep=args.deep,
                                only_finished_before=None if args.include_future else time.time() - 3 * 3600)
    for r in rep["games"]:
        flag = "OK " if r["verified"] else "BAD"
        print(f"{flag} {r['schedule_date']} {r['game_key']:28} {str(r['classification']):26} "
              f"{str(r['book_class']):24} tables={r['tables_checked']} {'; '.join(r['problems'][:2])}")
    print(json.dumps({k: v for k, v in rep.items() if k != "games"}, indent=2))
    return 0 if rep["n_with_problems"] == 0 else 1


def cmd_missing(args) -> int:
    from . import season_index
    cfg = load_config(root=args.root)
    rows = season_index.missing_games(cfg.root)
    for r in rows:
        print(f"{r['schedule_date']} {r['game_key']:28} {r['capture_status']:24} {r['missing_reason']}")
    print(f"{len(rows)} games not COMPLETE")
    return 0


def cmd_storage(args) -> int:
    from . import compact as C
    from . import storage as ST
    cfg, games = _cfg_and_games(args)
    per = []
    for g in games:
        gd = C.game_dir(cfg.root, g)
        if not gd.exists():
            continue
        share = ST.tape_share_for_game(cfg.root, C.game_tickers(g))
        per.append({"game_key": g["game_key"], "sport": g.get("sport"), **ST.game_storage(gd, tape_share_bytes=share)})
    streams = {s: ST.stream_report(cfg.root, s)["total"] for s in ("kalshi", "espn", "rest", "backfill")}
    th = ST.DiskThresholds(cfg.warn_free_gb, cfg.critical_free_gb, cfg.halt_optional_free_gb)
    disk = ST.disk_status(cfg.root, th)
    ws_games = [p["total_bytes"] for p in per if p["tape_compressed_bytes_attributed"] > 0]
    non_ws = [p["table_bytes"] + p["espn_bytes"] + p["derived_bytes"] + p["other_bytes"] for p in per
              if p["tape_compressed_bytes_attributed"] == 0]
    avg = (sum(non_ws) / len(non_ws)) if non_ws else None
    measured_non_ws = {
        "games": len(non_ws), "avg_compacted_bytes_per_game": avg,
        "nba_season_gb_1230_games": (avg * 1230 / ST.GB) if avg else None,
        "scope": "compacted tables only (trades, status, rest_books, venue candles, ESPN state/plays); excludes raw tapes",
        "raw_tape_bytes_measured": {k: v["file_bytes"] for k, v in streams.items()},
    }
    rep = {"per_game": per, "tape_streams": streams, "measured_non_websocket": measured_non_ws,
           "disk": {"free_bytes": disk.free_bytes, "level": disk.level, "halt_optional": disk.halt_optional},
           "projection": ST.project(ws_games, games_per_week=None, games_per_season={"NBA": 1230, "NCAAB": None}),
           "projection_note": ("order-book (WebSocket) bytes are UNMEASURED until a game is captured live; "
                               "no figure is guessed. REST/ESPN/backfill bytes above are measured.")}
    ST.write_report(cfg.root / "index" / "storage_report.json", rep)
    print(json.dumps({k: v for k, v in rep.items() if k != "per_game"}, indent=2, default=str))
    print(f"{len(per)} games with archive data; full per-game table in index/storage_report.json")
    return 0


def cmd_replay(args) -> int:
    from . import compact as C
    cfg, games = _cfg_and_games(args)
    if not games:
        print("no such game in the registry")
        return 2
    res = C.compact_game(cfg.root, games[0], stream=args.stream)
    print(json.dumps({"game_key": res.game_key, "stream": args.stream, "status": res.status,
                      "REPLAY_HASH": res.replay_hash, "tables": {k: v.get("rows") for k, v in res.tables.items()},
                      "errors": res.errors}, indent=2))
    return 0 if not res.errors else 1


def cmd_validate(args) -> int:
    from . import validate as V
    cfg, games = _cfg_and_games(args)
    if not games:
        print("no such game in the registry")
        return 2
    rep = V.validate_game(cfg.root, games[0], replay=True)
    print(json.dumps(rep.to_json(), indent=2))
    return 0 if rep.passed else 1


def cmd_discover_once(args) -> int:
    from . import agent
    cfg = load_config(root=args.root)
    print(json.dumps(agent.discover_once(cfg), indent=2, default=str))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="momento-data", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", help="archive root (default $MOMENTO_ARCHIVE_ROOT or ~/MomentoArchive/2026-27)")
    top = p.add_subparsers(dest="group", required=True)
    arch = top.add_parser("archive").add_subparsers(dest="cmd", required=True)

    s = arch.add_parser("status")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)

    s = arch.add_parser("install-runtime")
    s.add_argument("--no-build", action="store_true")
    s.add_argument("--allow-network", action="store_true",
                   help="permit pip/uv to download dependencies if the offline cache cannot satisfy them")
    s.set_defaults(fn=cmd_install_runtime)

    s = arch.add_parser("install-launchd")
    s.add_argument("--apply", action="store_true", help="actually load the agents with launchctl")
    s.add_argument("--agent-only", action="store_true", help="install only the Python agent (no credential needed)")
    s.add_argument("--recovery-start", default="get_snapshot", choices=["reconnect", "get_snapshot", "resubscribe"])
    s.add_argument("--subscription-mode", default="shared", choices=["shared"],
                   help="per_game exists only for the loopback mock: Kalshi allows one orderbook_delta sid per connection")
    s.set_defaults(fn=cmd_install_launchd)

    s = arch.add_parser("uninstall-launchd")
    s.add_argument("--apply", action="store_true")
    s.set_defaults(fn=cmd_uninstall_launchd)

    s = arch.add_parser("run-jobs")
    s.add_argument("--no-backfill", action="store_true")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_run_jobs)
    arch.add_parser("missing").set_defaults(fn=cmd_missing)
    s = arch.add_parser("storage")
    s.add_argument("--date")
    s.add_argument("--game")
    s.set_defaults(fn=cmd_storage)
    for name, fn in (("replay", cmd_replay), ("validate", cmd_validate)):
        s = arch.add_parser(name)
        s.add_argument("--game", required=True, help="game key / Kalshi event ticker")
        if name == "replay":
            s.add_argument("--stream", default="kalshi", choices=["kalshi", "rest", "backfill"])
        s.set_defaults(fn=fn)

    nba = top.add_parser("nba").add_subparsers(dest="cmd", required=True)
    s = nba.add_parser("backfill")
    s.add_argument("--season", default="2026-27")
    s.add_argument("--date", help="only games of this schedule date (YYYY-MM-DD)")
    s.add_argument("--days", type=int, default=14, help="how far back to register finished games")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_nba_backfill)
    s = nba.add_parser("verify")
    s.add_argument("--season", default="2026-27")
    s.add_argument("--date")
    s.add_argument("--deep", action="store_true", help="also re-run the replay determinism check")
    s.add_argument("--include-future", action="store_true", help="also list games that have not been played yet")
    s.set_defaults(fn=cmd_nba_verify)

    arch.add_parser("launchd-status").set_defaults(fn=cmd_launchd_status)
    arch.add_parser("discover-once").set_defaults(fn=cmd_discover_once)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
