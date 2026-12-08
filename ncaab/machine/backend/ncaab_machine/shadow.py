"""MACHINE-NCAAB shadow collector (V1): prospective record of pre-tip forecasts + the market, scored later.

Mirror of the NBA `com.momento.machine.shadow` idea (prospective, never replayed): for every game the supervisor forecast,
after tip it freezes ONE immutable record holding
  - the published pre-tip forecast (newest run received at or before tip) and the game's FIRST pre-tip forecast;
  - the market snapshots per source (`sportsbook`, `kalshi`): opening, at forecast time (known at the run's cutoff), closing
    (last capture within `CLOSE_MAX_MIN` minutes before tip, otherwise `close_unavailable` with the reason);
  - later, the final score (STRYKE-NCAAB).
Append-only JSONL under <data>/shadow/: market.jsonl, forecasts.jsonl, outcomes.jsonl. A game is frozen once; a later
recomputation that differs is counted in `integrity.freeze_mismatch` and never replaces the record (NBA snapshot rule).

Market inputs are PLUGGABLE (`MarketSource`). Shipped: `FileLinesSource`, which reads JSONL written by an external poller:
    {"captured_at_ns": int, "gid": "<ESPN game id>", "source": "sportsbook"|"kalshi", "p_home": no-vig home prob,
     "spread_home": float|null, "total": float|null, "n_books": int|null}
No NCAAB sportsbook poller exists yet (research/nba_predictions is NBA only) and the Kalshi ticker -> ESPN gid mapping is an
open gap (ncaab/README.md), so without a poller the log is empty and every evaluation shows `market: unavailable` with its
sample size — never imputed. Owner 2026-12-03: Kalshi-derived data is no longer private (rows keep `private: false`).
PIT: a market row is *known* at max(captured_at, ingested_at); `at forecast` uses `known <= cutoff`, `opening` records whether it was
known at the cutoff, `closing` is a market fact (captured_at <= tip) used only to score, never as a model input.
Research only; submits nothing.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Protocol

from . import config

CLOSE_MAX_MIN = 30
SOURCES = ("sportsbook", "kalshi")


class MarketSource(Protocol):
    def fetch(self, now: dt.datetime) -> list[dict]: ...


class FileLinesSource:
    """JSONL files (*.jsonl) in a directory (env NCAAB_MARKET_LINES, default <data>/market_in); incremental by byte offset."""
    def __init__(self, directory: Path | None = None):
        self.dir = Path(directory or os.environ.get("NCAAB_MARKET_LINES") or (config.data_dir() / "market_in"))
        self._off: dict[str, int] = {}

    def fetch(self, now):
        rows = []
        if not self.dir.exists():
            return rows
        for f in sorted(self.dir.glob("*.jsonl")):
            with f.open("rb") as fh:
                fh.seek(self._off.get(f.name, 0))
                data = fh.read()
                end = data.rfind(b"\n")
                if end < 0:
                    continue
                self._off[f.name] = self._off.get(f.name, 0) + end + 1
                for line in data[:end].splitlines():
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        continue
        return rows


def _ns(t: dt.datetime) -> int:
    return int(t.timestamp() * 1e9)


def _read(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def _append(p: Path, rec: dict) -> None:
    with p.open("a") as f:
        f.write(json.dumps(rec, default=float, sort_keys=True) + "\n")


class ShadowCollector:
    def __init__(self, provider, data_dir: Path | None = None, sources: list[MarketSource] | None = None, clock=None):
        self.provider = provider
        self.dir = (Path(data_dir) if data_dir else config.data_dir()) / "shadow"
        self.dir.mkdir(parents=True, exist_ok=True)
        if sources is None:
            sources = [FileLinesSource(Path(data_dir) / "market_in" if data_dir else None)]
            from . import kalshi_archive as KA
            if KA.archive_root() is not None:                         # Kalshi quotes from the archive (read-only) when it is on this host
                sources.append(KA.ArchiveQuoteSource(state_path=self.dir / "archive_quote_state.json"))
        self.sources = sources
        self.clock = clock or (lambda: dt.datetime.now(dt.timezone.utc))
        self.sup = None
        self.integrity = {"freeze_mismatch": 0, "market_rows_rejected": 0}
        self._market: list[dict] | None = None

    def attach(self, sup) -> "ShadowCollector":
        self.sup = sup
        return self

    # ------------------------------------------------------------------ market log
    @property
    def market(self) -> list[dict]:
        if self._market is None:
            self._market = _read(self.dir / "market.jsonl")
        return self._market

    def ingest(self, now: dt.datetime) -> int:
        seen = {(r["gid"], r["source"], r["captured_at_ns"]) for r in self.market}
        n = 0
        for src in self.sources:
            for r in src.fetch(now):
                if r.get("source") not in SOURCES or not r.get("gid") or r.get("captured_at_ns") is None or r.get("p_home") is None \
                        or not (0.0 < float(r["p_home"]) < 1.0) or int(r["captured_at_ns"]) > _ns(now) + 5_000_000_000:
                    self.integrity["market_rows_rejected"] += 1       # malformed or from the future: never stored
                    continue
                key = (r["gid"], r["source"], int(r["captured_at_ns"]))
                if key in seen:
                    continue
                seen.add(key)
                rec = {"gid": str(r["gid"]), "source": r["source"], "captured_at_ns": int(r["captured_at_ns"]), "ingested_at_ns": _ns(now),
                       "p_home": float(r["p_home"]), "spread_home": r.get("spread_home"), "total": r.get("total"), "n_books": r.get("n_books"),
                       "private": False, **{k: r[k] for k in ("ticker", "mapping_confidence", "home_bid", "home_ask", "home_bid_qty", "home_ask_qty", "p_home_mid_raw") if k in r}}      # owner 2026-12-03: Kalshi-derived data is no longer private
                rec["known_ns"] = max(rec["captured_at_ns"], rec["ingested_at_ns"])
                _append(self.dir / "market.jsonl", rec)
                self.market.append(rec)
                n += 1
        return n

    def _rows(self, gid: str, source: str) -> list[dict]:
        return sorted((r for r in self.market if r["gid"] == gid and r["source"] == source), key=lambda r: r["captured_at_ns"])

    def line_at(self, gid: str, as_of: dt.datetime) -> dict | None:
        """Sportsbook line KNOWN at `as_of` (used by the supervisor to price cover/total probabilities at the market line)."""
        ns = _ns(as_of)
        rows = [r for r in self._rows(gid, "sportsbook") if r["known_ns"] <= ns]
        if not rows:
            return None
        r = rows[-1]
        return {"spread_home": r.get("spread_home"), "total": r.get("total"), "p_home": r["p_home"], "captured_at_ns": r["captured_at_ns"]}

    def market_at(self, gid: str, as_of: dt.datetime) -> dict:
        """Latest snapshot per source KNOWN at `as_of` (known_ns <= as_of): what a market-informed model may read at its cutoff."""
        ns = _ns(as_of)
        out = {}
        for src in SOURCES:
            rows = [r for r in self._rows(gid, src) if r["known_ns"] <= ns]
            out[src] = {k: rows[-1].get(k) for k in ("p_home", "spread_home", "total", "n_books", "captured_at_ns")} if rows else None
        return out

    def snapshots(self, gid: str, source: str, cutoff: dt.datetime, tip: dt.datetime) -> dict:
        rows = self._rows(gid, source)
        out: dict = {"n_captures": len(rows)}
        if not rows:
            return out | {"opening": None, "at_forecast": None, "closing": None, "close_unavailable": "no captures"}
        f = lambda r: {k: r.get(k) for k in ("p_home", "spread_home", "total", "n_books", "captured_at_ns")}  # noqa: E731
        o = rows[0]
        out["opening"] = f(o) | {"known_at_cutoff": o["known_ns"] <= _ns(cutoff)}
        known = [r for r in rows if r["known_ns"] <= _ns(cutoff)]
        out["at_forecast"] = (f(known[-1]) | {"minutes_before_cutoff": (_ns(cutoff) - known[-1]["captured_at_ns"]) / 6e10}) if known else None
        pre = [r for r in rows if r["captured_at_ns"] <= _ns(tip)]
        if pre and (_ns(tip) - pre[-1]["captured_at_ns"]) <= CLOSE_MAX_MIN * 6e10:
            out["closing"] = f(pre[-1]) | {"minutes_before_tip": (_ns(tip) - pre[-1]["captured_at_ns"]) / 6e10}
        else:
            out["closing"] = None
            out["close_unavailable"] = ("no capture before tip" if not pre else f"last pre-tip capture {(_ns(tip) - pre[-1]['captured_at_ns']) / 6e10:.0f} min before tip "
                                                                               f"(> {CLOSE_MAX_MIN})")
        out["private"] = False
        return out

    # ------------------------------------------------------------------ freeze + outcomes
    def frozen(self) -> dict[str, dict]:
        return {r["gid"]: r for r in _read(self.dir / "forecasts.jsonl")}

    def freeze(self, now: dt.datetime) -> int:
        sup = self.sup
        done = self.frozen()
        n = 0
        for gid in [r["gid"] for r in sup.db.execute("SELECT DISTINCT gid FROM runs").fetchall()]:
            first = sup.db.execute("SELECT * FROM runs WHERE gid=? ORDER BY seq LIMIT 1", [gid]).fetchone()
            tip = dt.datetime.fromisoformat(first["tip"])
            if tip > now:
                continue
            pub = sup.published(gid, as_of=tip)                      # newest run received at or before tip
            if pub is None:
                continue
            out = sup.load_run(pub["run_id"])
            cutoff = dt.datetime.fromisoformat(pub["cutoff"])
            rec = {"gid": gid, "home": out["game"]["home"], "away": out["game"]["away"], "date_et": out["game"].get("date_et"), "tip": pub["tip"],
                   "run_id": pub["run_id"], "cutoff": pub["cutoff"], "received_at": pub["received_at"], "classification": pub["classification"],
                   "release_id": pub["release_id"], "coef_train_through": pub["train_through"], "n_runs_pre_tip": sup.db.execute(
                       "SELECT count(*) FROM runs WHERE gid=? AND received_at<=?", [gid, pub["tip"]]).fetchone()[0],
                   "first_run_id": first["run_id"], "first_p_home": first["p_home"], "p_home": pub["p_home"],
                   "margin": out["points"]["margin"], "total": out["points"]["total"], "p_ot": out["p_ot"],
                   "cover_at_market_line": out.get("cover") if (out["supervisor"].get("market_lines_at_cutoff") or {}).get("spread_home") is not None else None,
                   "totals_at_market_line": out.get("totals") if (out["supervisor"].get("market_lines_at_cutoff") or {}).get("total") is not None else None,
                   "market_lines_at_cutoff": out["supervisor"].get("market_lines_at_cutoff"),
                   "market": {s: self.snapshots(gid, s, cutoff, tip) for s in SOURCES}, "frozen_at": now.isoformat(timespec="seconds")}
            if gid in done:
                if done[gid]["run_id"] != rec["run_id"]:
                    self.integrity["freeze_mismatch"] += 1
                continue
            _append(self.dir / "forecasts.jsonl", rec)
            n += 1
        return n

    def frozen_models(self) -> dict[tuple, dict]:
        return {(r["gid"], r["model_id"]): r for r in _read(self.dir / "model_forecasts.jsonl")}

    def freeze_models(self, now: dt.datetime) -> int:
        """One immutable record per (game, model) after tip: the newest forecast received at or before tip + market snapshots."""
        from . import multi
        sup = self.sup
        multi.ensure_schema(sup.db)
        done = self.frozen_models()
        n = 0
        for g in sup.db.execute("SELECT DISTINCT gid, model_id, tip FROM forecasts").fetchall():
            tip = dt.datetime.fromisoformat(g["tip"])
            if tip > now or (g["gid"], g["model_id"]) in done:
                continue
            pub = multi.published(sup, g["gid"], g["model_id"], as_of=tip)
            if pub is None:
                continue
            first = sup.db.execute("SELECT * FROM forecasts WHERE gid=? AND model_id=? ORDER BY seq LIMIT 1", [g["gid"], g["model_id"]]).fetchone()
            fc = multi.load_forecast(sup, pub["forecast_id"])
            cutoff = dt.datetime.fromisoformat(pub["cutoff"])
            home, away, date_et = sup.db.execute("SELECT home, away, game_date_et FROM triggers WHERE gid=? LIMIT 1", [g["gid"]]).fetchone()
            rec = {"gid": g["gid"], "model_id": g["model_id"], "model_version": pub["model_version"], "home": home, "away": away, "date_et": date_et,
                   "tip": pub["tip"], "forecast_id": pub["forecast_id"], "cutoff": pub["cutoff"], "received_at": pub["received_at"],
                   "classification": pub["classification"], "p_home": pub["p_home"], "first_p_home": first["p_home"],
                   "n_forecasts_pre_tip": sup.db.execute("SELECT count(*) FROM forecasts WHERE gid=? AND model_id=? AND received_at<=?",
                                                         [g["gid"], g["model_id"], pub["tip"]]).fetchone()[0],
                   "margin": fc.margin or {}, "total": fc.total or {}, "uncertainty": fc.uncertainty, "not_modelled": fc.not_modelled,
                   "market": {s_: self.snapshots(g["gid"], s_, cutoff, tip) for s_ in SOURCES}, "frozen_at": now.isoformat(timespec="seconds")}
            _append(self.dir / "model_forecasts.jsonl", rec)
            try:                                              # immutable, hash-chained copy of what was predicted (never overwritten)
                from .prediction_store import PredictionStore
                PredictionStore(self.dir.parent).save(
                    gid=g["gid"], checkpoint="pregame", kind="pregame", model=g["model_id"], live=None, basis="receipt_time_recorded",
                    snapshot_sha256=__import__("hashlib").sha256(json.dumps({k: rec[k] for k in ("gid", "model_id", "forecast_id", "cutoff", "received_at", "p_home")}, sort_keys=True).encode()).hexdigest(),
                    payload={"p_home": rec["p_home"], "margin": rec["margin"], "total": rec["total"], "first_p_home": rec["first_p_home"], "n_forecasts_pre_tip": rec["n_forecasts_pre_tip"]},
                    model_version=rec["model_version"], cutoff=rec["cutoff"], now=now)
            except Exception as e:  # noqa: BLE001
                self.integrity["prediction_store_errors"] = self.integrity.get("prediction_store_errors", 0) + 1
            n += 1
        return n

    def model_records(self) -> list[dict]:
        oc = self.outcomes()
        return [dict(f, outcome=oc.get(g)) for (g, _m), f in self.frozen_models().items()]

    def outcomes(self) -> dict[str, dict]:
        return {r["gid"]: r for r in _read(self.dir / "outcomes.jsonl")}

    def collect_outcomes(self, now: dt.datetime) -> int:
        have = self.outcomes()
        n = 0
        for gid in sorted(set(self.frozen()) | {k[0] for k in self.frozen_models()}):
            if gid in have:
                continue
            fin = self.provider.final(gid)
            if fin:
                _append(self.dir / "outcomes.jsonl", {"gid": gid, **fin, "recorded_at": now.isoformat(timespec="seconds")})
                n += 1
        return n

    def cycle(self) -> dict:
        import fcntl
        with open(self.dir / ".lock", "a") as lk:             # one shadow writer at a time (the runtime loop and the daily job both call this)
            fcntl.flock(lk, fcntl.LOCK_EX)
            try:
                return self._cycle()
            finally:
                fcntl.flock(lk, fcntl.LOCK_UN)

    def _cycle(self) -> dict:
        now = self.clock()
        return {"market_rows": self.ingest(now), "frozen": self.freeze(now), "models_frozen": self.freeze_models(now), "outcomes": self.collect_outcomes(now)}

    def status(self) -> dict:
        fz, oc = self.frozen(), self.outcomes()
        by_src = {s: len({r["gid"] for r in self.market if r["source"] == s}) for s in SOURCES}
        return {"market_rows": len(self.market), "games_with_market": by_src, "frozen_forecasts": len(fz), "frozen_model_forecasts": len(self.frozen_models()), "outcomes": len(oc),
                "awaiting_outcome": len(set(fz) - set(oc)), "integrity": self.integrity,
                "note": "no market source configured/produced rows: evaluation reports market as unavailable" if not self.market else None}

    def records(self) -> list[dict]:
        """Joined (forecast, market, outcome) records for evaluation.py."""
        oc = self.outcomes()
        return [dict(f, outcome=oc.get(g)) for g, f in self.frozen().items()]


def daily(data_dir: Path | None = None) -> dict:
    """One daily shadow pass (what the launchd plist runs): ingest market snapshots, freeze every game whose tip passed, record outcomes, write the
    day's report `<data>/shadow/daily/<UTC date>.json` (counts, market freshness, prediction-store verification). Idempotent; immutable by key."""
    from . import evaluation as EV, supervisor as SUP
    from .prediction_store import PredictionStore
    refresh = None
    if os.environ.get("NCAAB_STORE_REFRESH") == "1":          # best effort: a failed refresh keeps the current store and is reported
        try:
            from . import store_refresh as SR
            refresh = SR.refresh()
        except Exception as e:  # noqa: BLE001
            refresh = {"status": "failed", "reason": f"{type(e).__name__}: {str(e)[:200]}"}
    sup, sh = SUP.build(data_dir=data_dir)
    cyc = sh.cycle()
    ps = PredictionStore(sh.dir.parent)
    rep = EV.evaluate(sh)
    day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    out = {"date": day, "store_refresh": refresh, "cycle": cyc, "status": sh.status(), "prediction_store": ps.verify(), "eval_status": rep["status"], "scored_games": rep["population"]["with_outcome"],
           "models_scored": {m: r["population"]["with_outcome"] for m, r in rep.get("models", {}).items()},
           "market_quality": {s: v.get("quality") for s, v in rep.get("markets", {}).items()}}
    d = sh.dir / "daily"
    d.mkdir(exist_ok=True)
    (d / f"{day}.json").write_text(json.dumps(out, indent=1, default=str))
    return out


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="ncaab_machine.shadow")
    ap.add_argument("cmd", choices=["daily", "status"])
    ap.add_argument("--data", default=None)
    a = ap.parse_args(argv)
    if a.cmd == "daily":
        print(json.dumps(daily(Path(a.data) if a.data else None), default=str))
    else:
        from . import supervisor as SUP
        print(json.dumps(SUP.build(data_dir=Path(a.data) if a.data else None)[1].status(), default=str, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
