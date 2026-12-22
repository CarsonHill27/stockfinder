// "Ask the desk" (v3.0) — an AI research analyst grounded in StockFinder's own data.
// Thread list on the left, the conversation in the middle, and a right rail showing
// exactly what data the desk could see plus quick prompts. See /static/sf-registry.js.
'use strict';
(function(){
SF.icons.spark='<path d="M12 3l1.8 5.4L19 10l-5.2 1.6L12 17l-1.8-5.4L5 10l5.2-1.6Z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8Z"/>';
SF.icons.chat='<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.9A8 8 0 1 1 21 12Z"/><path d="M8.5 11h.01M12 11h.01M15.5 11h.01"/>';
SF.icons.pen='<path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4Z"/>';
SF.icons.send='<path d="M22 2 11 13"/><path d="m22 2-7 20-4-9-9-4Z"/>';
SF.icons.eye='<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>';

const D = window.SFD = { threads:[], curId:null, cur:null, status:null, busy:false, preview:null, prefill:'' };
const QUICK = ['Bull vs bear on $NVDA', "What's moving my portfolio today?", "Explain today's top signal like I'm new",
  'Is my portfolio too concentrated?', 'What does the current market regime mean for me?', 'Which holding has the weakest quality score?'];
const SRC_ICON = {market:'trend', signals:'signals', portfolio:'portfolio', watchlist:'watch', alerts:'alerts', journal:'journal'};
const srcIcon = id => id.startsWith('ticker:') ? 'search' : (SRC_ICON[id]||'layers');
const j = (u, o) => rawApi(u, o);
const send_ = (u, method, body) => rawApi(u, {method, headers:{'Content-Type':'application/json'}, body: body?JSON.stringify(body):undefined});

// ------------------------------------------------------------- rendering ---
function md(s){
  let h = mdLite(String(s||'').replace(/(^|[\s(])_([^_\n]+?)_(?=$|[\s.,;:)])/gm,'$1*$2*'));
  h = h.replace(/`([^`<]+)`/g,'<code>$1</code>');
  // cashtags open the ticker drawer (text is already escaped; symbol pattern is strict)
  return h.replace(/\$([A-Z]{1,6})(?![A-Za-z0-9])/g, (_m,t)=>`<a href="#" class="tk" onclick='openTicker("${t}");return false'>$${t}</a>`);
}
function srcList(sources){
  return (sources||[]).map(s=>`<li><span class="ak-si" data-k="${esc(String(s.id).split(':')[0])}">${ic(srcIcon(String(s.id)),13)}</span>
    <span class="ak-sl">${esc(s.label)}</span><span class="ak-sd">${esc(s.detail||'')}</span></li>`).join('');
}
function msgHtml(m){
  if(m.role==='user') return `<div class="ak-msg u"><div class="ak-bub">${esc(m.content).replace(/\n/g,'<br>')}</div></div>`;
  const n=(m.sources||[]).length;
  return `<div class="ak-msg a"><div class="ak-av">${ic('spark',16)}</div><div class="ak-body">
    <div class="md ak-md">${md(m.content)}</div>
    ${n?`<details class="ak-src"><summary>${ic('eye',13)} What the desk could see <span class="mutc">· ${n} source${n===1?'':'s'}</span></summary><ul>${srcList(m.sources)}</ul></details>`:''}
    <div class="ak-meta">${m.model==='demo'?'<span class="chip amb">Demo answer</span>':`<span>${esc(m.model||'')}</span>`}<span>${ago(m.created_at)}</span></div></div></div>`;
}
const typing = () => `<div class="ak-msg a" id="akTyping"><div class="ak-av">${ic('spark',16)}</div><div class="ak-body"><div class="ak-dots" aria-label="The desk is thinking"><i></i><i></i><i></i></div></div></div>`;

function threadList(){
  if(!D.threads.length) return `<div class="ak-empty-th">No chats yet. Your conversations are saved here.</div>`;
  return D.threads.map(t=>`<div class="ak-th${t.id===D.curId?' on':''}" data-id="${t.id}" onclick="SFD.open(${t.id})" tabindex="0" onkeydown="if(event.key==='Enter')SFD.open(${t.id})">
      <div class="ak-tt" title="${esc(t.title)}">${esc(t.title)}</div>
      <div class="ak-ts">${esc(t.last||'')}</div>
      <div class="ak-tw">${ago(t.updated_at)} · ${t.n_messages} msg</div>
      <span class="ak-acts"><button class="ak-ib" title="Rename" aria-label="Rename chat" onclick="SFD.rename(${t.id},event)">${ic('pen',13)}</button><button class="ak-ib del" title="Delete" aria-label="Delete chat" onclick="SFD.del(${t.id},event)">${ic('x',13)}</button></span></div>`).join('');
}
function statusChip(){
  const s=D.status||{};
  if(s.configured) return `<span class="ak-chip ok">${ic('spark',12)} ${s.local?'Local':'Claude'} · ${esc(s.model||'')}</span>`;
  if(s.demo) return `<span class="ak-chip amb">Demo answers (no API key)</span>`;
  return `<span class="ak-chip neg">No API key</span>`;
}
function emptyState(){
  const s=D.status||{};
  const can=s.can_ask;
  return `<div class="ak-hero">
    <div class="ak-orb">${ic('spark',34)}</div>
    <h2>Ask the desk</h2>
    <p>A plain-spoken research analyst that reads <b>your</b> StockFinder data (the latest scan, market regime, Portfolio, watchlist, alerts and journal plans) and explains it. It always gives the bear case${Q('devils_advocate')}, teaches the jargon it uses, and never tells you what to buy.</p>
    ${can?'':`<div class="ak-keybox"><b>${ic('key',14)} Connect a local model or Claude</b>
      <p>For local chat, set desk_local_model and desk_local_port in config.yaml and restart. For Claude, follow these steps.</p><ol><li>Get a key at console.anthropic.com (API keys).</li><li>Open <b>Settings → Keys</b> and paste it into <b>Anthropic (Claude)</b>.</li><li>Save, then come back here.</li></ol>
      <button class="primary sm" onclick="go('settings')">${ic('settings',13)} Open Settings</button></div>`}
    <div class="ak-examples">${QUICK.slice(0,4).map(q=>`<button class="ak-ex" ${can?'':'disabled'} onclick="SFD.quick(${esc(JSON.stringify(q))})"><span>${esc(q)}</span>${ic('right',14)}</button>`).join('')}</div>
  </div>`;
}
function convo(){
  const msgs=(D.cur&&D.cur.messages)||[];
  return msgs.length ? msgs.map(msgHtml).join('') : emptyState();
}
function rail(){
  const last=[...((D.cur&&D.cur.messages)||[])].reverse().find(m=>m.role==='assistant'&&(m.sources||[]).length);
  const src=last?last.sources:((D.preview&&D.preview.sources)||[]);
  const can=(D.status||{}).can_ask;
  return `<div class="panel intel ak-rp">
      <div class="panel-h"><h2>${ic('eye',15)}What the desk can see</h2><span class="sub">${last?'for the last answer':'right now'}</span></div>
      <ul class="ak-srcs">${srcList(src)||'<li class="mutc">Loading…</li>'}</ul>
      <div class="ak-fine"> ${D.status?.local?'Your question and context go to your configured local server.':D.status?.configured?'Your question and context go to Anthropic.':'No AI provider connected.'} Mention a ticker as <b>$TSLA</b> to add its full drawer data.</div></div>
    <div class="panel ak-rp"><div class="panel-h"><h2>${ic('zap',15)}Quick prompts</h2></div>
      <div class="ak-qp">${QUICK.map(q=>`<button class="ak-q" ${can?'':'disabled'} onclick="SFD.quick(${esc(JSON.stringify(q))})">${esc(q)}</button>`).join('')}</div></div>
    <div class="panel ak-rp"><div class="panel-h"><h2>${ic('shield',15)}House rules</h2></div>
      <ul class="ak-rules"><li><b>Facts vs opinion.</b> Numbers come from your data; opinions are labelled.</li>
        <li><b>Always the bear case.</b> Every answer covers what could go wrong.</li>
        <li><b>Teaches as it goes.</b> Jargon gets a one-line definition.</li>
        <li><b>No orders, no sizing.</b> It can't trade and won't tell you how much to buy.</li>
        <li><b>Buzz is weak evidence.</b> It says so when a signal is mostly chatter.</li></ul></div>`;
}
function draw(){
  const v=V(); if(STATE.view!=='desk') return;
  const s=D.status||{};
  v.innerHTML=`<div class="akw"><div class="ak" id="ak">
    <div class="panel intel ak-left">
      <div class="ak-lh"><button class="primary sm ak-new" onclick="SFD.newChat()">${ic('plus',13)} New chat</button></div>
      <div class="ak-threads" id="akThreads">${threadList()}</div></div>
    <div class="panel ak-mid">
      <div class="ak-mh"><div class="ak-title" id="akTitle">${esc(D.cur?D.cur.title:'New chat')}</div><span class="spacer"></span>${statusChip()}</div>
      <div class="ak-scroll" id="akScroll"><div class="ak-msgs" id="akMsgs">${convo()}</div></div>
      <div class="ak-comp">
        <textarea id="akIn" rows="1" placeholder="${s.can_ask?'Ask about a ticker ($NVDA), your portfolio, a term, today\'s signals…':'Connect a local model or Claude to ask the desk'}" ${s.can_ask?'':'disabled'} aria-label="Ask the desk"></textarea>
        <div class="ak-cr"><span class="ak-hint"><kbd>Ctrl</kbd>+<kbd>Enter</kbd> to send</span>
          <button class="primary ak-send" id="akSend" ${s.can_ask?'':'disabled'} onclick="SFD.send()">${ic('send',14)} Send</button></div></div></div>
    <div class="ak-right" id="akRail">${rail()}</div></div></div>`;
  const ta=$('#akIn');
  ta.addEventListener('keydown', e=>{ if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)){ e.preventDefault(); D_send(); } });
  ta.addEventListener('input', ()=>grow(ta));
  if(D.prefill){ ta.value=D.prefill; D.prefill=''; grow(ta); setTimeout(()=>{ ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); },60); }
  fit(); bottom(true);
}
function grow(ta){ ta.style.height='auto'; ta.style.height=Math.min(220, ta.scrollHeight)+'px'; }
function fit(){ const el=$('#ak'); if(!el) return; const top=el.getBoundingClientRect().top + ($('#content')?.scrollTop||0);
  el.style.height=Math.max(520, window.innerHeight-top-24)+'px'; }
function bottom(force){ const sc=$('#akScroll'); if(!sc) return; if(force || sc.scrollHeight-sc.scrollTop-sc.clientHeight<160) sc.scrollTop=sc.scrollHeight; }
window.addEventListener('resize', ()=>{ if(STATE.view==='desk') fit(); });

// ------------------------------------------------------------------- data ---
async function loadThreads(){ try{ D.threads=(await j('/api/desk/threads')).threads||[]; }catch{ D.threads=[]; } }
async function loadThread(){
  if(!D.curId){ D.cur=null; return; }
  try{ D.cur=(await j('/api/desk/threads/'+D.curId)).thread; }catch{ D.curId=null; D.cur=null; store.set('deskThread',null); }
}
async function loadPreview(){ try{ D.preview=await j('/api/desk/context'); }catch{ D.preview={sources:[]}; } }
async function render(){
  if(!D.status) V().innerHTML=`<div class="panel"><div class="note"><span class="loader"></span> opening the desk…</div></div>`;
  if(D.curId==null && !D.fresh) D.curId=store.get('deskThread',null);
  D.fresh=false;
  try{ D.status=await j('/api/desk/status'); }catch(e){ V().innerHTML=`<div class="panel"><div class="note">Couldn't reach the desk: ${esc(e.message)}. Restart StockFinder and try again.</div></div>`; return; }
  await Promise.all([loadThreads(), loadThread(), loadPreview()]);
  draw();
}
function refreshSide(){ const t=$('#akThreads'); if(t) t.innerHTML=threadList(); const r=$('#akRail'); if(r) r.innerHTML=rail();
  const h=$('#akTitle'); if(h) h.textContent=D.cur?D.cur.title:'New chat'; }

// ------------------------------------------------------------------- send ---
async function D_send(text){
  const ta=$('#akIn'); text=(text ?? (ta?ta.value:'')).trim();
  if(!text || D.busy) return;
  if(!(D.status||{}).can_ask){ toast('Add an Anthropic API key in Settings → Keys first.'); return; }
  D.busy=true; const btn=$('#akSend'); if(btn) btn.disabled=true;
  const box=$('#akMsgs');
  if(!(D.cur&&D.cur.messages&&D.cur.messages.length)) box.innerHTML='';
  box.insertAdjacentHTML('beforeend', msgHtml({role:'user', content:text}) + typing());
  if(ta){ ta.value=''; grow(ta); }
  bottom(true);
  let failed=null;
  try{
    const r=await fetch('/api/desk/ask',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({question:text, thread_id:D.curId, stream:true})});
    const ct=r.headers.get('content-type')||'';
    if(ct.includes('text/event-stream')) failed=await readStream(r);
    else { const d=await r.json().catch(()=>({}));
      if(d.thread_id){ D.curId=d.thread_id; }
      if(!r.ok || !d.ok) failed=d.error||('Request failed ('+r.status+').'); }
  }catch(e){ failed="Couldn't reach StockFinder: "+e.message; }
  if(D.curId) store.set('deskThread', D.curId);
  await Promise.all([loadThreads(), loadThread()]);
  D.busy=false;
  if(STATE.view!=='desk') return;
  $('#akMsgs').innerHTML=convo();
  if(failed){ $('#akMsgs').insertAdjacentHTML('beforeend', `<div class="warnbox ak-err">${ic('alerts',14)} ${esc(failed)}</div>`);
    const t=$('#akIn'); if(t && !t.value){ t.value=text; grow(t); } }
  refreshSide(); bottom(true);
  const b=$('#akSend'); if(b) b.disabled=false;
  if(window.SFQ) SFQ.sync();
}
async function readStream(r){
  const reader=r.body.getReader(), dec=new TextDecoder(); let buf='', text='', el=null, raf=0, err=null;
  const paint=()=>{ raf=0; if(el) el.innerHTML=md(text); bottom(); };
  for(;;){
    const {value, done}=await reader.read(); if(done) break;
    buf+=dec.decode(value,{stream:true});
    let i;
    while((i=buf.indexOf('\n\n'))>=0){
      const chunk=buf.slice(0,i); buf=buf.slice(i+2);
      let ev='message', data='';
      for(const line of chunk.split('\n')){ if(line.startsWith('event:')) ev=line.slice(6).trim(); else if(line.startsWith('data:')) data+=line.slice(5).trim(); }
      let p={}; try{ p=JSON.parse(data||'{}'); }catch{}
      if(ev==='meta'){ D.curId=p.thread_id; store.set('deskThread', D.curId); }
      else if(ev==='delta'){
        if(!el){ const t=$('#akTyping'); if(t){ t.removeAttribute('id'); t.querySelector('.ak-body').innerHTML='<div class="md ak-md"></div>'; el=t.querySelector('.ak-md'); } }
        text+=p.text||''; if(!raf) raf=requestAnimationFrame(paint);
      }
      else if(ev==='error'){ err=p.error||'The desk could not answer.'; }
    }
  }
  return err;
}

// ---------------------------------------------------------------- actions ---
Object.assign(D, {
  send: ()=>D_send(),
  quick: q=>{ if(!(D.status||{}).can_ask){ const t=$('#akIn'); if(t){ t.value=q; } return; } D_send(q); },
  async open(id){ if(D.busy) return; D.curId=id; store.set('deskThread',id); await loadThread(); draw(); },
  newChat(){ if(D.busy) return; D.curId=null; D.cur=null; store.set('deskThread',null); draw(); $('#akIn')?.focus(); },
  rename(id, e){
    e.stopPropagation();
    const row=document.querySelector(`.ak-th[data-id="${id}"]`); if(!row) return;
    const t=D.threads.find(x=>x.id===id); const tt=row.querySelector('.ak-tt');
    tt.innerHTML=`<input class="ak-ren" value="${esc(t?t.title:'')}" maxlength="80" aria-label="Chat name">`;
    const inp=tt.querySelector('input'); inp.focus(); inp.select();
    inp.onclick=ev=>ev.stopPropagation();
    let done=false;
    const save=async ok=>{ if(done) return; done=true; const v=inp.value.trim();
      if(ok && v && (!t || v!==t.title)){ try{ await send_('/api/desk/threads/'+id,'PATCH',{title:v}); }catch(er){ toast("Couldn't rename: "+er.message); } }
      await loadThreads(); if(D.curId===id) await loadThread(); refreshSide(); };
    inp.onkeydown=ev=>{ if(ev.key==='Enter'){ ev.preventDefault(); save(true); } else if(ev.key==='Escape'){ ev.stopPropagation(); save(false); } };
    inp.onblur=()=>save(true);
  },
  async del(id, e){
    e.stopPropagation();
    const b=e.currentTarget;
    if(!b.classList.contains('arm')){ b.classList.add('arm'); b.innerHTML='Delete?'; b.title='Click again to delete this chat';
      setTimeout(()=>{ if(b.isConnected){ b.classList.remove('arm'); b.innerHTML=ic('x',13); b.title='Delete'; } }, 3000); return; }
    try{ await send_('/api/desk/threads/'+id,'DELETE'); }catch(er){ toast("Couldn't delete: "+er.message); return; }
    if(D.curId===id){ D.curId=null; D.cur=null; store.set('deskThread',null); }
    await loadThreads(); draw(); toast('Chat deleted');
  },
  askAbout(tk){
    closeDrawer();
    D.curId=null; D.cur=null; D.fresh=true; store.set('deskThread',null);
    D.prefill=`Bull vs bear on $${tk}: what does the data say, and what would I need to check before acting?`;
    if(STATE.view==='desk') render(); else go('desk');
  },
});

// ------------------------------------------------------------ registration ---
SF.views.desk = {icon:'chat', label:'Ask the desk', section:'Intel', title:'Ask the desk',
  sub:'An AI analyst that reads your data, gives the bear case and explains the jargon', render};
SF.cmds.push({label:'Ask the desk (AI analyst)', icon:'chat', hint:'page', run:()=>go('desk')});
SF.cmds.push({label:'New desk chat', icon:'spark', hint:'action', run:()=>{ D.curId=null; D.cur=null; D.fresh=true; store.set('deskThread',null); go('desk'); }});
SF.drawer.push(async (tk, _d, body)=>{
  if(!body || body.querySelector('.ak-drawer')) return;
  const el=document.createElement('div'); el.className='ak-drawer';
  el.innerHTML=`<button class="sm ak-dbtn" onclick='SFD.askAbout(${esc(JSON.stringify(String(tk)))})'>${ic('spark',13)} Ask the desk about $${esc(tk)}</button>
    <span class="mutc">bull vs bear, from your data</span>`;
  const first=body.firstElementChild; if(first) first.after(el); else body.prepend(el);
});

SF.css(`
.view:has(> .akw){max-width:none}
.akw{container-type:inline-size}
.ak{display:grid;grid-template-columns:minmax(240px,300px) minmax(0,1fr) minmax(300px,380px);gap:16px;min-height:520px}
@container (min-width:1950px){.ak{grid-template-columns:320px minmax(0,1fr) 420px;gap:20px}}
.ak .panel{border-radius:14px;display:flex;flex-direction:column;min-height:0}
.ak .panel.intel{border-top:2px solid var(--cyan,#35D0FF)}
.ak-left{overflow:hidden}
.ak-lh{padding:14px;border-bottom:1px solid var(--line,#2B2450)}
.ak-new{width:100%;justify-content:center}
.ak-threads{overflow:auto;padding:8px;display:flex;flex-direction:column;gap:4px;flex:1}
.ak-th{position:relative;padding:10px 12px;border-radius:8px;cursor:pointer;border:1px solid transparent}
.ak-th:hover{background:var(--s3,#251F45)}
.ak-th.on{background:var(--s2,#1C1735);border-color:var(--line2,#3A3168);box-shadow:inset 3px 0 0 var(--cyan,#35D0FF)}
.ak-th:focus-visible{outline:2px solid var(--cyan,#35D0FF);outline-offset:-2px}
.ak-tt{font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding-right:46px}
.ak-ts{font-size:12px;color:var(--mut,#A39BC9);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px}
.ak-tw{font-size:11px;color:var(--dim,#6E6696);margin-top:3px;font-variant-numeric:tabular-nums}
.ak-acts{position:absolute;top:7px;right:6px;display:none;gap:2px}
.ak-th:hover .ak-acts,.ak-th.on .ak-acts,.ak-th:focus-within .ak-acts{display:flex}
.ak-ib{border:none;background:transparent;color:var(--mut,#A39BC9);padding:4px;border-radius:6px;line-height:0}
.ak-ib:hover{background:var(--s3,#251F45);color:var(--txt,#EEEAFF)}
.ak-ib.del.arm{background:var(--loss,#FF4D78);color:#fff;line-height:1.2;font-size:11px;padding:3px 7px}
.ak-ren{width:100%;font-size:13px;padding:3px 6px}
.ak-empty-th{padding:18px 12px;color:var(--dim,#6E6696);font-size:12.5px;line-height:1.5}
.ak-mid{overflow:hidden}
.ak-mh{display:flex;align-items:center;gap:10px;padding:14px 20px;border-bottom:1px solid var(--line,#2B2450)}
.ak-title{font-family:var(--f-display,inherit);font-weight:700;font-size:17px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ak-chip{display:inline-flex;align-items:center;gap:5px;font-size:11.5px;padding:3px 10px;border-radius:20px;border:1px solid var(--line2,#3A3168);color:var(--mut,#A39BC9);white-space:nowrap}
.ak-chip.ok{color:var(--cyan,#35D0FF);border-color:color-mix(in srgb,var(--cyan,#35D0FF) 45%,transparent);background:color-mix(in srgb,var(--cyan,#35D0FF) 10%,transparent)}
.ak-chip.amb{color:var(--warn,#FFB338);border-color:color-mix(in srgb,var(--warn,#FFB338) 45%,transparent);background:color-mix(in srgb,var(--warn,#FFB338) 10%,transparent)}
.ak-chip.neg{color:var(--loss,#FF4D78);border-color:color-mix(in srgb,var(--loss,#FF4D78) 45%,transparent)}
.ak-scroll{flex:1;overflow:auto;min-height:0}
.ak-msgs{max-width:1080px;margin:0 auto;padding:22px 28px 28px;display:flex;flex-direction:column;gap:18px}
.ak-msg{display:flex;gap:12px;align-items:flex-start}
.ak-msg.u{justify-content:flex-end}
.ak-bub{max-width:min(78%,720px);background:var(--s3,#251F45);border:1px solid var(--line2,#3A3168);padding:10px 14px;border-radius:14px 14px 4px 14px;font-size:14px;line-height:1.55}
.ak-av{flex:0 0 32px;height:32px;border-radius:10px;display:grid;place-items:center;color:var(--bg,#0D0A1C);
  background:linear-gradient(135deg,var(--cyan,#35D0FF),var(--violet,#9B6BFF))}
.ak-body{flex:1;min-width:0}
.ak-md{font-size:14.5px;line-height:1.65;color:var(--txt,#EEEAFF)}
.ak-md p{margin:0 0 9px}.ak-md ul{margin:4px 0 10px;padding-left:20px}.ak-md li{margin:3px 0}
.ak-md b{color:#fff}.ak-md code{font-family:var(--f-mono,monospace);font-size:12.5px;background:var(--s2,#1C1735);padding:1px 5px;border-radius:5px}
.ak-md a.tk{color:var(--cyan,#35D0FF);font-weight:600}
.ak-src{margin-top:8px;border:1px solid var(--line,#2B2450);border-radius:8px;background:var(--s2,#1C1735)}
.ak-src summary{cursor:pointer;padding:7px 11px;font-size:12px;color:var(--cyan,#35D0FF);display:flex;align-items:center;gap:6px;list-style:none}
.ak-src summary::-webkit-details-marker{display:none}
.ak-src ul{margin:0;padding:4px 12px 10px;list-style:none}
.ak-srcs{list-style:none;margin:0;padding:10px 16px;display:flex;flex-direction:column;gap:2px}
.ak-src li,.ak-srcs li{display:grid;grid-template-columns:24px auto 1fr;align-items:center;gap:8px;padding:5px 0;font-size:12.5px}
.ak-si{width:22px;height:22px;border-radius:6px;display:grid;place-items:center;background:color-mix(in srgb,var(--cyan,#35D0FF) 14%,transparent);color:var(--cyan,#35D0FF)}
.ak-si[data-k="portfolio"],.ak-si[data-k="watchlist"],.ak-si[data-k="journal"]{background:color-mix(in srgb,var(--jade,#22E5A0) 14%,transparent);color:var(--jade,#22E5A0)}
.ak-si[data-k="alerts"]{background:color-mix(in srgb,var(--warn,#FFB338) 14%,transparent);color:var(--warn,#FFB338)}
.ak-si[data-k="ticker"]{background:color-mix(in srgb,var(--pink,#FF6BD5) 14%,transparent);color:var(--pink,#FF6BD5)}
.ak-sl{font-weight:600;white-space:nowrap}.ak-sd{color:var(--mut,#A39BC9);text-align:right;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-variant-numeric:tabular-nums}
.ak-meta{display:flex;gap:10px;margin-top:6px;font-size:11px;color:var(--dim,#6E6696)}
.ak-dots{display:flex;gap:5px;padding:12px 2px}
.ak-dots i{width:8px;height:8px;border-radius:50%;background:var(--cyan,#35D0FF);opacity:.35;animation:akdot 1.1s infinite}
.ak-dots i:nth-child(2){animation-delay:.18s}.ak-dots i:nth-child(3){animation-delay:.36s}
@keyframes akdot{0%,80%,100%{opacity:.25;transform:translateY(0)}40%{opacity:1;transform:translateY(-3px)}}
@media (prefers-reduced-motion:reduce){.ak-dots i{animation:none;opacity:.7}}
.ak-err{margin:0;padding:10px 14px;border-radius:8px;display:flex;gap:8px;align-items:center}
.ak-comp{border-top:1px solid var(--line,#2B2450);padding:14px 20px 16px;background:color-mix(in srgb,var(--s2,#1C1735) 55%,transparent)}
.ak-comp textarea{width:100%;resize:none;min-height:48px;max-height:220px;font:inherit;font-size:14.5px;line-height:1.5;padding:12px 14px;border-radius:10px;
  background:var(--s2,#1C1735);border:1px solid var(--line2,#3A3168);color:var(--txt,#EEEAFF);box-sizing:border-box}
.ak-comp textarea:focus{outline:none;border-color:var(--cyan,#35D0FF);box-shadow:0 0 0 3px color-mix(in srgb,var(--cyan,#35D0FF) 20%,transparent)}
.ak-cr{display:flex;align-items:center;gap:10px;margin-top:8px}
.ak-hint{font-size:11.5px;color:var(--dim,#6E6696);flex:1}
.ak-hint kbd{font-family:var(--f-ui,inherit);font-size:10.5px;border:1px solid var(--line2,#3A3168);border-radius:4px;padding:0 5px;background:var(--s2,#1C1735)}
.ak-send{display:inline-flex;align-items:center;gap:6px;padding:8px 18px}
.ak-hero{max-width:860px;margin:4vh auto 0;text-align:center;padding:10px 10px 20px}
.ak-orb{width:76px;height:76px;margin:0 auto 14px;border-radius:24px;display:grid;place-items:center;color:var(--bg,#0D0A1C);
  background:radial-gradient(circle at 30% 25%,#fff6,transparent 40%),linear-gradient(135deg,var(--cyan,#35D0FF),var(--violet,#9B6BFF) 60%,var(--pink,#FF6BD5));
  box-shadow:0 0 60px color-mix(in srgb,var(--violet,#9B6BFF) 45%,transparent)}
.ak-hero h2{font-family:var(--f-display,inherit);font-size:30px;margin:0 0 8px;letter-spacing:-.01em}
.ak-hero>p{color:var(--mut,#A39BC9);font-size:14.5px;line-height:1.65;max-width:640px;margin:0 auto 22px}
.ak-examples{display:grid;grid-template-columns:1fr 1fr;gap:10px;text-align:left}
.ak-ex{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:14px 16px;border-radius:10px;background:var(--s2,#1C1735);
  border:1px solid var(--line2,#3A3168);color:var(--txt,#EEEAFF);font-size:14px;text-align:left}
.ak-ex:hover:not(:disabled){border-color:var(--cyan,#35D0FF);background:var(--s3,#251F45)}
.ak-ex:disabled{opacity:.55;cursor:not-allowed}
.ak-ex .ico{color:var(--cyan,#35D0FF);flex:0 0 auto}
.ak-keybox{text-align:left;border:1px solid color-mix(in srgb,var(--warn,#FFB338) 45%,transparent);background:color-mix(in srgb,var(--warn,#FFB338) 8%,transparent);
  border-radius:10px;padding:14px 18px;margin:0 auto 20px;max-width:560px;font-size:13.5px}
.ak-keybox > b{display:flex;align-items:center;gap:6px;color:var(--warn,#FFB338)}
.ak-keybox ol{margin:8px 0 12px;padding-left:20px;line-height:1.7;color:var(--txt,#EEEAFF)}
.ak-right{display:flex;flex-direction:column;gap:16px;min-height:0;overflow:auto}
.ak-rp .panel-h{border-bottom:1px solid var(--line,#2B2450)}
.ak-fine{font-size:11.5px;color:var(--dim,#6E6696);padding:0 16px 14px;line-height:1.5}
.ak-qp{display:flex;flex-direction:column;gap:6px;padding:12px 14px 14px}
.ak-q{text-align:left;padding:9px 12px;border-radius:8px;background:var(--s2,#1C1735);border:1px solid var(--line,#2B2450);color:var(--txt,#EEEAFF);font-size:13px}
.ak-q:hover:not(:disabled){border-color:var(--violet,#9B6BFF);background:var(--s3,#251F45)}
.ak-q:disabled{opacity:.55;cursor:not-allowed}
.ak-rules{margin:0;padding:10px 16px 14px 32px;font-size:12.5px;line-height:1.55;color:var(--mut,#A39BC9)}
.ak-rules li{margin:4px 0}.ak-rules b{color:var(--txt,#EEEAFF)}
.ak-drawer{display:flex;align-items:center;gap:10px;margin:12px 0 4px;font-size:12px}
.ak-dbtn{display:inline-flex;align-items:center;gap:6px;border-color:color-mix(in srgb,var(--cyan,#35D0FF) 55%,transparent);color:var(--cyan,#35D0FF);
  background:color-mix(in srgb,var(--cyan,#35D0FF) 10%,transparent);font-weight:600}
.ak-dbtn:hover{background:color-mix(in srgb,var(--cyan,#35D0FF) 18%,transparent);border-color:var(--cyan,#35D0FF)}
@container (max-width:1320px){.ak{grid-template-columns:230px minmax(0,1fr)}.ak-right{display:none}}
@container (max-width:760px){.ak{grid-template-columns:minmax(0,1fr)}.ak-left{display:none}}
`);
})();
