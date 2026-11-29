#!/usr/bin/env python3
"""Read-only: web/fresh64_hz1_data.json from the hz-1 SHADOW copy ~/MomentoArchive/machine-cellrun-fresh64-hz1/slate.json (synced by another chat every 30 s).
Same compact shape as fresh64_data.py (reuses its build()). Shadow run, not the release. If the source is missing/unreadable the output is {"available": false, ...}; nothing is invented."""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fresh64_data
SRC = os.path.expanduser("~/MomentoArchive/machine-cellrun-fresh64-hz1/slate.json")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "fresh64_hz1_data.json")

def make(src=SRC):
    try:
        out = fresh64_data.build(src)
    except (OSError, ValueError) as e:
        return {"available": False, "reason": f"{os.path.basename(os.path.dirname(src))}/slate.json {type(e).__name__}", "games": {}}
    out["available"] = True
    out["source_mtime_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(os.path.getmtime(src)))
    out["label"] = "hz-1 SHADOW run (read-only copy); not the release"
    return out

if __name__ == "__main__":
    out = make(); tmp = OUT + ".tmp"; json.dump(out, open(tmp, "w"), separators=(",", ":")); os.replace(tmp, OUT)
    print("fresh64_hz1:", "available" if out["available"] else "NOT available (" + out["reason"] + ")", len(out["games"]), "games")
