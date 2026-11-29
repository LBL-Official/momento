#!/usr/bin/env python3
"""PUBLIC feed filter: private feed JSON (web/*.json) -> public, forecasts-only feed.

  python3 bin/public_feed_filter.py --in web --out /var/lib/momento-v1/feed-public [--report report.json]

Policy (D-OWNER-2026-10-29, AGENTS.md, PERMISSION_QUESTION.md): no written Kalshi authorization exists, Kalshi data
terms prohibit public display / derivative use, Pinnacle values are sportsbook-terms data. So the public feed carries
model forecast content only (probabilities, intervals, calibration labels, caveats, decision/coverage counts) and NO
Kalshi-derived or Pinnacle-derived field. Private feeds and the private page (:3761) are untouched.

FAIL CLOSED, in this order:
  1. A file with no schema rule in SCHEMAS is OMITTED (never passed through). kalshi_data.json and
     drift_families.json have an explicit OMIT rule.
  2. Per file, top-level keys not in the rule's `keep` list are dropped.
  3. Everywhere below the top level (generic sanitize): any dict key matching KEY_RE (kalshi, pinnacle, quote, gap,
     signal, bid, ask, mid_c, devig, lambda, drift, KX, ticker, market_informed, ...) is dropped; any dict key that
     is a market-informed grid column (MxL5) is dropped; any string value matching VALUE_RE (the scan patterns) or
     a local filesystem path drops its dict key (or list element). Nothing is rewritten except via explicit rules.
  4. manual_board.json (the only file with market rows) and fresh64 cells use explicit per-level key ALLOWLISTS.
  5. SCAN: the finished output (every key and every string value, manifest included) is grepped for
     kalshi, pinnacle, KX, bid_c, ask_c, mid_c, signal (+ market_informed). Any hit aborts the run (exit 1) and NOTHING
     is written. The only allowed literal text is PUBLIC_DISCLAIMER.
The manifest names no stripped key (it would trip its own scan): stripped_fields holds per-file category counts only;
the detailed key-level breakdown goes to --report (private, never published) and stdout.
Stdlib only, no network. Output files are written atomically; stale *.json in --out not in the new set are removed.
"""
import argparse, copy, hashlib, json, os, re, sys, tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

PUBLIC_DISCLAIMER = "Forecasts only. No market prices are shown. Development-grade models."
NOT_SHOWN = "NOT_SHOWN"
ALLOW_STRINGS = {PUBLIC_DISCLAIMER, "No market prices shown", "No market prices are shown"}

KEY_RE = re.compile(r"kalshi|pinnacle|quote|gap|signal|bid|ask|mid_c|devig|lambda|drift|ticker|market_informed|"
                    r"pin_vs|_pin_|exec_c|\bmi\b|^mi$|^kx", re.I)
KEY_CS_RE = re.compile(r"KX")            # case-sensitive anywhere in a key
L5_KEY_RE = re.compile(r"^M\d+xL5$")     # market-informed grid column
# scan patterns (spec): kalshi, pinnacle, KX, bid_c, ask_c, mid_c, signal; plus the MARKET_INFORMED label
SCAN_CI = re.compile(r"kalshi|pinnacle|bid_c|ask_c|mid_c|signal|market[_ ]informed", re.I)
SCAN_CS = re.compile(r"KX")
PATH_RE = re.compile(r"(^|[\s\"'(])(/Users/|/var/|/home/|~/|MomentoArchive)")

def bad_key(k):
    return bool(KEY_RE.search(k) or KEY_CS_RE.search(k) or L5_KEY_RE.match(k))

def bad_str(s):
    if s in ALLOW_STRINGS: return None
    t = s
    for a in ALLOW_STRINGS: t = t.replace(a, "")
    if SCAN_CI.search(t) or SCAN_CS.search(t): return "forbidden_text"
    if PATH_RE.search(s): return "local_path"
    return None

# ---------------------------------------------------------------- generic sanitize
class Stats:
    def __init__(self): self.keys = Counter(); self.cat = Counter(); self.kept_fields = 0
    def drop(self, k, cat): self.keys[k] += 1; self.cat[cat] += 1

def sanitize(o, st, keyname=""):
    """Return sanitized copy, or the sentinel _DROP if the value itself must go."""
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if bad_key(k):
                st.drop(k, "market_field"); continue
            sv = sanitize(v, st, k)
            if sv is _DROP: continue
            out[k] = sv; st.kept_fields += 1
        return out
    if isinstance(o, list):
        out = []
        for v in o:
            sv = sanitize(v, st, keyname)
            if sv is _DROP: continue
            out.append(sv)
        return out
    if isinstance(o, str):
        o = rewrite_text(o, st)
        why = bad_str(o)
        if why:
            st.drop(keyname or "<list item>", "market_text" if why == "forbidden_text" else "path_text")
            return _DROP
    return o
_DROP = object()

# Narrow, explicit rewrites of model-only caveat text that merely names the market. Anything not listed here and matching
# the forbidden patterns is DROPPED, not rewritten.
REWRITES = [
    (", Kalshi 'N+')", ", 'N+')"),
    ("no Kalshi price; ", ""),
    ("the model is the PREGAME forecast, the Kalshi line is live in-game; not comparable, no signal",
     "the model is the PREGAME forecast and is not updated for live play"),
]
def rewrite_text(s, st):
    for a, b in REWRITES:
        if a in s: s = s.replace(a, b); st.cat["text_rewritten"] += 1
    return s

def pick(d, keep):
    return {k: d[k] for k in keep if k in d}

# ---------------------------------------------------------------- per-file rules
def r_slate(d, st):
    d = pick(d, ["built_utc", "games"]); d["label"] = "Model forecast, development-grade. " + PUBLIC_DISCLAIMER
    return d
def r_live(d, st): return pick(d, ["built_utc", "games"])
def r_periods(d, st):
    out = pick(d, ["built_utc", "headline_arm", "games"]); out["label"] = "DEVELOPMENT-GRADE prospective model forecast; outcome-blind; not calibrated for periods. " + PUBLIC_DISCLAIMER
    return out
def r_periods_cal(d, st): return pick(d, ["built_utc", "games"])

def l5_neutral(c):
    """A grid cell in the market-informed column becomes a neutral 'not shown' entry (identity kept so the grid keeps its shape)."""
    return {"c": c.get("c"), "m": c.get("m"), "l": c.get("l"), "st": NOT_SHOWN, "rs": NOT_SHOWN, "p": None,
            "why": "not shown", "ev": None, "deg": None}
def fresh_game(g, st):
    cells = []
    for c in g.get("cells", []):
        if L5_KEY_RE.match(str(c.get("c", ""))) or c.get("mi") or c.get("l") == "L5":
            cells.append(l5_neutral(c)); st.cat["l5_cells_replaced"] += 1
        else:
            cells.append(pick(c, ["c", "m", "l", "st", "rs", "p", "why", "ev", "deg"]))
    g = dict(g); g["cells"] = cells
    cnt = dict(g.get("counts") or {})
    if "NOT_RUN_PENDING_OWNER" in cnt:                     # these are exactly the not-shown cells
        cnt[NOT_SHOWN] = cnt.pop("NOT_RUN_PENDING_OWNER")
    g["counts"] = cnt
    return g
def r_fresh(d, st):
    d = pick(d, ["generated_utc", "claim", "cell_status_counts", "frozen_weights_sha256", "games", "available", "source_mtime_utc", "label"])
    csc = dict(d.get("cell_status_counts") or {})
    if "PENDING_OWNER" in csc: csc[NOT_SHOWN] = csc.pop("PENDING_OWNER")
    d["cell_status_counts"] = csc
    d["games"] = {gid: fresh_game(g, st) for gid, g in (d.get("games") or {}).items()}
    if "label" in d: d["label"] = "Second-host copy of the 64-cell grid run; not the release. " + PUBLIC_DISCLAIMER
    return d

def r_grid(d, st):
    d = pick(d, ["available", "built_utc", "source_generated_utc", "source_mtime_utc", "label", "horizons", "games"])
    return d
def r_stack(d, st):
    d = pick(d, ["built_utc", "label", "grade", "verified", "claim", "formula", "coefficients", "coefficients_sha256", "addendum",
                 "dev_evidence", "member_versions", "games", "n_games", "status_counts"])
    return d
def r_chain(d, st):
    d = pick(d, ["built_utc", "label", "chain", "coverage", "markets", "games"])
    d["label"] = "UNCALIBRATED in-game remaining-score ladders: raw engine paths from the live checkpoint state, no calibration; outcome-blind; no edge claim. " + PUBLIC_DISCLAIMER
    return d
def r_cov(d, st):
    d = pick(d, ["built_utc", "red_after_s", "latency_basis", "hz1_mode", "observer_heartbeat", "slate_rule", "totals", "games",
                 "coverage_monitor", "source_age_s", "gaps", "errors"])
    if "gaps" in d:                                        # operational coverage gaps (caveats), renamed so the key survives the filter
        d["known_limitations"] = d.pop("gaps")
    for g in d.get("games", []):                           # per-cell market-informed counters
        for dec in g.get("decisions", []):
            for host in ("mac", "hz1"):
                cells = (dec.get(host) or {}).get("cells")
                if isinstance(cells, dict) and "market_informed" in cells:
                    cells["not_shown"] = cells.pop("market_informed")
    return d

# manual board: explicit allowlists at each level (the only file that carries market rows)
MB_GAME = ["available", "reason", "gid", "away", "home", "slate_et", "tip_utc", "calibration_serving", "served_full_variant",
           "in_progress", "in_progress_note", "payloads", "markets"]
MB_PAY = ["available", "reason", "sha_ok", "ready_utc", "cutoff_utc", "tip_utc", "n_paths", "source", "evidence"]
MB_MKT = ["key", "group", "title", "calibration", "model_label", "rows", "n_rows", "evidence", "interval_basis", "rows_basis", "period", "mean", "sd"]
MB_ROW = ["line", "side", "strike", "model", "alt", "no_model_reason", "player", "p_play", "protected", "caveat", "calibration"]
def r_board(d, st):
    out = pick(d, ["built_utc", "calibration_serving", "errors"])
    games = []
    for g in d.get("games", []):
        g2 = pick(g, MB_GAME)
        if isinstance(g2.get("payloads"), dict):
            g2["payloads"] = {k: pick(v, MB_PAY) for k, v in g2["payloads"].items() if isinstance(v, dict)}
        mk = []
        for m in g.get("markets", []):
            m2 = pick(m, MB_MKT)
            rows = []
            for r in m.get("rows", []):
                if r.get("model") is None and r.get("alt") is None:
                    st.cat["rows_without_model_omitted"] += 1; continue   # such rows exist only as market-side listings
                rows.append(pick(r, MB_ROW))
            if not rows: continue
            m2["rows"] = rows; m2["n_rows"] = len(rows)
            mk.append(m2)
        g2["markets"] = mk
        games.append(g2)
    out["games"] = games
    return out

def omit(why): return ("OMIT", why)
SCHEMAS = {
    "slate_data.json": r_slate, "live_data.json": r_live, "periods_data.json": r_periods,
    "periods_calibrated.json": r_periods_cal, "fresh64_data.json": r_fresh, "fresh64_hz1_data.json": r_fresh,
    "manual_board.json": r_board, "ingame_chain.json": r_chain, "decision_coverage.json": r_cov,
    "grid_winner.json": r_grid, "stack_winner.json": r_stack,
    "kalshi_data.json": omit("market quotes: provider permission pending, private"),
    "drift_families.json": omit("market-quote drift comparison: provider permission pending, private"),
}

# ---------------------------------------------------------------- scan
def scan(o, path="$"):
    """Yield (path, text) for every key or string value that still matches a forbidden pattern."""
    if isinstance(o, dict):
        for k, v in o.items():
            if bad_str(k) == "forbidden_text" or bad_key(k): yield (path + "/" + k, "key")
            yield from scan(v, path + "/" + k)
    elif isinstance(o, list):
        for i, v in enumerate(o): yield from scan(v, "%s[%d]" % (path, i))
    elif isinstance(o, str):
        if bad_str(o): yield (path, o[:80])

def sha(b): return hashlib.sha256(b).hexdigest()

def atomic_write(dst: Path, data: bytes):
    fd, tmp = tempfile.mkstemp(dir=dst.parent, prefix="." + dst.name + ".")
    try:
        with os.fdopen(fd, "wb") as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, 0o644); os.replace(tmp, dst)
    except BaseException:
        if os.path.exists(tmp): os.unlink(tmp)
        raise

def count_fields(o):
    if isinstance(o, dict): return len(o) + sum(count_fields(v) for v in o.values())
    if isinstance(o, list): return sum(count_fields(v) for v in o)
    return 0

def filter_feed(files):
    """files: {name: parsed_json}. Returns (public {name: obj}, manifest dict, report dict, violations list). Pure."""
    public, report, omitted = {}, {"files": {}, "omitted": {}}, {}
    cat_total = Counter(); stripped = {}
    for name in sorted(files):
        rule = SCHEMAS.get(name)
        if rule is None:
            omitted[name] = "no schema rule (fail closed)"; continue
        if isinstance(rule, tuple):
            omitted[name] = rule[1]; continue
        src = copy.deepcopy(files[name]); before = count_fields(src)
        st = Stats()
        try:
            shaped = rule(src, st)
        except Exception as e:                              # a rule that cannot run on this shape must not leak
            omitted[name] = "rule failed: %s: %s" % (type(e).__name__, e); continue
        clean = sanitize(shaped, st)
        if clean is _DROP: omitted[name] = "whole document matched a forbidden pattern"; continue
        public[name] = clean
        after = count_fields(clean)
        report["files"][name] = {"fields_before": before, "fields_after": after, "fields_removed": before - after,
                                 "dropped_keys": dict(st.keys.most_common()), "categories": dict(st.cat)}
        stripped[name] = {"fields_before": before, "fields_after": after, "fields_removed": before - after,
                          "market_field_drops": st.cat["market_field"] + st.cat["market_text"],
                          "path_text_drops": st.cat["path_text"], "not_shown_cells": st.cat["l5_cells_replaced"],
                          "rows_without_model_omitted": st.cat["rows_without_model_omitted"]}
    report["omitted"] = omitted
    man = {"public_mode": True, "disclaimer": PUBLIC_DISCLAIMER,
           "generated_utc": datetime.now(timezone.utc).isoformat(), "files": {},
           "stripped_fields": stripped, "omitted_count": len(omitted)}
    for n, obj in public.items():
        b = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
        man["files"][n] = {"sha256": sha(b), "bytes": len(b)}
    violations = [(n, p, t) for n, o in list(public.items()) + [("feed_manifest.json", man)] for p, t in scan(o)]
    return public, man, report, violations

def run(src: Path, out: Path, report_path=None):
    files = {}
    for p in sorted(src.glob("*.json")):
        if p.name == "feed_manifest.json": continue
        try: files[p.name] = json.loads(p.read_bytes())
        except Exception as e: print("skip %s: invalid json (%s)" % (p.name, e), file=sys.stderr)
    public, man, report, viol = filter_feed(files)
    if viol:
        print("PUBLIC FEED SCAN FAILED: %d forbidden key/value(s); NOTHING WRITTEN" % len(viol), file=sys.stderr)
        for v in viol[:20]: print("  %s %s : %s" % v, file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    for n, obj in public.items():
        b = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode()
        assert sha(b) == man["files"][n]["sha256"]
        atomic_write(out / n, b)
    atomic_write(out / "feed_manifest.json", json.dumps(man, indent=1).encode())
    for p in out.glob("*.json"):                           # remove stale files that are no longer part of the public set
        if p.name not in public and p.name != "feed_manifest.json": p.unlink()
    for n, r in report["files"].items():
        print("%-26s fields %7d -> %7d (removed %d)" % (n, r["fields_before"], r["fields_after"], r["fields_removed"]))
    for n, why in report["omitted"].items(): print("%-26s OMITTED: %s" % (n, why))
    print("public feed: %d files + feed_manifest.json -> %s (scan clean)" % (len(public), out))
    if report_path: Path(report_path).write_text(json.dumps(report, indent=1))
    return 0

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--in", dest="src", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--report", help="private detailed report path (never publish)")
    a = ap.parse_args()
    if Path(a.src).resolve() == Path(a.out).resolve(): sys.exit("--in and --out must differ")
    sys.exit(run(Path(a.src), Path(a.out), a.report))

if __name__ == "__main__":
    main()
