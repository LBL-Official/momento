/* Order ticket: post-only MAKER NO bids + cancel. Every rule is enforced by the server (orders.py); this file only mirrors it and
   makes the two steps (stage, confirm) fast. Loaded after the dashboard script and uses its globals. */
let OS=null,ORD=null,STG=null,TKMSG=null,TKCONF=0,TKT=null;const TKP={};
async function loadOrderStatus(){try{OS=await (await fetch('/api/order/status')).json();chip()}catch(e){}}
async function fetchOrders(){if(!OS||OS.mode==='OFF')return;try{const t=selRung[sel];ORD=await (await fetch('/api/orders'+(t?'?ticker='+t:''))).json();drawOrdersStrip();chip()}catch(e){}}
function post(path,body){return fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Ticket-Token':OS?OS.token:''},body:JSON.stringify(body)}).then(r=>r.json())}
function chip(){let el=document.getElementById('ochip');if(!el){const h=document.querySelector('header');if(!h)return;el=document.createElement('span');el.id='ochip';el.className='pill';const sp=h.querySelector('.sp');h.insertBefore(el,sp)}
 if(!OS){el.textContent='ORDERS …';return}
 const m=OS.mode,c=OS.caps;el.textContent=m==='DEMO'?`DEMO · fake money · ${OS.host}`:m==='OFF'?'ORDERS OFF':m==='DISARMED'?'DISARMED':m==='DRY'?'ORDERS · DRY RUN':OS.armed?`LIVE ARMED ≤${c.max_contracts} / $${c.max_notional_usd}`:'LIVE · NOT ARMED';
 el.className='pill '+(m==='DEMO'||(m==='LIVE'&&OS.armed)?'ok':m==='DISARMED'||(m==='LIVE'&&!OS.armed)?'bad':'')}
function ticketShell(){const el=document.getElementById('tticket');if(!el)return null;if(el.dataset.t===selRung[sel]&&el.firstChild)return el;
 el.dataset.t=selRung[sel]||'';const t=selRung[sel];TKT=t;
 el.innerHTML=`<div class=tk><div class=tkh><b>TICKET</b> <span id=tkmode class=mut></span></div>
  <div class=tkrow><label>NO bid ¢<br><span class=stp><button id=tkdn>−</button><input id=tkp type=number min=1 max=99 step=1><button id=tkup>+</button></span></label><label>Size<br><b id=tkq></b></label><button id=tkbid title="set to the current best NO bid">join bid</button><button id=tkimp title="one tick above the best NO bid">bid +1</button></div>
  <div id=tkpre class=mini></div><div id=tkbtn></div><div id=tkmsg class=mini></div><div id=tkacct class=mini></div></div>`;
 const p=$('#tkp');p.value=TKP[t]!=null?TKP[t]:'';
 p.oninput=()=>{TKP[t]=p.value===''?null:Math.round(+p.value);STG=null;drawTicket()};
 $('#tkdn').onclick=()=>{TKP[t]=Math.max(1,(TKP[t]||curBid(t)||50)-1);$('#tkp').value=TKP[t];STG=null;drawTicket()};
 $('#tkup').onclick=()=>{TKP[t]=Math.min(99,(TKP[t]||curBid(t)||50)+1);$('#tkp').value=TKP[t];STG=null;drawTicket()};
 $('#tkbid').onclick=()=>{const b=curBid(t);if(b!=null){TKP[t]=b;$('#tkp').value=b;STG=null;drawTicket()}};
 $('#tkimp').onclick=()=>{const b=curBid(t);if(b!=null){TKP[t]=Math.min(99,b+1);$('#tkp').value=TKP[t];STG=null;drawTicket()}};
 return el}
function curBid(t){const f=ID.findByTicker(ST,t);return f&&f.r.no_bid!=null?Math.round(f.r.no_bid*100):null}
function curAsk(t){const f=ID.findByTicker(ST,t);return f&&f.r.yes_bid!=null?Math.round((1-f.r.yes_bid)*100):null}
function drawTicket(){const el=ticketShell();if(!el)return;const t=selRung[sel];if(!t)return;
 if(!OS){return}
 if(OS.mode==='OFF'){el.innerHTML='<div class=mini style="padding:8px 12px">Order entry is OFF. Start the dashboard with <b>MOMENTO_NCAAB_ORDERS=1</b> (DRY RUN) to use the ticket; sending real orders also needs <b>MOMENTO_NCAAB_LIVE=1</b> and your arming file.</div>';el.dataset.t='';return}
 const R=RES(),ok=R.ok,price=TKP[t],ask=curAsk(t),bid=curBid(t),q=DEC.qty,intq=Number.isInteger(q)&&q>=1;
 if(document.activeElement!==$('#tkp')&&$('#tkp').value===''&&bid!=null){TKP[t]=bid;$('#tkp').value=bid}
 const pr=TKP[t];$('#tkq').textContent=q;$('#tkmode').textContent=OS.mode==='DEMO'?'DEMO EXCHANGE (fake money; prices shown are production)':OS.mode==='DRY'?'DRY RUN (nothing is sent)':OS.mode==='DISARMED'?'DISARMED':OS.armed?'LIVE · ARMED':'LIVE · NOT ARMED';
 const local=[];if(!ok)local.push('identity: '+R.reason);if(!(Number.isInteger(pr)&&pr>=1&&pr<=99))local.push('price must be 1–99');if(!intq)local.push('size must be a whole number');
 if(OS.mode!=='DEMO'&&ask!=null&&Number.isInteger(pr)&&pr>=ask)local.push(`${pr}¢ would cross the ask (${ask}¢)`);if(OS.mode==='DISARMED')local.push('DISARM file present');if(OS.mode==='LIVE'&&!OS.armed)local.push('not armed');
 if(OS.caps&&intq&&q>OS.caps.max_contracts)local.push(`size > cap ${OS.caps.max_contracts}`);if(OS.caps&&intq&&Number.isInteger(pr)&&q*pr/100>OS.caps.max_notional_usd)local.push(`notional $${(q*pr/100).toFixed(2)} > cap $${OS.caps.max_notional_usd}`);
 const B=document.getElementById('banner');if(B&&B.className==='bad')local.push('screen is NOT LIVE');
 const strike=ok?R.rung.strike:'—';
 $('#tkpre').innerHTML=Number.isInteger(pr)&&intq?`Maker bid NO · O/U ${strike} · <b>${pr}¢ × ${q}</b> · rests until a seller hits it (may not fill) · best ask ${ask==null?'—':ask+'¢'} · fee ≈ ${usd(((q)*0.0175*(pr/100)*(1-pr/100)))} · expires on the exchange in ${OS.expiry_s}s`:'';
 const stg=STG&&STG.t===t&&STG.price===pr&&STG.qty===q?STG:null;
 if(stg){const left=Math.max(0,stg.ttl-(Date.now()-stg.t0)/1000);if(left<=0){STG=null;TKMSG='Stage expired — stage again';return drawTicket()}
  const p=stg.preview;$('#tkbtn').innerHTML=`<div class=conf><div><b>CONFIRM</b> maker bid NO ${strike} @ ${p.price_c}¢ × ${p.qty}<br><span class=mut>all-in ${p.all_in_c.toFixed(1)}¢ · if filled cost ${usd(p.cost_if_filled)} · win ${usd(p.win_net)} / lose ${usd(p.lose_net)} · ${stg.mode==='DRY'?'DRY RUN':stg.mode==='DEMO'?'DEMO ORDER':'REAL ORDER'}</span></div><div class=cbtn><button id=tkok class=go>Confirm (Enter) ${left.toFixed(0)}s</button><button id=tkno>Esc</button></div></div>`;
  $('#tkok').onclick=confirmOrder;$('#tkno').onclick=()=>{STG=null;TKMSG='Discarded';drawTicket()}}
 else{$('#tkbtn').innerHTML=`<button id=tkstage class="go" ${local.length?'disabled':''}>Stage bid (B)</button>${local.length?`<div class="gates neg">${local.map(x=>'• '+x).join('<br>')}</div>`:''}`;if(!local.length)$('#tkstage').onclick=stageOrder}
 $('#tkmsg').innerHTML=TKMSG||'';const pos=ORD&&ORD.connected&&ORD.position&&ORD.position.ticker===t?ORD.position:null;
 $('#tkacct').innerHTML=pos?`ACCOUNT: NO held <b>${pos.no_held}</b> · exposure ${usd(pos.cost_dollars)} · resting orders ${pos.resting}`:(ORD&&!ORD.connected?`<span class=mut>Account not connected${ORD.error?' ('+ORD.error+')':' (set MOMENTO_NCAAB_ACCOUNT=1 to read positions and orders)'}; position stays MANUAL.</span>`:'')}
async function stageOrder(){const t=selRung[sel],R=RES();if(!R.ok||!t)return;const pr=TKP[t],q=DEC.qty;TKMSG='staging…';drawTicket();
 try{const r=await post('/api/order/stage',{ticker:t,gid:sel,strike:R.rung.strike,price_c:pr,qty:q});
  if(r.ok){STG={id:r.stage_id,t0:Date.now(),ttl:r.ttl_s,preview:r.preview,mode:r.mode,t,price:pr,qty:q};TKMSG=''}else{STG=null;TKMSG=`<span class=neg>REFUSED: ${(r.reasons||['unknown']).join(' · ')}</span>`}}catch(e){TKMSG='<span class=neg>stage failed: '+e+'</span>'}drawTicket()}
async function confirmOrder(){if(!STG)return;const s=STG;STG=null;TKMSG='sending…';drawTicket();
 try{const r=await post('/api/order/confirm',{stage_id:s.id});
  if(r.ok)TKMSG=r.dry?`<span class=warn>DRY RUN — nothing sent.</span> body logged (post_only, YES ask ${r.body.price}).`:`<span class=pos>Order resting${r.order_id?' · '+String(r.order_id).slice(0,8):''}</span> ${(r.messages||[]).map(m=>m.text).join(' · ')}`;
  else TKMSG=`<span class=neg>${r.unknown_state?'UNKNOWN STATE — ':'REFUSED: '}${(r.reasons||[r.message||'failed']).join(' · ')}</span>`}catch(e){TKMSG='<span class=neg>confirm failed — state unknown, check the Orders strip: '+e+'</span>'}
 drawTicket();fetchOrders()}
function ordRowLabel(o){const k=parseFloat(o.ticker.split('-').pop())-0.5,yp=parseFloat(o.yes_price),no=Math.round((1-yp)*100);return`O/U ${k} · NO bid ${no}¢ · rem ${o.remaining}`}
function drawOrdersStrip(){const el=document.getElementById('tords');if(!el)return;if(!OS||OS.mode==='OFF'){el.innerHTML='';return}
 if(!ORD||!ORD.connected){el.innerHTML='';return}
 const rows=ORD.orders.map(o=>`<div class=ordr><span>${ordRowLabel(o)}${o.expires?' · exp '+new Date(o.expires*1000).toLocaleTimeString([],{hour:'numeric',minute:'2-digit',second:'2-digit'}):''}</span><button data-o="${o.order_id}" data-t="${o.ticker}">Cancel</button></div>`).join('');
 el.innerHTML=`<div class=tk><div class=tkh><b>RESTING ORDERS</b> ${ORD.orders.length?`<button id=cxall>${TKCONF>Date.now()?'CONFIRM cancel all totals':'CANCEL ALL'}</button>`:''}</div>${rows||'<div class=mini>none</div>'}</div>`;
 el.querySelectorAll('button[data-o]').forEach(b=>b.onclick=async()=>{const r=await post('/api/order/cancel',{ticker:b.dataset.t,order_id:b.dataset.o});TKMSG=r.ok?'Cancel sent':`<span class=neg>${r.message||'cancel refused'}</span>`;drawTicket();fetchOrders()});
 const ca=document.getElementById('cxall');if(ca)ca.onclick=async()=>{if(TKCONF<Date.now()){TKCONF=Date.now()+4000;drawOrdersStrip();return}TKCONF=0;const r=await post('/api/order/cancel_all',{});TKMSG=r.ok?`Cancel-all sent (${r.cancelled??0})`:'<span class=neg>cancel-all had failures</span>';drawTicket();fetchOrders()}}
document.addEventListener('keydown',ev=>{if(!OS||OS.mode==='OFF')return;const tg=ev.target&&ev.target.tagName;if(tg==='INPUT'||tg==='SELECT'||tg==='TEXTAREA')return;
 if(ev.key==='b'||ev.key==='B'){const b=document.getElementById('tkstage');if(b&&!b.disabled){ev.preventDefault();stageOrder()}}
 else if(ev.key==='Enter'&&STG){ev.preventDefault();confirmOrder()}else if(ev.key==='Escape'&&STG){STG=null;TKMSG='Discarded';drawTicket()}});
setInterval(()=>{if(STG)drawTicket()},500);setInterval(loadOrderStatus,5000);setInterval(fetchOrders,3000);loadOrderStatus();
