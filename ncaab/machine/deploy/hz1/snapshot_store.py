#!/usr/bin/env python3
"""Atomic local snapshot of the STRYKE-NCAAB store: copy SRC -> DST only when the source is quiescent and the copy opens read-only with sane contents.
Quiescent = no writer holds SRC's .writer.lock (flock non-blocking probe, released at once) AND size+mtime are identical before and after the copy AND the DuckDB copy
opens read-only with tables/games. Otherwise the current snapshot is kept and exit code 2 (the timer retries). Idempotent: unchanged source -> exit 0 'unchanged'.
  snapshot_store.py [--src F] [--dst-dir D] [--wait-s N]"""
import argparse, fcntl, json, os, shutil, sys, time  # noqa: E401
from pathlib import Path


def lock_free(src: Path) -> bool:
    lock = src.parent / ".writer.lock"
    if not lock.exists():
        return True
    fd = os.open(lock, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)      # shared probe: fails only while a writer holds LOCK_EX; released immediately
        fcntl.flock(fd, fcntl.LOCK_UN)
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(fd)


def check(path: Path) -> dict:
    import duckdb
    c = duckdb.connect(str(path), read_only=True)
    try:
        t = {r[0] for r in c.execute("select table_name from information_schema.tables").fetchall()}
        need = {"games", "plays", "team_game", "player_game", "teams", "availability_signals"}
        if not need <= t:
            raise RuntimeError(f"missing tables {sorted(need - t)}")
        n, mx = c.execute("select count(*), max(date_et) from games where season='2026-27'").fetchone()
        if not n:
            raise RuntimeError("no 2026-27 games")
        return {"games": n, "max_date_et": str(mx), "completed": c.execute("select count(*) from games where season='2026-27' and completed").fetchone()[0]}
    finally:
        c.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="/var/lib/momento/ncaab/stryke/db/ncaab_stryke.duckdb")
    ap.add_argument("--dst-dir", default="/var/lib/momento/ncaab/machine/stryke-snapshot/db")
    ap.add_argument("--wait-s", type=int, default=900)
    a = ap.parse_args(argv)
    src, dstd = Path(a.src), Path(a.dst_dir)
    dstd.mkdir(parents=True, exist_ok=True)
    dst, meta = dstd / "ncaab_stryke.duckdb", dstd / "snapshot.json"
    t_end = time.time() + a.wait_s
    while not lock_free(src):
        if time.time() > t_end:
            print(json.dumps({"status": "busy", "reason": "writer holds the source lock"})); return 2
        time.sleep(15)
    st0 = src.stat()
    prev = json.loads(meta.read_text()) if meta.exists() else {}
    if prev.get("src_size") == st0.st_size and prev.get("src_mtime") == st0.st_mtime_ns and dst.exists():
        print(json.dumps({"status": "unchanged", **prev})); return 0
    tmp = dstd / f".part.{os.getpid()}"
    try:
        shutil.copyfile(src, tmp)
        st1 = src.stat()
        if (st1.st_size, st1.st_mtime_ns) != (st0.st_size, st0.st_mtime_ns) or not lock_free(src) or tmp.stat().st_size != st0.st_size:
            print(json.dumps({"status": "retry", "reason": "source changed or writer started during the copy"})); return 2
        info = check(tmp)
        if dst.exists():
            old = check(dst)
            if (info["max_date_et"], info["completed"]) < (old["max_date_et"], old["completed"]):
                print(json.dumps({"status": "kept", "reason": "new copy older than current snapshot", "new": info, "old": old})); return 2
        with open(tmp, "rb") as fh:
            os.fsync(fh.fileno())
        os.replace(tmp, dst)
        out = {"status": "snapshotted", "src_size": st0.st_size, "src_mtime": st0.st_mtime_ns, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **info}
        meta.write_text(json.dumps(out))
        print(json.dumps(out)); return 0
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"status": "failed", "reason": str(e)[:300], "kept_current": dst.exists()})); return 1
    finally:
        if tmp.exists():
            tmp.unlink()


if __name__ == "__main__":
    sys.exit(main())
