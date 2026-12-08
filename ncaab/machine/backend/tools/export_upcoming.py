"""Export the runtime's stored pregame forecasts of UPCOMING (and in-progress / just-finished) games for the site/publisher: one JSON per game + an index.
Read-only on the runtime data dir (sqlite opened mode=ro, gz forecast files read). Writes atomically into <out>/upcoming/ (schema ncaab-site-upcoming/1.0).
  python tools/export_upcoming.py --data /var/lib/momento/ncaab/machine/runtime --store /var/lib/momento/ncaab/machine/stryke-snapshot --out /var/lib/momento/ncaab/machine/export/site/v1 [--since-h 12]
Per game: every model M1..M8 with status ok (latest published forecast + its history of reruns) or the reason it has none (blocked / unavailable / skipped / error / not_run),
the market snapshot known from the shadow log, the availability fingerprint and cutoffs. Nothing is imputed."""
from __future__ import annotations

import argparse, datetime as dt, gzip, json, os, sqlite3, sys, tempfile  # noqa: E401
from pathlib import Path

MODELS = [f"M{i}" for i in range(1, 9)]


def _w(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp.")
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, default=str)
    os.replace(tmp, path)


def build(data: Path, store: Path | None, out: Path, since_h: float = 12.0, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    c = sqlite3.connect(f"file:{data / 'supervisor.sqlite'}?mode=ro", uri=True, timeout=30)
    c.row_factory = sqlite3.Row
    since = (now - dt.timedelta(hours=since_h)).isoformat(timespec="seconds")
    trig = {r["gid"]: dict(r) for r in c.execute("SELECT gid, home, away, tip, game_date_et, neutral, venue_state FROM triggers WHERE tip >= ? GROUP BY gid", [since])}
    names = {}
    if store and (store / "db" / "ncaab_stryke.duckdb").exists():
        import duckdb
        con = duckdb.connect(str(store / "db" / "ncaab_stryke.duckdb"), read_only=True)
        try:
            names = {str(r[0]): {"name": r[1], "short": r[2]} for r in con.execute("SELECT team_id, display_name, short_name FROM teams WHERE season = '2026-27'").fetchall()}
        finally:
            con.close()
    mk = {}
    mf = data / "shadow" / "market.jsonl"
    if mf.exists():
        for line in mf.read_text().splitlines():
            r = json.loads(line)
            mk.setdefault(r["gid"], {})[r["source"]] = r
    index = []
    for gid, g in sorted(trig.items(), key=lambda kv: kv[1]["tip"]):
        fcs = [dict(r) for r in c.execute("SELECT * FROM forecasts WHERE gid=? ORDER BY model_id, seq", [gid]).fetchall()]
        st = {}
        for r in c.execute("SELECT m.model_id, m.status, m.detail, m.updated_at FROM model_status m JOIN triggers t ON t.trigger_id=m.trigger_id WHERE t.gid=? ORDER BY m.updated_at", [gid]):
            st[r["model_id"]] = {"status": r["status"], "reason": r["detail"], "at": r["updated_at"]}
        models = {}
        for m in MODELS:
            rows = [f for f in fcs if f["model_id"] == m]
            if rows:
                pub = rows[-1]
                doc = json.loads(gzip.decompress(Path(pub["path"]).read_bytes()))
                models[m] = {"status": "ok", "model_version": pub["model_version"], "p_home": pub["p_home"], "margin": doc.get("margin"), "total": doc.get("total"), "p_ot": doc.get("p_ot"),
                             "extras": {k: doc.get("extras", {}).get(k) for k in ("history_tier", "derived_fields", "pace") if doc.get("extras")},
                             "received_at": pub["received_at"], "cutoff": pub["cutoff"], "classification": pub["classification"], "trigger_kind": pub["kind"], "n_forecasts": len(rows),
                             "history": [{"received_at": r["received_at"], "cutoff": r["cutoff"], "p_home": r["p_home"], "kind": r["kind"]} for r in rows]}
            elif m == "M1":
                # M1 runs in the supervisor core path; a missing row means not run yet / blocked
                r = c.execute("SELECT status, last_error FROM triggers WHERE gid=? ORDER BY due_at DESC LIMIT 1", [gid]).fetchone()
                models[m] = {"status": (r["status"] if r else "not_run"), "reason": (r["last_error"] if r else None)}
            else:
                models[m] = st.get(m) or {"status": "not_run", "reason": "no forecast attempt recorded yet (trigger not due or not processed)"}
        tip = dt.datetime.fromisoformat(g["tip"])
        doc = {"schema": "ncaab-site-upcoming/1.0", "generated": now.isoformat(timespec="seconds"),
               "game": {"gid": gid, "tip_utc": g["tip"], "date_et": g["game_date_et"], "neutral": bool(g["neutral"]), "venue_state": g["venue_state"],
                        "home": {"id": g["home"], **names.get(g["home"], {})}, "away": {"id": g["away"], **names.get(g["away"], {})},
                        "phase": "upcoming" if tip > now else "tipped"},
               "forecasts": models, "n_models_ok": sum(1 for v in models.values() if v["status"] == "ok"),
               "market": {s: {k: r.get(k) for k in ("p_home", "home_bid", "home_ask", "captured_at_ns", "ticker")} for s, r in mk.get(gid, {}).items()} or None,
               "basis": "pregame forecasts stored by the runtime with receipt time (recorded); cutoff = min(now, tip); classification experimental (no college live readiness)"}
        _w(out / "upcoming" / f"{gid}.json", doc)
        index.append({"gid": gid, "tip_utc": g["tip"], "home": doc["game"]["home"], "away": doc["game"]["away"], "n_models_ok": doc["n_models_ok"],
                      "models": {m: v["status"] for m, v in models.items()}, "file": f"upcoming/{gid}.json"})
    _w(out / "upcoming_index.json", {"schema": "ncaab-site-upcoming-index/1.0", "generated": now.isoformat(timespec="seconds"), "n_games": len(index), "games": index})
    return {"games": len(index), "with_all_8": sum(1 for g in index if g["n_models_ok"] == 8), "models_ok_total": sum(g["n_models_ok"] for g in index)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--store")
    ap.add_argument("--out", required=True)
    ap.add_argument("--since-h", type=float, default=12.0)
    a = ap.parse_args(argv)
    print(json.dumps(build(Path(a.data), Path(a.store) if a.store else None, Path(a.out), a.since_h)))


if __name__ == "__main__":
    main()
