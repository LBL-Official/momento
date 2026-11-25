"""Next test, step 3 (motivating order): align order submission, fills, our ESPN scoreboard/summary receipts,
play receipts and the executable NO bid at +15/30/60 s, App State vs Yale (ESPN 401929285), 2026-11-24.

Inputs (ours): raw ESPN tape segments (HTTP_RESP, receipt = record wall_ns), the 113 ladder ticker frames from the
raw Kalshi tape (motivating_tape.py output) and the account order/fills (GET).

  cd research/kalshi_archive/python && uv run --python 3.14 --with pyarrow python ../../ncaab_h2_pace/mto/motivating_replay.py
"""
import glob
import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kalshi_archive/python"))
from momento_archive.tape import parse_http_resp, stream_segment  # noqa: E402

A = Path.home() / "MomentoArchive/ncaab/h2pace"
GID = "401929285"
TICK = "KXNCAAMBTOTAL-26NOV24APPYALE-113"
iso = lambda ns: datetime.fromtimestamp(ns / 1e9, timezone.utc).strftime("%H:%M:%S.%f")[:-3]  # noqa: E731
ns_of = lambda s: int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1e9)  # noqa: E731


def main():
    sb, plays_first = [], {}
    for seg in sorted(glob.glob(str(A / "espn_tape/appyale/*.mkt"))):
        for r in stream_segment(seg).records():
            if r.kind_name != "HTTP_RESP":
                continue
            m, body = parse_http_resp(r.payload)
            u = m.get("url", "")
            if "mens-college-basketball" not in u or m.get("status") != 200:
                continue
            if body[:2] == b"\x1f\x8b":
                import gzip as gz
                body = gz.decompress(body)
            try:
                j = json.loads(body)
            except ValueError:
                continue
            if "/scoreboard" in u:
                for e in j.get("events", []):
                    if e["id"] == GID:
                        c = e["competitions"][0]
                        sc = {x["homeAway"]: int(x["score"]) for x in c["competitors"]}
                        sb.append((r.wall_ns, e["status"]["type"]["shortDetail"], sc["away"], sc["home"]))
            elif "/summary" in u and f"event={GID}" in u:
                for p in j.get("plays", []):
                    if p["id"] not in plays_first:
                        plays_first[p["id"]] = (r.wall_ns, p.get("wallclock"), p["period"]["number"], p["clock"]["displayValue"],
                                                p.get("awayScore"), p.get("homeScore"), (p.get("text") or "")[:50])
    # changes only
    sbc, last = [], None
    for x in sorted(sb):
        if x[1:] != last:
            sbc.append(x); last = x[1:]
    quotes = []
    for ln in gzip.open(A / "appyale_tape.jsonl.gz", "rt"):
        o = json.loads(ln)
        if o["type"] == "ticker" and o["msg"]["market_ticker"] == TICK:
            quotes.append((o["wall_ns"], float(o["msg"]["yes_bid_dollars"]), float(o["msg"]["yes_ask_dollars"])))
    quotes.sort()

    def nobid(t):
        q = [x for x in quotes if x[0] <= t]
        return (round(1 - q[-1][2], 2), round(1 - q[-1][1], 2)) if q else (None, None)

    acct = json.load(open(A / "appyale_account.json"))
    order_ns = ns_of("2026-11-24T21:08:08.496631Z")
    events = [("ORDER submitted (NO 44c x600, later 800)", order_ns)]
    events += [(f"FILL {f['count_fp']} @ NO {f['no_price_dollars']}", ns_of(f["created_time"])) for f in acct["fills"]]
    lines = ["| UTC | Source | What | NO bid/ask (113) | +15 s | +30 s | +60 s |", "|---|---|---|---|---|---|---|"]
    rows = [(t, "account", w) for w, t in events]
    rows += [(t, "ESPN scoreboard receipt", f"{d}: {a}-{h}") for t, d, a, h in sbc if order_ns - 300e9 <= t <= order_ns + 420e9]
    for pid, (t, wc, per, clk, a, h, txt) in plays_first.items():
        if order_ns - 120e9 <= t <= order_ns + 360e9 and per == 2:
            lag = (t - ns_of(wc)) / 1e9 if wc else None
            rows.append((t, f"ESPN play receipt (event {wc[11:19] if wc else '?'}, lag {lag:.0f}s)" if lag is not None else "ESPN play receipt",
                         f"{clk} {a}-{h} {txt}"))
    for t, src, what in sorted(rows):
        nb = nobid(t)
        plus = [nobid(t + dt * 1_000_000_000)[0] for dt in (15, 30, 60)]
        lines.append(f"| {iso(t)} | {src} | {what} | {nb[0]}/{nb[1]} | {plus[0]} | {plus[1]} | {plus[2]} |")
    out = "\n".join(lines)
    (Path(__file__).parent / "MOTIVATING_REPLAY.md").write_text(
        "# Motivating order replay: App State vs Yale, 2026-11-24 (our receipts, raw tape)\n\n"
        "NO bid/ask = 1 − YES ask / 1 − YES bid on the 113 strike (over 112.5) at that instant; +15/30/60 s = NO bid "
        "then. Scoreboard rows are shown when the scoreboard state changed. Play rows are the first summary poll "
        "containing the play; lag = our receipt − ESPN event wallclock.\n\n" + out + "\n")
    print(out)


if __name__ == "__main__":
    main()
