"""Build per-game halftime/second-half history from local ESPN summaries (P5-vs-P5, 2024-25 + 2025-26).
Pure stdlib. Output: hist/games.json. Research only. Closing total (pt) exists for 2025-26 only."""
import glob, json, os, statistics as st
from pathlib import Path
ROOT = Path("/Users/user/Desktop/Momento/Backtesting Suite/Data/NCAAB")
SEAS = {"2024-25": ROOT / "2024-2025/warehouse/raw/espn/summary", "2025-26": ROOT / "2025-2026/warehouse/raw/espn/summary"}
OUT = Path(__file__).parent / "hist" / "games.json"

def clk(s):
    s = str(s)
    if ":" in s: a, b = s.split(":"); return int(a) * 60 + float(b)
    return float(s)

def parse(path, season):
    d = json.load(open(path)); comp = d["header"]["competitions"][0]
    if comp.get("status", {}).get("type", {}).get("name") != "STATUS_FINAL": return None
    tm = {c["homeAway"]: c for c in comp["competitors"]}; hid, aid = tm["home"]["id"], tm["away"]["id"]
    rows, seen = [], set()
    for i, p in enumerate(d.get("plays") or []):
        if p["id"] in seen: continue
        seen.add(p["id"]); t = (p.get("team") or {}).get("id")
        rows.append(dict(i=i, per=p["period"]["number"], clk=clk(p["clock"]["displayValue"]), type=p["type"]["text"],
                         hs=int(p["homeScore"]), as_=int(p["awayScore"]), side="h" if t == hid else "a" if t == aid else None,
                         sv=1 if p.get("scoringPlay") else 0, pa=p.get("pointsAttempted") or 0))
    if not rows: return None
    rows.sort(key=lambda r: (r["per"], -r["clk"], r["i"]))
    g = {}
    for r in rows: g.setdefault((r["per"], r["clk"]), []).append(r)
    for k, v in g.items():
        h, a = max(x["hs"] for x in v), max(x["as_"] for x in v)
        for x in v: x["hs"], x["as_"] = h, a
    mono = all(rows[i]["hs"] <= rows[i+1]["hs"] and rows[i]["as_"] <= rows[i+1]["as_"] for i in range(len(rows)-1))
    if not mono: return None
    p1 = [r for r in rows if r["per"] == 1]; p2 = [r for r in rows if r["per"] == 2]
    if not p1 or not p2: return None
    h1, a1 = p1[-1]["hs"], p1[-1]["as_"]; h2, a2 = p2[-1]["hs"], p2[-1]["as_"]
    if p1[-1]["clk"] > 5 or p2[-1]["clk"] > 5: return None
    # path: margin at each game minute of the 1H, lead changes
    def margin_at(m):  # game minute m (0..20) of 1H -> margin (home-away) at that elapsed time
        best = (0, 0)
        for r in p1:
            if 1200 - r["clk"] <= m * 60: best = (r["hs"], r["as_"])
            else: break
        return best[0] - best[1]
    ms = [margin_at(m) for m in range(0, 21)]
    diffs = [ms[i+1] - ms[i] for i in range(20)]
    lead, lc = 0, 0
    for r in p1:
        mg = r["hs"] - r["as_"]; s = (mg > 0) - (mg < 0)
        if s != 0:
            if lead != 0 and s != lead: lc += 1
            lead = s
    reg = [r for r in rows if r["per"] <= 2]; pts_ot = [r for r in rows if r["per"] >= 3]
    tp, mgp, j, cur = [], [], 0, (0, 0)
    for m in range(0, 41):
        while j < len(reg) and (reg[j]["per"] - 1) * 1200 + (1200 - reg[j]["clk"]) <= m * 60: cur = (reg[j]["hs"], reg[j]["as_"]); j += 1
        tp.append(cur[0] + cur[1]); mgp.append(cur[0] - cur[1])
    ot = (pts_ot[-1]["hs"] + pts_ot[-1]["as_"] - (h2 + a2)) if pts_ot else 0
    rec = dict(tp=tp, mg=mgp, ot=ot, season=season, gid=os.path.basename(path)[:-5], f1=h1 + a1, s2=h2 + a2 - (h1 + a1), hm=h1 - a1,
               lc1=lc, vol1=round(st.pstdev(diffs), 3), maxlead1=max(abs(x) for x in ms),
               low_mid=sum(1 for x in ms if abs(x) <= 3), pt=None)
    for p in d.get("pickcenter") or []:
        if p.get("overUnder"): rec["pt"] = float(p["overUnder"]); break
    for side in ("h", "a"):
        for per, ps in ((1, p1), (2, p2)):
            q = [r for r in ps if r["side"] == side]
            rec[f"{side}{per}_3pa"] = sum(1 for r in q if r["pa"] == 3)
            rec[f"{side}{per}_3pm"] = sum(1 for r in q if r["pa"] == 3 and r["sv"] == 1)
            rec[f"{side}{per}_fta"] = sum(1 for r in q if r["type"] == "MadeFreeThrow")
            rec[f"{side}{per}_ftm"] = sum(1 for r in q if r["type"] == "MadeFreeThrow" and r["sv"] == 1)
            rec[f"{side}{per}_pf"] = sum(1 for r in q if r["type"] == "PersonalFoul")
            f = [r["clk"] for r in q if r["type"] == "PersonalFoul"]   # remaining clock at each team foul, in order
            rec[f"{side}{per}_f7"] = f[6] if len(f) >= 7 else None     # clock (s left) when team reached 7 (opponent in 1-and-1)
            rec[f"{side}{per}_f10"] = f[9] if len(f) >= 10 else None   # 10th (opponent in double bonus)
    return rec

out = []
for s, d in SEAS.items():
    for f in sorted(glob.glob(str(d / "*.json"))):
        try: r = parse(f, s)
        except Exception: r = None
        if r: out.append(r)
OUT.write_text(json.dumps(out, separators=(",", ":")))
print(len(out), "games ->", OUT, "with pt:", sum(1 for r in out if r["pt"]))
