"""Derive the READ-ONLY hosted "ITM Pace Trade" package from the owner's local desks. Run: python3 tools/derive.py
Sources (never edited): momento-nba/ (the live desk: NBA :3761, NCAAB :3771 via MOMENTO_LEAGUE), momento-ncaab/ shared modules, momento-pace-public/ (read-only NCAAB quant engine).
Removed for real: the order path (orders.py, /api/order*, /api/orders, token, ticket UI, B/Enter/Esc), the demo bot + Bot tab, the Maker panel (Pinnacle-based), Pinnacle, account reads."""
import re, shutil
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; DST = Path(__file__).resolve().parents[1]
NBA, NCAAB, PUB = ROOT / "momento-nba", ROOT / "momento-ncaab", ROOT / "momento-pace-public"

def sub(s, a, b, n=1):
    assert a in s, "missing: " + a[:90]
    return s.replace(a, b) if n == 0 else s.replace(a, b, n)

# ---------------------------------------------------------------- desk (both leagues)
for f in ("edges.py", "nba_quant.py"): shutil.copy(NBA / f, DST / "desk" / f)
for f in ("calc.py", "house.py", "dists.py"): shutil.copy(NCAAB / f, DST / "desk" / f)
for f in ("games.json", "validation.json"): shutil.copy(NBA / "hist" / f, DST / "desk/hist" / f)
for f in ("quant.html", "logo.png"): shutil.copy(NBA / "web" / f, DST / "desk/web" / f)
dj = (NCAAB / "web/decision.js").read_text().replace("Orders placed elsewhere are not touched by this file.", "This file only computes; nothing here acts on the exchange.")
dj = dj.replace("Displayed exit depth: orders available in the snapshot", "Displayed exit depth: bids available in the snapshot")
(DST / "desk/web/decision.js").write_text(dj)
nq = (DST / "desk/nba_quant.py").read_text()
(DST / "desk/nba_quant.py").write_text(nq)
cp = (DST / "desk/calc.py").read_text().replace("No I/O, no orders.", "No I/O."); (DST / "desk/calc.py").write_text(cp)

s = (NBA / "server.py").read_text()
s = sub(s, 'sys.path.insert(0, str(HERE.parent / "momento-ncaab"))\n', "")
s = sub(s, "import calc, orders ", "import calc ")
s = re.sub(r'orders\.ALLOWED_HOSTS \|= .*\n', "", s)
s = sub(s, "\nasync def get(url, params=None):", "\nasync def _get(url, params=None):")
s = sub(s, "        r.raise_for_status(); return r.json()\n", "        r.raise_for_status(); return r.json()\nimport itm_guard\nget = itm_guard.limit(_get)               # every Kalshi / ESPN request goes through the shared token bucket\n")
s = sub(s, '"mode": orders.arming()["mode"]', '"mode": "READ-ONLY"')
a = s.index("# ------------------------------------------------------------------------------------------------ order ticket"); b = s.index("import edges, pin as _pinmod")
s = s[:a] + s[b:]
a = s.index("import edges, pin as _pinmod"); b = s.index('@app.get("/api/edges")')
s = s[:a] + "import edges\nPINB = None                                                      # no sportsbook data in the hosted build\n" + s[b:]
s = sub(s, "    import pin as _pin\n", "")
s = re.sub(r"    pfit = PINB\.for_kalshi\(.*\n", "    pfit = None\n", s)
s = sub(s, '"pin": ({k: pfit[k] for k in ("mu", "sigma", "age_s", "board_age_s", "live", "pin_game", "n", "resid_pp")} if pfit else None)}', '"pin": None}')
s = sub(s, 'ENGINE = {"url": "http://127.0.0.1:3751", "up": False, "ts": 0.0}', 'ENGINE = {"url": os.environ.get("ITM_ENGINE_URL", "http://127.0.0.1:3772/engine"), "up": False, "ts": 0.0}')
s = sub(s, 'ENGINE["url"] + "/api/order/status"', 'ENGINE["url"] + "/api/state"')
s = sub(s, 'return FileResponse(HERE.parent / "momento-ncaab" / "web" / "decision.js", headers={"Cache-Control": "no-store"})', 'return FileResponse(WEB / "decision.js", headers={"Cache-Control": "no-store"})')
s = sub(s, '"""MOMENTO NBA: live NBA totals (full game + first half) ladders, game state, pace vs market-implied pace, order book, manual order ticket.\nPublic GETs (Kalshi market data, ESPN scoreboard). Orders go through ../momento-ncaab/orders.py: DRY unless the owner arms it; never automatic."""', '"""ITM Pace Trade (hosted, READ-ONLY): live totals ladders, game state, pace vs market-implied pace, order book. Public GETs only (Kalshi market data, ESPN)."""')
s = sub(s, '@app.get("/")\nasync def index()', '@app.get("/quant")\nasync def quant_page(): return FileResponse(WEB / "quant.html", headers={"Cache-Control": "no-store"})\n\n@app.get("/")\nasync def index()')
(DST / "desk/desk_server.py").write_text(s)

h = (NBA / "web/index.html").read_text()
h = re.sub(r'<button data-v=maker class="[^"]*" title="[^"]*">Maker</button>', "", h)
h = sub(h, "${ST.engine.native?'':`<button data-v=bot class=\"${UI.view==='bot'?'on':''}\">Bot</button>`}", "")
a = h.index("/* ---------- ticket */"); b = h.index("function toggleFS(){")
stub = ("/* ---------- read-only build: no ticket, no orders */\n"
        "function bestBid(){const B=BK.d&&BK.d.ticker===selTicker()?BK.d:null;return B&&B.no_bids[0]?Math.round(B.no_bids[0][0]*100):null}\n"
        "function bestAsk(){const B=BK.d&&BK.d.ticker===selTicker()?BK.d:null;return B&&B.no_asks[0]?Math.round(B.no_asks[0][0]*100):null}\n"
        "function drawTicket(){const el=$('#ticket');if(el)el.innerHTML='<div class=note>Read-only view: no ordering from this page.</div>'}\nfunction drawOrders(){}\nfunction refreshTicketLive(){}\n\n")
h = h[:a] + stub + h[b:]
h = re.sub(r'    <div class=sec><h4><span>Ticket · post-only NO bid \(under\)</span><span id=tmode></span></h4><div id=ticket></div></div>\n    <div class=sec><h4><span>Resting orders</span></h4><div id=olist></div></div>`;', '    <div class=sec><h4><span>Read-only</span></h4><div id=ticket></div></div>`;', h)
h = re.sub(r"async function pollOrders\(\).*\n", "", h); h = re.sub(r"async function initOrders\(\).*\n", "", h)
h = sub(h, "pollBook();pollOrders();initOrders();", "pollBook();")
h = sub(h, "<span><kbd>B</kbd> stage bid <kbd>Enter</kbd> confirm <kbd>Esc</kbd> cancel</span>", "")
h = sub(h, "  else if((k==='b'||k==='B')&&tag!=='input'){const b=$('#stage');if(b)b.click()}\n  else if(k==='Enter'){const b=$('#conf');if(b){ev.preventDefault();b.click()}}\n  else if(k==='Escape'){if(STG.s){STG.s=null;drawTicket()}}});", "  });")
h = sub(h, "v=(UI.view==='maker'||eng)?UI.view:'trade'", "v=eng?UI.view:'trade'")
h = re.sub(r"if\(first\)fr\.innerHTML=`<div class=fnote id=fnote></div><iframe id=f-maker data-src=\"/static/maker\.html\"></iframe>`;", "if(first)fr.innerHTML=`<div class=fnote id=fnote></div>`;", h)
h = re.sub(r"<iframe id=f-quant data-src=\"\$\{ST\.engine\.native\?'/static/quant\.html':ST\.engine\.url\+'/\?embed=analysis'\}\"></iframe>\$\{ST\.engine\.native\?'':`<iframe id=f-bot data-src=\"\$\{ST\.engine\.url\}/\?embed=bot\"></iframe>`\}", "<iframe id=f-quant data-src=\"${ST.engine.native?'static/quant.html':'engine/?embed=analysis'}\"></iframe>", h)
h = sub(h, "[['#f-maker','maker'],['#f-quant','quant'],['#f-bot','bot']]", "[['#f-quant','quant']]")
h = sub(h, "(maker||ST.engine.native)?location.origin:ST.engine.url", "location.origin")
h = re.sub(r"([`'\"])/(api|static)/", r"\1\2/", h)
h = sub(h, "window.open(`/?solo=1#/g/", "window.open(`?solo=1#/g/")
h = sub(h, '<a class="brand" href="/">', '<a class="brand" href="https://strykemachine.com/nba">')
h = sub(h, 'href="/static/logo.png"', 'href="static/logo.png"') if 'href="/static/logo.png"' in h else h
h = re.sub(r"(?<![A-Za-z0-9_.])/static/", "static/", h)
a = h.index("${hasPin?'<th title=\"Pinnacle de-vigged"); b = h.index("':''}", a) + len("':''}")
h = h[:a] + h[b:]
h = h.replace("drawOrders", "drawRO")
h = sub(h, "ST.engine.native?'static/quant.html'", "ST.engine.native?'quant'")
h = sub(h, "decision card, depth, ticket, orders */", "decision card, depth */")
h = sub(h, "read-only build: no ticket, no orders */", "read-only build: no ticket */")
h = sub(h, "$(maker?'#f-maker':UI.view==='quant'?'#f-quant':'#f-bot')", "$('#f-quant')")
a = h.index("${PN?`"); b = h.index("' · no Pinnacle line for this game'}", a) + len("' · no Pinnacle line for this game'}")
h = h[:a] + h[b:]
(DST / "desk/web/index.html").write_text(h)
q = (DST / "desk/web/quant.html").read_text()
q = re.sub(r"([`'\"])/api/", r"\1api/", q); (DST / "desk/web/quant.html").write_text(q)

# ---------------------------------------------------------------- engine (NCAAB quant, read-only; from momento-pace-public)
for f in ("calc.py", "dists.py", "house.py"): shutil.copy(PUB / f, DST / "engine" / f)
for f in ("games.json", "policy_eval.json", "replay_vamarq.json", "validation.json"): shutil.copy(PUB / "hist" / f, DST / "engine/hist" / f)
for f in ("index.html", "decision.js", "identity.js", "logo.png"): shutil.copy(PUB / "web" / f, DST / "engine/web" / f)
e = (PUB / "server.py").read_text()
e = sub(e, "\nasync def get(url, params=None):", "\nasync def _get(url, params=None):")
e = sub(e, "        r.raise_for_status(); return r.json()\n", "        r.raise_for_status(); return r.json()\nimport itm_guard\nget = itm_guard.limit(_get)\n")
(DST / "engine/engine_server.py").write_text(e)


# ---------------------------------------------------------------- pacing: slower market polls, round-robin live_data (the per-class buckets in desk/itm_guard.py enforce the rates)
ds = (DST / "desk/desk_server.py").read_text()
ds = sub(ds, 'repr(ex)[:200]\n        await asyncio.sleep(1)\n\nasync def poll_espn', 'repr(ex)[:200]\n        await asyncio.sleep(float(os.environ.get("ITM_MARKETS_S", "4")))\n\nasync def poll_espn')
old = """            tasks = []
            for g in list(S["games"].values()):
                e = find_event(g, "full")
                if g["state"] == "in" and e: tasks.append(_kx_one(g, e))
            if tasks: await asyncio.gather(*tasks)"""
new = """            cands = []
            for g in list(S["games"].values()):
                e = find_event(g, "full")
                if g["state"] == "in" and e: cands.append((g, e))
            cands.sort(key=lambda ge: (S["kx"].get(ge[0]["id"]) or {}).get("rx", 0))          # round robin: the stalest live game first
            tasks = [_kx_one(g, e) for g, e in cands[:int(os.environ.get("ITM_KX_N", "3"))]]
            if tasks: await asyncio.gather(*tasks)"""
ds = sub(ds, old, new)
old = """    if need: await asyncio.gather(*[_fetch_book(t) for t in need[:14]])
    return {t: _books[t] for t in tickers if t in _books}"""
new = """    for i in range(0, len(need), 40):                                  # ONE batched request per 40 tickers (the per-ticker endpoint cost 14 requests per ladder refresh)
        chunk = need[i:i + 40]
        try:
            r = await get(f"{KALSHI}/markets/orderbooks", [("tickers", t) for t in chunk]); tn = time.time()
            for ob in r.get("orderbooks", []):
                f = ob.get("orderbook_fp") or {}
                _books[ob["ticker"]] = (tn, {"yes": sorted(([float(p), float(q)] for p, q in f.get("yes_dollars") or []), reverse=True), "no": sorted(([float(p), float(q)] for p, q in f.get("no_dollars") or []), reverse=True)})
        except Exception as ex: S["book_err"] = repr(ex)[:200]
    return {t: _books[t] for t in tickers if t in _books}"""
ds = sub(ds, old, new)
ds = sub(ds, "async def fetch_books(tickers, ttl=2.0):", "async def fetch_books(tickers, ttl=float(os.environ.get(\"ITM_BOOK_TTL\", \"4.0\"))):")
(DST / "desk/desk_server.py").write_text(ds)
en = (DST / "engine/engine_server.py").read_text()
old = """            tasks = []
            for ev in list(S["events"].values()):
                g = match(ev)
                if g and g["state"] == "in": tasks.append(_kx_one(ev, g))
            if tasks: await asyncio.gather(*tasks)"""
new = """            cands = []
            for ev in list(S["events"].values()):
                g = match(ev)
                if g and g["state"] == "in": cands.append((ev, g))
            cands.sort(key=lambda eg: (S["kx"].get(eg[1]["id"]) or {}).get("rx", 0))
            tasks = [_kx_one(ev, g) for ev, g in cands[:int(os.environ.get("ITM_KX_N", "3"))]]
            if tasks: await asyncio.gather(*tasks)"""
en = sub(en, old, new)
en = sub(en, '            S["kalshi_err"] = repr(ex)\n        await asyncio.sleep(1)\n', '            S["kalshi_err"] = repr(ex)\n        await asyncio.sleep(float(os.environ.get("ITM_MARKETS_S", "4")))\n')
(DST / "engine/engine_server.py").write_text(en)
print("derived")

# ---------------------------------------------------------------- no positions in public builds (owner 2026-12-01): same rules as momento-pace-public/tools/strip_positions.py
import sys
sys.path.insert(0, str(PUB / "tools")); import strip_positions as SP
(DST / "desk/calc.py").write_text(SP.calc_py((DST / "desk/calc.py").read_text()))
(DST / "desk/web/decision.js").write_text(SP.decision_js((DST / "desk/web/decision.js").read_text()))
dh = (DST / "desk/web/index.html").read_text()
dh = sub(dh, ",mode:'entry',held:0,basis:null,autoSel:true}", ",mode:'entry',autoSel:true}")
dh = sub(dh, ", ORD={d:null,ok:0,status:null}", "")
dh = sub(dh, "mode=(ORD.status&&ORD.status.mode)||d.mode||'OFF'", "mode=d.mode||'OFF'")
dh = sub(dh, "const rk=[t,UI.mode,UI.scope,ORD.status&&ORD.status.mode,!!(ORD.d&&ORD.d.position&&ORD.d.position.ticker===t)].join('|');", "const rk=[t,UI.scope].join('|');")
dh = dh.replace("acct=ORD.d&&ORD.d.connected&&ORD.d.position&&ORD.d.position.ticker===t?ORD.d.position:null;", ";")
dh = dh.replace("acct=ORD.d&&ORD.d.connected&&ORD.d.position&&ORD.d.position.ticker===t?ORD.d.position:null,live=", "live=")
dh = sub(dh, "const B=BK.d&&BK.d.ticker===t?BK.d:null,;", "const B=BK.d&&BK.d.ticker===t?BK.d:null;") if "const B=BK.d&&BK.d.ticker===t?BK.d:null,;" in dh else dh
dh = sub(dh, "  const held=acct?acct.no_held:UI.held;\n", "")
a = dh.index("<div class=dctl><div class=seg id=dmode>"); b = dh.index("<div id=card></div>", a)
dh = dh[:a] + "<div class=dctl><span class=mut>Generic read-only calculator: exit depth and scoring at the size you type. Nothing here stores or shows anyone's holdings.</span></div>\n    " + dh[b:]
dh = re.sub(r"  el\.querySelectorAll\('#dmode button'\)\.forEach\(b=>b\.onclick=\(\)=>\{UI\.mode=b\.dataset\.m;save\(\);drawRight\(\)\}\);\n  const hi=\$\('#held'\);if\(hi\)hi\.oninput=e=>\{UI\.held=\+e\.target\.value\|\|0;drawCardOnly\(\)\};const bi=\$\('#basis'\);if\(bi\)bi\.oninput=e=>\{UI\.basis=e\.target\.value===''\?null:\+e\.target\.value;drawCardOnly\(\)\};\n", "", dh)
dh = sub(dh, "{mode:UI.mode,ticker:t,", "{mode:'entry',ticker:t,")
dh = sub(dh, ",Q:UI.qty,held:acct?acct.no_held:UI.held,basisC:UI.basis,manualInventory:!acct,", ",Q:UI.qty,")
dh = sub(dh, ";UI.mode=localStorage.getItem('mn_m')||UI.mode}catch(e){}", "}catch(e){}")
dh = sub(dh, ";localStorage.setItem('mn_m',UI.mode)}catch(e){}}", "}catch(e){}}")
(DST / "desk/web/index.html").write_text(dh)
print("positions stripped")
sys.path.insert(0, str(Path(__file__).parent)); import gui
(DST / "desk/desk_server.py").write_text(gui.server((DST / "desk/desk_server.py").read_text()))
(DST / "desk/web/index.html").write_text(gui.html((DST / "desk/web/index.html").read_text()))
print("gui applied")
