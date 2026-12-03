"""Append-only raw store: every changed version of every fetched document is kept forever.

Layout under <root>/raw/:
    <kind>/<key>/<received_at_ns>.json.gz      the document (only when its content hash changed)
    <kind>/<key>/<received_at_ns>.meta.json    url, status, request_sent_at_ns, received_at_ns, sha256
    polls/<utc date>.jsonl                      one line per fetch (stored or not): the poll log

Revisions are never rewritten or deleted (append-only; directive: keep every changed version). Pattern
provenance: forked from the NBA feed-revision conventions (ingestion GAME_FEEDS first_seen/prev_poll); local
reimplementation, nothing imported from research/kalshi_archive.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import time
from pathlib import Path


class RawStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _doc_dir(self, kind: str, key: str) -> Path:
        return self.root / kind / key

    def latest(self, kind: str, key: str) -> Path | None:
        d = self._doc_dir(kind, key)
        if not d.is_dir():
            return None
        revs = sorted(d.glob("*.json.gz"))
        return revs[-1] if revs else None

    def latest_meta(self, kind: str, key: str) -> dict | None:
        p = self.latest(kind, key)
        if p is None:
            return None
        return json.loads(p.with_name(p.name[:-len(".json.gz")] + ".meta.json").read_text())

    def revisions(self, kind: str, key: str) -> list[Path]:
        d = self._doc_dir(kind, key)
        return sorted(d.glob("*.json.gz")) if d.is_dir() else []

    def read(self, path: Path) -> dict:
        with gzip.open(path, "rb") as fh:
            return json.load(fh)

    def put(self, kind: str, key: str, body: bytes, *, url: str, status: int,
            request_sent_at_ns: int, received_at_ns: int) -> tuple[Path | None, bool]:
        """Store one fetched document. Returns (path, stored): stored=False when the content is byte-identical
        to the newest kept revision (the poll is still logged)."""
        sha = hashlib.sha256(body).hexdigest()
        prev = self.latest_meta(kind, key)
        stored = prev is None or prev["sha256"] != sha
        path = None
        if stored:
            d = self._doc_dir(kind, key)
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{received_at_ns}.json.gz"
            tmp = path.with_suffix(".tmp")
            with gzip.open(tmp, "wb", compresslevel=6) as fh:
                fh.write(body)
            tmp.replace(path)
            meta = {"url": url, "status": status, "sha256": sha,
                    "request_sent_at_ns": request_sent_at_ns, "received_at_ns": received_at_ns,
                    "prev_received_at_ns": prev["received_at_ns"] if prev else None}
            mp = path.with_name(f"{received_at_ns}.meta.json")
            mp.write_text(json.dumps(meta, sort_keys=True))
        self._log_poll({"kind": kind, "key": key, "url": url, "status": status, "sha256": sha,
                        "request_sent_at_ns": request_sent_at_ns, "received_at_ns": received_at_ns,
                        "stored": stored})
        return path, stored

    def _log_poll(self, rec: dict) -> None:
        day = time.strftime("%Y-%m-%d", time.gmtime(rec["received_at_ns"] / 1e9))
        p = self.root / "polls" / f"{day}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as fh:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
