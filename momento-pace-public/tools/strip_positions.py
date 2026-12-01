"""Public builds show NO position of anyone's: remove the held / basis / managing-position features for real (code, strings, storage keys, endpoint parameters).
Kept: the generic read-only entry calculator (exit capacity within 1c at a size the viewer types, scoring sentence)."""
import re

def sub(s, a, b):
    assert a in s, "missing: " + a[:90]
    return s.replace(a, b, 1)

def server(s):
    s = sub(s, ", qty: float = 0, avg: float | None = None):", "):")
    a = s.index("    if qty > 0:\n        sizes = [100, 400, 800]"); b = s.index('    out["scalp"] =', a); s = s[:a] + s[b:]
    s = sub(s, "async def ladder(gid: str, qty: float = 100, event: str | None = None, held: str | None = None, hqty: float = 0):", "async def ladder(gid: str, qty: float = 100, event: str | None = None):")
    a = s.index("    sw = None\n    if held and hqty > 0:"); b = s.index("    ok_rows = [r for r in rows if r[\"edge_c\"] is not None]", a)
    s = s[:a] + "    sw = None\n" + s[b:]
    s = s.replace("# ----------------------------------------------------------------------------------------------- position card", "# ----------------------------------------------------------------------------------------------- strike card")
    return s

def decision_js(d):
    d = d.replace("Manual trade decision card", "Trade decision card")
    a = d.index("    if (r.cap && inp.mode === 'manage' && inp.held > 0 && inp.basisC != null) {"); b = d.index("    return r;\n  }", a)
    d = d[:a] + d[b:]
    d = sub(d, "const mode = inp.mode === 'manage' ? 'MANAGING POSITION' : 'CONSIDERING ENTRY';", "const mode = 'CONSIDERING ENTRY';")
    d = sub(d, "if (r.cap && inp.mode === 'entry' && inp.book.asks) {", "if (r.cap && inp.book.asks) {")
    a = d.index("    if (r.manage) {"); b = d.index("    // scoring sentence", a)
    d = d[:a] + d[b:]
    return d

def engine_html(h):
    h = re.sub(r"let POS=\{\};try\{POS=JSON\.parse\(localStorage\.getItem\('mn_pos'\)\|\|'\{\}'\)\}catch\(e\)\{\}\n", "", h)
    a = h.index("const savePos="); b = h.index("async function fetchCard()")
    h = h[:a] + "function cardUrl(){const t=selRung[sel];return`api/card/${t}?gid=${sel}&strike=${selStrike[sel]}`}\n" + h[b:]
    h = sub(h, "<h3>Position card</h3>", "<h3>Strike card</h3>")
    h = sub(h, "Position card · IDENTITY MISMATCH", "Strike card · IDENTITY MISMATCH")
    h = sub(h, "const form=posForm(t);let body='';", "let body='';")
    h = sub(h, "d=C.decision,P=C.position,K=C.identity.strike", "K=C.identity.strike")
    m = re.search(r"  const posLine=P\?`.*?(<div class=cell><div class=k>Score · clock</div>.*?</div></div>)`:'<div class=mini[^']*>Enter quantity[^']*';\n", h, re.S)
    assert m, "posLine"
    h = h[:m.start()] + "  const posLine=`<div class=grid4>" + m.group(1) + "`;\n" + h[m.end():]
    a = h.index("   <div class=cell><div class=k>Full-size liquidation (net)</div>"); b = h.index("\n", a)
    h = h[:a] + h[b + 1:]
    a = h.index("  let dec='';if(d&&d.v_hold!=null)"); b = h.index("  const rate=", a)
    h = h[:a] + "  let dec='',tr='';\n" + h[b:]
    h = sub(h, "Position card · over ${R.rung.strike} · NO · ${t} <span class=pos>identity ✓</span></h3>${form}${body}</div>`;hookForm(t)}", "Strike card · over ${R.rung.strike} · NO · ${t} <span class=pos>identity ✓</span></h3>${body}</div>`}")
    h = sub(h, "const hp=POS[selRung[sel]]||{},hq=hp.qty>0?`&held=${selRung[sel]}&hqty=${hp.qty}`:'';", "")
    h = sub(h, "?qty=${DEC.qty||100}${hq}`", "?qty=${DEC.qty||100}`")
    h = sub(h, "<div id=tpos></div><div id=tposf></div>", "")
    h = sub(h, "$('#tbook').innerHTML='';$('#tpos').innerHTML='';$('#tposf').innerHTML='';return}", "$('#tbook').innerHTML='';return}")
    h = sub(h, ",Q=DEC.qty,held=(POS[t]||{}).qty||0;", ",Q=DEC.qty;")
    h = sub(h, "sellTake=mark(bids,held)", "sellTake=mark(bids,0)")
    h = sub(h, "Shaded ◂ = what ${Q} bought (asks) / ${held||0} held sold (bids) would consume.", "Shaded ◂ = what buying ${Q} (asks) would consume.")
    a = h.index(" // ---- position (manual / replay entry), liquidation and marks"); b = h.index("function drawTradeRight") if False else h.index("document.addEventListener('keydown'", a)
    h = h[:a] + "}\n" + h[b:]
    a = h.index("let DMODE=(function(){"); b = h.index("/* The decision card:", a)
    h = h[:a] + h[b:]
    h = sub(h, ",p=POS[t]||{},held=p.qty||0,acct=null;", ";")
    h = sub(h, "{mode:DMODE,ticker:t,", "{mode:'entry',ticker:t,")
    h = sub(h, "Q:DEC.qty,held:acct?acct.no_held:held,basisC:p.avg==null?null:p.avg,manualInventory:!acct,", "Q:DEC.qty,")
    a = h.index("const ctl=`<div class=dctl><span>Mode</span>"); b = h.index("el.innerHTML=ctl+DECISION.buildCard(inp);", a)
    h = h[:a] + "const ctl=`<div class=dctl><span style=\"margin-left:auto\">size ${f0n(DEC.qty)} (presets / custom below)</span><button data-open=1>details</button></div>`;\n " + h[b:]
    h = re.sub(r" ?el\.querySelectorAll\('\.dctl button\[data-m\]'\)[^\n]*\n ?const fb=el\.querySelector\('button\[data-full\]'\)[^\n]*\n", "", h)
    h = re.sub(r"  if\(L\.switch\)banner\+=`[^`]*`\}", "  }", h)
    h = re.sub(r"\$\{L\.switch\?'<th title=\"[^\"]*\">[^<]*</th>':''\}", "", h)
    h = re.sub(r"\$\{L\.switch\?`<td class=[^`]*`:''\}", "", h)
    h = h.replace(" Fills and cancels: not shown (no account feed).", "")
    h = h.replace("set('pos',", "set('scard',").replace("stalePanels.push('position card')", "stalePanels.push('strike card')")
    h = h.replace("drawPos", "drawStrike").replace("posLine", "scoreCell").replace("id=pos>", "id=scard>").replace("$('#pos')", "$('#scard')")
    return h


def calc_py(c):
    import re as _re
    for name in ("trim_table", "decision", "ev_settle_cents"):
        m = _re.search(r"^def %s\(.*?(?=^def |^# -{5,}|\Z)" % name, c, _re.S | _re.M)
        assert m, name
        c = c[:m.start()] + c[m.end():]
    c = c.replace("Pure helpers for the NCAAB totals position card: fees, bid-ladder walk, required scoring rate, neighbor fair price,\nhold-vs-sell. Dollars per contract throughout; $1 payoff per winning contract. No I/O.", "Pure helpers for the totals ladder: fees, bid-ladder walk, required scoring rate, neighbor fair price, price-aware strike selection.\nDollars per contract throughout; $1 payoff per winning contract. No I/O.")
    return c
