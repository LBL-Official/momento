"""Game metadata (neutral site, conference game, D-I status, venue) from the raw ESPN scoreboard responses in OUR
tape (s3://…/kalshi-archive/2026-27/tape/espn/<utc date>/). One evening segment per schedule date; the latest
response per game wins. Output: ~/MomentoArchive/ncaab/h2pace/panel/meta.parquet

  cd research/kalshi_archive/python && uv run --python 3.14 --with pyarrow --with pandas python ../../ncaab_h2_pace/meta.py
"""
import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "kalshi_archive/python"))
import pandas as pd  # noqa: E402
from momento_archive.tape import parse_http_resp, stream_segment  # noqa: E402

B = "s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27/tape/espn"
TMP = Path.home() / "MomentoArchive/ncaab/h2pace/espn_tape"
OUT = Path.home() / "MomentoArchive/ncaab/h2pace/panel/meta.parquet"


def segs(utc_day: date, hhmm: list[str]) -> list[str]:
    r = subprocess.run(["aws", "s3", "ls", f"{B}/{utc_day}/"], capture_output=True, text=True).stdout.splitlines()
    rows = [(ln.split()[1][:5], ln.split()[3]) for ln in r if ln.endswith(".mkt")]
    out = []
    for h in hhmm:
        c = [f for t, f in rows if t >= h]   # listing times are local (PT) upload times; good enough to spread picks
        if c and c[0] not in out:
            out.append(c[0])
    return out


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="d0", default="2026-11-02")
    ap.add_argument("--to", dest="d1", default="2026-11-24")
    a = ap.parse_args()
    TMP.mkdir(parents=True, exist_ok=True)
    meta = {}
    if OUT.exists():   # merge: keep earlier games, refresh the requested dates
        meta = {r["espn_id"]: r for r in pd.read_parquet(OUT).to_dict("records")}
    d = date.fromisoformat(a.d0)
    while d <= date.fromisoformat(a.d1):
        want = d.strftime("%Y%m%d")
        for day, hh in ((d, ["12:00", "16:00", "20:00"]), (d + timedelta(days=1), ["00:00"])):
            for f in segs(day, hh):
                p = TMP / f"{day}_{f}"
                if not p.exists():
                    subprocess.run(["aws", "s3", "cp", "--quiet", f"{B}/{day}/{f}", str(p)], check=True)
                for r in stream_segment(p).records():
                    if r.kind_name != "HTTP_RESP":
                        continue
                    m, body = parse_http_resp(r.payload)
                    u = m.get("url", "")
                    if "mens-college-basketball/scoreboard" not in u or f"dates={want}" not in u or m.get("status") != 200:
                        continue
                    if body[:2] == b"\x1f\x8b":
                        import gzip
                        body = gzip.decompress(body)
                    try:
                        events = json.loads(body).get("events", [])
                    except ValueError:
                        continue
                    for e in events:
                        comp = e["competitions"][0]
                        cs = comp["competitors"]
                        meta[e["id"]] = {"espn_id": e["id"], "sched_date": str(d), "neutral": comp.get("neutralSite"),
                                         "conf_game": comp.get("conferenceCompetition"),
                                         "venue": (comp.get("venue") or {}).get("fullName"),
                                         "d1_both": all(c["team"].get("conferenceId") for c in cs),
                                         "home_abbr": next((c["team"].get("abbreviation") for c in cs if c["homeAway"] == "home"), None),
                                         "away_abbr": next((c["team"].get("abbreviation") for c in cs if c["homeAway"] == "away"), None),
                                         "home_conf": next((c["team"].get("conferenceId") for c in cs if c["homeAway"] == "home"), None),
                                         "away_conf": next((c["team"].get("conferenceId") for c in cs if c["homeAway"] == "away"), None),
                                         "notes": "; ".join(n.get("headline", "") for n in comp.get("notes") or [])}
        print(d, len(meta), flush=True)
        d += timedelta(days=1)
    pd.DataFrame(meta.values()).to_parquet(OUT)
    print("->", OUT, len(meta))


if __name__ == "__main__":
    main()
