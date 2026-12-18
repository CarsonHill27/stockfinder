// Pipeline (v3.0.2) — the investing loop on one board, the trade inbox and the
// dashboard's Today panel. Discover → Research → Plan → Act (at your broker) →
// Monitor → Review. Every stage is derived server-side from data the app already
// has (watchlist, journal, holdings, broker syncs); nothing is typed twice.
// StockFinder never places orders: "Log the buy" only records one you made.
// See /static/sf-registry.js for the hooks used here.
'use strict';
(function(){
SF.icons.pipe='<rect x="3" y="4" width="5" height="16" rx="1.5"/><rect x="10" y="4" width="5" height="10" rx="1.5"/><rect x="17" y="4" width="4" height="13" rx="1.5"/>';
SF.icons.inbox='<path d="M3 13h5l1.5 3h5L16 13h5"/><path d="M5.5 5h13L21 13v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-6Z"/>';
SF.icons.pin='<path d="M9 4h6l-1 6 3 3H7l3-3Z"/><path d="M12 13v8"/>';
SF.icons.sun='<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>';

const P = window.SFP = { data:null, today:null, q:'', showAll:false, t:null };
const STAGE_TONE = {spotted:'--cyan', researching:'--violet', planned:'--gold', holding:'--jade', review:'--orange', done:'--r-common'};
const STAGE_ICON = {spotted:'eye', researching:'book', planned:'journal', holding:'portfolio', review:'check', done:'trophy'};
const TONE = {gold:'--gold', loss:'--loss', warn:'--warn', cyan:'--cyan', jade:'--jade', violet:'--violet'};
const sv = s => `var(${STAGE_TONE[s]||'--mut'})`;
const J = o => esc(JSON.stringify(o));
const fmtD = ts => { try{ const d=new Date(ts); return d.toLocaleDateString(undefined,{month:'short',day:'numeric'}); }catch{ return ''; } };
const icn = (n, s) => ic((typeof ICONS!=='undefined' && ICONS[n]) ? n : 'alerts', s);

// ------------------------------------------------------------- actions ---
// One place turns a server "next action" ({label, do, …}) into a click.
P.act = function(a){
  if(!a) return;
  switch(a.do){
    case 'ticker': return openTicker(a.ticker);
    case 'plan': return window.SFJ ? SFJ.plan(a.ticker) : go('journal');
    case 'review': return window.SFJ ? SFJ.open(a.entry_id,'review') : go('journal');
    case 'entry': return window.SFJ ? SFJ.open(a.entry_id) : go('journal');
    case 'go': return go(a.view);
    case 'rules': return editRules(a.holding_id, a.ticker, a.tp??null, a.sl??null, a.ts??null);
    case 'inbox': return P.inbox(a.event_id);
    case 'logbuy': return P.logBuy(a.ticker, a.entry_id, a.price);
  }
};
P.actIdx = (i, src) => { const list = src==='today' ? (P.today?.items||[]).map(x=>x.action) : (P.data?.cards||[]).map(c=>c.next_action); P.act(list[i]); };

async function refresh(){ SWR.m.delete('/api/pipeline'); SWR.m.delete('/api/today');
  if(STATE.view==='pipeline') await render(true); else if(STATE.view==='dashboard') await todayPanel(V()); else await loadToday(); }
P.refresh = refresh;
// re-read the board after the journal modal / sell-rules drawer closes
function hookClose(){
  for(const fn of ['closeModal','closeDrawer']){
    const orig=window[fn]; if(!orig || orig.__sfp) continue;
    const w=function(){ const r=orig.apply(this, arguments);
      if(STATE.view==='pipeline' || STATE.view==='dashboard'){ clearTimeout(P.t); P.t=setTimeout(refresh, 350); } return r; };
    w.__sfp=true; window[fn]=w;
  }
}

// --------------------------------------------------------------- inbox ---
P.inbox = async function(id){
  let d=P.data; if(!d || !(d.inbox||[]).some(x=>x.id===id)){ try{ d=P.data=await rawApi('/api/pipeline'); }catch(e){ toast(e.message); return; } }
  const it=(d.inbox||[]).find(x=>x.id===id); if(!it){ toast('That inbox item was already handled.'); return refresh(); }
  const buy = it.kind==='buy'||it.kind==='increase';
  const plans = (it.plans||[]).map(p=>`<label class="pl-plan"><input type="radio" name="plPlan" value="${p.id}" ${p.id===it.suggested_plan_id?'checked':''}>
      <span><b>Plan from ${esc(fmtD(p.created_at))}</b>${p.executed?' <span class="chip">already linked once</span>':''}
      <small>entry ${money(p.entry)} · stop ${money(p.stop)} · target ${money(p.target)}${p.size_usd?` · size ${money(p.size_usd)}`:''}</small></span></label>`).join('');
  openModal(`<div class="pl-ib">${ph('inbox','Trade inbox', esc(it.account||''), '<button class="sm" type="button" onclick="closeModal()">✕</button>')}
    <div class="pad">
      <div class="pl-ibh"><span class="pl-ibk" data-k="${esc(it.kind)}">${icn(buy?'plus':'right',16)}</span>
        <div><div class="pl-ibt">${esc(it.title)}</div><div class="mutc">${esc(fmtSh(it.shares_before))} → ${esc(fmtSh(it.shares_after))} shares${it.price?` · about ${money(it.price)} a share`:''} · spotted ${esc(ago(it.detected_at))}${it.demo?' · <span class="chip amb">demo</span>':''}</div></div></div>
      <p class="pl-ibq">${esc(it.question)}</p>
      ${buy ? (plans ? `<div class="pl-plans">${plans}</div>
          <p class="mutc pl-small">Linking marks the plan as carried out (shares, price, account) so its review compares what you planned with what you did.</p>`
        : `<p class="mutc pl-small">There's no open buy plan for ${esc(it.ticker)}. Logging it creates a journal entry flagged <b>unplanned</b> — the review will grade the process honestly, and you can still add a thesis now.</p>`)
        : `<p class="mutc pl-small">This closes your open plan for ${esc(it.ticker)} at the sale price (or logs one if you never wrote it) and opens the review: did you follow the plan, and was it the process or luck?</p>`}
      <div class="pl-ibf">
        <button class="ghost sm" onclick="SFP.inboxDo(${it.id},'dismiss')">Dismiss</button><span class="spacer"></span>
        ${buy ? `${plans?`<button class="sm" onclick="SFP.inboxDo(${it.id},'unplanned')">Log as unplanned buy</button>
          <button class="primary sm" onclick="SFP.inboxDo(${it.id},'link')">${icn('link',13)} Link to plan</button>`
          :`<button class="primary sm" onclick="SFP.inboxDo(${it.id},'unplanned')">Log as unplanned buy</button>`}`
        : `<button class="primary sm" onclick="SFP.inboxDo(${it.id},'review')">${icn('check',13)} Review this trade</button>`}
      </div></div></div>`);
};
P.inboxDo = async function(id, what){
  const body={};
  if(what==='link'){ const r=document.querySelector('input[name=plPlan]:checked'); if(!r){ toast('Pick the plan this buy belongs to.'); return; } body.plan_id=+r.value; }
  try{
    const res=await post(`/api/pipeline/inbox/${id}/${what}`, body);
    if(res && res.error) throw new Error(res.error);
    closeModal();
    if(what==='link') toast('Linked — the plan is marked as carried out.');
    else if(what==='unplanned'){ toast('Logged as an unplanned buy. Add the thesis while it\'s fresh.'); if(window.SFJ&&res.entry) setTimeout(()=>SFJ.open(res.entry.id), 200); }
    else if(what==='review'){ if(window.SFJ&&res.review_id) setTimeout(()=>SFJ.open(res.review_id,'review'), 200); }
    else toast('Dismissed.');
    refresh();
  }catch(e){ toast(e.message||String(e)); }
};

// ---------------------------------------------------- log a manual buy ---
P.logBuy = function(tk, planId, price){
  openModal(`<div class="pl-ib">${ph('portfolio',`Log the buy · ${esc(tk)}`,'record a buy you made at your broker','<button class="sm" type="button" onclick="closeModal()">✕</button>')}
    <form class="pad" onsubmit="return SFP.saveBuy(event,${J(tk)},${planId||'null'})" autocomplete="off">
      <p class="mutc pl-small">StockFinder never places orders. Buy at your broker first, then record it here — or link a brokerage on Accounts and the trade inbox picks it up for you.</p>
      <div class="pl-row"><label class="f">Shares<input id="plSh" type="number" step="any" min="0" required autofocus style="width:120px"></label>
        <label class="f">Price per share<input id="plPx" type="number" step="any" min="0" required value="${price??''}" style="width:140px"></label></div>
      <div class="pl-ibf"><span class="spacer"></span><button type="button" class="ghost sm" onclick="closeModal()">Cancel</button>
        <button class="primary sm" type="submit">Save to portfolio</button></div></form></div>`);
  setTimeout(()=>$('#plSh')?.focus(), 50);
};
P.saveBuy = async function(ev, tk, planId){
  ev.preventDefault();
  try{ const r=await post('/api/pipeline/log-buy',{ticker:tk, shares:$('#plSh').value, price:$('#plPx').value, plan_id:planId});
    if(r && r.error) throw new Error(r.error);
    closeModal(); toast(`${tk} added to Portfolio${r.entry?' and the plan marked as carried out':''}. Set a stop next.`); refresh();
  }catch(e){ toast(e.message||String(e)); }
  return false;
};

// --------------------------------------------------------- pin / drop ---
P.pin = async (tk, on, e) => { e&&e.stopPropagation(); try{ await post('/api/pipeline/pin',{ticker:tk,on}); refresh(); }catch(x){ toast(x.message); } };
P.drop = async (tk, e) => { e&&e.stopPropagation();
  if(!confirm(`Drop ${tk} from your pipeline? It comes off your watchlist and off the board until you touch it again.`)) return;
  try{ const r=await post('/api/pipeline/drop',{ticker:tk}); if(r&&r.error) throw new Error(r.error); toast(`${tk} dropped.`); refresh(); }catch(x){ toast(x.message); } };
P.addIdea = async e => { e.preventDefault(); const i=$('#plAdd'); const tk=(i.value||'').trim().toUpperCase().replace(/[^A-Z0-9.\-]/g,'');
  if(!tk) return false;
  const have=(P.data?.cards||[]).find(c=>c.ticker===tk);
  if(have){ i.value=''; toast(`${tk} is already on your pipeline (${have.stage_label}).`); return false; }
  try{ await post('/api/watchlist/add',{ticker:tk}); i.value=''; toast(`${tk} spotted — it's on your watchlist.`); refresh(); }catch(x){ toast(x.message); }
  return false; };
P.filter = v => { P.q=(v||'').trim().toUpperCase(); draw(); };

// --------------------------------------------------------------- board ---
function facts(c){
  const out=[];
  if(c.price!=null) out.push(`<span class="pl-f"><b>${money(c.price)}</b>${c.day_change_pct!=null?` <span class="${cls(c.day_change_pct)}">${pct(c.day_change_pct)}</span>`:''}</span>`);
  if(c.held) out.push(`<span class="pl-f">${fmtSh(c.held.shares)} sh${c.held.pl!=null?` · <b class="${cls(c.held.pl)}">${c.held.pl>=0?'+':''}${money(c.held.pl)}</b> <span class="${cls(c.held.pl_pct)}">${pct(c.held.pl_pct)}</span>`:''}</span>`);
  if(c.plan && c.plan.action==='buy' && c.plan.status!=='reviewed' && c.stage!=='done'){
    const p=c.plan;
    out.push(`<span class="pl-f pl-lad" title="Plan: entry, stop, target">${p.entry!=null?`<i>E</i>${money(p.entry)}`:''}${p.stop!=null?` <i class="s">S</i>${money(p.stop)}`:''}${p.target!=null?` <i class="t">T</i>${money(p.target)}`:''}${p.reward_risk?` <span class="mutc">${Number(p.reward_risk).toFixed(1)}:1</span>`:''}</span>`);
  }
  if(c.watch && c.watch.target_price && !c.held) out.push(`<span class="pl-f mutc">target ${money(c.watch.target_price)}</span>`);
  return out.join('');
}
function card(c, i){
  const a=c.next_action||{};
  return `<article class="pl-card${c.pinned?' pinned':''}${(c.inbox||[]).length?' hasib':''}" style="--st:${sv(c.stage)}" onclick='openTicker(${J(c.ticker)})' tabindex="0"
      onkeydown="if(event.key==='Enter')openTicker(${J(c.ticker)})">
    <div class="pl-ct"><span class="tk">${esc(c.ticker)}</span>
      ${c.signal&&c.signal.rating?`<span class="rating ${ratingClass(c.signal.rating)}">${esc(c.signal.rating)}${c.signal.score!=null?` ${esc(c.signal.score)}`:''}</span>`:''}
      <span class="spacer"></span>
      ${c.days_in_stage!=null?`<span class="pl-age" title="Days in this stage">${c.days_in_stage}d</span>`:''}
      <button class="pl-ico${c.pinned?' on':''}" title="${c.pinned?'Unpin':'Pin to the top'}" aria-label="${c.pinned?'Unpin':'Pin'} ${esc(c.ticker)}" onclick='SFP.pin(${J(c.ticker)},${!c.pinned},event)'>${icn('pin',13)}</button></div>
    ${c.name?`<div class="pl-nm">${esc(c.name)}</div>`:''}
    <div class="pl-why">${(c.inbox||[]).length?`<span class="pl-dot" title="In the trade inbox"></span>`:''}${esc(c.why)}${c.demo?' <span class="chip amb">demo</span>':''}</div>
    <div class="pl-facts">${facts(c)}</div>
    <div class="pl-foot"><button class="sm pl-go" onclick="event.stopPropagation();SFP.actIdx(${i})">${esc(a.label||'Open')}</button>
      ${c.can_drop?`<button class="ghost sm pl-drop" title="Remove from the pipeline" onclick='SFP.drop(${J(c.ticker)},event)'>Drop</button>`:''}</div>
  </article>`;
}
const EMPTY = {
  spotted:`Nothing spotted. Browse <a href="#" onclick="go('signals');return false">Signals</a> and add names to your watchlist.`,
  researching:'Add a note or a target price to a watchlist name to start researching it.',
  planned:'Write a trade plan from any researching card or ticker drawer.',
  holding:'Positions show up here from Portfolio or a linked brokerage.',
  review:'Closed trades and plans past their review date land here.',
  done:'Reviewed decisions collect here for a few months.'};
function inboxStrip(d){
  const ib=d.inbox||[]; if(!ib.length) return '';
  return `<section class="panel gold pl-inbox" id="plInbox">${ph('inbox','Trade inbox', `${ib.length} new from your broker sync${d.demo?' · demo examples':''}`)}
    <div class="pl-ibl">${ib.map(it=>{ const buy=it.kind==='buy'||it.kind==='increase';
      return `<button class="pl-ibi" onclick="SFP.inbox(${it.id})"><span class="pl-ibk" data-k="${esc(it.kind)}">${icn(buy?'plus':'right',14)}</span>
        <span class="pl-ibx"><b>${esc(it.title)}</b><small>${esc(it.question)} · ${esc(ago(it.detected_at))}</small></span>
        <span class="pl-ibc">${buy?(it.plans.length?'Link':'Log'):'Review'}</span></button>`; }).join('')}</div></section>`;
}
function draw(){
  const d=P.data; if(!d || STATE.view!=='pipeline') return;
  const cs=d.cards.map((c,i)=>[c,i]).filter(([c])=>!P.q || c.ticker.includes(P.q) || (c.name||'').toUpperCase().includes(P.q));
  V().innerHTML=`<div class="pl">
    <div class="pl-bar">
      <div class="pl-loop" aria-label="The investing loop">${d.stages.map((s,i)=>`<span class="pl-step" style="--st:${sv(s.id)}"><i></i>${esc(s.label)} <b>${s.count}</b></span>${i<d.stages.length-1?'<span class="pl-arr" aria-hidden="true"></span>':''}`).join('')}</div>
      <span class="spacer"></span>
      <input class="pl-q" placeholder="Filter tickers" value="${esc(P.q)}" oninput="SFP.filter(this.value)" aria-label="Filter the pipeline">
      <form class="pl-addf" onsubmit="return SFP.addIdea(event)"><input id="plAdd" placeholder="Spot a ticker" maxlength="10" spellcheck="false" aria-label="Add a ticker to the pipeline"><button class="sm">${icn('plus',12)} Add</button></form>
      ${d.demo?'<span class="chip amb">Demo data</span>':''}
    </div>
    ${inboxStrip(d)}
    <div class="pl-board" id="plBoard">${d.stages.map(s=>{ const col=cs.filter(([c])=>c.stage===s.id);
      return `<section class="pl-col" style="--st:${sv(s.id)}" aria-label="${esc(s.label)}">
        <header class="pl-ch"><span class="pl-cic">${icn(STAGE_ICON[s.id],14)}</span><b>${esc(s.label)}</b><span class="pl-cn">${col.length}</span>
          <small>${esc(s.hint)}</small></header>
        <div class="pl-cb">${col.length?col.map(([c,i])=>card(c,i)).join(''):`<div class="pl-empty">${P.q?'No matches.':EMPTY[s.id]}</div>`}</div></section>`; }).join('')}</div>
    ${d.total?'':`<div class="panel"><div class="pad">Your pipeline is empty. Open <a href="#" onclick="go('signals');return false">Signals</a>, add a few names to your watchlist, and they'll start here as <b>Spotted</b>.</div></div>`}
  </div>`;
  fit();
}
function fit(){ const b=$('#plBoard'); if(!b) return; const top=b.getBoundingClientRect().top;
  b.style.height=Math.max(420, window.innerHeight-top-22)+'px'; }
window.addEventListener('resize', ()=>{ if(STATE.view==='pipeline') fit(); });
async function render(quiet){
  hookClose();
  if(!P.data || !quiet) { if(!P.data) V().innerHTML=`<div class="panel"><div class="note"><span class="loader"></span> laying out your pipeline…</div></div>`; }
  try{ P.data=await rawApi('/api/pipeline'); }
  catch(e){ if(!P.data){ V().innerHTML=`<div class="panel"><div class="note">Couldn't load the pipeline: ${esc(e.message)}. Restart StockFinder and try again.</div></div>`; return; } }
  draw(); loadToday();
}

// --------------------------------------------------------------- today ---
async function loadToday(){
  try{ P.today=await rawApi('/api/today'); }catch{ return null; }
  navBadge(); return P.today;
}
function navBadge(){
  const b=document.querySelector('#nav .nav[data-v="pipeline"]'); if(!b || !P.today) return;
  let ct=b.querySelector('.ct'); if(!ct){ ct=document.createElement('span'); ct.className='ct'; ct.id='cPipe'; b.appendChild(ct); }
  const n=P.today.attention||0; ct.textContent=n; ct.classList.toggle('pl-hot', n>0);
  b.title = n ? `${n} thing${n===1?'':'s'} need you today` : 'Nothing needs you today';
}
function row(it, i){
  const tone=`var(${TONE[it.tone]||'--mut'})`;
  let t=esc(it.title);
  if(it.ticker){ const k=it.title.indexOf(it.ticker);
    if(k>=0) t=esc(it.title.slice(0,k))+`<a href="#" class="td-tk" onclick='openTicker(${J(it.ticker)});return false'>${esc(it.ticker)}</a>`+esc(it.title.slice(k+it.ticker.length)); }
  return `<div class="td-row" style="--tt:${tone}">
    <span class="td-ic">${icn(it.icon,15)}</span>
    <div class="td-tx"><div class="td-t">${t}</div><div class="td-w" title="${esc(it.why)}">${esc(it.why)}</div></div>
    <button class="sm td-go" onclick="SFP.actIdx(${i},'today')">${esc(it.action.label)}</button></div>`;
}
async function todayPanel(view){
  if(STATE.view!=='dashboard') return;
  const t=await loadToday(); if(!t || STATE.view!=='dashboard') return;
  let box=view.querySelector('#sfToday');
  if(!box){ box=document.createElement('section'); box.id='sfToday'; box.className='panel gold td'; view.prepend(box); }
  const items=t.items||[], max=8, shown=P.showAll?items:items.slice(0,max);
  const pills=t.stages.map(s=>`<button class="td-pill" style="--st:${sv(s.id)}" onclick="go('pipeline')" title="${esc(s.label)} on your pipeline"><i></i>${esc(s.label)} <b>${t.counts[s.id]||0}</b></button>`).join('');
  box.innerHTML = ph('sun','Today', items.length?`${t.attention} need${t.attention===1?'s':''} you${t.demo?' · demo data':''}`:'', `<span class="td-pills">${pills}</span>`)
    + (items.length ? `<div class="td-list">${shown.map(row).join('')}</div>
        ${items.length>max?`<div class="td-more"><button class="ghost sm" onclick="SFP.toggleAll()">${P.showAll?'Show less':`Show all ${items.length}`}</button></div>`:''}`
      : `<div class="td-quiet">${icn('check',16)} <b>Nothing needs you today.</b> <span class="mutc">Your pipeline is up to date — browse Signals if you're looking for ideas.</span></div>`);
}
P.toggleAll = () => { P.showAll=!P.showAll; todayPanel(V()); };
(SF.after.dashboard=SF.after.dashboard||[]).push(view=>{ hookClose(); return todayPanel(view); });
window.addEventListener('load', ()=>setTimeout(loadToday, 1500));
setInterval(()=>{ if(!document.hidden) loadToday(); }, 180000);

// -------------------------------------------------------- ticker drawer ---
SF.drawer.push(async (tk, d, body)=>{
  let b; try{ b=await api('/api/pipeline'); }catch{ return; }
  const c=(b.cards||[]).find(x=>x.ticker===tk);
  const el=document.createElement('div'); el.className='pl-dr';
  if(c){ const i=(b.cards||[]).indexOf(c); P._drawer=b;
    el.innerHTML=`<span class="pl-drs" style="--st:${sv(c.stage)}"><i></i>${esc(c.stage_label)}</span><span class="mutc pl-drw">${esc(c.why)}</span><span class="spacer"></span>
      <button class="sm" onclick="SFP.drawerAct(${i})">${esc(c.next_action.label)}</button>`;
  } else {
    el.innerHTML=`<span class="pl-drs" style="--st:var(--dim)"><i></i>Not on your pipeline</span><span class="spacer"></span>
      <button class="sm" onclick='SFP.spot(${J(tk)})'>${icn('plus',12)} Spot it</button>`;
  }
  body.prepend(el);
});
P.drawerAct = i => { const c=(P._drawer?.cards||[])[i]; if(c) P.act(c.next_action); };
P.spot = async tk => { try{ await post('/api/watchlist/add',{ticker:tk}); toast(`${tk} is on your pipeline as Spotted.`); SWR.m.delete('/api/pipeline'); const e=document.querySelector('.pl-dr'); if(e) e.innerHTML=`<span class="pl-drs" style="--st:${sv('spotted')}"><i></i>Spotted</span><span class="mutc pl-drw">Added to your watchlist</span>`; }catch(x){ toast(x.message); } };

// ------------------------------------------------------------ registry ---
SF.views.pipeline = {icon:'pipe', label:'Pipeline', section:'Yours', before:'portfolio', live:true, title:'Pipeline',
  sub:'Every idea from first look to final review — one board, one next step each', render};
SF.cmds.push({label:'Open pipeline', icon:'pipe', hint:'page', run:()=>go('pipeline')});
SF.cmds.push({label:'Trade inbox', icon:'inbox', hint:'page', run:async()=>{ go('pipeline'); setTimeout(()=>{ const b=$('#plInbox'); if(b) b.scrollIntoView({block:'start'}); else toast('The trade inbox is empty — nothing new from your broker.'); }, 700); }});
SF.prefetch.push('/api/today');
SF.learnCats.push(['flow','Your workflow','pipe']);
SF.terms.push(
  {id:'investing_loop', term:'The investing loop (pipeline)', cat:'flow',
   short:'Discover → research → plan → act at your broker → monitor → review. The Pipeline page puts every idea on one stage of it.',
   body:'Each ticker you touch sits in exactly one stage: Spotted (on the watchlist), Researching (a note, a target or questions asked), Planned (an open buy plan), Holding, Review due (sold, closed or past its review date) and Done. The stage comes from what you already did in the app — you never move cards by hand — and every card shows the one next step.',
   why:'Most beginner mistakes happen between the stages: buying without a plan, holding without a stop, never reviewing. Seeing the whole loop makes the skipped step obvious.',
   watch:'A stage is a reminder, not a recommendation. Nothing on the board says to buy or sell; it only shows where your own process is.',
   where:['pipeline','Pipeline'], related:['trade_inbox','trading_journal','habit_quests']},
  {id:'trade_inbox', term:'Trade inbox', cat:'flow',
   short:'When a broker sync shows a new position or a share change, StockFinder asks you to link it to your plan, log it as unplanned, or review the sale.',
   body:'After each brokerage sync or CSV import, StockFinder compares the positions with the previous read of the same account. A new position or a change of more than 1% becomes an inbox item. The first sync of an account is treated as history, so nothing fires for what you already owned. Linking marks the plan as carried out; logging an unplanned buy creates a journal entry flagged unplanned; a sale closes the plan at the sale price and opens the review.',
   why:'It closes the loop between the app and your broker without you typing anything twice — every real trade ends up graded in the journal.',
   watch:'Read-only: StockFinder never places, changes or cancels orders. Dividend reinvestments under 1% are ignored on purpose.',
   where:['pipeline','Pipeline › Trade inbox'], related:['investing_loop','trading_journal']});
SF.guides.push({id:'investing_loop', title:'The investing loop in StockFinder', mins:3, steps:[
  ['Discover','Browse <b>Signals</b>, the dashboard or Ask the desk. When a name looks interesting, add it to your watchlist — it lands on the <a data-term="investing_loop">Pipeline</a> as <b>Spotted</b>.'],
  ['Research','Open the ticker drawer, read the breakdown and the bear case, compare it, ask the desk. Add a note or a target price on the watchlist and the card moves to <b>Researching</b>.'],
  ['Plan','Click <b>Write a plan</b>. The journal opens with the ticker filled in: thesis, what would prove you wrong, entry, stop, target and size. Now it\'s <b>Planned</b>.'],
  ['Act at your broker','Buy at Fidelity (or wherever) yourself — StockFinder never places orders. With a linked account the <a data-term="trade_inbox">trade inbox</a> spots the buy on the next sync and asks to link it to your plan. Without one, use <b>Log the buy</b>.'],
  ['Monitor','The card sits in <b>Holding</b>. The dashboard\'s <b>Today</b> panel shows what needs you: stops hit, earnings coming, risk limits, reviews due. If a holding has no stop, its next step says so.'],
  ['Review','When you sell (or the review date arrives) the card moves to <b>Review due</b>. Grade the decision honestly — process and outcome separately — and it\'s <b>Done</b>. Then start the loop again.']]});

SF.css(`
.view:has(> .pl){max-width:none}
.pl{display:flex;flex-direction:column;gap:14px}
.pl-bar{display:flex;align-items:center;gap:10px 14px;flex-wrap:wrap}
.pl-loop{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.pl-step{display:inline-flex;align-items:center;gap:7px;font-size:12.5px;color:var(--mut);padding:5px 11px;border-radius:20px;background:var(--s1);border:1px solid var(--line)}
.pl-step i,.td-pill i,.pl-drs i{width:8px;height:8px;border-radius:2px;transform:rotate(45deg);background:var(--st);box-shadow:0 0 8px var(--st)}
.pl-step b{color:var(--txt);font-variant-numeric:tabular-nums}
.pl-arr{width:14px;height:1px;background:var(--line2);position:relative}
.pl-arr::after{content:"";position:absolute;right:0;top:-3px;border:3.5px solid transparent;border-left-color:var(--line2);border-right:0}
.pl-q{width:180px}
.pl-addf{display:flex;gap:6px}.pl-addf input{width:130px;text-transform:uppercase}.pl-addf input::placeholder{text-transform:none}
.nav .ct.pl-hot{background:var(--gold-t,rgba(255,179,56,.14));color:var(--gold);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--gold) 45%,transparent)}
.app.rail .nav .ct.pl-hot{display:block}
.pl-inbox .panel-h{min-height:44px;padding-top:9px;padding-bottom:9px}
.pl-ibl{display:grid;grid-template-columns:repeat(auto-fill,minmax(380px,1fr));gap:10px;padding:12px 14px}
.pl-ibi{display:grid;grid-template-columns:auto 1fr auto;gap:10px;align-items:center;text-align:left;padding:10px 12px;border-radius:8px;
  background:var(--s2);border:1px solid var(--line);color:var(--txt);cursor:pointer}
.pl-ibi:hover{background:var(--s3);border-color:color-mix(in srgb,var(--gold) 45%,var(--line))}
.pl-ibx{min-width:0}.pl-ibx b{display:block;font-size:13.5px}.pl-ibx small{display:block;color:var(--mut);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pl-ibc{font-size:12px;font-weight:650;color:var(--gold)}
.pl-ibk{flex:0 0 30px;width:30px;height:30px;border-radius:8px;display:grid;place-items:center;color:var(--gain);background:var(--gain-t);border:1px solid var(--gain-b)}
.pl-ibk[data-k=sell],.pl-ibk[data-k=decrease]{color:var(--loss-txt);background:var(--loss-t);border-color:var(--loss-b)}
.pl-board{display:grid;grid-template-columns:repeat(6,minmax(250px,1fr));gap:12px;min-height:420px;overflow-x:auto;padding-bottom:2px}
.pl-col{display:flex;flex-direction:column;min-height:0;background:var(--s1);border:1px solid var(--line);border-top:2px solid var(--st);border-radius:var(--r,14px);overflow:hidden}
.pl-ch{display:grid;grid-template-columns:auto 1fr auto;column-gap:8px;align-items:center;padding:11px 13px 10px;border-bottom:1px solid var(--line);
  background:linear-gradient(180deg,color-mix(in srgb,var(--st) 10%,transparent),transparent)}
.pl-ch b{font-family:var(--f-display);font-size:15.5px;font-stretch:86%}
.pl-ch small{grid-column:1/-1;color:var(--dim);font-size:11.5px;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pl-cic{width:24px;height:24px;border-radius:7px;display:grid;place-items:center;color:var(--st);background:color-mix(in srgb,var(--st) 15%,transparent)}
.pl-cn{font-size:12px;font-weight:650;color:var(--st);background:color-mix(in srgb,var(--st) 12%,transparent);border-radius:20px;padding:1px 9px;font-variant-numeric:tabular-nums}
.pl-cb{flex:1;overflow-y:auto;padding:10px;display:flex;flex-direction:column;gap:9px;scrollbar-width:thin}
.pl-empty{font-size:12.5px;color:var(--dim);line-height:1.5;padding:14px 6px;text-align:center}
.pl-card{position:relative;display:flex;flex-direction:column;gap:6px;padding:11px 12px 10px;border-radius:9px;background:var(--s2);border:1px solid var(--line);
  border-left:3px solid var(--st);cursor:pointer;min-width:0}
.pl-card:hover,.pl-card:focus-visible{background:var(--s3);border-color:color-mix(in srgb,var(--st) 50%,var(--line));border-left-color:var(--st);outline:none}
.pl-card.pinned{box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--gold) 40%,transparent)}
.pl-ct{display:flex;align-items:center;gap:8px;min-width:0}
.pl-ct .tk{font-size:19px}
.pl-age{font-size:11px;color:var(--dim);font-variant-numeric:tabular-nums}
.pl-ico{background:transparent;border:0;padding:3px;color:var(--dim);border-radius:6px;line-height:0;cursor:pointer}
.pl-ico:hover{color:var(--txt);background:var(--s1)}.pl-ico.on{color:var(--gold)}
.pl-nm{font-size:11.5px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:-4px}
.pl-why{font-size:12.5px;color:var(--mut);line-height:1.4;display:flex;align-items:baseline;gap:6px;flex-wrap:wrap}
.pl-dot{width:7px;height:7px;border-radius:50%;background:var(--gold);box-shadow:0 0 8px var(--gold);flex:none;align-self:center}
.pl-facts{display:flex;flex-direction:column;gap:3px;font-size:12.5px;font-variant-numeric:tabular-nums}
.pl-facts:empty{display:none}
.pl-f b{font-weight:650}
.pl-lad{color:var(--mut)}.pl-lad i{font-style:normal;font-size:10px;font-weight:700;color:var(--cyan);margin-right:3px;padding:0 3px;border-radius:3px;background:var(--cyan-t)}
.pl-lad i.s{color:var(--loss-txt);background:var(--loss-t)}.pl-lad i.t{color:var(--gain);background:var(--gain-t)}
.pl-foot{display:flex;gap:6px;align-items:center;margin-top:2px}
.pl-go{flex:1;border-color:color-mix(in srgb,var(--st) 55%,var(--line));color:var(--txt);background:color-mix(in srgb,var(--st) 12%,var(--s1))}
.pl-go:hover{background:color-mix(in srgb,var(--st) 22%,var(--s1))}
.pl-drop{color:var(--dim)}.pl-drop:hover{color:var(--loss-txt)}
.pl-ib .pad{display:flex;flex-direction:column;gap:12px}
.pl-ibh{display:flex;gap:12px;align-items:center}.pl-ibt{font-family:var(--f-display);font-size:18px;font-weight:700}
.pl-ibq{margin:0;font-weight:600}
.pl-small{margin:0;font-size:12.5px;line-height:1.5}
.pl-plans{display:flex;flex-direction:column;gap:6px}
.pl-plan{display:flex;gap:10px;align-items:flex-start;padding:9px 11px;border-radius:8px;background:var(--s2);border:1px solid var(--line);cursor:pointer}
.pl-plan:has(input:checked){border-color:var(--gold);background:color-mix(in srgb,var(--gold) 8%,var(--s2))}
.pl-plan input{width:auto;min-width:0;margin:3px 0 0;flex:none;padding:0}
.pl-plan small{display:block;color:var(--mut);font-size:12px;margin-top:2px;font-variant-numeric:tabular-nums}
.pl-ibf{display:flex;gap:8px;align-items:center}
.pl-row{display:flex;gap:12px;flex-wrap:wrap}
.pl-dr{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:9px 12px;margin-bottom:12px;border-radius:9px;background:var(--s2);border:1px solid var(--line)}
.pl-drs{display:inline-flex;align-items:center;gap:7px;font-weight:650;font-size:13px;color:var(--txt)}
.pl-drw{font-size:12.5px}
/* Today */
.td{margin-bottom:16px}
.td .panel-h{min-height:46px}
.td-pills{display:flex;gap:6px;flex-wrap:wrap}
.td-pill{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--mut);padding:3px 10px;border-radius:20px;background:var(--s2);border:1px solid var(--line);cursor:pointer}
.td-pill:hover{color:var(--txt);border-color:color-mix(in srgb,var(--st) 55%,var(--line))}
.td-pill b{color:var(--txt);font-variant-numeric:tabular-nums}
.td-list{display:grid;grid-template-columns:1fr;gap:0 18px;padding:6px 14px 8px}
@media (min-width:1800px){.td-list{grid-template-columns:repeat(2,minmax(0,1fr))}}
.td-row{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:12px;align-items:center;padding:8px 4px;border-bottom:1px solid var(--line)}
.td-row:hover{background:color-mix(in srgb,var(--tt) 5%,transparent)}
.td-ic{width:30px;height:30px;border-radius:8px;display:grid;place-items:center;color:var(--tt);background:color-mix(in srgb,var(--tt) 14%,transparent);border:1px solid color-mix(in srgb,var(--tt) 32%,transparent)}
.td-tx{min-width:0}
.td-t{font-size:13.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.td-tk{font-family:var(--f-display);font-weight:750;font-stretch:80%;font-size:15px;color:var(--txt);text-decoration:none}
.td-tk:hover{color:var(--cyan)}
.td-w{font-size:12px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.td-go{white-space:nowrap}
.td-more{padding:0 18px 12px}
.td-quiet{display:flex;align-items:center;gap:8px;padding:14px 18px;color:var(--gain)}
.td-quiet .mutc{font-weight:400}
.view:has(#sfToday) .jdue{display:none}
@media (max-width:1100px){.pl-board{grid-template-columns:repeat(6,260px)}.pl-q{width:130px}}
`);
})();
