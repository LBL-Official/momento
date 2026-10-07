"""Freeze manifest: SHA-256 of every file that defines the study, recorded BEFORE any prospective outcome is computed.

``FREEZE.sha256`` is the machine record; ``FREEZE.json`` carries the study start timestamp (the clean prospective sample
is exactly the matches whose first book observation is at or after it) and the git HEAD the freeze was cut from.
The git commit that CONTAINS these files cannot contain its own hash, so it is recorded beside them in
``FREEZE_COMMIT.txt`` (written afterwards, excluded from the manifest) and as the git tag ``tennis-first80-85-65-v1-freeze``.

Anything changed after the freeze must be logged in ``CHANGELOG_AFTER_FREEZE.md``; ``verify`` reports every changed file
that the changelog does not name (``unlogged``). A strategy-material change is a NEW version and a NEW prospective sample,
never an edit.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

FROZEN_PATTERNS = (
    "PREREGISTRATION.md", "VENDOR_SOURCE.sha256", "COLLECTOR_SOURCE.sha256",
    "src/tfx/*.py", "src/vendor/momento_archive/*.py", "tests/*.py", "tools/*",
)
EXTRA_FILES = ("../replay_tennis_first80",)                       # the replay command lives beside the study directory
EXCLUDE_PARTS = ("__pycache__", ".pytest_cache", ".DS_Store")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def manifest(study_dir: str | Path) -> dict[str, str]:
    d = Path(study_dir)
    out: dict[str, str] = {}
    for pat in FROZEN_PATTERNS:
        for p in sorted(d.glob(pat)):
            if p.is_file() and not any(x in p.parts for x in EXCLUDE_PARTS):
                out[str(p.relative_to(d))] = _sha(p)
    for rel in EXTRA_FILES:
        p = (d / rel).resolve()
        if p.is_file():
            out[rel] = _sha(p)
    return out


def fill_preregistration(study_dir: str | Path, start_utc: str, parent_head: str | None, params_hash: str) -> bool:
    """Replace the three placeholders in PREREGISTRATION.md with the real values BEFORE the manifest hashes it."""
    p = Path(study_dir) / "PREREGISTRATION.md"
    if not p.exists():
        return False
    t = p.read_text()
    if "{{STUDY_START_UTC}}" not in t:
        return False
    t = (t.replace("{{STUDY_START_UTC}}", start_utc).replace("{{PARENT_GIT_HEAD}}", parent_head or "unavailable")
         .replace("{{FROZEN_PARAMS_HASH}}", params_hash))
    p.write_text(t)
    return True


def git_head(repo: str | Path) -> str | None:
    try:
        return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    except Exception:                                              # noqa: BLE001
        return None


def write_freeze(study_dir: str | Path, repo: str | Path, *, study_start_utc: str | None = None) -> dict:
    d = Path(study_dir)
    start = study_start_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    from . import config as C
    head = git_head(repo)
    fill_preregistration(d, start, head, C.frozen_hash())
    man = manifest(d)
    lines = [f"# FREEZE record (UTC {start}); no prospective outcome statistic existed at this point",
             f"# git HEAD at freeze: {head}", f"# frozen-parameter hash: {C.frozen_hash()}"]
    lines += [f"{h}  {p}" for p, h in sorted(man.items())]
    (d / "FREEZE.sha256").write_text("\n".join(lines) + "\n")
    start_ns = int(datetime.fromisoformat(start.replace("Z", "+00:00")).timestamp() * 1e9)
    doc = {"study_version": C.STUDY_VERSION, "study_start_utc": start, "study_start_ns": start_ns,
           "git_head_at_freeze": head, "frozen_hash": C.frozen_hash(), "n_files": len(man)}
    (d / "FREEZE.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    return doc


def read_freeze(study_dir: str | Path) -> dict | None:
    p = Path(study_dir) / "FREEZE.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def verify(study_dir: str | Path) -> dict:
    d = Path(study_dir)
    f = d / "FREEZE.sha256"
    if not f.exists():
        return {"frozen": False, "ok": False, "detail": "no FREEZE.sha256"}
    rec: dict[str, str] = {}
    for line in f.read_text().splitlines():
        if line.startswith("#") or not line.strip():
            continue
        h, _, p = line.partition("  ")
        rec[p.strip()] = h.strip()
    cur = manifest(d)
    changed = sorted(p for p in rec if p in cur and cur[p] != rec[p])
    missing = sorted(p for p in rec if p not in cur)
    added = sorted(p for p in cur if p not in rec)
    log = d / "CHANGELOG_AFTER_FREEZE.md"
    text = log.read_text() if log.exists() else ""
    unlogged = sorted(p for p in changed + missing + added if p not in text)
    return {"frozen": True, "ok": not unlogged, "changed": changed, "missing": missing, "added": added,
            "unlogged": unlogged, "n_recorded": len(rec)}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["write", "verify"])
    ap.add_argument("--dir", default=str(Path(__file__).resolve().parents[2]))
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[4]))
    ap.add_argument("--start-utc")
    a = ap.parse_args(argv)
    if a.cmd == "write":
        print(json.dumps(write_freeze(a.dir, a.repo, study_start_utc=a.start_utc), indent=1))
        return 0
    r = verify(a.dir)
    print(json.dumps(r, indent=1))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
