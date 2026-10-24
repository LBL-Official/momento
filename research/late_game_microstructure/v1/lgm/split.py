"""Eligibility (data completeness only) and the locked chronological split, per config/split_rule_v1.md (+A1, A2).

Usage: python -m lgm.split [--write]   (prints the audit; --write locks config/split_v1.json once, never overwrites)
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone

import duckdb
import pandas as pd

from . import V1
from . import data as D

EXCLUDED_FROM_OOS = {"KXNBAGAME-26OCT23NOPUTA": "hypothesis_source"}


def audit() -> pd.DataFrame:
    g = D.games().copy()
    con = duckdb.connect()
    gens = con.sql(f"select * from read_parquet('{D.DER / 'gens.parquet'}')").df()
    ctl = con.sql(f"select * from read_parquet('{D.DER / 'ctl.parquet'}')").df()
    a = D.all_actions()
    rows = []
    for gk, r in g.iterrows():
        why = []
        if not str(r.game_id).startswith("002"):
            why.append("not regular season")
        if not r.final or pd.isna(r.end_ns):
            why.append("not final in league feed")
            rows.append({"game_key": gk, "eligible": False, "why": "; ".join(why)})
            continue
        q4, end = int(r.q4_start_ns), int(r.end_ns)
        need_to = end + 30_000_000_000
        for team in (r.away, r.home):
            t = f"{gk}-{team}"
            gt = gens[gens.ticker == t]
            cover = gt[(gt.start_wall <= q4) & ((gt.end_wall >= need_to) |
                                                ((gt.end_reason == "NEW_SNAPSHOT") & (gt.end_wall > end)) |
                                                (gt.end_reason == "END_OF_DATA") & (gt.end_wall >= need_to))]
            if cover.empty:
                why.append(f"{team} book not one exact generation over Q4..buzzer+30s")
        ga = a[(a.game_key == gk) & (a.period >= 4)]
        if ga.time_actual_ns.isna().any() or ga.empty:
            why.append("Q4 actions without timeActual")
        bad = ctl[(ctl.wall_ns >= q4) & (ctl.wall_ns <= need_to) &
                  ctl.ev.str.contains("DROPPED|RESTART|DISCONNECT|SEQ_GAP|SEQ_REORDER|connect", case=False)]
        if len(bad):
            why.append(f"collector events in window: {sorted(set(bad.ev))}")
        rows.append({"game_key": gk, "eligible": not why, "why": "; ".join(why)})
    out = pd.DataFrame(rows).set_index("game_key").join(g[["tip_utc", "end_first_seen_ns", "game_id"]])
    return out


def choose(au: pd.DataFrame) -> dict:
    el = au[au.eligible].copy()
    el["k1"] = el.tip_utc.astype("int64")
    el["k2"] = el.end_first_seen_ns.astype("int64")
    el = el.reset_index().sort_values(["k1", "k2", "game_key"], ascending=[False, False, True])
    cand = el[~el.game_key.isin(EXCLUDED_FROM_OOS)]
    oos = list(cand.game_key.iloc[:5])
    dev = sorted(set(el.game_key) - set(oos), key=lambda k: (au.loc[k, "tip_utc"], k))
    return {"oos": oos, "dev": dev, "hypothesis_source": [k for k in EXCLUDED_FROM_OOS if k in dev],
            "ineligible": {k: au.loc[k, "why"] for k in au.index if not au.loc[k, "eligible"]}}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    au = audit()
    print(au[["tip_utc", "eligible", "why"]].to_string())
    s = choose(au)
    print(json.dumps(s, indent=1))
    if "--write" in argv:
        if D.SPLIT.exists():
            raise SystemExit("split_v1.json already locked; never overwritten")
        rule = (V1 / "config" / "split_rule_v1.md").read_bytes()
        s["rule_sha256"] = hashlib.sha256(rule).hexdigest()
        s["locked_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        D.SPLIT.write_text(json.dumps(s, indent=1))
        print("locked", D.SPLIT)


if __name__ == "__main__":
    main()
