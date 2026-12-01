"""Derive the READ-ONLY public package from the owner's `momento-ncaab/` (which stays untouched). Run: python3 tools/derive.py
Copies only the read paths (Kalshi public REST + ESPN) and removes, for real: the order path, the demo bot, the ticket UI, Pinnacle, disk logging, account reads."""
import re, shutil
from pathlib import Path
SRC = Path(__file__).resolve().parents[2] / "momento-ncaab"; DST = Path(__file__).resolve().parents[1]

def sub(s, a, b, n=1):
    assert s.count(a) >= 1, a[:80]
    return s.replace(a, b) if n == 0 else s.replace(a, b, n)

for f in ("calc.py", "dists.py", "house.py"): shutil.copy(SRC / f, DST / f)
for f in ("games.json", "policy_eval.json", "replay_vamarq.json", "validation.json"): shutil.copy(SRC / "hist" / f, DST / "hist" / f)
for f in ("decision.js", "identity.js", "logo.png"): shutil.copy(SRC / "web" / f, DST / "web" / f)
dj = (DST / "web/decision.js").read_text().replace("Orders placed elsewhere are not touched by this file.", "This file only computes; nothing here acts on the exchange.")
dj = dj.replace("Displayed exit depth: orders available in the snapshot", "Displayed exit depth: bids available in the snapshot")
(DST / "web/decision.js").write_text(dj)
cp = (DST / "calc.py").read_text().replace("No I/O, no orders.", "No I/O.")
(DST / "calc.py").write_text(cp)

s = (SRC / "server.py").read_text()
s = sub(s, "import calc, house, scalp, dists, orders, autobot, autoreport, lots, exits, pin", "import calc, house, dists")
s = re.sub(r"PIN = pin\.Board\(\).*\n", "", s)
s = sub(s, 'LOGDIR = Path.home() / "MomentoArchive" / "momento-ncaab" / "ladder"\n', "")
s = sub(s, "    LOGDIR.mkdir(parents=True, exist_ok=True)\n", "")
a = s.index('                snap = {"ts": round(now, 2)'); b = s.index("                for r in ev[\"rungs\"]:\n                    if now - _last_log")
s = s[:a] + '                left = g["left"]\n' + s[b:]
s = sub(s, "; asyncio.create_task(auto_loop())", "")
s = sub(s, "async def card(ticker: str, gid: str, strike: float | None = None, qty: float = 0, avg: float | None = None, orders: str = \"\"):", "async def card(ticker: str, gid: str, strike: float | None = None, qty: float = 0, avg: float | None = None):")
a = s.index("    # open orders are kept SEPARATE from held inventory"); b = s.index("    if qty > 0:\n        sizes = [100, 400, 800]")
s = s[:a] + s[b:]
s = sub(s, "    pfit = PIN.for_kalshi(ev[\"teams\"][0], ev[\"teams\"][1], ev.get(\"start\")) if ev.get(\"teams\") and ev[\"teams\"][0] else None\n", "    pfit = None\n")
a = s.index("        if pfit:"); b = s.index("        row[\"breakeven_p\"]")
s = s[:a] + s[b:]
s = re.sub(r'        sc\["dyn"\] = \{h: scalp\.now_state\(.*\n', '        sc["dyn"] = {}\n', s)
a = s.index("# ----------------------------------------------------------------------------------------------- order ticket"); b = s.index('@app.get("/")')
s = s[:a] + s[b:]
s = s.replace('"""Batch order books (cached 2 s). Returns ticker -> {yes:[(p,q)], no:[(p,q)]} best-first. base=None: production; pass orders.api_base() for the demo exchange."""', '"""Batch order books (cached 2 s). Returns ticker -> {yes:[(p,q)], no:[(p,q)]} best-first."""')
s = re.sub(r'            "pin": \(\{k: pfit\[k\].*\n', "", s)
s = s.replace('"pre-resting vs reactive order comparison (queue, latency, partial fills, exit depth)"', '"pre-resting vs reactive placement comparison (queue, latency, partial fills, exit depth)"')
s = s.replace("    pfit = None\n", "")
s = s.replace("if pfit else None", "if False else None")
(DST / "server.py").write_text(s)

h = (SRC / "web/index.html").read_text()
h = sub(h, "<b data-t=bot>BOT · rules · report</b>", "")
h = sub(h, "<div id=tticket></div><div id=tords></div>", "")
h = sub(h, '<div id=bv style="display:none"></div>', "")
h = sub(h, "else if(t==='bot'&&window.drawBot){BOTT=0;drawBot()}", "")
h = sub(h, ";if(window.drawTicket)drawTicket()}", "}")
h = sub(h, 'ORD&&ORD.connected&&ORD.position&&ORD.position.ticker===t?ORD.position:null', "null")
h = sub(h, '</script><script src="/static/ticket.js"></script></body>', "</script></body>")
h = re.sub(r' <label>Open orders \(qty@¢, …\) — separate from held<br><input id=po value="\$\{p\.orders\?\?\'\'\}" placeholder="300@47" style="width:170px"></label>\n', "", h)
h = sub(h, "['pq','pa','po','pl']", "['pq','pa','pl']")
h = sub(h, ",orders:$('#po').value", "")
h = sub(h, "&orders=${encodeURIComponent(p.orders||'')}", "")
h = re.sub(r"   <div class=cell><div class=k>Open orders \(not held\)</div>.*\n", "", h)
h = re.sub(r"<label>Open orders<input id=po value=\"\$\{p\.orders\?\?''\}\" placeholder=\"300@47\"></label>", "", h)
h = re.sub(r"\$\{C\.orders&&C\.orders\.length\?' · open orders \(not held\): '\+C\.orders\.map\(o=>o\.qty\+'@'\+\(o\.price\*100\)\.toFixed\(0\)\+'¢'\)\.join\(', '\):''\}", "", h)
h = re.sub(r'<a [^>]*href="http://127\.0\.0\.1:3771"[^>]*>[^<]*</a>', '<a href="https://strykemachine.com/pace-spread/" style="color:inherit">Halftime pace-spread study &rarr;</a>', h)
h = sub(h, "<b data-t=trade>TRADE</b>", "<b data-t=trade>LADDER · decision</b>")
h = re.sub(r"([`'\"])/(api|static)/", r"\1\2/", h)       # relative URLs: the app works at / (local) and under a path prefix such as /pace-live/ (proxy)
h = re.sub(r"(?<![A-Za-z0-9_.])/static/", "static/", h)      # any remaining absolute asset URL (img src, CSS url())
(DST / "web/index.html").write_text(h)
import sys; sys.path.insert(0, str(Path(__file__).parent)); import strip_positions as SP
(DST / "calc.py").write_text(SP.calc_py((DST / "calc.py").read_text()))
(DST / "server.py").write_text(SP.server((DST / "server.py").read_text()))
(DST / "web/decision.js").write_text(SP.decision_js((DST / "web/decision.js").read_text()))
(DST / "web/index.html").write_text(SP.engine_html((DST / "web/index.html").read_text()))
print("derived")
