"""Build per-minute NBA score paths from the NBA liveData play-by-play (rotations archive) into hist/games.json, same schema as
momento-ncaab/hist_build.py (tp/mg at game minutes 0..48, ot, season, gid, f1/s2/hm for the first half, lc1, vol1, pt) plus quarter totals q.
As-of discipline: tp[m]/mg[m] use only actions whose elapsed regulation time is <= m*60 (the last known score at that clock).
Closing total `pt` comes from the ESPN summary pickcenter (2025-26 only; ~80% of games) matched on date + teams; otherwise None.
Regular season only. Pure stdlib. Research only."""
import glob, gzip, json, re, sqlite3, statistics as st, sys
from pathlib import Path
RAW = Path.home() / "MomentoArchive/rotations/data/raw"; DB = Path.home() / "MomentoArchive/rotations/data/nba.sqlite"
OUT = Path(__file__).parent / "hist" / "games.json"
ALIAS = {"NY": "NYK", "SA": "SAS", "GS": "GSW", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX", "BKN": "BKN"}
L = 48

def secs(c):
    m = re.match(r"PT(\d+)M([\d.]+)S", c or ""); return int(m.group(1)) * 60 + float(m.group(2)) if m else None

def parse(path, season, gid):
    a = json.load(gzip.open(path)); rows = []
    for x in a:
        if x.get("scoreHome") in (None, "") or x.get("scoreAway") in (None, ""): continue
        c = secs(x.get("clock")); p = x.get("period")
        if c is None or not p: continue
        rows.append((x["orderNumber"], p, c, int(x["scoreHome"]), int(x["scoreAway"])))
    if not rows: return None
    rows.sort()
    for i in range(len(rows) - 1):                                   # scores must never decrease in play order
        if rows[i][3] > rows[i + 1][3] or rows[i][4] > rows[i + 1][4]: return None
    reg = [r for r in rows if r[1] <= 4]; otr = [r for r in rows if r[1] > 4]
    if not reg or reg[-1][2] > 1: return None
    def el(r): return (r[1] - 1) * 720 + (720 - r[2])
    tp, mg, j, cur = [], [], 0, (0, 0)
    for m in range(L + 1):
        while j < len(reg) and el(reg[j]) <= m * 60: cur = (reg[j][3], reg[j][4]); j += 1
        tp.append(cur[0] + cur[1]); mg.append(cur[0] - cur[1])
    fin = rows[-1]; ot = (fin[3] + fin[4]) - tp[L]
    if tp[L] != reg[-1][3] + reg[-1][4]: return None
    ms = mg[:25]; diffs = [ms[i + 1] - ms[i] for i in range(24)]; lead = lc = 0
    for r in rows:
        if r[1] > 2: break
        s = ((r[3] - r[4]) > 0) - ((r[3] - r[4]) < 0)
        if s:
            if lead and s != lead: lc += 1
            lead = s
    return dict(tp=tp, mg=mg, ot=ot, season=season, gid=gid, f1=tp[24], s2=tp[48] - tp[24], hm=mg[24], lc1=lc, vol1=round(st.pstdev(diffs), 3),
                maxlead1=max(abs(x) for x in ms), q=[tp[12], tp[24] - tp[12], tp[36] - tp[24], tp[48] - tp[36]], pt=None)

def espn_totals():
    out = {}
    for f in glob.glob(str(RAW / "espn" / "summary_*.json.gz")):
        try:
            d = json.load(gzip.open(f)); comp = d["header"]["competitions"][0]
            ou = next((float(p["overUnder"]) for p in d.get("pickcenter") or [] if p.get("overUnder")), None)
            tm = {c["homeAway"]: ALIAS.get(c["team"]["abbreviation"], c["team"]["abbreviation"]) for c in comp["competitors"]}
            if ou: out[(comp["date"][:10], tm["home"], tm["away"])] = ou
        except Exception: continue
    return out

def main():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    G = {r[0]: r for r in con.execute("select gid,season,date,tip,home,away,home_pts,away_pts from games where stype='regular' and has_pbp=1")}
    tot = espn_totals(); out = []; skipped = 0; npt = 0
    import datetime as dt
    for gid, (g, season, date, tip, home, away, hp, ap) in G.items():
        f = RAW / season / f"{gid}_pbp.json.gz"
        if not f.exists(): continue
        r = parse(f, season, gid)
        if not r or r["tp"][48] + r["ot"] != hp + ap: skipped += 1; continue
        tipd = dt.datetime.fromisoformat(tip.replace("Z", "+00:00"))
        for k in (tipd.date(), (tipd + dt.timedelta(days=1)).date(), (tipd - dt.timedelta(days=1)).date()):
            if (k.isoformat(), home, away) in tot: r["pt"] = tot[(k.isoformat(), home, away)]; npt += 1; break
        r["date"] = date; out.append(r)
    out.sort(key=lambda r: (r["date"], r["gid"]))
    OUT.write_text(json.dumps(out, separators=(",", ":")))
    import collections
    print(len(out), "games ->", OUT, "skipped", skipped, "with pt", npt, dict(collections.Counter(r["season"] for r in out)))

if __name__ == "__main__": main()
