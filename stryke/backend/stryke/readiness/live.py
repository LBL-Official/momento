"""Live 2026-27 readiness audit (mandate section 16) and latency / staleness tracking.

Capabilities are checked against the code and the archived observations, never assumed: for each required live
input the adapter that provides it is named, with its evidence (rows archived with receipt time) or the gap. Latency
is measured from the feed's own event wallclock (timeActual) to the archive receipt time of the response that first
carried the event (live_pbp_archive), per archived game; staleness = seconds since the last successful archive
response of a live game. The 2026-27 regular season has no completed validation games yet (it starts 2026-10-20);
functional checks run on preseason / historical fixtures with the competition type kept separate."""
from __future__ import annotations

import datetime as dt
import gzip
import json

from .. import config
from ..availability import store as AS
from ..store import db

OUT = config.STATE / "readiness"
LIVE_VERSION = "live-readiness-1.0.0"
REQUIRED = [
    ("pregame NBA injury reports", "availability.injury_reports (official PDFs, slot publication time; live poll = receipt time Tier A)", "injury_report_files"),
    ("roster updates", "availability.snapshot.prior_roster + live box-score roster (live_box_snapshots status/dnp fields are ARCHIVED, never read as pregame knowledge)", "live_box_snapshots"),
    ("starting lineup announcements", "lineup.news (research/nba_news feed: NBA.com / RotoWire confirmed + expected starters, attributed) — not archived with receipt time", None),
    ("live PBP", "live.archive.archive_once → live_pbp_archive (gzip response + receipt time)", "live_pbp_archive"),
    ("live box-score snapshots", "live.archive.archive_once → live_box_snapshots (per-player rows + receipt time)", "live_box_snapshots"),
    ("player on-court reconstruction", "reconstruct.game.build on the archived actions (same engine as historical)", "live_pbp_archive"),
    ("in-game injury information", "live box notPlayingReason / status changes between snapshots (archived); no in-game injury feed", "live_box_snapshots"),
    ("live player foul counts", "events period-1 fouls from the archived PBP (availability.snapshot.q1_state)", "live_pbp_archive"),
    ("source corrections", "archive keeps every response; corrections surface as content_hash changes between archives of the same game", "live_pbp_archive"),
    ("exact information receipt times", "received_at on every archived response / row", "live_pbp_archive"),
    ("live Q1-ending feature snapshots", "live.archive.freeze_q1 → availability.snapshot + rotation.training.forecast_game + q2.context (same builders)", "rotation_forecasts_asof"),
    ("snapshot versioning", "snapshot_id / context_id hashes, feature + model versions in replay_manifests / q2 context metadata", "replay_manifests"),
    ("replay of captured observations", "rotation.parity.recorded_event_set + snapshot_from_stream over live_pbp_archive", "live_pbp_archive"),
]


def _latency_rows(limit_games: int = 20) -> list[dict]:
    rows = AS.q("SELECT gid, received_at, raw_path, n_actions, last_time_actual, period, clock FROM live_pbp_archive ORDER BY received_at")
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(r["gid"], []).append(r)
    out = []
    for gid, rs in list(by.items())[-limit_games:]:
        seen: dict[int, dt.datetime] = {}; lat = []
        for r in rs:
            try:
                acts = json.loads(gzip.open(r["raw_path"]).read())["game"]["actions"]
            except Exception:  # noqa: BLE001
                continue
            rx = r["received_at"]
            for a in acts:
                n = int(a.get("actionNumber", 0))
                if n in seen:
                    continue
                seen[n] = rx
                ta = a.get("timeActual")
                if ta:
                    try:
                        t = dt.datetime.fromisoformat(ta.replace("Z", "+00:00"))
                        lat.append((rx - t).total_seconds())
                    except ValueError:
                        pass
        gaps = [(rs[i + 1]["received_at"] - rs[i]["received_at"]).total_seconds() for i in range(len(rs) - 1)]
        out.append({"gid": gid, "responses": len(rs), "first_rx": rs[0]["received_at"].isoformat(), "last_rx": rs[-1]["received_at"].isoformat(), "max_period": max((r["period"] or 0) for r in rs),
                    "latency_s": {"n": len(lat), "median": float(sorted(lat)[len(lat) // 2]) if lat else None, "p90": float(sorted(lat)[int(len(lat) * 0.9)]) if lat else None, "max": max(lat) if lat else None},
                    "poll_gap_s": {"median": float(sorted(gaps)[len(gaps) // 2]) if gaps else None, "max": max(gaps) if gaps else None, "stale_gaps_gt_120s": sum(1 for g in gaps if g > 120)}})
    return out


def audit(persist: bool = True) -> dict:
    AS.ensure()
    counts = {t: db.q(f"SELECT count(*) n FROM {t}")[0]["n"] for t in ("injury_report_files", "live_box_snapshots", "live_pbp_archive", "rotation_forecasts_asof", "replay_manifests")}
    caps = []
    for name, adapter, table in REQUIRED:
        n = counts.get(table) if table else None
        status = "VERIFIED" if (table and n) else ("IMPLEMENTED_UNEXERCISED" if table else "PARTIAL")
        caps.append({"input": name, "adapter": adapter, "evidence_table": table, "archived_rows": n, "status": status})
    lat = _latency_rows()
    last_rx = AS.q("SELECT max(received_at) t FROM live_pbp_archive")[0]["t"]
    now = dt.datetime.now(dt.timezone.utc)
    stale_s = (now - last_rx).total_seconds() if last_rx else None
    sched = db.q("SELECT season, stype, count(*) n, min(date) d0, max(date) d1 FROM games WHERE season = '2026-27' GROUP BY 1, 2")
    frozen = AS.q("SELECT count(*) n, max(created_at) t FROM rotation_forecasts_asof WHERE tier = 'A'")[0]
    from ..sources import status as src
    try:
        probe = src.probe()
    except Exception as e:  # noqa: BLE001
        probe = {"error": f"{type(e).__name__}: {e}"}
    reg_start = "2026-10-20"
    res = {"version": LIVE_VERSION, "checked_at": now.isoformat(timespec="seconds"), "capabilities": caps, "archive_counts": counts,
           "latency": {"games": lat, "note": "feed timeActual → first archive receipt; includes the mirror's own publication delay"}, "staleness": {"last_archive_rx": last_rx.isoformat() if last_rx else None, "seconds_since_last_rx": stale_s, "live_games_now": None},
           "tier_a_snapshots": {"n": frozen["n"], "last": frozen["t"].isoformat() if frozen["t"] else None}, "season_2026_27": {"stored": sched, "regular_season_starts": reg_start, "regular_season_validation_games": 0, "note": "no 2026-27 regular-season game exists yet; preseason games are stored under stype=preseason and never pooled with regular evidence"},
           "sources": probe, "degraded_states": ["stale feed > 120 s between polls → snapshot carries 'stale_feed' limitation", "missing box response → availability from PBP + priors only (Tier C)", "no injury report before tip → Tier C", "cutoff cannot be placed (no wallclock) → unsupported, never guessed"],
           "verdict": "READY WITH DOCUMENTED LIMITATIONS" if counts["live_pbp_archive"] else "NOT READY: no live observation has been archived with a receipt time yet (run POST /api/live/archive/start on a game night; preseason fixtures count functionally, not as validation)"}
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "live_readiness.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def latest() -> dict | None:
    p = OUT / "live_readiness.json"
    return json.loads(p.read_text()) if p.exists() else None
