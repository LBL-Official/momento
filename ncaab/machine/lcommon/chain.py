"""NCAAB media-timeout decision chain (the college counterpart of the NBA V1 timeout decision recorder): received event -> state rebuilt from events first received <= T ->
frozen input snapshot -> forecast -> hash-chained, insert-only store.

Trigger: an OfficialTVTimeOut (the first of the second half is flagged `first_2h`; every media mark is recorded). T = the trigger event's first RECEIPT.
Deadline = the earlier of T + 90 s and the first receipt of a play after the stoppage (play resumed). A forecast ready after the deadline is a MISSED row
(computed for audit, `published=false`, reason LATE_COMPUTE or PLAY_RESUMED), never a served one. `pit_basis` labels the receipt clock: `reconstructed`
(archive wallclock + lag) or `recorded` (real poller stamps); a chain mixes neither silently: the label is part of every hashed body.
Store: JSONL, append-only, one row per (game, trigger): {key, seq, prev, hash = sha256(prev + canon(body)), body}. `verify()` recomputes the chain;
`append()` refuses a duplicate key. Research only: nothing here trades.
"""
from __future__ import annotations
import hashlib, json, pathlib
from .events import Builder, receipt_of
from .interface import METHODS, sha
from .snapshot import freeze
from .deadline import Budget

DEADLINE_S = 90.0


def canon(o) -> str:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), default=str)


class Chain:
    def __init__(self, path):
        self.path = pathlib.Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.rows = [json.loads(x) for x in self.path.read_text().splitlines() if x.strip()] if self.path.exists() else []
        self.keys = {r["key"] for r in self.rows}

    def append(self, key: str, body: dict) -> dict:
        if key in self.keys:
            raise ValueError(f"duplicate key {key}: the store is insert-only")
        prev = self.rows[-1]["hash"] if self.rows else "0" * 64
        row = {"key": key, "seq": len(self.rows), "prev": prev, "hash": hashlib.sha256((prev + canon(body)).encode()).hexdigest(), "body": body}
        with self.path.open("a") as f:
            f.write(json.dumps(row, sort_keys=True, default=str) + "\n")
        self.rows.append(row)
        self.keys.add(key)
        return row

    def verify(self) -> dict:
        prev = "0" * 64
        for i, r in enumerate(self.rows):
            if r["seq"] != i or r["prev"] != prev or r["hash"] != hashlib.sha256((prev + canon(r["body"])).encode()).hexdigest():
                return {"ok": False, "first_bad_seq": i, "n": len(self.rows)}
            prev = r["hash"]
        return {"ok": True, "n": len(self.rows), "head": prev}


def record_game(chain: Chain, plays: list[dict], game_id, home_id, away_id, contract, methods=("L3", "L8"), *, runtime_fn=None, avail=(), market_fn=None,
                kinds=("MEDIA_TIMEOUT",)) -> list[dict]:
    """Walk a game's events in order; at each trigger freeze, forecast, and insert one row (SERVED or MISSED). `runtime_fn(method_runtime_s)` may override the
    measured runtime (tests, replay of a slow host). Returns the rows written."""
    ordered = sorted(plays, key=lambda r: int(r["seq"]))
    b = Builder(game_id, home_id, away_id)
    written, first_2h_done = [], False
    for i, e in enumerate(ordered):
        b.feed(e)
        if e["type_text"] not in ("OfficialTVTimeOut",) or "MEDIA_TIMEOUT" not in kinds:
            continue
        st = b.snapshot()
        T = receipt_of(e)
        resume = next((receipt_of(x) for x in ordered[i + 1:] if x["type_text"] not in ("Substitution", "OfficialTVTimeOut", "ShortTimeOut", "RegularTimeOut", "PersonalFoul", "Technical Foul")
                       and receipt_of(x) > T), None)
        first = st.period == 2 and not first_2h_done
        first_2h_done = first_2h_done or st.period == 2
        key = f"{game_id}|{e['seq']}"
        if key in chain.keys:
            continue
        snap = freeze(st, contract, T, avail=avail, market=tuple(market_fn(T)) if market_fn else (), constants_id="")
        deadline_ns = T + int(DEADLINE_S * 1e9)
        if resume is not None:
            deadline_ns = min(deadline_ns, resume)
        fcs, worst = {}, 0.0
        for m in methods:
            f = METHODS[m]().forecast(snap, Budget(trigger="MEDIA_TIMEOUT"))
            rt = runtime_fn(f.runtime_s) if runtime_fn else f.runtime_s
            worst = max(worst, rt)
            fcs[m] = {"status": f.status, "p_home": f.p_home, "margin_mean": f.margin_mean, "total_mean": f.total_mean, "flags": f.flags, "runtime_s": rt}
        ready_ns = T + int(worst * 1e9)
        late = ready_ns > deadline_ns
        reason = None if not late else ("PLAY_RESUMED" if resume is not None and ready_ns > resume and resume <= T + int(DEADLINE_S * 1e9) else "LATE_COMPUTE")
        body = {"game_id": str(game_id), "trigger": "MEDIA_TIMEOUT", "trigger_seq": int(e["seq"]), "first_2h_media_timeout": first, "period": st.period, "clock_s": st.clock_s,
                "score": [st.home, st.away], "team_fouls": list(st.team_fouls), "media_timeout_n": st.media_timeouts, "pit_basis": st.pit_basis, "first_receipt_ns": T,
                "play_resume_receipt_ns": resume, "deadline_ns": deadline_ns, "ready_ns": ready_ns, "published": not late, "status": "MISSED_OPPORTUNITY" if late else "SERVED",
                "miss_reason": reason, "snapshot_sha256": snap.sha256, "forecasts": fcs, "label": "EXPERIMENTAL", "contract_m": contract.m_id}
        written.append(chain.append(key, body))
    return written
