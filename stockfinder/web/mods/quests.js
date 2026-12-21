// Quests (v3.0) — habit achievements with an MMO coat of paint. Every quest rewards a
// good investing habit (plans, reviews, diversification, learning) and nothing rewards
// trading volume, buys, returns or degen plays. Progress is computed server-side from
// data the app already has; the browser reports only what it alone knows (Learn guides
// opened, flashcards known, the report card visited). See /static/sf-registry.js.
'use strict';
(function(){
SF.icons.trophy='<path d="M8 21h8M12 17v4M7 4h10v5a5 5 0 0 1-10 0Z"/><path d="M17 5h3v2a3 3 0 0 1-3 3M7 5H4v2a3 3 0 0 0 3 3"/>';
SF.icons.hex='<path d="M12 2 21 7v10l-9 5-9-5V7Z"/>';

const Qs = window.SFQ = { data:null, filter:'active', chain:'', t:null, busy:false };
const TIER_ORDER = {legendary:0, epic:1, rare:2, common:3};
const TIER_VAR = {common:'--r-common,#CFC8EE', rare:'--r-rare,#3D8BFF', epic:'--r-epic,#B65CFF', legendary:'--r-legendary,#FF8A1F'};
const tierColor = t => `var(${TIER_VAR[t]||TIER_VAR.common})`;
const fmtD = ts => { try{ return new Date(ts).toLocaleDateString(undefined,{month:'short',day:'numeric'}); }catch{ return ''; } };

// ---------------------------------------------------- client-side progress ---
function clientReport(){
  return { guides: store.get('questGuides',[]), cards: (store.get('known',[])||[]).length, views: store.get('questViews',[]) };
}
function markView(v){ const a=store.get('questViews',[]); if(!a.includes(v)){ a.push(v); store.set('questViews',a); } Qs.sync(); }
// a Learn guide counts as read when you open it yourself (the first one starts open)
document.addEventListener('click', e=>{
  const sum=e.target.closest && e.target.closest('details.guide > summary'); if(!sum) return;
  const det=sum.parentElement; if(det.open) return;
  const title=(sum.querySelector('.gt')?.textContent || sum.textContent || '').trim().slice(0,60); if(!title) return;
  const a=store.get('questGuides',[]); if(!a.includes(title)){ a.push(title); store.set('questGuides',a); Qs.sync(); }
}, true);

// ------------------------------------------------------------------ sync ---
Qs.sync = (now) => { clearTimeout(Qs.t); Qs.t=setTimeout(doSync, now?0:700); };
async function doSync(){
  if(Qs.busy) return Qs.sync();
  Qs.busy=true;
  try{
    const d=await rawApi('/api/quests/sync',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(clientReport())});
    const prevLv=store.get('questLv',null);
    Qs.data=d; badge();
    (d.new||[]).forEach((q,i)=>setTimeout(()=>questToast(q), i*650));
    if(prevLv!=null && d.level.level>prevLv) setTimeout(()=>levelToast(d.level), (d.new||[]).length*650);
    store.set('questLv', d.level.level);
    if(STATE.view==='quests' && (d.new||[]).length) draw();
  }catch(e){ /* quests are a bonus layer: never bother the user over them */ }
  finally{ Qs.busy=false; }
}
setInterval(()=>{ if(!document.hidden) Qs.sync(); }, 120000);
window.addEventListener('load', ()=>setTimeout(()=>Qs.sync(true), 1800));
for(const v of ['dashboard','portfolio','watch','journal','invest','learn','settings','desk','alerts'])
  (SF.after[v]=SF.after[v]||[]).push(()=>Qs.sync());
(SF.after.perf=SF.after.perf||[]).push(()=>markView('report'));

// ----------------------------------------------------------------- toasts ---
function toastBox(){ let b=document.getElementById('qxToasts'); if(!b){ b=document.createElement('div'); b.id='qxToasts'; b.setAttribute('aria-live','polite'); document.body.appendChild(b); } return b; }
function pop(html, tier){
  const el=document.createElement('div'); el.className='qx-toast'; el.style.setProperty('--tc', tierColor(tier));
  el.innerHTML=html; el.onclick=()=>{ el.remove(); go('quests'); };
  toastBox().appendChild(el); requestAnimationFrame(()=>el.classList.add('in'));
  setTimeout(()=>{ el.classList.remove('in'); setTimeout(()=>el.remove(), 400); }, 5200);
}
function questToast(q){
  pop(`<span class="qx-ti">${ic('trophy',20)}</span><div><div class="qx-tk">Quest complete</div><div class="qx-tn">${esc(q.name)}</div>
    <div class="qx-tp">+${q.points} pts · ${esc(q.tier[0].toUpperCase()+q.tier.slice(1))}</div></div>`, q.tier);
}
function levelToast(l){
  pop(`<span class="qx-ti">${ic('hex',20)}</span><div><div class="qx-tk">Level up</div><div class="qx-tn">Adventurer level ${l.level}</div>
    <div class="qx-tp">${esc(l.title)}</div></div>`, 'legendary');
}

// ----------------------------------------------------------- sidebar badge ---
function badge(){
  const d=Qs.data; if(!d) return;
  const foot=document.querySelector('.sidefoot'); if(!foot) return;
  let el=foot.querySelector('.qx-badge');
  if(!el){ el=document.createElement('button'); el.className='qx-badge'; el.type='button'; el.onclick=()=>go('quests'); foot.prepend(el); }
  const l=d.level;
  el.title=`Adventurer level ${l.level}: ${l.title}. ${d.completed}/${d.total} quests complete. Click for the quest log.`;
  el.innerHTML=`<span class="qx-bh">${l.level}</span><span class="qx-bt"><b>${esc(l.title)}</b><span class="qx-bb"><i style="width:${l.pct}%"></i></span></span>`;
}

// ------------------------------------------------------------------- page ---
function card(q){
  const pct=Math.round(100*q.progress/Math.max(1,q.goal));
  return `<article class="qc${q.done?' done':''}" data-tier="${esc(q.tier)}" style="--tc:${tierColor(q.tier)}">
    <div class="qc-top"><span class="qc-ic">${ic(q.icon,19)}</span>
      <div class="qc-h"><div class="qc-name">${esc(q.name)}</div>
        <div class="qc-tier"><span class="qc-gem"></span>${esc(q.tier_label)} · ${q.points} pts · ${esc(q.chain_label)}</div></div>
      ${q.done?`<span class="qc-seal" title="Completed">${ic('check',16)}</span>`:''}</div>
    <div class="qc-task">${esc(q.task)}</div>
    <div class="qc-prog"><div class="qc-pb"><i style="width:${pct}%"></i></div><span class="qc-pn">${q.progress}/${q.goal}</span></div>
    ${q.note?`<div class="qc-note">${esc(q.note)}</div>`:''}
    <p class="qc-why">${esc(q.why)}</p>
    <div class="qc-foot">${q.done?`<span class="qc-when">${ic('check',12)} Completed${q.completed_at?' '+fmtD(q.completed_at):''}</span>`
      :`<button class="sm qc-go" onclick="go(${esc(JSON.stringify(q.where))})">${ic('right',12)} ${esc(q.where_label)}</button>`}</div>
  </article>`;
}
function draw(){
  const d=Qs.data; if(!d || STATE.view!=='quests') return;
  const l=d.level, qs=d.quests;
  const inChain=q=>!Qs.chain || q.chain===Qs.chain;
  const active=qs.filter(q=>!q.done && inChain(q)).sort((a,b)=>(b.progress/b.goal)-(a.progress/a.goal) || TIER_ORDER[b.tier]-TIER_ORDER[a.tier]);
  const done=qs.filter(q=>q.done && inChain(q)).sort((a,b)=>String(b.completed_at||'').localeCompare(String(a.completed_at||'')));
  const next=qs.filter(q=>!q.done).sort((a,b)=>(b.progress/b.goal)-(a.progress/a.goal) || TIER_ORDER[b.tier]-TIER_ORDER[a.tier]).slice(0,3);
  const tiers=['common','rare','epic','legendary'].map(t=>{ const all=qs.filter(q=>q.tier===t); return [t, all.filter(q=>q.done).length, all.length]; });
  const pts=qs.filter(q=>q.done).reduce((s,q)=>s+q.points,0);
  const seg=(k,lbl,n)=>`<button class="seg ${Qs.filter===k?'on':''}" onclick="SFQ.setFilter('${k}')">${lbl} <span class="mutc">${n}</span></button>`;
  const show = Qs.filter==='done' ? [] : active;
  const showDone = Qs.filter==='active' ? [] : done;
  V().innerHTML=`<div class="qx">
    <section class="panel gold qx-hero">
      <div class="qx-emb" aria-hidden="true"><svg viewBox="0 0 100 112"><defs><linearGradient id="qxg" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" style="stop-color:var(--gold,#FFB338)"/><stop offset=".55" style="stop-color:var(--orange,#FF8A1F)"/><stop offset="1" style="stop-color:var(--pink,#FF6BD5)"/></linearGradient></defs>
        <path d="M50 4 94 29v54L50 108 6 83V29Z" style="fill:var(--s2,#1C1735)" stroke="url(#qxg)" stroke-width="5"/>
        <path d="M50 18 82 36v40L50 94 18 76V36Z" fill="url(#qxg)" opacity=".16"/></svg><span>${l.level}</span></div>
      <div class="qx-hi">
        <div class="qx-k">Adventurer level ${l.level}</div>
        <div class="qx-title">${esc(l.title)}</div>
        <div class="qx-xb"><i style="width:${l.pct}%"></i></div>
        <div class="qx-xp"><b>${l.points}</b> pts${l.next_at!=null?` · ${l.to_next} to level ${l.level+1}`:' · max level (legendary)'}</div>
        <p class="qx-rule">${ic('shield',13)} Quests reward habits like plans, reviews, diversification and learning. Never buys, volume, returns or degen plays.</p>
      </div>
      <div class="qx-tiers">${tiers.map(([t,a,b])=>`<div class="qx-tier" style="--tc:${tierColor(t)}"><span class="qc-gem"></span><b>${a}<span>/${b}</span></b><small>${t[0].toUpperCase()+t.slice(1)}</small></div>`).join('')}
        <div class="qx-tier tot"><b>${d.completed}<span>/${d.total}</span></b><small>Quests done</small></div>
        <div class="qx-tier tot"><b>${pts}<span>/${d.max_points}</span></b><small>Points</small></div></div>
      <div class="qx-next"><div class="qx-nk">Next up</div>${next.length?next.map(q=>`<button class="qx-nq" style="--tc:${tierColor(q.tier)}" onclick="go(${esc(JSON.stringify(q.where))})">
          <span class="qc-ic sm">${ic(q.icon,15)}</span><span class="qx-nt"><b>${esc(q.name)}</b><small>${esc(q.task)}</small></span><span class="qx-np">${q.progress}/${q.goal}</span></button>`).join('')
        :'<div class="mutc">Every quest complete. You\'re the kind of investor these were written for.</div>'}</div>
    </section>
    <div class="qx-bar">
      <div class="segs">${seg('active','In progress',qs.filter(q=>!q.done).length)}${seg('done','Completed',d.completed)}${seg('all','All',d.total)}</div>
      <div class="qx-chains"><button class="qx-cc ${!Qs.chain?'on':''}" onclick="SFQ.setChain('')">All chains</button>${d.chains.map(c=>`<button class="qx-cc ${Qs.chain===c.id?'on':''}" onclick="SFQ.setChain('${c.id}')">${esc(c.label)}</button>`).join('')}</div>
      ${d.demo?'<span class="chip amb">Demo data. Progress here resets when you go live</span>':''}
    </div>
    ${show.length?`<h3 class="qx-sh">In progress <span>${show.length}</span></h3><div class="qx-grid">${show.map(card).join('')}</div>`:''}
    ${showDone.length?`<h3 class="qx-sh">Completed <span>${showDone.length}</span></h3><div class="qx-grid">${showDone.map(card).join('')}</div>`:''}
    ${!show.length&&!showDone.length?`<div class="panel"><div class="note">Nothing here with these filters.</div></div>`:''}
  </div>`;
}
async function render(){
  if(!Qs.data) V().innerHTML=`<div class="panel"><div class="note"><span class="loader"></span> opening the quest log…</div></div>`;
  try{ Qs.data=await rawApi('/api/quests/sync',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(clientReport())}); }
  catch(e){ if(!Qs.data){ V().innerHTML=`<div class="panel"><div class="note">Couldn't load quests: ${esc(e.message)}. Restart StockFinder and try again.</div></div>`; return; } }
  badge(); (Qs.data.new||[]).forEach((q,i)=>setTimeout(()=>questToast(q), i*650));
  store.set('questLv', Qs.data.level.level);
  draw();
}
Qs.setFilter = f => { Qs.filter=f; draw(); };
Qs.setChain = c => { Qs.chain=c; draw(); };

SF.views.quests = {icon:'trophy', label:'Quests', section:'System', after:'learn', title:'Quests',
  sub:'Level up by building the habits that keep investors in the game', render};
SF.cmds.push({label:'Open the quest log', icon:'trophy', hint:'page', run:()=>go('quests')});
SF.terms.push({id:'habit_quests', term:'Quests (adventurer level)', cat:'psych',
  short:'Achievements for good investing habits like plans, reviews, diversification and learning. Never for trading more.',
  body:'Each quest checks something the app already knows: whether your account size is set, whether you wrote a plan and read the bear case before buying, whether every holding has a stop, whether any single stock is over 10% of the portfolio. Points add up to an adventurer level.',
  why:'Most of investing success is boring process done consistently. Quests make the process visible, and deliberately ignore returns, so luck can\'t level you up.',
  watch:'There are no points for number of trades, buys, profits or degen plays. Those reward exactly the behaviour that drains beginner accounts.',
  where:['quests','Quests'], related:['trading_journal','concentration_risk','devils_advocate']});

SF.css(`
.view:has(> .qx){max-width:none}
.qx{display:flex;flex-direction:column;gap:18px}
.qx-hero{display:grid;grid-template-columns:auto minmax(260px,1.1fr) auto minmax(320px,1fr);gap:28px;align-items:center;padding:22px 26px;border-top:2px solid var(--gold,#FFB338);
  background:radial-gradient(1200px 200px at 0% 0%,color-mix(in srgb,var(--gold,#FFB338) 10%,transparent),transparent 60%),var(--s1,#151129)}
@media (max-width:1700px){.qx-hero{grid-template-columns:auto 1fr auto}.qx-next{grid-column:1/-1}}
@media (max-width:1100px){.qx-hero{grid-template-columns:auto 1fr}.qx-tiers{grid-column:1/-1}}
.qx-emb{position:relative;width:104px;height:116px}
.qx-emb svg{width:100%;height:100%;filter:drop-shadow(0 0 22px color-mix(in srgb,var(--gold,#FFB338) 35%,transparent))}
.qx-emb span{position:absolute;inset:0;display:grid;place-items:center;font-family:var(--f-display,inherit);font-size:42px;font-weight:800;color:var(--gold,#FFB338);font-variant-numeric:tabular-nums}
.qx-k{font-size:12px;color:var(--gold,#FFB338);font-weight:600;letter-spacing:.02em}
.qx-title{font-family:var(--f-display,inherit);font-size:30px;font-weight:800;line-height:1.1;margin:2px 0 12px}
.qx-xb{height:10px;border-radius:10px;background:var(--s2,#1C1735);border:1px solid var(--line,#2B2450);overflow:hidden}
.qx-xb i{display:block;height:100%;border-radius:10px;background:linear-gradient(90deg,var(--gold,#FFB338),var(--orange,#FF8A1F),var(--pink,#FF6BD5))}
.qx-xp{font-size:12.5px;color:var(--mut,#A39BC9);margin-top:6px;font-variant-numeric:tabular-nums}.qx-xp b{color:var(--txt,#EEEAFF)}
.qx-rule{display:flex;gap:6px;align-items:flex-start;font-size:12px;color:var(--dim,#6E6696);margin:12px 0 0;line-height:1.5}
.qx-rule .ico{flex:0 0 auto;margin-top:2px;color:var(--jade,#22E5A0)}
.qx-tiers{display:grid;grid-template-columns:repeat(3,minmax(92px,1fr));gap:8px}
.qx-tier{background:var(--s2,#1C1735);border:1px solid var(--line,#2B2450);border-radius:8px;padding:9px 12px;display:grid;grid-template-columns:auto 1fr;column-gap:8px;align-items:center}
.qx-tier b{font-family:var(--f-display,inherit);font-size:20px;font-variant-numeric:tabular-nums;color:var(--tc,var(--txt,#EEEAFF))}
.qx-tier b span{font-size:12px;color:var(--dim,#6E6696);font-weight:500}
.qx-tier small{grid-column:1/-1;font-size:11px;color:var(--mut,#A39BC9)}
.qx-tier.tot{grid-template-columns:1fr}.qx-tier.tot b{color:var(--gold,#FFB338)}
.qc-gem{width:10px;height:10px;transform:rotate(45deg);border-radius:2px;background:var(--tc);box-shadow:0 0 10px var(--tc);display:inline-block;flex:0 0 auto}
.qx-next{display:flex;flex-direction:column;gap:8px;min-width:0}
.qx-nk{font-size:12px;color:var(--mut,#A39BC9);font-weight:600}
.qx-nq{display:grid;grid-template-columns:auto 1fr auto;gap:10px;align-items:center;text-align:left;padding:9px 12px;border-radius:8px;background:var(--s2,#1C1735);
  border:1px solid var(--line,#2B2450);border-left:3px solid var(--tc);color:var(--txt,#EEEAFF)}
.qx-nq:hover{background:var(--s3,#251F45)}
.qx-nt{min-width:0}.qx-nt b{display:block;font-size:13px}.qx-nt small{display:block;font-size:11.5px;color:var(--mut,#A39BC9);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.qx-np{font-size:12px;color:var(--mut,#A39BC9);font-variant-numeric:tabular-nums}
.qx-bar{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.qx-chains{display:flex;gap:6px;flex-wrap:wrap}
.qx-cc{font-size:12.5px;padding:5px 12px;border-radius:20px;background:transparent;border:1px solid var(--line2,#3A3168);color:var(--mut,#A39BC9)}
.qx-cc:hover{color:var(--txt,#EEEAFF)}.qx-cc.on{background:color-mix(in srgb,var(--gold,#FFB338) 14%,transparent);border-color:var(--gold,#FFB338);color:var(--gold,#FFB338)}
.qx-sh{font-family:var(--f-display,inherit);font-size:16px;margin:6px 0 -4px;display:flex;align-items:center;gap:8px}
.qx-sh span{font-family:var(--f-ui,inherit);font-size:12px;color:var(--mut,#A39BC9);font-weight:500}
.qx-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:14px}
@media (min-width:2200px){.qx-grid{grid-template-columns:repeat(auto-fill,minmax(380px,1fr));gap:16px}}
.qc{position:relative;display:flex;flex-direction:column;gap:10px;padding:16px 18px;border-radius:14px;background:var(--s1,#151129);border:1px solid var(--line,#2B2450);
  border-top:2px solid var(--tc);min-width:0}
.qc[data-tier="legendary"]{background:linear-gradient(180deg,color-mix(in srgb,var(--tc) 9%,transparent),transparent 55%),var(--s1,#151129)}
.qc[data-tier="epic"]{background:linear-gradient(180deg,color-mix(in srgb,var(--tc) 6%,transparent),transparent 50%),var(--s1,#151129)}
.qc:hover{border-color:color-mix(in srgb,var(--tc) 55%,var(--line,#2B2450));border-top-color:var(--tc)}
.qc-top{display:flex;gap:12px;align-items:center}
.qc-ic{flex:0 0 40px;height:40px;border-radius:10px;display:grid;place-items:center;color:var(--tc);background:color-mix(in srgb,var(--tc) 14%,transparent);
  border:1px solid color-mix(in srgb,var(--tc) 35%,transparent)}
.qc-ic.sm{flex-basis:30px;width:30px;height:30px;border-radius:8px}
.qc-h{flex:1;min-width:0}
.qc-name{font-family:var(--f-display,inherit);font-size:17px;font-weight:700;line-height:1.2}
.qc-tier{display:flex;align-items:center;gap:7px;font-size:11.5px;color:var(--tc);margin-top:3px}
.qc-seal{flex:0 0 30px;height:30px;border-radius:50%;display:grid;place-items:center;color:var(--bg,#0D0A1C);background:var(--jade,#22E5A0);
  box-shadow:0 0 16px color-mix(in srgb,var(--jade,#22E5A0) 55%,transparent)}
.qc-task{font-size:13.5px;line-height:1.5;color:var(--txt,#EEEAFF)}
.qc-prog{display:flex;align-items:center;gap:10px}
.qc-pb{flex:1;height:7px;border-radius:7px;background:var(--s2,#1C1735);overflow:hidden}
.qc-pb i{display:block;height:100%;border-radius:7px;background:var(--tc)}
.qc.done .qc-pb i{background:var(--jade,#22E5A0)}
.qc-pn{font-size:12px;font-variant-numeric:tabular-nums;color:var(--mut,#A39BC9);min-width:34px;text-align:right}
.qc-note{font-size:12px;color:var(--warn,#FFB338)}
.qc-why{margin:0;font-size:12.5px;line-height:1.55;color:var(--mut,#A39BC9);flex:1}
.qc-foot{display:flex;align-items:center}
.qc-go{display:inline-flex;align-items:center;gap:5px}
.qc-when{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--jade,#22E5A0)}
.qx-badge{display:flex;align-items:center;gap:9px;width:100%;padding:7px 9px;border-radius:8px;background:color-mix(in srgb,var(--gold,#FFB338) 8%,transparent);
  border:1px solid color-mix(in srgb,var(--gold,#FFB338) 35%,transparent);color:var(--txt,#EEEAFF);text-align:left;cursor:pointer}
.qx-badge:hover{background:color-mix(in srgb,var(--gold,#FFB338) 15%,transparent)}
.qx-bh{flex:0 0 26px;height:28px;display:grid;place-items:center;font-weight:800;font-size:12.5px;color:var(--bg,#0D0A1C);background:var(--gold,#FFB338);
  clip-path:polygon(50% 0,100% 25%,100% 75%,50% 100%,0 75%,0 25%);font-variant-numeric:tabular-nums}
.qx-bt{flex:1;min-width:0;display:flex;flex-direction:column;gap:4px}
.qx-bt b{font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--gold,#FFB338)}
.qx-bb{height:4px;border-radius:4px;background:var(--s3,#251F45);overflow:hidden}.qx-bb i{display:block;height:100%;background:var(--gold,#FFB338)}
#qxToasts{position:fixed;right:22px;bottom:22px;display:flex;flex-direction:column;gap:10px;z-index:9999;pointer-events:none}
.qx-toast{pointer-events:auto;cursor:pointer;display:flex;gap:12px;align-items:center;min-width:280px;max-width:380px;padding:12px 16px;border-radius:12px;
  background:var(--s1,#151129);border:1px solid color-mix(in srgb,var(--tc) 55%,transparent);border-left:4px solid var(--tc);
  box-shadow:0 0 30px color-mix(in srgb,var(--tc) 30%,transparent);opacity:0;transform:translateY(12px);transition:opacity .3s,transform .3s}
.qx-toast.in{opacity:1;transform:none}
@media (prefers-reduced-motion:reduce){.qx-toast{transition:none;transform:none}}
.qx-ti{flex:0 0 40px;height:40px;border-radius:10px;display:grid;place-items:center;color:var(--tc);background:color-mix(in srgb,var(--tc) 16%,transparent)}
.qx-tk{font-size:11px;color:var(--tc);font-weight:700}.qx-tn{font-family:var(--f-display,inherit);font-weight:700;font-size:15px}
.qx-tp{font-size:11.5px;color:var(--mut,#A39BC9)}
`);
})();
