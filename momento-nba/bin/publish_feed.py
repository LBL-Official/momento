#!/usr/bin/env python3
"""Publish the slate feed JSON files atomically to a target dir and write feed_manifest.json.

  python3 bin/publish_feed.py --target /srv/feed/nba [--src web] [--include extra.json ...]

Each file is copied to a temp name in the target dir then os.replace()d, so readers never see
partial JSON. Files that do not parse as JSON are skipped (reported), never published.
The manifest is written last: {generated_utc, files:{name:{sha256,bytes,mtime}}} (mtime = source mtime, UTC ISO).

PRIVATE vs PUBLIC: this publisher copies the PRIVATE feed (includes Kalshi quotes, Pinnacle values, signals, drift) as-is;
serve it only to the private page / trusted hosts. Anything public must be a SEPARATE directory produced by
  python3 bin/public_feed_filter.py --in <private feed dir> --out <public feed dir>
(forecasts only: drops every Kalshi/Pinnacle-derived field, omits kalshi_data.json and drift_families.json, scans its own
output, writes its own feed_manifest.json with public_mode:true). The V1 feed-sync writes /var/lib/momento-v1/feed-public/.
No written Kalshi authorization exists and Pinnacle is sportsbook-terms data: whether any of it may be shown publicly is an
OWNER decision (D-OWNER-2026-10-29); until then public = forecasts only.
Optional sync to S3-style storage is documented only (not run), e.g.:
  aws s3 sync /srv/feed/nba s3://BUCKET/nba --cache-control no-store --exclude '*' --include '*.json'
Cron/systemd: run every 5-10 s after the builders (or `--loop 5`). Stdlib only, no network.
"""
import argparse, hashlib, json, os, sys, tempfile, time
from datetime import datetime, timezone
from pathlib import Path

FILES = ["slate_data.json", "live_data.json", "kalshi_data.json", "periods_data.json",
         "periods_calibrated.json", "fresh64_data.json", "fresh64_hz1_data.json",
         "manual_board.json", "ingame_chain.json", "drift_families.json", "decision_coverage.json"]

def atomic_write(dst: Path, data: bytes):
    fd, tmp = tempfile.mkstemp(dir=dst.parent, prefix="." + dst.name + ".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
    except BaseException:
        if os.path.exists(tmp): os.unlink(tmp)
        raise

def publish(src: Path, target: Path, names):
    target.mkdir(parents=True, exist_ok=True)
    files, skipped = {}, []
    for n in names:
        p = src / n
        if not p.is_file(): skipped.append((n, "missing")); continue
        b = p.read_bytes()
        try: json.loads(b)
        except Exception as e: skipped.append((n, "invalid json: %s" % e)); continue
        atomic_write(target / n, b)
        files[n] = {"sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b),
                    "mtime": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat()}
    man = {"generated_utc": datetime.now(timezone.utc).isoformat(), "files": files}
    atomic_write(target / "feed_manifest.json", json.dumps(man, indent=1).encode())
    return files, skipped

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(Path(__file__).resolve().parents[1] / "web"))
    ap.add_argument("--target", required=True)
    ap.add_argument("--include", nargs="*", default=[])
    ap.add_argument("--loop", type=float, default=0, help="repeat every N seconds")
    a = ap.parse_args()
    while True:
        files, skipped = publish(Path(a.src), Path(a.target), FILES + a.include)
        print("published %d files, skipped %s" % (len(files), skipped), flush=True)
        if not a.loop: break
        time.sleep(a.loop)

if __name__ == "__main__":
    main()
