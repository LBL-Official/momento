"""Dataset manifest: every tape segment used (name, bytes, record range, wall range) and SHA-256 of the derived tables.
Usage: python -m lgm.manifest -> artifacts/dataset_manifest.json"""

import hashlib
import json
from pathlib import Path

from . import DATA, S3_ROOT, V1


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest()


def main():
    segs = []
    for j in sorted((DATA / "extract" / "kalshi").glob("*/seg_*.json")):
        m = json.loads(j.read_text())
        src = Path(m["segment"])
        segs.append({"day": src.parent.name, "segment": src.name, "bytes": src.stat().st_size,
                     "first_rec_idx": m["first_rec_idx"], "last_rec_idx": m["last_rec_idx"],
                     "first_wall_ns": m["first_wall_ns"], "last_wall_ns": m["last_wall_ns"], "n_rec": m["n_rec"],
                     "n_kept": m["n_kept"], "seq_anomalies": len(m["anoms"])})
    nba = sorted(str(p.relative_to(DATA / "tape")) for p in (DATA / "tape" / "nba").glob("*/seg_*.mkt"))
    derived = {p.name: {"bytes": p.stat().st_size, "sha256": sha(p)} for p in sorted((DATA / "derived").glob("*.parquet"))}
    out = {"source": f"{S3_ROOT}/tape/{{kalshi,nba}}/<day>/", "kalshi_segments": segs, "nba_segments": nba,
           "derived": derived, "split": json.loads((V1 / "config" / "split_v1.json").read_text())}
    (V1 / "artifacts" / "dataset_manifest.json").write_text(json.dumps(out, indent=1))
    print(len(segs), "kalshi segments,", len(nba), "nba segments,", len(derived), "derived tables")


if __name__ == "__main__":
    main()
