"""Daily read-only refresh of the STRYKE-NCAAB store on this Mac from momento-hz-1 (authoritative: /var/lib/momento/ncaab/stryke/db/ncaab_stryke.duckdb).

Rules: Hetzner only (never AWS/S3); read-only on the server (stat + scp download, no command that writes there); the local file is replaced ATOMICALLY: download to a temp
file in the same directory, check the remote file did not change (size + mtime) during the copy, open the copy read-only with DuckDB and run sanity queries
(tables exist, games count, latest date, not older than the current file), fsync, then os.replace. A failed check keeps the current store and returns a reason.
Readers (supervisor, shadow) open the store per call with read_only=True and never hold it open, so a replace is safe. Local layout = ncaab/stryke/config.db_path:
<NCAAB_STRYKE_DATA>/db/ncaab_stryke.duckdb. The nightly server build runs 14:40 UTC (evening sweeps 01:10 / 03:40 / 05:50 UTC); refresh after 15:00 UTC.
Env: NCAAB_REFRESH_SSH_KEY (default ~/.ssh/momento_hetzner), NCAAB_REFRESH_HOST (default root@116.203.95.242), NCAAB_REFRESH_REMOTE (default the path above).
CLI: python -m ncaab_machine.store_refresh [--dest DIR] [--force]"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HOST = os.environ.get("NCAAB_REFRESH_HOST", "root@116.203.95.242")
KEY = os.environ.get("NCAAB_REFRESH_SSH_KEY", str(Path.home() / ".ssh" / "momento_hetzner"))
REMOTE = os.environ.get("NCAAB_REFRESH_REMOTE", "/var/lib/momento/ncaab/stryke/db/ncaab_stryke.duckdb")
SSH = ["ssh", "-i", KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "StrictHostKeyChecking=yes"]


def _remote_stat() -> tuple[int, int]:
    r = subprocess.run(SSH + [HOST, f"stat -c '%s %Y' {REMOTE}"], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"remote stat failed: {r.stderr.strip()[:200]}")
    a, b = r.stdout.split()
    return int(a), int(b)


def _check(path: Path) -> dict:
    import duckdb
    con = duckdb.connect(str(path), read_only=True)
    try:
        t = {r[0] for r in con.execute("select table_name from information_schema.tables").fetchall()}
        need = {"games", "plays", "team_game", "player_game", "teams", "availability_signals"}
        if not need <= t:
            raise RuntimeError(f"missing tables {sorted(need - t)}")
        n, mx = con.execute("select count(*), max(date_et) from games where season='2026-27'").fetchone()
        done = con.execute("select count(*) from games where season='2026-27' and completed").fetchone()[0]
        if not n or not mx:
            raise RuntimeError("no 2026-27 games")
        return {"games_2026_27": n, "completed": done, "max_date_et": str(mx)}
    finally:
        con.close()


def refresh(dest_root: Path | None = None, force: bool = False) -> dict:
    root = Path(dest_root or os.environ.get("NCAAB_STRYKE_DATA") or Path.home() / "MomentoArchive" / "ncaab" / "stryke")
    db = root / "db" / "ncaab_stryke.duckdb"
    db.parent.mkdir(parents=True, exist_ok=True)
    out = {"dest": str(db), "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    size0, mt0 = _remote_stat()
    meta = db.with_suffix(".refresh.json")
    prev = json.loads(meta.read_text()) if meta.exists() else {}
    if not force and prev.get("remote_mtime") == mt0 and prev.get("remote_size") == size0 and db.exists():
        return out | {"status": "unchanged", "remote_mtime": mt0}
    tmp = db.parent / f".ncaab_stryke.duckdb.part.{os.getpid()}"
    try:
        r = subprocess.run(["scp", "-q", "-i", KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", f"{HOST}:{REMOTE}", str(tmp)], capture_output=True, text=True, timeout=1800)
        if r.returncode != 0:
            raise RuntimeError(f"scp failed: {r.stderr.strip()[:200]}")
        size1, mt1 = _remote_stat()
        if (size1, mt1) != (size0, mt0) or tmp.stat().st_size != size0:
            raise RuntimeError("remote file changed during the copy (writer active): kept the current store")
        info = _check(tmp)
        if db.exists():
            old = _check(db)
            if info["max_date_et"] < old["max_date_et"] or info["completed"] < old["completed"]:
                raise RuntimeError(f"downloaded store is older than the current one ({info} vs {old})")
        with open(tmp, "rb") as fh:
            os.fsync(fh.fileno())
        os.replace(tmp, db)
        meta.write_text(json.dumps({"remote_mtime": mt1, "remote_size": size1, "refreshed_at": out["at"], **info}))
        return out | {"status": "refreshed", "remote_mtime": mt1, "bytes": size1, **info}
    except Exception as e:  # noqa: BLE001
        return out | {"status": "failed", "reason": str(e)[:300], "kept_current": db.exists()}
    finally:
        if tmp.exists():
            tmp.unlink()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ncaab_machine.store_refresh")
    ap.add_argument("--dest", default=None)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    r = refresh(Path(a.dest) if a.dest else None, a.force)
    print(json.dumps(r))
    return 0 if r["status"] != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
