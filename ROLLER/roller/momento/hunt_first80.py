"""FIRST80 80 Hunt: slice the bot-rule wick replay ledger. Read-only research.

Population is the deployed FIRST80 bot rule (ask touch, wick included, maker bid
at ask-1 following to 81, hold to settlement) replayed on minute candles + the
trade tape: `research/first80_day_records/games.csv` (run.py), NBA touch-minute
features from `loss_predictors_features.csv`, and the 2026 NBA preseason replay
on the archived order book (`preseason_2026_games.csv`).

It is not the bid-close FIRST80 (936 / 1182) and not a fill log. Buckets are
fixed in advance, not fitted. Missing is UNAVAILABLE, never 0.
"""

from __future__ import annotations

import csv
import math
from datetime import date
from pathlib import Path
from typing import Any

from roller.paths import find_root, momento_root

SCHEMA = "momento_hunt_first80_v1"
MODELS = ("TOUCH", "THROUGH", "ALL")
MODEL_NOTE = {
    "TOUCH": "bot fill, front of queue (primary)",
    "THROUGH": "bot fill, back of queue (conservative)",
    "ALL": "every touch bought at 80, no fill test",
}
PRESEASON = "NBA 2026 preseason"
MAX_TRADES = 3000

# field -> (kind, label, default bucket edges for numeric fields; a bucket is [edge_i, edge_i+1))
FIELDS: dict[str, tuple[str, str, tuple[float, ...]]] = {
    "population": ("cat", "Population (league season)", ()),
    "league": ("cat", "League", ()),
    "lane": ("cat", "Lane (Q2/Q3, H1/H2 window)", ()),
    "touch_src": ("cat", "Touch source (print vs candle wick)", ()),
    "is_home": ("cat", "Signal team is home", ()),
    "half": ("cat", "Season half (split at season median date)", ()),
    "month": ("cat", "Month", ()),
    "weekday": ("cat", "Weekday", ()),
    "price": ("num", "Entry price (c)", (79, 80, 81, 82, 83)),
    "ask_at_touch": ("num", "Ask at touch (c)", (80, 81, 82, 83, 84, 86)),
    "lead": ("num", "Signal team lead (pts, NBA)", (-50, 1, 6, 11, 16, 60)),
    "game_min_left": ("num", "Game minutes left (NBA)", (0, 18, 24, 30, 36, 49)),
    "pre_mid": ("num", "Pregame mid (c, NBA)", (0, 50, 60, 70, 80, 101)),
    "rise_5m": ("num", "Mid rise over prior 5 min (c, NBA)", (-100, 0, 5, 10, 20, 101)),
    "touch_min_bid_close": ("num", "Bid close in touch minute (c, NBA)", (0, 78, 79, 80, 81, 101)),
    "touch_min_spread": ("num", "Spread in touch minute (c, NBA)", (0, 2, 3, 5, 101)),
    "confirmed_touch_min": ("cat", "Bid close >= 80 in touch minute (NBA)", ()),
    "confirmed_2min": ("cat", "Bid close >= 80 in touch or next minute (NBA)", ()),
    "fill_delay_min": ("num", "Minutes from touch to fill", (0, 0.17, 1, 5, 1000)),
}
NBA_FEATURES = (
    "lead",
    "game_min_left",
    "pre_mid",
    "rise_5m",
    "touch_min_bid_close",
    "touch_min_spread",
    "confirmed_touch_min",
    "confirmed_2min",
)

# Bracket box -> preset. Boxes without a preset have no wick-replay view yet.
PRESETS: dict[str, dict[str, Any]] = {
    "database": {"title": "Coverage by population", "group_by": "population", "populations": "all"},
    "signal_generation": {"title": "Wick-only vs print touches", "group_by": "touch_src"},
    "trade_breakdown": {"title": "Economics by entry price", "group_by": "price"},
    "position_stratification": {"title": "Win rate by lead", "group_by": "lead"},
    "data_modeling": {"title": "Win rate by game minutes left", "group_by": "game_min_left"},
    "dynamic_risk_engine": {"title": "Price holding after the touch", "group_by": "confirmed_2min"},
    "data_analysis": {"title": "Season halves (stability)", "group_by": "half"},
    "game_modeling": {"title": "Pregame price", "group_by": "pre_mid"},
}
NO_PRESET_NOTE = "No wick-replay view: needs order-book data the replay does not have."


class HuntError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def records_dir() -> Path:
    return momento_root(find_root()) / "research" / "first80_day_records"


def _f(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(out) else out


def _flag(value: Any) -> str | None:
    num = _f(value)
    return None if num is None else ("yes" if num >= 1 else "no")


def _fee(price: float) -> float:
    return 1.75 * (price / 100) * (1 - price / 100)


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


_CACHE: dict[str, Any] = {"key": None, "rows": None}


def _sources() -> dict[str, Path]:
    base = records_dir()
    return {
        "games": base / "games.csv",
        "features": base / "loss_predictors_features.csv",
        "preseason": base / "preseason_2026_games.csv",
    }


def load_rows() -> list[dict[str, Any]]:
    src = _sources()
    if not src["games"].is_file():
        raise HuntError("UNAVAILABLE", f"missing {src['games']}", 409)
    key = tuple((p.name, p.stat().st_mtime) for p in src.values() if p.is_file())
    if _CACHE["key"] == key:
        return _CACHE["rows"]
    features: dict[str, dict[str, str]] = {}
    if src["features"].is_file():
        features = {row["event"]: row for row in _read(src["features"])}
    rows: list[dict[str, Any]] = []
    for g in _read(src["games"]):
        if g.get("status") != "SIGNAL" or _f(g.get("dead_at_signal")) == 1:
            continue
        row: dict[str, Any] = {
            "league": g["sport"],
            "population": g["season"],
            "event": g["event"],
            "date": g["date"],
            "team": g["team"],
            "home": g["home"],
            "away": g["away"],
            "lane": g["lane"] or None,
            "touch_src": g["touch_src"] or None,
            "touch_utc": g["touch_utc"],
            "ask_at_touch": _f(g["ask_at_touch"]),
            "won": _f(g["won"]),
            "is_home": "yes" if g["team"] == g["home"] else "no",
        }
        for model in MODELS:
            m = model.lower()
            row[f"{m}_filled"] = _f(g.get(f"{m}_filled")) == 1
            row[f"{m}_price"] = _f(g.get(f"{m}_price"))
            row[f"{m}_pnl"] = _f(g.get(f"{m}_pnl_c"))
            row[f"{m}_delay"] = _f(g.get(f"{m}_min_after_touch"))
        feat = features.get(g["event"]) if g["sport"] == "NBA" else None
        for name in NBA_FEATURES:
            raw = feat.get(name) if feat else None
            row[name] = _flag(raw) if name.startswith("confirmed") else _f(raw)
        rows.append(row)
    if src["preseason"].is_file():
        for p in _read(src["preseason"]):
            if p.get("trade") != "1":
                continue
            book = p.get("src") == "BOOK"
            price = _f(p.get("price"))
            row = {
                "league": "NBA",
                "population": PRESEASON,
                "event": p["event"],
                "date": p["date"],
                "team": p["team"],
                "home": p["home"],
                "away": p["away"],
                "lane": (p.get("b_lane") if book else p.get("c_lane")) or None,
                "touch_src": "BOOK" if book else "CANDLE_REPLAY",
                "touch_utc": "",
                "ask_at_touch": _f(p.get("b_ask0") if book else p.get("c_ask0")),
                "won": _f(p.get("won")),
                "is_home": "yes" if p["team"] == p["home"] else "no",
                "touch_filled": True,
                "touch_price": price,
                "touch_pnl": _f(p.get("pnl_c")),
                "touch_delay": (_f(p.get("b_touch_delay_s")) or 0) / 60 if book else None,
            }
            for model in ("THROUGH", "ALL"):
                m = model.lower()
                row.update({f"{m}_filled": False, f"{m}_price": None, f"{m}_pnl": None, f"{m}_delay": None})
            for name in NBA_FEATURES:
                row[name] = None
            rows.append(row)
    _derive(rows)
    _CACHE.update(key=key, rows=rows)
    return rows


def _derive(rows: list[dict[str, Any]]) -> None:
    by_pop: dict[str, list[str]] = {}
    for row in rows:
        by_pop.setdefault(row["population"], []).append(row["date"])
    mids = {pop: sorted(dates)[len(dates) // 2] for pop, dates in by_pop.items()}
    for row in rows:
        row["half"] = "H1" if row["date"] < mids[row["population"]] else "H2"
        row["month"] = row["date"][:7]
        row["weekday"] = date.fromisoformat(row["date"]).strftime("%a")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float | None, float | None]:
    if n == 0:
        return None, None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(100 * (c - h), 2), round(100 * (c + h), 2)


def trades_for(rows: list[dict[str, Any]], model: str) -> list[dict[str, Any]]:
    m = model.lower()
    out = []
    for row in rows:
        if not row[f"{m}_filled"] or row["won"] is None or row[f"{m}_price"] is None:
            continue
        out.append({**row, "price": row[f"{m}_price"], "pnl": row[f"{m}_pnl"], "fill_delay_min": row[f"{m}_delay"]})
    return out


def stats(trades: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(trades)
    wins = sum(1 for t in trades if t["won"] == 1)
    lo, hi = wilson(wins, n)
    pnl = [t["pnl"] for t in trades if t["pnl"] is not None]
    prices = [t["price"] for t in trades]
    breakeven = sum(p + _fee(p) for p in prices) / n if n else None
    return {
        "n": n,
        "wins": wins,
        "losses": n - wins,
        "win_pct": round(100 * wins / n, 2) if n else None,
        "wilson_lo": lo,
        "wilson_hi": hi,
        "avg_price": round(sum(prices) / n, 2) if n else None,
        "breakeven_pct": round(breakeven, 2) if breakeven is not None else None,
        "pnl_per_trade_c": round(sum(pnl) / len(pnl), 2) if pnl else None,
        "pnl_total_c": round(sum(pnl), 1) if pnl else None,
    }


def _bucket_label(edges: tuple[float, ...], value: float | None) -> str | None:
    if value is None:
        return None
    for lo, hi in zip(edges, edges[1:]):
        if lo <= value < hi:
            single = hi - lo == 1 and float(lo).is_integer()
            return _num(lo) if single else f"{_num(lo)} to <{_num(hi)}"
    return f"<{_num(edges[0])}" if value < edges[0] else f"≥{_num(edges[-1])}"


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def _value(trade: dict[str, Any], field: str) -> Any:
    return trade.get(field)


def _matches(trade: dict[str, Any], flt: dict[str, Any]) -> bool:
    field = flt.get("field")
    if field not in FIELDS:
        raise HuntError("UNKNOWN_FIELD", f"unknown field {field}")
    value = _value(trade, field)
    if "in" in flt:
        allowed = {str(v) for v in flt["in"] or []}
        if FIELDS[field][0] == "num":
            return _bucket_label(FIELDS[field][2], value) in allowed
        return value is not None and str(value) in allowed
    lo, hi = _f(flt.get("min")), _f(flt.get("max"))
    if value is None:
        return False
    if lo is not None and value < lo:
        return False
    if hi is not None and value > hi:
        return False
    return True


def catalog() -> dict[str, Any]:
    rows = load_rows()
    pops: dict[str, dict[str, Any]] = {}
    for row in rows:
        p = pops.setdefault(row["population"], {"population": row["population"], "league": row["league"], "signals": 0, "first": row["date"], "last": row["date"]})
        p["signals"] += 1
        p["first"] = min(p["first"], row["date"])
        p["last"] = max(p["last"], row["date"])
    for p in pops.values():
        p["models"] = [m for m in MODELS if any(r[f"{m.lower()}_filled"] for r in rows if r["population"] == p["population"])]
    fields = []
    for name, (kind, label, edges) in FIELDS.items():
        values = sorted({str(r[name]) for r in rows if r.get(name) is not None}) if kind == "cat" else None
        if name == "fill_delay_min":
            values = None
        fields.append({"field": name, "kind": kind, "label": label, "edges": list(edges), "values": values, "nba_only": name in NBA_FEATURES})
    return {
        "schema_version": SCHEMA,
        "live_execution": False,
        "population_note": "Deployed FIRST80 bot rule (ask touch incl. wick, maker bid ask-1 following to 81, hold). Replay on candles + trade tape; preseason 2026 on the archived order book. Not bid close. Not a fill log.",
        "source": str(records_dir().relative_to(momento_root(find_root()))),
        "models": [{"model": m, "note": MODEL_NOTE[m]} for m in MODELS],
        "populations": sorted(pops.values(), key=lambda p: p["first"]),
        "fields": fields,
        "presets": PRESETS,
        "no_preset_note": NO_PRESET_NOTE,
    }


def query(body: dict[str, Any]) -> dict[str, Any]:
    rows = load_rows()
    model = str(body.get("model") or "TOUCH").upper()
    if model not in MODELS:
        raise HuntError("UNKNOWN_MODEL", f"model must be one of {MODELS}")
    pops = body.get("populations") or ["NBA 2025-26"]
    if pops == "all" or pops == ["all"]:
        pops = sorted({r["population"] for r in rows})
    pops = set(pops)
    filters = list(body.get("filters") or [])
    group_by = body.get("group_by") or None
    if group_by is not None and group_by not in FIELDS:
        raise HuntError("UNKNOWN_FIELD", f"unknown group_by {group_by}")
    in_pop = [r for r in rows if r["population"] in pops]

    def select(model_name: str) -> list[dict[str, Any]]:
        return [t for t in trades_for(in_pop, model_name) if all(_matches(t, f) for f in filters)]

    trades = select(model)
    baseline = stats(trades_for(in_pop, model))
    result = stats(trades)
    groups = []
    if group_by:
        kind, _, edges = FIELDS[group_by]
        custom = body.get("edges")
        if kind == "num" and custom:
            edges = tuple(sorted(float(e) for e in custom))
        buckets: dict[str, list[dict[str, Any]]] = {}
        for t in trades:
            value = _value(t, group_by)
            label = _bucket_label(edges, value) if kind == "num" else (None if value is None else str(value))
            buckets.setdefault(label if label is not None else "UNAVAILABLE", []).append(t)
        order = [_bucket_label(edges, lo) for lo in edges[:-1]] if kind == "num" else sorted(k for k in buckets if k != "UNAVAILABLE")
        order = [k for k in dict.fromkeys(order + sorted(buckets)) if k in buckets]
        if "UNAVAILABLE" in order:
            order.remove("UNAVAILABLE")
            order.append("UNAVAILABLE")
        for label in order:
            sub = buckets[label]
            groups.append({"bucket": label, **stats(sub), "halves": {h: stats([t for t in sub if t["half"] == h]) for h in ("H1", "H2")}})
    trades.sort(key=lambda t: (t["date"], t.get("touch_utc") or ""))
    cols = ["date", "population", "event", "team", "home", "away", "lane", "touch_src", "ask_at_touch", "price", "fill_delay_min", "won", "pnl", "half", *NBA_FEATURES]
    return {
        "schema_version": SCHEMA,
        "live_execution": False,
        "model": model,
        "populations": sorted(pops),
        "filters": filters,
        "group_by": group_by,
        "result": result,
        "baseline": baseline,
        "delta_win_pct": round(result["win_pct"] - baseline["win_pct"], 2) if result["n"] and baseline["n"] else None,
        "halves": {h: stats([t for t in trades if t["half"] == h]) for h in ("H1", "H2")},
        "models": {m: stats(select(m)) for m in MODELS},
        "groups": groups,
        "columns": cols,
        "trades": [{c: t.get(c) for c in cols} for t in trades[:MAX_TRADES]],
        "trades_truncated": len(trades) > MAX_TRADES,
    }
