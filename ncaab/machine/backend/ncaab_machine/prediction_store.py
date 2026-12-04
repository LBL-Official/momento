"""Saved-predictions store: ORIGINAL predictions are immutable (spec §6).

Append-only JSONL `<data>/predictions/predictions.jsonl`. A record is keyed by (gid, checkpoint, kind, model, live, basis). The FIRST record for a key is the
original (`version: 1`, `original: true`). A later save for the same key never overwrites: it is appended as `version: n` with `supersedes` = the previous
record id and `original: false`; reads default to the original. Every record carries the checkpoint snapshot sha256, the model version, the cutoff and the
save time; `id` = sha256 of the canonical content, `prev_hash` chains records so tampering with an earlier line is detectable (`verify()`).
Research only; no order code."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

from . import config


def _canon(o) -> str:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), default=str)


class PredictionStore:
    def __init__(self, data_dir: Path | None = None):
        self.path = (Path(data_dir) if data_dir else config.data_dir()) / "predictions" / "predictions.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def key(r: dict) -> tuple:
        return (r["gid"], r["checkpoint"], r["kind"], r["model"], r.get("live"), r.get("basis"))

    def all(self) -> list[dict]:
        return [json.loads(x) for x in self.path.read_text().splitlines() if x.strip()] if self.path.exists() else []

    def save(self, *, gid: str, checkpoint: str, kind: str, model: str, live: str | None, basis: str, snapshot_sha256: str, payload: dict,
             model_version: str = "", cutoff: str = "", now: dt.datetime | None = None) -> dict:
        """kind: pregame | live. payload = the forecast (p_home, margin/total, ladder ...). Returns the stored record."""
        rows = self.all()
        k = (gid, checkpoint, kind, model, live, basis)
        prior = [r for r in rows if self.key(r) == k]
        rec = {"gid": gid, "checkpoint": checkpoint, "kind": kind, "model": model, "live": live, "basis": basis, "snapshot_sha256": snapshot_sha256,
               "model_version": model_version, "cutoff": cutoff, "saved_at": (now or dt.datetime.now(dt.timezone.utc)).isoformat(timespec="seconds"),
               "payload": payload, "version": len(prior) + 1, "original": not prior, "supersedes": prior[-1]["id"] if prior else None,
               "prev_hash": rows[-1]["id"] if rows else None}
        rec["id"] = hashlib.sha256(_canon(rec).encode()).hexdigest()
        with self.path.open("a") as f:
            f.write(json.dumps(rec, default=str) + "\n")
        return rec

    def get(self, gid: str, checkpoint: str, kind: str, model: str, live: str | None = None, basis: str = "event_time", latest: bool = False) -> dict | None:
        rs = [r for r in self.all() if self.key(r) == (gid, checkpoint, kind, model, live, basis)]
        return (rs[-1] if latest else rs[0]) if rs else None

    def for_game(self, gid: str) -> list[dict]:
        return [r for r in self.all() if r["gid"] == gid]

    def verify(self) -> dict:
        """Recompute every id and the prev_hash chain; returns {ok, n, bad:[line numbers]}."""
        rows, bad, prev = self.all(), [], None
        for i, r in enumerate(rows):
            body = {k: v for k, v in r.items() if k != "id"}
            if hashlib.sha256(_canon(body).encode()).hexdigest() != r["id"] or r["prev_hash"] != prev:
                bad.append(i + 1)
            prev = r["id"]
        return {"ok": not bad, "n": len(rows), "bad_lines": bad}
