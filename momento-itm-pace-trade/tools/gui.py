"""Trading-GUI changes for the hosted ITM Pace Trade desk (owner 2026-12-01): no decision box, no disclaimers, game sidebar with filters, pace gap per game."""
import re

def sub(s, a, b):
    assert a in s, "missing: " + a[:100]
    return s.replace(a, b, 1)

def server(s):
    s = sub(s, "def game_out(g):\n", "def _game_out_base(g):\n")
    s = sub(s, "ENGINE = {", '''def _pace_summary(g):
    """Per-game market pace spread for the sidebar: market-implied scoring rate minus the observed rate, in points per game length."""
    e = find_event(g, "full")
    if not e: return None
    rungs = [r for r in e["rungs"] if r["strike"] is not None]
    try: pb = pace_block(g, "full", rungs)
    except Exception: return None
    L = SCOPE["full"]["len"]; ir, orr = pb.get("implied_rate"), pb.get("obs_rate")
    return {"implied": pb.get("implied_total"), "gap_pts": pb.get("gap_pts"), "gap_perL": (ir - orr) * L if ir is not None and orr else None, "obs_rate": orr, "left": pb.get("left")}

def game_out(g):
    o = _game_out_base(g); o["pace"] = _pace_summary(g); return o

ENGINE = {''')
    return s

CSS = """
#wrap{display:flex;height:calc(100% - 56px)}#wrap #app{height:100%;flex:1;min-width:0}
#side{width:300px;flex:none;border-right:1px solid var(--line);display:flex;flex-direction:column;min-height:0;background:var(--bg)}
#sctl{padding:10px 10px 6px;border-bottom:1px solid var(--line);display:flex;flex-direction:column;gap:7px}
#sctl input,#sctl select{background:var(--p);border:1px solid var(--line);border-radius:6px;color:var(--t);padding:5px 7px;font:inherit;font-weight:700;width:100%}
#sfl{display:flex;flex-wrap:wrap;gap:4px}#sfl button{background:var(--p);border:1px solid var(--line);color:var(--m);border-radius:6px;padding:3px 8px;font:inherit;font-size:11.5px;font-weight:800;cursor:pointer}#sfl button.on{background:var(--t);color:var(--bg)}
.srow2{display:flex;gap:6px}.srow2>*{flex:1}.srow2 label{font-size:10px;color:var(--m);letter-spacing:.07em;text-transform:uppercase;font-weight:800;display:flex;flex-direction:column;gap:3px}
#slist{overflow:auto;flex:1;min-height:0}
.sg{padding:8px 10px;border-bottom:1px solid var(--line);cursor:pointer;display:grid;grid-template-columns:1fr auto;gap:2px 8px}.sg:hover{background:var(--p)}.sg.on{background:var(--p);box-shadow:inset 3px 0 var(--t)}
.sg .t{font-weight:800}.sg .gp{font-weight:900;text-align:right}.sg .s{color:var(--m);font-size:11.5px}.sg .i{color:var(--m);font-size:11.5px;text-align:right}
.sg .b{grid-column:1/3;display:flex;gap:4px;flex-wrap:wrap}.sg .b i{font-style:normal;font-size:9.5px;font-weight:900;letter-spacing:.06em;border:1px solid var(--line);border-radius:4px;padding:0 5px;color:var(--y)}
.sg.fin{opacity:.5}#scount{font-size:11px;color:var(--m);padding:4px 10px}
@media(max-width:980px){#wrap{flex-direction:column;height:auto}#side{width:auto;max-height:42vh;border-right:0;border-bottom:1px solid var(--line)}}
html.solo #side,html.fs #side{display:none}
"""

SIDE_JS = r"""
/* ---------- game sidebar + filters */
const FS={q:'',m:'all',gap:0,sort:'gap'};try{Object.assign(FS,JSON.parse(localStorage.getItem('itm_side')||'{}'))}catch(e){}
const saveFS=()=>{try{localStorage.setItem('itm_side',JSON.stringify(FS))}catch(e){}};
function gflags(g){const L=SCOPE.full.len,H=L/2,el=g.elapsed,live=g.state==='in',d=(g.detail||'').toLowerCase();
  const ht=live&&/half/.test(d),stop=live&&!ht&&(g.timeout||/timeout|delay|stoppage|review|end of/.test(d));
  return{live,ht,stop,h1e:live&&!ht&&el!=null&&el>=H-5&&el<H,h2s:live&&!ht&&el!=null&&el>=H&&el<=H+5}}
const gapOf=g=>g.pace&&g.pace.gap_perL!=null?g.pace.gap_perL:null;
function visGames(){const q=FS.q.trim().toLowerCase();
  let gs=ST.games.filter(g=>{const f=gflags(g);
    if(FS.m==='live'&&!f.live)return false;if(FS.m==='ht'&&!f.ht)return false;if(FS.m==='h1e'&&!f.h1e)return false;if(FS.m==='h2s'&&!f.h2s)return false;if(FS.m==='stop'&&!f.stop)return false;
    if(FS.m==='pre'&&g.state!=='pre')return false;
    if(FS.gap>0){const v=gapOf(g);if(v==null||Math.abs(v)<FS.gap)return false}
    if(q&&!(`${g.away.abbr} ${g.home.abbr} ${g.away.name||''} ${g.home.name||''}`.toLowerCase().includes(q)))return false;return true});
  const rank={in:0,pre:1,post:2};
  gs.sort((a,b)=>{if(FS.sort==='gap'){const x=gapOf(a),y=gapOf(b);if((x==null)!==(y==null))return x==null?1:-1;if(x!=null&&y!=null&&x!==y)return Math.abs(y)-Math.abs(x)}
    if(FS.sort==='clock'){const x=a.elapsed||0,y=b.elapsed||0;if(a.state==='in'&&b.state==='in')return y-x}
    return (rank[a.state]-rank[b.state])||String(a.start).localeCompare(String(b.start))});
  return gs}
function drawSide(){const el=$('#slist');if(!el)return;const gs=visGames();
  document.querySelectorAll('#sfl button').forEach(b=>b.classList.toggle('on',b.dataset.m===FS.m));
  $('#scount').textContent=gs.length+' of '+ST.games.length+' games';
  el.innerHTML=gs.map(g=>{const f=gflags(g),v=gapOf(g),fin=g.state==='post',pre=g.state==='pre';
    const s=f.live?`<span class="live">●</span> ${g.away.score}–${g.home.score} · ${plabel(g)} ${g.clock}`:fin?`Final ${g.away.score}–${g.home.score}`:`Tip ${tipET(g.start)} ET`;
    const imp=g.pace&&g.pace.implied!=null?'impl '+f1(g.pace.implied,1):'';
    const badges=[f.ht?'HALFTIME':'',f.stop?'STOPPAGE':'',f.h1e?'LAST 5 · 1H':'',f.h2s?'FIRST 5 · 2H':''].filter(Boolean).map(x=>`<i>${x}</i>`).join('');
    return `<div class="sg ${g.id===UI.gid?'on':''} ${fin?'fin':''}" data-id="${g.id}"><span class=t>${g.away.abbr} @ ${g.home.abbr}</span><span class="gp ${v==null?'':v>0?'pos':'neg'}" title="market-implied scoring rate minus observed, points per ${SCOPE.full.len} min">${v==null?'—':sgn(v,1)}</span><span class=s>${s}</span><span class=i>${imp}</span>${badges?`<span class=b>${badges}</span>`:''}</div>`}).join('')||'<div class=mut style="padding:14px">no games match these filters</div>';
  el.querySelectorAll('.sg').forEach(c=>c.onclick=()=>pick(c.dataset.id))}
function initSide(){const s=$('#side');
  s.innerHTML=`<div id=sctl><input id=sq placeholder="Search team" value="${FS.q}"><div id=sfl><button data-m=all>All</button><button data-m=live>Live</button><button data-m=ht>Halftime</button><button data-m=h1e>Last 5 · 1H</button><button data-m=h2s>First 5 · 2H</button><button data-m=stop>Stoppage</button><button data-m=pre>Upcoming</button></div>
   <div class=srow2><label>Pace spread ≥<input id=sgap type=number min=0 step=0.5 value="${FS.gap||''}" placeholder="any"></label><label>Sort<select id=ssort><option value=gap>Pace spread</option><option value=clock>Game clock</option><option value=tip>Tip time</option></select></label></div></div><div id=scount></div><div id=slist></div>`;
  $('#ssort').value=FS.sort;
  $('#sq').oninput=e=>{FS.q=e.target.value;saveFS();drawSide()};$('#sgap').oninput=e=>{FS.gap=+e.target.value||0;saveFS();drawSide()};$('#ssort').onchange=e=>{FS.sort=e.target.value;saveFS();drawSide()};
  document.querySelectorAll('#sfl button').forEach(b=>b.onclick=()=>{FS.m=b.dataset.m;saveFS();drawSide()})}
"""

def html(h):
    h = sub(h, "#app{height:calc(100% - 56px);display:flex;flex-direction:column}", "#app{height:calc(100% - 56px);display:flex;flex-direction:column}" + CSS)
    h = re.sub(r'  <div class="seg" id="gfilter">.*?</div>\n  <nav id="chips"></nav>\n', '  <span style="flex:1"></span>\n', h, flags=re.S)
    h = sub(h, '<div id="app">', '<div id="wrap"><aside id="side"></aside>\n<div id="app">')
    h = sub(h, '<span><kbd>1</kbd><kbd>2</kbd><kbd>3</kbd> size 100/400/800</span></div>\n</div>', '<span><kbd>1</kbd><kbd>2</kbd><kbd>3</kbd> size 100/400/800</span></div>\n</div></div>')
    h = sub(h, '<script src="static/decision.js"></script>\n', '')
    # sidebar replaces the chip bar
    a = h.index("function drawTop(){const chips=$('#chips');"); b = h.index("document.querySelectorAll('#gfilter button').forEach(b=>b.classList.toggle('on',b.dataset.f===UI.filter));\n", a) + len("document.querySelectorAll('#gfilter button').forEach(b=>b.classList.toggle('on',b.dataset.f===UI.filter));\n")
    h = h[:a] + "function drawTop(){drawSide();\n" + h[b:]
    h = sub(h, "  if(UI.gid&&UI.filter==='live'&&!ST.games.some(g=>g.state==='in'))UI.filter='all';\n", "")
    h = sub(h, "document.querySelectorAll('#gfilter button').forEach(b=>b.onclick=()=>{UI.filter=b.dataset.f;save();drawTop()});\n", "initSide();\n")
    h = sub(h, "const gs=ST.games.filter(g=>UI.filter==='all'||g.state==='in');const i=", "const gs=visGames();const i=")
    # no decision box, no ticket/read-only panel
    a = h.index("function drawCardOnly(){"); b = h.index("function drawDepth(B)")
    h = h[:a] + "function drawCardOnly(){}\n" + h[b:]
    h = re.sub(r"  el\.innerHTML=`<div class=dctl>.*?<div class=sec><h4><span>Read-only</span></h4><div id=ticket></div></div>`;\n  drawCardOnly\(\);drawDepth\(B\);drawTicket\(B\);drawRO\(\)\}",
               "  el.innerHTML=`<div class=sec><h4><span>Order book · NO side</span><span class=mut>${B?f1(B.age_s)+'s old':'loading'}</span></h4><div id=depth></div></div><div id=fboard></div>`;\n  drawDepth(B);drawFB()}", h, flags=re.S)
    h = sub(h, "if(UI.rkey===rk&&$('#card')){const B0=BK.d&&BK.d.ticker===t?BK.d:null;drawCardOnly();drawDepth(B0);refreshTicketLive();const ag=el.querySelector('.sec h4 .mut');if(ag)ag.textContent=B0?f1(B0.age_s)+'s old':'loading';drawRO();return}",
               "if(UI.rkey===rk&&$('#depth')){const B0=BK.d&&BK.d.ticker===t?BK.d:null;drawDepth(B0);const ag=el.querySelector('.sec h4 .mut');if(ag)ag.textContent=B0?f1(B0.age_s)+'s old':'loading';return}")
    h = sub(h, "/* ---------- right panel: decision card, depth */", "/* ---------- right panel: order book (no decision box) */")
    h = sub(h, "function drawTicket(){const el=$('#ticket');if(el)el.innerHTML='<div class=note>Read-only view: no ordering from this page.</div>'}\nfunction drawRO(){}\nfunction refreshTicketLive(){}\n", "function drawFB(){}\n")
    h = h + ""
    h = sub(h, "/* ---------- right panel: order book (no decision box) */", SIDE_JS + "/* ---------- right panel: order book (no decision box) */")
    return h
