// Alerts page (inbox, rule builder + backtest, track record), the Watchlist desk,
// the "Alert me when" popover and the drawer's alerts section.
// app.js's loadAlerts / loadWatch hand over to SFRules here.
//
// Controls carry data-rl="action"; one listener dispatches them to ACT, so nothing
// typed by the user or scraped from the web ends up inside an inline handler.
'use strict';
(() => {
  const R = window.SFRules = {};
  const A = {tab:null, inbox:null, meta:null, rules:null, quality:null, draft:null, probe:null, bt:null, btName:null, say:'', err:'', busy:'', years:1,
    f:{q:'', state:'active', kind:'', sev:'', group:'day', days:30}};
  const W = {data:null, arch:null, archFilter:'', q:'', mv:null};
  const SEV = {high:['High','neg'], medium:['Medium','amb'], low:['Low','mutc']};
  const KIND = {take_profit:['target','pos','Take profit'], stop_loss:['shield','neg','Stop loss'], trailing_stop:['trend','amb','Trailing stop'],
    sentiment_reversal:['buzz','amb','Sentiment flip'], target_hit:['target','pos','Target hit'], gap:['gap','amb','Gap at open'],
    ext_move:['moon','amb','Extended-hours move'], rule:['zap','violetc','Your rule']};
  const kindOf = k => KIND[k] || (SF.alertKinds[k] ? [SF.alertKinds[k].icon||'alerts', SF.alertKinds[k].tone||'amb', SF.alertKinds[k].label||k] : ['alerts','amb',k]);
  const KTERM = {gap:'gap', ext_move:'extended_hours', take_profit:'take_profit', stop_loss:'stop_loss', trailing_stop:'trailing_stop', sentiment_reversal:'sentiment_reversal', target_hit:'watch_target', rule:'alert_rule'};
  const tkCell = t => SYS_TICKERS.has(t) ? `<span class="mutc">${esc(t)}</span>` : tkLink(t);
  const btn = (act, label, data={}, c='sm', title='') => `<button type="button" class="${c}" data-rl="${act}"${title?` title="${esc(title)}" aria-label="${esc(title)}"`:''}${Object.entries(data).map(([k,v])=>` data-${k}="${esc(v)}"`).join('')}>${label}</button>`;
  const opt = (v, l, cur) => `<option value="${esc(v)}" ${String(v)===String(cur)?'selected':''}>${esc(l)}</option>`;
  const plural = (n, w) => `${n} ${w}${n===1?'':'s'}`;
  const dash = '<span class="mutc">—</span>';
  const p1 = v => v==null ? dash : `<span class="${cls(v)}">${pct1(v)}</span>`;
  const pts = v => v==null ? dash : `<span class="${cls(v)}">${sgn(v,1)}</span>`;
  // first glossary id that exists: other pages may define the same idea under another name
  const term = (...ids) => ids.find(i => LEARN.byId[i]) || '';
  const jsonPost = b => ({method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(b)});   // with rawApi: reads that shouldn't wipe the page cache

  // ---------------------------------------------------------------- dispatch ---
  const ACT = {}, FIELD = {};
  document.addEventListener('click', e => {
    const el = e.target.closest('[data-rl]'); if(!el || el.disabled) return;
    const fn = ACT[el.dataset.rl]; if(!fn) return;
    e.preventDefault();
    Promise.resolve().then(()=>fn(el, e)).catch(err => toast(err.message || 'That didn\'t work', 5000));
  });
  const onField = e => { const el=e.target.closest && e.target.closest('[data-rf]'); if(el && FIELD[el.dataset.rf]) FIELD[el.dataset.rf](el, e.type); };
  document.addEventListener('input', onField); document.addEventListener('change', onField);

  // popover: anchored, closes on outside click or Esc (before the drawer does)
  let popEl = null, popFrom = null;
  function closePop(back){ if(!popEl) return; popEl.remove(); popEl=null; if(back && popFrom && popFrom.isConnected) popFrom.focus({preventScroll:true}); popFrom=null; }
  function pop(anchor, html, w=320){
    const r = anchor.getBoundingClientRect(); closePop();
    popEl = document.createElement('div'); popEl.className='rl-pop'; popEl.style.width=Math.min(w, innerWidth-16)+'px'; popEl.innerHTML=html; popEl.setAttribute('role','dialog');
    document.body.append(popEl); popFrom=anchor; placePop(r);
    (popEl.querySelector('input,button')||popEl).focus({preventScroll:true});
    return popEl;
  }
  function placePop(r){
    const h=popEl.offsetHeight, w=popEl.offsetWidth;
    popEl.style.left = Math.max(8, Math.min(r.left, innerWidth-w-8))+'px';
    popEl.style.top = Math.max(8, r.bottom+6+h>innerHeight-8 ? r.top-h-6 : r.bottom+6)+'px';
  }
  document.addEventListener('mousedown', e => { if(popEl && !popEl.contains(e.target)) closePop(); });
  window.addEventListener('keydown', e => { if(popEl && e.key==='Escape'){ e.preventDefault(); e.stopPropagation(); closePop(true); } }, true);
  ACT.popClose = () => closePop(true);

  // =================================================================== alerts ===
  const needMeta = async () => { if(!A.meta) A.meta = await rawApi('/api/rules/meta'); return A.meta; };
  const here = v => STATE.view===v;

  R.loadAlerts = async function(){
    A.tab = A.tab || store.get('alTab','inbox');
    if(!$('#alRoot')) V().innerHTML = `<div id="alRoot"><div class="al-top" id="alTop"></div><div id="alBody"></div></div>`;
    if($('#alBody').dataset.tab!==A.tab){ $('#alBody').dataset.tab=A.tab; $('#alBody').innerHTML='<div class="panel"><div class="note"><span class="loader"></span> loading…</div></div>'; }
    top(); refreshAlerts().then(()=>here('alerts')&&top());
    try{
      if(A.tab==='inbox'){ A.inbox = await api('/api/alerts/inbox?days='+A.f.days); if(here('alerts')&&A.tab==='inbox') renderInbox(); }
      else if(A.tab==='rules'){ const [, r] = await Promise.all([needMeta(), api('/api/rules'), loadGroups()]); A.rules=r; if(here('alerts')&&A.tab==='rules') renderRules(); }
      else { A.quality = await api('/api/alerts/quality'); if(here('alerts')&&A.tab==='quality') renderQuality(); }
    }catch(e){ const b=$('#alBody'); if(b) b.innerHTML=`<div class="panel"><div class="note">Couldn't load this: ${esc(e.message)} ${btn('reload','Try again')}</div></div>`; }
  };
  ACT.reload = () => R.loadAlerts();
  function top(){
    const t=$('#alTop'); if(!t) return;
    const seg=(k,i,l,n)=>`<button type="button" class="seg ${A.tab===k?'on':''}" data-rl="tab" data-k="${k}">${ic(i,14)} ${l}${n!=null?` <span class="mutc">${n}</span>`:''}</button>`;
    t.innerHTML = `<div class="segs">${seg('inbox','alerts','Inbox',STATE.alerts.length)}${seg('rules','zap','Rules',A.rules?A.rules.rules.length:null)}${seg('quality','perf','Track record')}</div><span class="spacer"></span>${btn('newRule', ic('plus',13)+' New rule', {}, 'primary')}`;
  }
  ACT.tab = el => { A.tab=el.dataset.k; store.set('alTab',A.tab); return R.loadAlerts(); };

  // ------------------------------------------------------------------- inbox ---
  function shown(){
    const f=A.f, q=f.q.trim().toLowerCase();
    return ((A.inbox&&A.inbox.alerts)||[]).filter(a => (f.state==='all'||a.state===f.state) && (!f.kind||(f.kind.startsWith('r:') ? String(a.rule_id)===f.kind.slice(2) : a.kind===f.kind))
      && (!f.sev||a.severity===f.sev) && (!q||(a.ticker+' '+a.message+' '+(a.rule||'')+' '+kindOf(a.kind)[2]).toLowerCase().includes(q)));
  }
  function renderInbox(){
    const all=A.inbox.alerts, f=A.f, n=s=>all.filter(a=>a.state===s).length;
    const kinds=[...new Set(all.map(a=>a.kind))].filter(k=>k!=='rule'), rl=new Map(all.filter(a=>a.rule_id).map(a=>[a.rule_id,a.rule||'Deleted rule']));
    const seg=(k,v,l)=>`<button type="button" class="seg ${f[k]===v?'on':''}" data-rl="inSet" data-k="${k}" data-v="${v}">${l}</button>`;
    $('#alBody').innerHTML = `<div class="panel">
      <div class="toolbar">
        <input type="search" data-rf="inQ" placeholder="Search alerts…" value="${esc(f.q)}" style="width:200px" aria-label="Search alerts">
        <span class="segs sm">${seg('state','active',`Unread ${n('active')}`)}${seg('state','snoozed',`Snoozed ${n('snoozed')}`)}${seg('state','done','Read')}${seg('state','all','All')}</span>
        <select data-rf="inSel" data-k="kind" aria-label="Kind">${opt('','Every kind',f.kind)}${kinds.map(k=>opt(k,kindOf(k)[2],f.kind)).join('')}${rl.size?`<optgroup label="Your rules">${opt('rule','All your rules',f.kind)}${[...rl].map(([i,l])=>opt('r:'+i,l,f.kind)).join('')}</optgroup>`:''}</select>
        <select data-rf="inSel" data-k="sev" aria-label="Severity">${opt('','Any severity',f.sev)}${Object.entries(SEV).map(([k,v])=>opt(k,v[0],f.sev)).join('')}</select>
        <select data-rf="inSel" data-k="days" aria-label="How far back">${[[7,'Last 7 days'],[30,'Last 30 days'],[90,'Last 90 days'],[365,'Last year']].map(([v,l])=>opt(v,l,f.days)).join('')}</select>
        <span class="mutc" style="font-size:12px">Group by</span><span class="segs sm">${seg('group','day','Day')}${seg('group','ticker','Ticker')}${seg('group','rule','Kind')}</span>
        <span class="spacer"></span><span id="alAll"></span></div>
      <div id="alList"></div>
      <div class="footnote">"Since" is the price move from the moment the alert fired to now. Unread alerts stay here however old they are.${A.inbox.more?' Only the newest 400 are shown.':''}${A.inbox.demo?' Demo mode: these come from sample prices, are never pushed, and disappear once the app runs live.':''}</div></div>`;
    renderInboxList();
  }
  function renderInboxList(){
    const box=$('#alList'); if(!box) return;
    const rows=shown(), by=A.f.group, groups=new Map();
    for(const a of rows){ const k = by==='day'?a.day : by==='ticker'?a.ticker : a.rule_id?'r'+a.rule_id : a.kind; if(!groups.has(k)) groups.set(k,[]); groups.get(k).push(a); }
    const yest = new Date(Date.parse(A.inbox.today+'T12:00:00Z')-864e5).toISOString().slice(0,10);
    const title=(k,g)=> by==='day' ? (k===A.inbox.today?'Today':k===yest?'Yesterday':new Date(k+'T12:00:00').toLocaleDateString(undefined,{weekday:'long',month:'short',day:'numeric'})) : by==='ticker' ? tkCell(k) : esc(g[0].rule_id?g[0].rule||'Deleted rule':kindOf(g[0].kind)[2]);
    const open=rows.filter(a=>a.state!=='done');
    $('#alAll').innerHTML = open.length ? btn('ackShown', `${ic('check',13)} Mark ${open.length===1?'it':'all '+open.length} read`) : '';
    box.innerHTML = rows.length ? `<div style="overflow-x:auto"><table class="al-t"><thead><tr><th style="width:26px"></th><th style="width:80px">Ticker</th><th style="width:190px">Kind</th><th>What happened</th><th style="width:96px">At</th><th style="width:96px">Since${Q('since_fired')}</th><th style="width:120px">When</th><th style="width:170px"></th></tr></thead>${[...groups].map(([k,g])=>{
      const un=g.filter(a=>a.state!=='done'), mv=g.map(a=>a.since_pct).filter(v=>v!=null);
      return `<tbody><tr class="al-g"><td colspan="8"><b>${title(k,g)}</b> <span class="mutc">${plural(g.length,'alert')}${mv.length>1?` · average move since ${pct1(mv.reduce((a,b)=>a+b,0)/mv.length)}`:''}</span>${un.length>1&&groups.size>1?btn('ackGroup','Mark read',{ids:un.map(a=>a.id).join(',')},'sm ghost'):''}</td></tr>${g.map(alertRow).join('')}</tbody>`; }).join('')}</table></div>`
      : `<div class="empty">${A.inbox.alerts.length ? (A.f.state==='active'&&!A.f.q&&!A.f.kind&&!A.f.sev?'You\'re all caught up.':'Nothing matches these filters.') : `No alerts yet. Built-in checks cover your holdings' take-profit and stop levels, watchlist targets and gaps.<div style="margin-top:12px">${btn('tab',ic('zap',13)+' Set up your own rules',{k:'rules'})}</div>`}</div>`;
  }
  function alertRow(a){
    const [icon,tone,label]=kindOf(a.kind), s=SEV[a.severity]||SEV.low;
    return `<tr class="al-r ${a.state==='done'?'dim':''} sev-${esc(a.severity)}"><td class="${tone}" title="${s[0]} severity">${ic(icon,15)}</td><td>${tkCell(a.ticker)}</td>
      <td><span class="chip ell" title="${esc(a.rule||label)}">${a.rule?esc(a.rule):(KTERM[a.kind]?T(KTERM[a.kind],esc(label)):esc(label))}</span>${a.severity==='high'?'<span class="al-hi">High</span>':''}</td>
      <td class="wrap">${esc(a.message)}</td><td class="num">${a.price?money(a.price):dash}</td><td class="num">${p1(a.since_pct)}</td>
      <td class="mutc" title="${esc(new Date(a.created_at).toLocaleString())}">${ago(a.created_at)}${a.state==='snoozed'?`<br><small>back ${esc(new Date(a.snoozed_until).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric'}))}</small>`:''}</td>
      <td style="text-align:right">${a.state==='done'?btn('unack','Unread',{id:a.id},'sm ghost'):a.state==='snoozed'?btn('unsnooze','Wake',{id:a.id},'sm ghost')+' '+btn('ackOne','Read',{id:a.id}):btn('snoozeMenu',ic('clock',12)+' Snooze',{id:a.id},'sm ghost')+' '+btn('ackOne','Read',{id:a.id})}</td></tr>`;
  }
  ACT.inSet = el => { A.f[el.dataset.k]=el.dataset.v; renderInbox(); };
  FIELD.inQ = el => { A.f.q=el.value; renderInboxList(); };
  FIELD.inSel = (el, t) => { if(t!=='change') return; A.f[el.dataset.k]=el.dataset.k==='days'?+el.value:el.value; el.blur(); if(el.dataset.k==='days') R.loadAlerts(); else renderInboxList(); };
  const bulk = (action, ids, more={}) => post('/api/alerts/bulk', {action, ids, ...more});
  async function markRead(ids){
    await bulk('ack', ids); await after();
    toast(plural(ids.length,'alert')+' marked read', 6000, {label:'Undo', run: async()=>{ await bulk('unack', ids); after(); }});
  }
  async function after(){ await refreshAlerts(); if(here('alerts')) await R.loadAlerts(); else if(here('dashboard')) go('dashboard'); }
  ACT.ackShown = () => markRead(shown().filter(a=>a.state!=='done').map(a=>a.id));
  ACT.ackGroup = el => markRead(el.dataset.ids.split(',').map(Number));
  ACT.ackOne = el => markRead([+el.dataset.id]);
  ACT.unack = async el => { await bulk('unack',[+el.dataset.id]); await after(); };
  ACT.unsnooze = async el => { await bulk('unsnooze',[+el.dataset.id]); await after(); };
  const SNOOZE = [[1,'1 hour'],[4,'4 hours'],[24,'1 day'],[72,'3 days'],[168,'1 week']];
  ACT.snoozeMenu = el => { pop(el, `<div class="rl-h">Bring it back in</div><div class="rl-list">${SNOOZE.map(([h,l])=>btn('snoozeOne',l,{id:el.dataset.id,h},'sm ghost')).join('')}</div>`, 170); };
  ACT.snoozeOne = async el => { const id=+el.dataset.id, h=+el.dataset.h; closePop(); await bulk('snooze',[id],{hours:h}); toast('Snoozed'); await after(); };
  R.ackAll = async () => { const r=await post('/api/alerts/bulk',{action:'ack',all:true}); await after(); toast(plural(r.n,'alert')+' marked read', 6000, {label:'Undo', run: async()=>{ await bulk('unack', r.ids); after(); }}); };
  R.ackAlert = id => markRead([id]);

  // ------------------------------------------------------------ track record ---
  function renderQuality(){
    const q=A.quality, k=q.kinds;
    $('#alBody').innerHTML = `<div class="panel">${ph('perf','Which alerts earn their place',`${plural(q.total,'alert')} on record${q.demo?' · demo':''}`)}
      ${k.length?`<div style="overflow-x:auto"><table><thead><tr><th>Kind</th><th>Fired</th><th>Read</th><th>Typical wait</th><th>Median move, next 5 days${Q('alert_quality')}</th><th>vs SPY</th><th>Went up</th><th>Measured on</th><th>Last one</th></tr></thead><tbody>
      ${k.map(x=>{ const [icon,tone,label]=kindOf(x.kind), thin=x.moves_n<10;
        return `<tr><td><span class="${tone}">${ic(icon,14)}</span> ${x.rule?esc(x.rule):x.rule_id?'Deleted rule':esc(label)}</td><td class="num">${x.n}</td><td class="num">${x.acked} <span class="mutc">(${Math.round(100*x.acked/x.n)}%)</span></td>
        <td class="num">${x.median_wait_h==null?dash:x.median_wait_h<1?'under 1h':x.median_wait_h<48?Math.round(x.median_wait_h)+'h':Math.round(x.median_wait_h/24)+'d'}</td><td class="num">${p1(x.median_move)}</td><td class="num">${pts(x.median_excess)}</td><td class="num">${x.up_pct==null?dash:x.up_pct+'%'}</td>
        <td class="num ${thin&&x.moves_n?'amb':''}">${x.moves_n}${thin&&x.moves_n?' <small>(too few)</small>':''}</td><td class="mutc">${ago(x.last)}</td></tr>`; }).join('')}</tbody></table></div>`:`<div class="empty">No alerts have fired yet, so there's nothing to grade.</div>`}
      <div class="pad mutc" style="font-size:12.5px;line-height:1.6">A kind you rarely read, or whose moves look like any other week, is probably noise: raise its threshold or turn it off. The move is measured from the alert price to the close 5 trading days later, so alerts from the last week aren't counted yet. For a stop-loss or a bearish rule, a drop afterwards means the warning was right. Alerts that fire together share the same market, so the real sample is smaller than the count.</div></div>`;
  }

  // ------------------------------------------------------------------- rules ---
  const STAT = {armed:['Watching','pos','Checked at least once and waiting for a change.'], new:['No reading yet','mutc','Gets its first reading at the next scan or market-hours check.'],
    snoozed:['Snoozed','amb','Keeps reading, stays quiet.'], expired:['Expired','mutc','Past its expiry date.'], done:['Fired, done','cyanc','Set to fire once, and it did.'], off:['Off','mutc','Not being checked.'], empty:['Nothing to watch','amb','No tickers are in its scope right now.']};
  const stat = s => STAT[s] || STAT.new;
  function renderRules(){
    const d=A.rules, m=A.meta, L=d.rules, lc=d.last_check;
    top();
    $('#alBody').innerHTML = `<div id="rlBuild"></div>
      <div class="panel">${ph('zap',T('alert_rule','Your rules'), lc?`last checked ${ago(lc.at)}: ${plural(lc.tickers,'ticker')}${lc.of>lc.tickers?` of ${lc.of} (the rest at the next scan)`:''}, ${lc.fired} fired`:'checked after every scan, and every 5 minutes while the market is open')}
        ${L.length?`<div style="overflow-x:auto"><table class="rl-t"><thead><tr><th style="min-width:280px">Rule</th><th style="width:130px">Status</th><th style="width:170px">True right now</th><th style="width:90px">Severity</th><th style="width:60px">Fired</th><th style="width:100px">Last fired</th><th style="width:270px"></th></tr></thead><tbody>${L.map(ruleRow).join('')}</tbody></table></div>`
          :`<div class="empty" style="padding:26px">No rules yet. Start from one below, or build your own.</div>`}</div>
      <div class="panel" style="margin-top:var(--gap)">${ph('layers','Starting points','open one in the builder to test and change it before saving')}
        <div class="rl-tpl">${m.templates.map((t,i)=>`<div class="rl-card"><b>${esc(t.rule.name)}</b><p>${esc(t.why)}</p><p class="mutc">${esc(t.sentence)}</p><div class="row">${btn('useTpl','Open in builder',{i})}${btn('addTpl',ic('plus',12)+' Add as is',{i},'sm ghost')}</div></div>`).join('')}</div></div>`;
    renderBuilder();
  }
  function ruleRow(r){
    const [l,c,tip]=stat(r.status), sv=SEV[r.severity]||SEV.low;
    return `<tr class="${r.status==='off'||r.status==='expired'?'dim':''}"><td class="wrap"><b>${esc(r.name)}</b><div class="mutc" style="font-size:12.5px">${esc(r.sentence)}</div>${r.note?`<div class="rl-note">${ic('flag',11)} ${esc(r.note)}</div>`:''}</td>
      <td><span class="chip ${c}" title="${esc(tip)}">${l}</span>${r.snoozed_until&&r.status==='snoozed'?`<br><small class="mutc">until ${esc(new Date(r.snoozed_until).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric'}))}</small>`:''}</td>
      <td class="wrap">${r.true_n?r.true_now.slice(0,4).map(tkLink).join(' ')+(r.true_n>4?` <span class="mutc">+${r.true_n-4}</span>`:''):`<span class="mutc">none of ${r.covers}</span>`}</td>
      <td class="${sv[1]}">${sv[0]}${r.push?'':' <span class="mutc" title="Shows in the inbox only">quiet</span>'}</td><td class="num">${r.fires}</td><td class="mutc">${r.last_fired?ago(r.last_fired):'never'}</td>
      <td style="text-align:right;white-space:nowrap">${btn('editRule','Edit',{id:r.id})} ${btn('testRule','Check now',{id:r.id},'sm ghost')} ${btn('toggleRule',r.enabled?'Pause':'Resume',{id:r.id,on:r.enabled?'':'1'},'sm ghost')} ${btn('ruleMenu','⋯',{id:r.id},'sm ghost','More actions')}</td></tr>`;
  }
  const ruleBy = id => ((A.rules&&A.rules.rules)||[]).find(r=>r.id===+id);
  ACT.ruleMenu = el => { const r=ruleBy(el.dataset.id), id=el.dataset.id; if(!r) return;
    pop(el, `<div class="rl-list">${btn('ruleDo',ic('cards',13)+' Duplicate',{id,do:'duplicate'},'sm ghost')}${r.status==='done'||r.last_fired?btn('ruleDo',ic('rotate',13)+' Re-arm now',{id,do:'rearm'},'sm ghost','Clears the cooldown and the fired-once mark'):''}
      ${r.status==='snoozed'?btn('ruleDo',ic('clock',13)+' End snooze',{id,do:'unsnooze'},'sm ghost'):[[24,'1 day'],[72,'3 days'],[168,'1 week']].map(([h,l])=>btn('ruleDo',ic('clock',13)+' Snooze '+l,{id,do:'snooze',h},'sm ghost')).join('')}
      ${btn('ruleDel',ic('x',13)+' Delete',{id},'sm ghost danger')}</div>`, 190); };
  ACT.ruleDo = async el => { const {id,do:d,h}=el.dataset; closePop(); await post(`/api/rules/${id}/${d}`, h?{hours:+h}:{}); await R.loadAlerts(); };
  ACT.toggleRule = async el => { await post(`/api/rules/${el.dataset.id}/${el.dataset.on?'enable':'disable'}`); await R.loadAlerts(); };
  const delRule = id => api('/api/rules/'+id,{method:'DELETE'});
  ACT.ruleDel = async el => { closePop(); const r=await delRule(el.dataset.id); if(A.draft&&A.draft.id===+el.dataset.id) A.draft=null; await refreshAny();
    toast(`"${r.rule.name}" deleted`, 7000, {label:'Undo', run: async()=>{ await post(`/api/rules/${r.rule.id}/restore`); refreshAny(); }}); };
  const refreshAny = async () => { if(here('alerts')) await R.loadAlerts(); else if(here('watch')) await R.loadWatch(); if($('#drawer').classList.contains('open')) drawerFill(); };

  // ----------------------------------------------------------------- builder ---
  const blank = () => ({name:'', scope:'watchlist', scope_value:null, logic:'all', conds:[{type:'price_cross', dir:'above', level:100}], note:'', repeat:'rearm', cooldown_h:24, skip_first:true, severity:'medium', push:true, enabled:true, expires_on:null});
  let G = [];
  const loadGroups = async () => { try{ G=(await api('/api/watchdesk')).groups||[]; }catch{ G=[]; } };
  R.build = async function(draft){
    A.draft={...blank(), ...JSON.parse(JSON.stringify(draft||{}))}; if(draft&&draft.skip_first==null) A.draft.skip_first=A.draft.scope!=='ticker';
    A.probe=A.bt=null; A.err=''; A.say=''; A.tab='rules'; store.set('alTab','rules'); closePop();
    if(here('alerts')) await R.loadAlerts(); else go('alerts');
    describe(); $('#content').scrollTop=0;
  };
  ACT.newRule = () => R.build();
  ACT.useTpl = el => R.build(A.meta.templates[+el.dataset.i].rule);
  ACT.addTpl = async el => { const t=A.meta.templates[+el.dataset.i], r=await post('/api/rules', t.rule); await R.loadAlerts();
    toast(`"${t.rule.name}" is on`, 6000, {label:'Undo', run:async()=>{ await delRule(r.rule.id); refreshAny(); }}); };
  ACT.editRule = async el => { const id=+el.dataset.id; closePop(); const r=ruleBy(id)||(await api('/api/rules')).rules.find(x=>x.id===id); if(r){ closeDrawer(); await R.build(r); } };
  ACT.testRule = async el => { await R.build(ruleBy(el.dataset.id)); await ACT.checkNow(); };
  ACT.closeBuild = () => { A.draft=null; renderBuilder(); };

  function fieldHtml(c, i, f){
    if(f.type==='pick') return `<select data-rf="cond" data-i="${i}" data-k="${f.k}" aria-label="${esc(f.label||f.k)}">${f.options.map(o=>opt(o.v,o.label,c[f.k])).join('')}</select>`;
    return `<label class="rl-f">${f.label?`<span>${esc(f.label)}</span>`:''}${f.unit==='$'?'<span>$</span>':''}<input type="number" step="${f.type==='int'?1:'any'}" min="${f.min}" max="${f.max}" data-rf="cond" data-i="${i}" data-k="${f.k}" value="${esc(c[f.k]??f.default)}">${f.unit&&f.unit!=='$'?`<span>${esc(f.unit)}</span>`:''}</label>`;
  }
  function renderBuilder(){
    const box=$('#rlBuild'); if(!box) return;
    const d=A.draft, m=A.meta; if(!d){ box.innerHTML=''; return; }
    const cg=[...new Set(m.conds.map(c=>c.group))];
    const types=cur=>cg.map(g=>`<optgroup label="${esc(g[0].toUpperCase()+g.slice(1))}">${m.conds.filter(c=>c.group===g).map(c=>opt(c.type,c.label,cur)).join('')}</optgroup>`).join('');
    const cds=[[0,'No limit'],[1,'1 hour'],[4,'4 hours'],[24,'1 day'],[72,'3 days'],[120,'5 days'],[168,'1 week'],[240,'10 days'],[720,'30 days']]; if(!cds.some(c=>c[0]===+d.cooldown_h)) cds.push([+d.cooldown_h, d.cooldown_h+' hours']);
    const scope=d.scope==='group'?'g:'+d.scope_value:d.scope;
    box.innerHTML = `<div class="panel" style="margin-bottom:var(--gap)">${ph('zap', d.id?'Edit rule':'New rule', '', btn('closeBuild','✕',{},'sm ghost','Close the builder'))}
      <div class="rl-b"><div class="rl-form">
        <div class="rl-line"><span class="rl-w">Watch</span><select data-rf="scope" aria-label="What to watch">${opt('ticker','One ticker',scope)}${opt('watchlist','Everything on my watchlist',scope)}${G.map(g=>opt('g:'+g.id,`Watchlist group: ${g.name}`,scope)).join('')}${d.scope==='group'&&!G.some(g=>g.id===+d.scope_value)?opt(scope,'Deleted group',scope):''}${opt('holdings','Everything I hold',scope)}${opt('scan','Everything in the last scan',scope)}</select>
          ${d.scope==='ticker'?`<input data-rf="d" data-k="scope_value" placeholder="NVDA" value="${esc(d.scope_value||'')}" style="width:100px;text-transform:uppercase" aria-label="Ticker" spellcheck="false">`:''}</div>
        <div class="rl-line"><span class="rl-w">When</span><span class="segs sm"><button type="button" class="seg ${d.logic==='all'?'on':''}" data-rl="logic" data-v="all">all of these</button><button type="button" class="seg ${d.logic==='any'?'on':''}" data-rl="logic" data-v="any">any of these</button></span><span class="mutc" style="font-size:12px">are true</span></div>
        ${d.conds.map((c,i)=>{ const s=m.conds.find(x=>x.type===c.type)||m.conds[0]; return `<div class="rl-c"><select data-rf="ctype" data-i="${i}" aria-label="Condition">${types(c.type)}</select>${s.fields.map(f=>fieldHtml(c,i,f)).join('')}
          ${s.edge?`<span class="chip">${T('edge_trigger','event')}</span>`:''}${s.testable?'':`<span class="chip amb" title="${esc('Can\'t be backtested: '+s.why_not)}">live only</span>`}<span class="spacer"></span>${d.conds.length>1?btn('delCond',ic('x',13),{i},'sm ghost','Remove this condition'):''}${s.help?`<small class="mutc">${esc(s.help)}</small>`:''}</div>`; }).join('')}
        ${d.conds.length<m.max_conds?`<div>${btn('addCond',ic('plus',12)+' Add a condition')}</div>`:''}
        <div class="rl-set">
          <label class="f">Name<input data-rf="d" data-k="name" value="${esc(d.name)}" maxlength="80" placeholder="Filled in for you if left blank"></label>
          <label class="f">Note to self<input data-rf="d" data-k="note" value="${esc(d.note)}" maxlength="500" placeholder="What I'll do when this fires"></label></div>
        <div class="rl-set four">
          <label class="f">Repeat<select data-rf="d" data-k="repeat">${opt('rearm','Each time it turns true',d.repeat)}${opt('once','Once, then stop',d.repeat)}${opt('while_true','Keep reminding while true',d.repeat)}</select></label>
          <label class="f"><span>${T('rule_cooldown','Cooldown')}</span><select data-rf="d" data-k="cooldown_h">${cds.sort((a,b)=>a[0]-b[0]).map(([v,l])=>opt(v,l,d.cooldown_h)).join('')}</select></label>
          <label class="f">Severity<select data-rf="d" data-k="severity">${Object.entries(SEV).map(([k,v])=>opt(k,v[0],d.severity)).join('')}</select></label>
          <label class="f">Expires<input type="date" data-rf="d" data-k="expires_on" value="${esc(d.expires_on||'')}"></label></div>
        <div class="rl-chk"><label><input type="checkbox" data-rf="d" data-k="push" ${d.push?'checked':''}> Push to desktop, Discord or ntfy</label>
          <label title="Names where it's already true when the rule starts are noted but not alerted"><input type="checkbox" data-rf="d" data-k="skip_first" ${d.skip_first?'checked':''}> Ignore names where it's already true</label></div>
      </div>
      <div class="rl-out"><div class="infobox" id="rlSay"></div>
        <div class="row" style="flex-wrap:wrap;margin:12px 0">${btn('saveRule',ic('check',13)+(d.id?' Save changes':' Save rule'),{},'primary')}${btn('checkNow',ic('search',13)+' Is it true right now?',{},'')}
          <span class="rl-bt">${btn('backtest',ic('perf',13)+' Backtest',{},'')}<select data-rf="years" aria-label="Backtest window">${[[1,'1 year'],[2,'2 years'],[4,'4 years']].map(([v,l])=>opt(v,l,A.years)).join('')}</select></span></div>
        <div id="rlRes"></div></div></div><div id="rlMore"></div></div>`;
    paintSay(); paintRes();
  }
  const paintSay = () => { const e=$('#rlSay'); if(!e) return; e.className=A.err?'warnbox':'infobox'; e.textContent=A.err||A.say||'…'; };
  let descT=null, descN=0;
  function describe(){
    clearTimeout(descT);
    descT=setTimeout(async()=>{ const n=++descN; if(!A.draft) return; let say='', err='';
      try{ say=(await rawApi('/api/rules/describe', jsonPost(A.draft))).sentence; }catch(e){ err=e.message; }
      if(n===descN){ A.say=say; A.err=err; paintSay(); } }, 180);
  }
  function changed(structure){ A.probe=A.bt=null; if(structure) renderBuilder(); else paintRes(); describe(); }
  FIELD.d = el => { const k=el.dataset.k; let v=el.type==='checkbox'?el.checked:el.value; if(k==='cooldown_h') v=+v; if(k==='expires_on') v=v||null; if(!A.draft||A.draft[k]===v) return; A.draft[k]=v;
    if(['name','note','severity','push','expires_on'].includes(k)) describe(); else changed(false); };
  FIELD.cond = el => { const c=A.draft&&A.draft.conds[+el.dataset.i]; if(!c||String(c[el.dataset.k])===el.value) return; c[el.dataset.k]=el.value; changed(false); };
  FIELD.ctype = (el, t) => { if(t!=='change') return; const s=A.meta.conds.find(c=>c.type===el.value), c={type:s.type}; s.fields.forEach(f=>c[f.k]=f.default); A.draft.conds[+el.dataset.i]=c; el.blur(); changed(true); };
  FIELD.scope = (el, t) => { if(t!=='change') return; const v=el.value, d=A.draft; if(v.startsWith('g:')){ d.scope='group'; d.scope_value=v.slice(2); } else { d.scope=v; d.scope_value=null; }
    d.skip_first=d.scope!=='ticker'; el.blur(); changed(true); if(v==='ticker') $('#rlBuild [data-k="scope_value"]')?.focus(); };
  FIELD.years = (el, t) => { if(t==='change'){ A.years=+el.value; if(A.bt) ACT.backtest(); } };
  ACT.logic = el => { A.draft.logic=el.dataset.v; changed(true); };
  ACT.addCond = () => { const s=A.meta.conds.find(c=>c.type==='vol')||A.meta.conds[0], c={type:s.type}; s.fields.forEach(f=>c[f.k]=f.default); A.draft.conds.push(c); changed(true); };
  ACT.delCond = el => { A.draft.conds.splice(+el.dataset.i,1); changed(true); };
  ACT.saveRule = async el => { const d=A.draft; el.disabled=true; try{ const r=await post(d.id?'/api/rules/'+d.id:'/api/rules', d); A.draft=A.probe=A.bt=null; toast(`"${r.rule.name}" saved`); await R.loadAlerts(); } finally{ el.disabled=false; } };
  let runN=0;
  const logicOf = d => JSON.stringify([d.scope,d.scope_value,d.logic,d.conds,d.repeat,d.cooldown_h,d.skip_first]);
  async function runRes(key, url, body){
    const d=A.draft, stamp=logicOf(d), n=++runN; A.busy=key; paintRes();
    try{ const r=await rawApi(url, jsonPost(body)); if(n===runN && A.draft===d && logicOf(d)===stamp){ A[key]=r; if(key==='bt') A.btName=null; } }
    catch(e){ if(n===runN && A.draft===d){ A.err=e.message; paintSay(); } }
    finally{ if(n===runN){ A.busy=''; paintRes(); } }
  }
  ACT.checkNow = () => { A.bt=null; return runRes('probe','/api/rules/test',A.draft); };
  ACT.backtest = () => { A.probe=null; return runRes('bt','/api/rules/backtest',{rule:A.draft, years:A.years}); };

  const tick3 = ok => ok===true?`<span class="pos" title="true">${ic('check',12)}</span>`:ok===false?`<span class="mutc" title="false">${ic('x',12)}</span>`:'<span class="amb" title="no data">?</span>';
  function paintRes(){
    const b=$('#rlRes'); if(!b) return; $('#rlMore').innerHTML='';
    if(A.busy){ b.innerHTML=`<div class="note"><span class="loader"></span> ${A.busy==='bt'?'replaying daily bars…':'checking…'}</div>`; return; }
    if(A.probe){ const p=A.probe;
      b.innerHTML = `<div class="rl-sum">${p.checked?`True for <b>${p.true_n}</b> of ${p.checked} right now${p.unknown_n?`, no complete reading for ${p.unknown_n}`:''}${p.of>p.checked?` (first ${p.checked} of ${p.of})`:''}.`:'There are no tickers in this scope right now.'} <span class="mutc">Nothing was logged. Crossings are judged against yesterday's close.</span></div>
        ${p.rows.length?`<div class="rl-scroll"><table class="rl-tt"><tbody>${p.rows.map(r=>`<tr class="${r.true?'on':''}"><td style="width:24px">${tick3(r.true)}</td><td style="width:70px">${tkLink(r.ticker)}</td><td class="wrap">${r.details.map(x=>`<span class="rl-v">${tick3(x.ok)} ${esc(x.text)}</span>`).join('')}</td></tr>`).join('')}</tbody></table></div>`:''}`; return; }
    if(A.bt) return paintBt(b, A.bt);
    b.innerHTML = `<div class="mutc" style="font-size:12.5px;line-height:1.6">Test it before you save it. "Is it true right now?" shows every ticker with its actual values. ${T('rule_backtest','Backtest')} replays past daily bars through the same logic, showing when it would have fired and what came after.</div>`;
  }
  function paintBt(b, r){
    if(!r.testable){ b.innerHTML=`<div class="warnbox">${esc(r.note)}${r.skipped&&r.skipped.length?'<ul style="margin:6px 0 0;padding-left:18px">'+r.skipped.map(s=>`<li>${esc(s.say)}: ${esc(s.why)}</li>`).join('')+'</ul>':''}</div>`; return; }
    const N=r.names.find(n=>n.ticker===A.btName)||r.names[0], mine=N?r.fires.filter(f=>f.ticker===N.ticker):[];
    const st=(l,f,g)=>`<tr><td>${l}</td>${r.stats.map(s=>`<td class="num">${f(s)}</td><td class="num mutc">${g(s)}</td>`).join('')}</tr>`;
    const pc=v=>v==null?'—':pct1(v), pt=v=>v==null?'—':sgn(v,1);
    b.innerHTML = `<div class="rl-sum">Would have fired <b>${r.n}</b> time${r.n===1?'':'s'} since ${esc(r.from)}${r.tickers>1?` across ${r.tickers} tickers`:''}${r.demo?' <span class="chip amb">demo prices</span>':''}</div>
      ${r.n?`<table class="rl-tt rl-st"><thead><tr><th></th>${r.stats.map(s=>`<th>${s.days} days after</th><th>${T('baseline','any day')}</th>`).join('')}</tr></thead><tbody>
        ${st('Average move',s=>s.mean==null?'—':`<b class="${cls(s.mean)}">${pct1(s.mean)}</b>`,s=>pc(s.base_mean))}
        ${st(T('excess_return','vs SPY, points'),s=>s.excess==null?'—':`<span class="${cls(s.excess)}">${sgn(s.excess,1)}</span>`,s=>pt(s.base_excess))}
        ${st('Went up',s=>s.up_pct==null?'—':s.up_pct+'%',s=>s.base_up_pct==null?'—':s.base_up_pct+'%')}
        ${st('Worst to best',s=>s.low==null?'—':`${pct1(s.low)} to ${pct1(s.high)}`,()=>'')}
        ${st(T('separate_events','Outcomes / separate'),s=>`${s.n} / ${s.separate}`,()=>'')}</tbody></table>`:'<div class="infobox" style="margin:8px 0">It never fired in this window. Loosen a condition or try a longer one.</div>'}
      ${r.warnings.length?`<div class="warnbox" style="margin:10px 0;font-size:12.5px">${r.warnings.map(w=>`<div>${esc(w)}</div>`).join('')}</div>`:''}
`;
    if(!N) return;
    $('#rlMore').innerHTML = `<div class="rl-more"><div style="min-width:0">${r.names.length>1?`<div class="row" style="gap:6px;flex-wrap:wrap;margin-bottom:8px">${r.names.slice(0,12).map(n=>`<button type="button" class="chip rl-n ${n===N?'on':''}" data-rl="btName" data-t="${esc(n.ticker)}">${esc(n.ticker)} ${n.fires}</button>`).join('')}</div>`:''}
      <div id="rlChart"></div></div>
      ${mine.length?`<div class="rl-scroll" style="max-height:270px"><table class="rl-tt"><thead><tr><th>${esc(N.ticker)} fired on</th><th>Close</th><th>5 days</th><th>vs SPY</th><th>20 days</th><th>vs SPY</th></tr></thead><tbody>${mine.map(f=>`<tr><td>${esc(f.date)}</td><td class="num">${money(f.price)}</td><td class="num">${p1(f.r5)}</td><td class="num">${pts(f.x5)}</td><td class="num">${p1(f.r20)}</td><td class="num">${pts(f.x20)}</td></tr>`).join('')}</tbody></table></div>`:`<div class="note">Never fired for ${esc(N.ticker)}.</div>`}</div>`;
    SFViz.line($('#rlChart'), {series:[{name:N.ticker+' close', pts:N.pts, area:true}], height:210, fmtY:v=>money(v), vlines:mine.map(f=>({x:f.date}))});
  }
  ACT.btName = el => { A.btName=el.dataset.t; paintRes(); };

  // ================================================== "alert me when" popover ===
  const QUICK = {
    up:{c:v=>[{type:'price_cross',dir:'above',level:v}]}, down:{c:v=>[{type:'price_cross',dir:'below',level:v}]},
    big:{l:'moves 5% in a day', c:()=>[{type:'day_move',way:'either',pct:5}]}, rsi:{l:'RSI drops under 30', c:()=>[{type:'rsi_cross',dir:'below',level:30}]},
    high:{l:'hits a 52-week high', c:()=>[{type:'new_high',kind:'high',days:252}]}, ma50:{l:'loses its 50-day average', c:()=>[{type:'ma_cross',dir:'below',n:50,ma:'sma'}]},
    vol:{l:'trades 2x its usual volume', c:()=>[{type:'vol',x:2}]}, earn:{l:'reports within 3 days', c:()=>[{type:'earnings',days:3}]}, rate:{l:'changes signal rating', c:()=>[{type:'rating',way:'any'}]},
  };
  R.quick = async function(anchor, tk, price){
    const p=+price||null, up=p?+(p*1.05).toPrecision(4):'', dn=p?+(p*.95).toPrecision(4):'';
    const el=pop(anchor, `<div class="rl-h"><b>Alert me when ${esc(tk)}…</b>${btn('popClose','✕',{},'sm ghost','Close')}</div>
      <div class="rl-q"><span>rises above</span><input type="number" step="any" min="0" id="rqUp" value="${up}" aria-label="Rises above">${btn('quickAdd','Set',{q:'up',tk})}</div>
      <div class="rl-q"><span>falls below</span><input type="number" step="any" min="0" id="rqDn" value="${dn}" aria-label="Falls below">${btn('quickAdd','Set',{q:'down',tk})}</div>
      <div class="rl-list wrap">${Object.entries(QUICK).filter(([,v])=>v.l).map(([k,v])=>btn('quickAdd',v.l,{q:k,tk},'sm ghost')).join('')}</div>
      <div id="rqHave" class="mutc rl-have"><span class="loader sm"></span></div>
      <div style="padding:0 12px 12px">${btn('quickFull',ic('zap',12)+' Build a custom rule',{tk})}</div>`, 330);
    let html='';
    try{ const d=await api('/api/rules/ticker/'+encodeURIComponent(tk));
      html = d.rules.length ? `Already watched by:<br>${d.rules.map(r=>`<a href="#" data-rl="editRule" data-id="${r.id}">${esc(r.name)}</a> · ${esc(stat(r.status)[0].toLowerCase())}`).join('<br>')}` : 'No rules cover it yet.'; }catch{}
    if(popEl!==el) return;
    el.querySelector('#rqHave').innerHTML=html; if(anchor.isConnected) placePop(anchor.getBoundingClientRect());
  };
  ACT.quick = el => R.quick(el, el.dataset.tk, el.dataset.px);
  ACT.quickFull = el => { const tk=el.dataset.tk; closeDrawer(); return R.build({scope:'ticker', scope_value:tk, skip_first:false}); };
  ACT.quickAdd = async el => { const {q,tk}=el.dataset; let v=null;
    if(q==='up'||q==='down'){ v=+$(q==='up'?'#rqUp':'#rqDn').value; if(!(v>0)){ toast('Enter a price first'); return; } }
    const r=await post('/api/rules', {scope:'ticker', scope_value:tk, conds:QUICK[q].c(v), repeat:v?'once':'rearm'}); closePop(); await refreshAny();
    toast(`Rule set: ${r.rule.name}`, 6000, {label:'Undo', run:async()=>{ await delRule(r.rule.id); refreshAny(); }}); };

  // ================================================================ watchlist ===
  const gdot = g => `<i class="wd-dot" style="background:${esc(g.color)}"></i>`;
  const rangeBar = r => { if(r.low==null||r.high==null||!(r.high>r.low)||r.price==null) return dash;
    const x=v=>Math.max(0,Math.min(100,(v-r.low)/(r.high-r.low)*100)), t=r.target, out=t&&(t>r.high||t<r.low);
    return `<div class="wd-rng" title="52-week range ${esc(money(r.low))} to ${esc(money(r.high))}. Price ${esc(money(r.price))}${t?`, target ${esc(money(t))}${out?' (outside the range)':''}`:''}"><span class="tr"></span>${t?`<span class="sp" style="left:${Math.min(x(t),x(r.price))}%;width:${Math.abs(x(t)-x(r.price))}%"></span><b class="${out?'out':''}" style="left:${x(t)}%"></b>`:''}<i style="left:${x(r.price)}%"></i></div>`; };
  const tech = k => r => r.tech ? r.tech[k] : null, sig = k => r => r.sig ? r.sig[k] : null, fund = k => r => r.fund ? r.fund[k] : null;
  const pcol = (h, v, q) => ({h, v, q, c:r=>p1(v(r))});
  // h: header, v: sort value, c: cell html, q: glossary ids to try, e: extra class
  const COL = {
    price:{h:'Price', v:r=>r.price, c:r=>money(r.price)}, day:{h:'Day', v:r=>r.day, c:r=>`<span class="${cls(r.day)}">${pct(r.day)}</span>`},
    target:{h:'Target', v:r=>r.target, c:r=>`<button type="button" class="wd-ed" data-rl="edit" data-k="target" data-tk="${esc(r.ticker)}" title="Edit target">${r.target?money(r.target):'<span class="mutc">set</span>'}</button>`},
    dist:{h:'To target', q:['watch_target'], v:r=>r.to_target, c:r=>r.to_target==null?dash:`<span class="${Math.abs(r.to_target)<=3?'amb':'mutc'}">${pct1(r.to_target)}</span>`},
    range:{h:'52-week low to high', q:['range_position'], v:r=>r.high>r.low&&r.price!=null?(r.price-r.low)/(r.high-r.low):null, c:rangeBar},
    since:{h:'Since added', q:['since_added'], v:r=>r.since.pct, c:r=>r.since.pct==null?dash:`<span title="Added ${esc(new Date(r.created_at).toLocaleDateString())} at ${esc(money(r.since.from))}">${p1(r.since.pct)}</span>`},
    sincex:{h:'vs SPY', q:['excess_return'], v:r=>r.since.vs_spy, c:r=>r.since.vs_spy==null?(r.since.days===0?'<span class="mutc">new</span>':dash):pts(r.since.vs_spy)},
    note:{h:'Note', v:r=>r.note||null, e:'wd-n', c:r=>`<button type="button" class="wd-ed wd-note" data-rl="edit" data-k="note" data-tk="${esc(r.ticker)}" title="${esc(r.note||'Add a note')}">${r.note?esc(r.note):'<span class="mutc">add a note</span>'}</button>${r.note_info.state==='stale'?`<span class="amb" title="This note may be out of date">${ic('clock',12)}</span>`:''}`},
    ext:{h:'Ext. hrs', q:['extended_hours'], v:r=>{ const m=(W.mv||{})[r.ticker]; return m?m.move_pct:null; }, c:r=>extCell((W.mv||{})[r.ticker])},
    d5:pcol('5 days',r=>r.d5), m1:pcol('1 month',r=>r.m1), m3:pcol('3 months',r=>r.m3),
    spark:{h:'30 days', v:r=>r.m1, c:r=>miniSpark(r.spark)}, fromhi:{h:'From high', v:tech('from_high'), c:r=>tech('from_high')(r)==null?dash:`<span class="mutc">${pct1(r.tech.from_high)}</span>`},
    trend:{h:'Trend', q:['trend_score','trend','moving_average'], v:tech('trend'), c:r=>r.tech&&r.tech.trend_label?`<span class="chip ${r.tech.trend>=2?'pos':r.tech.trend<=-2?'neg':''}">${esc(r.tech.trend_label)}</span>`:dash},
    rsi:{h:'RSI', q:['rsi'], v:tech('rsi'), c:r=>tech('rsi')(r)==null?dash:`<span class="${r.tech.rsi>=70||r.tech.rsi<=30?'amb':''}">${Math.round(r.tech.rsi)}</span>`},
    s20:pcol('vs 20-day',tech('vs_sma20'),['sma','moving_average','ma']), s50:pcol('vs 50-day',tech('vs_sma50')), s200:pcol('vs 200-day',tech('vs_sma200')),
    macd:{h:'MACD', q:['macd'], v:tech('macd'), c:r=>tech('macd')(r)?`<span class="${r.tech.macd==='bull'?'pos':'neg'}">${r.tech.macd==='bull'?'Bullish':'Bearish'}</span>${r.tech.macd_flip?' <small class="amb">just flipped</small>':''}`:dash},
    vol:{h:'Volume', q:['rel_volume'], v:tech('vol_ratio'), c:r=>tech('vol_ratio')(r)==null?dash:`<span class="${r.tech.vol_ratio>=1.5?'amb':''}">${r.tech.vol_ratio.toFixed(1)}x</span>`},
    atr:{h:'ATR', q:['atr'], v:tech('atr_pct'), c:r=>tech('atr_pct')(r)==null?dash:r.tech.atr_pct.toFixed(1)+'%'},
    rs:{h:'vs SPY, 3 mo', q:['relative_strength'], v:tech('rs_3m'), c:r=>pts(tech('rs_3m')(r))},
    flags:{h:'Setups', v:r=>r.tech?(r.tech.squeeze?1:0)+(r.tech.cross?1:0):null, c:r=>!r.tech?dash:[r.tech.cross&&`<span class="chip ${r.tech.cross==='golden'?'pos':'neg'}">${esc(r.tech.cross)} cross</span>`, r.tech.squeeze&&'<span class="chip">squeeze</span>'].filter(Boolean).join(' ')||dash},
    rating:{h:'Signal', q:['signal_score'], v:sig('score'), c:r=>r.sig&&r.sig.rating?`<span class="rating ${ratingClass(r.sig.rating)}">${esc(r.sig.rating)} ${Math.round(r.sig.score)}</span>`:'<span class="mutc">not in last scan</span>'},
    ment:{h:'Mentions', q:['mention_volume'], v:sig('mentions'), c:r=>r.sig?`${r.sig.mentions??'—'}${r.sig.prior_mentions?` <small class="mutc">was ${r.sig.prior_mentions}</small>`:''}`:dash},
    sent:{h:'Sentiment', q:['sentiment'], v:sig('social_sentiment'), c:r=>sig('social_sentiment')(r)==null?dash:`<span class="${cls(r.sig.social_sentiment)}">${sgn(r.sig.social_sentiment)}</span>`},
    smart:{h:'Smart money', q:['smart_money'], v:sig('smart_money'), c:r=>sig('smart_money')(r)==null?dash:`<span class="${cls(r.sig.smart_money)}">${sgn(r.sig.smart_money)}</span>`},
    inv:{h:'Investor score', q:['quality_score'], v:sig('quality_score'), c:r=>sig('quality_score')(r)==null?dash:Math.round(r.sig.quality_score)},
    cap:{h:'Market cap', q:['market_cap'], v:fund('market_cap'), c:r=>fund('market_cap')(r)==null?dash:capM(r.fund.market_cap)}, sector:{h:'Sector', v:fund('sector'), c:r=>fund('sector')(r)?esc(r.fund.sector):dash},
    grade:{h:'Investor score', q:['quality_score'], v:fund('quality'), c:r=>fund('quality')(r)==null?dash:`${Math.round(r.fund.quality)}${r.fund.grade?` <span class="mutc">${esc(r.fund.grade)}</span>`:''}`},
    short:{h:'Short % float', q:['short_interest'], v:fund('short_pct'), c:r=>fund('short_pct')(r)==null?dash:`<span class="${r.fund.short_pct>=20?'amb':''}">${(+r.fund.short_pct).toFixed(1)}%</span>`},
    tmean:{h:'Analyst target', q:['analyst'], v:r=>r.fund&&r.fund.target_mean&&r.price?r.fund.target_mean/r.price-1:null, c:r=>r.fund&&r.fund.target_mean?`${money(r.fund.target_mean)} ${r.price?`<small class="mutc">${pct1((r.fund.target_mean/r.price-1)*100)}</small>`:''}`:dash},
    rec:{h:'Consensus', v:fund('rec'), c:r=>fund('rec')(r)?esc(String(r.fund.rec).replace(/_/g,' ')):dash},
    earn:{h:'Next earnings', v:r=>r.events.earnings_days, c:r=>r.events.earnings?`<span class="${r.events.earnings_days<=5?'amb':''}">${inDays(r.events.earnings_days)}</span> <small class="mutc">${esc(r.events.earnings.slice(5))}</small>`:'<span class="mutc">none listed</span>'},
    al7:{h:'Alerts, 7 days', v:r=>r.alerts7, c:r=>r.alerts7||'<span class="mutc">0</span>'},
    ins:{h:'Insider trades', q:['insider'], v:r=>r.sig?r.events.ins_buys-r.events.ins_sells:null, c:r=>!r.sig?dash:r.events.ins_buys||r.events.ins_sells?`<span class="pos">${r.events.ins_buys} buy</span> <span class="mutc">/ ${r.events.ins_sells} sell</span>`:'<span class="mutc">none</span>'},
    cong:{h:'Congress', q:['congress'], v:r=>r.sig?r.events.congress:null, c:r=>!r.sig?dash:r.events.congress||'<span class="mutc">0</span>'}, unus:{h:'Unusual options', q:['unusual_options'], v:r=>r.sig?r.events.unusual:null, c:r=>!r.sig?dash:r.events.unusual||'<span class="mutc">0</span>'},
    dil:{h:'Dilution', q:['dilution'], v:r=>+!!r.events.dilution, c:r=>r.events.dilution?'<span class="chip neg">risk</span>':dash},
  };
  const inDays = n => n===0?'today':n===1?'tomorrow':`in ${n} days`;
  const SETS = {plan:['My plan',['spark','target','dist','range','since','sincex','note']], price:['Price action',['ext','d5','m1','m3','spark','range','fromhi','since','sincex']],
    tech:['Technicals',['trend','rsi','s20','s50','s200','macd','vol','atr','rs','flags']], sig:['Signals',['rating','ment','sent','smart','inv','al7']],
    fund:['Fundamentals',['cap','sector','grade','short','tmean','rec']], ev:['Events',['earn','ext','al7','ins','cong','unus','dil']]};

  const editing = () => !!document.querySelector('#wdTable .wd-in');
  R.loadWatch = async function(){
    if(editing()) return;     // a refresh mustn't throw away a half-typed edit
    if(!$('#wdRoot')) loading();
    let d; try{ d=await api('/api/watchdesk'); }catch(e){ if(here('watch')) V().innerHTML=`<div class="panel"><div class="note">Couldn't load the watchlist: ${esc(e.message)}</div></div>`; return; }
    W.data=d; STATE.watchN=d.rows.length; STATE.watched=new Set(d.rows.map(r=>r.ticker)); updateCounts();
    if(!here('watch') || editing()) return;
    renderWatch();
    moversMap().then(m=>{ W.mv=m; if(here('watch') && $('#wdRoot') && (W.set==='price'||W.set==='ev') && W.data.rows.length && !editing()) table(); });
    if(d.dropped) loadArch();
  };
  function renderWatch(){
    const d=W.data; W.set=W.set||store.get('wdSet','plan'); if(!SETS[W.set]) W.set='plan'; W.sort=W.sort||store.get('wdSort',{c:'ticker',d:1}); W.g=W.g??store.get('wdGroup',0);
    if(W.g && !d.groups.some(g=>g.id===W.g)) W.g=0;
    const keep=id=>esc($(id)?.value||'');
    V().innerHTML = `<div id="wdRoot"><div class="panel">
      <form class="toolbar" data-form="add" style="align-items:end">
        <label class="f">Ticker<input id="wT" placeholder="NVDA" required style="width:90px" spellcheck="false" value="${keep('#wT')}"></label>
        <label class="f">Target price<input id="wP" type="number" step="any" min="0" placeholder="optional" style="width:110px" value="${keep('#wP')}"></label>
        <label class="f">Note<input id="wN" placeholder="why it's here" style="width:240px" value="${keep('#wN')}"></label><button class="primary" type="submit">${ic('plus',13)} Add</button>
        ${btn('bulkOpen',ic('download',13)+' Paste a list',{},'')}<span class="spacer"></span>
        ${d.rows.length>6?`<input type="search" data-rf="wq" placeholder="Filter…" value="${esc(W.q)}" style="width:150px" aria-label="Filter the watchlist">`:''}</form>
      ${d.rows.length?`<div class="wd-bar"><div class="wd-gs" id="wdGroups"></div><span class="spacer"></span><div class="segs sm">${Object.entries(SETS).map(([k,[l]])=>`<button type="button" class="seg ${W.set===k?'on':''}" data-rl="wset" data-k="${k}">${l}</button>`).join('')}</div></div>
      <div class="wd-heat" id="wdHeat"></div>`:''}
      <div style="overflow-x:auto" id="wdTable"></div>${d.demo?'<div class="footnote">Demo prices.</div>':''}</div>
      ${d.rows.length||d.dropped?`<div class="wd-low ${d.rows.length&&d.dropped?'two':''}">${d.rows.length?'<div class="panel" id="wdNudge"></div>':''}${d.dropped?`<div class="panel" id="wdArch">${ph('rotate','Dropped names')}<div class="note"><span class="loader"></span></div></div>`:''}</div>`:''}</div>`;
    if(!d.rows.length){ $('#wdTable').innerHTML=`<div class="empty">Nothing on your watchlist yet. Add a name above, paste a list${watchIdeas()}</div>`; return; }
    chips(); heat(); table(); nudges(); if(W.arch) archPanel();
  }
  const inView = () => { const q=W.q.trim().toLowerCase(); return W.data.rows.filter(r=>(!W.g||r.groups.includes(W.g))&&(!q||(r.ticker+' '+(r.name||'')+' '+(r.note||'')).toLowerCase().includes(q))); };
  function chips(){
    const d=W.data;
    $('#wdGroups').innerHTML = `<button type="button" class="chip wd-g ${W.g?'':'on'}" data-rl="wgroup" data-id="0">All ${d.rows.length}</button>${d.groups.map(g=>`<button type="button" class="chip wd-g ${W.g===g.id?'on':''}" data-rl="wgroup" data-id="${g.id}">${gdot(g)}${esc(g.name)} ${g.n}</button>`).join('')}${btn('groupNew',ic('plus',11)+' Group',{},'chip wd-g')}${W.g?btn('groupEdit','Edit group',{id:W.g},'sm ghost'):''}`;
  }
  function heat(){
    const L=inView().filter(r=>r.day!=null).sort((a,b)=>b.day-a.day), m=Math.max(3,...L.map(r=>Math.abs(r.day)));
    $('#wdHeat').innerHTML = L.length?`<span class="mutc wd-hl">Today</span>`+L.map(r=>`<a href="#" onclick='openTicker(${esc(JSON.stringify(r.ticker))});return false' class="wd-t" style="background:color-mix(in srgb,var(${r.day<0?'--loss':'--gain'}) ${Math.round(8+Math.min(1,Math.abs(r.day)/m)*50)}%,var(--s2))"><b>${esc(r.ticker)}</b> ${pct1(r.day)}</a>`).join(''):'';
  }
  function table(){
    const box=$('#wdTable'); if(!box) return;
    const cols=['price','day',...SETS[W.set][1]], s=W.sort, by=s.c==='ticker'?r=>r.ticker:(COL[s.c]||COL.price).v;
    const L=inView().sort((a,b)=>{ const x=by(a), y=by(b); if(x==null||y==null) return x==null?(y==null?0:1):-1; return (typeof x==='string'?x.localeCompare(y):x-y)*s.d||a.ticker.localeCompare(b.ticker); });
    STATE.ctx=L.map(r=>r.ticker);
    const th=(k,h,q)=>`<th data-rl="wsort" data-k="${k}" aria-sort="${s.c===k?(s.d>0?'ascending':'descending'):'none'}">${h}${s.c===k?(s.d>0?' ▴':' ▾'):''}${q?Q(term(...q)):''}</th>`, gs=Object.fromEntries(W.data.groups.map(g=>[g.id,g]));
    box.innerHTML = `<table class="wd-tb"><thead><tr>${th('ticker','Ticker')}${cols.map(k=>th(k,COL[k].h,COL[k].q)).join('')}<th style="cursor:default"></th></tr></thead><tbody>${L.map(r=>`<tr data-row="${esc(r.ticker)}"><td>${tkLink(r.ticker)}<button type="button" class="wd-tags" data-rl="tags" data-tk="${esc(r.ticker)}" title="Groups" aria-label="Groups for ${esc(r.ticker)}">${r.groups.map(g=>gs[g]?`<i class="wd-dot" style="background:${esc(gs[g].color)}" title="${esc(gs[g].name)}"></i>`:'').join('')||'<i class="wd-dot none"></i>'}</button></td>
      ${cols.map(k=>`<td class="num ${COL[k].e||''}">${COL[k].c(r)}</td>`).join('')}
      <td style="text-align:right;white-space:nowrap">${btn('quick',ic('alerts',13)+(r.rules?` ${r.rules}`:''),{tk:r.ticker,px:r.price??''},'sm ghost','Alert me when…'+(r.rules?` (${plural(r.rules,'rule')} on it)`:''))} ${btn('dropMenu',ic('x',12),{tk:r.ticker},'sm ghost danger','Take off the watchlist')}</td></tr>`).join('')||`<tr><td colspan="${cols.length+2}" class="empty">${W.q?'Nothing matches that filter.':'No names in this group yet. Use the dot next to a ticker to put it in.'}</td></tr>`}</tbody></table>`;
    const none=k=>!W.data.rows.some(r=>r[k]);
    const missing = L.length&&W.data.rows.every(r=>r.price==null)?'Prices aren\'t available right now. Your targets and notes are safe, and the rest fills in when the price source answers.':W.set==='tech'&&none('tech')?'No price history is available right now, so technicals are blank.':W.set==='sig'&&none('sig')?'None of these names were in a recent scan. Run a scan to fill this in.':W.set==='fund'&&none('fund')?'Fundamentals come with a scan, and none of these names were in a recent one.':W.set==='ev'&&!W.data.has_calendar?'The earnings calendar isn\'t available right now, so dates may be missing.':'';
    if(missing) box.insertAdjacentHTML('beforeend', `<div class="pad mutc" style="font-size:12.5px">${missing}</div>`);
  }
  ACT.wset = el => { W.set=el.dataset.k; store.set('wdSet',W.set); $$('#wdRoot .wd-bar .seg').forEach(b=>b.classList.toggle('on',b.dataset.k===W.set)); table(); };
  ACT.wgroup = el => { W.g=+el.dataset.id; store.set('wdGroup',W.g); chips(); heat(); table(); };
  ACT.wsort = el => { const c=el.dataset.k; W.sort={c, d:W.sort.c===c?-W.sort.d:(['ticker','note','sector','rec','earn'].includes(c)?1:-1)}; store.set('wdSort',W.sort); table(); };
  FIELD.wq = el => { W.q=el.value; heat(); table(); };
  const FORM = {
    async add(){ const tk=$('#wT').value.trim(); const b={ticker:tk}, t=$('#wP').value, n=$('#wN').value.trim(); if(t) b.target_price=t; if(n) b.note=n; await post('/api/watchlist/add',b); ['#wT','#wP','#wN'].forEach(s=>$(s).value=''); toast(tk.toUpperCase()+' added'); await R.loadWatch(); $('#wT')?.focus(); window.SFS?.refresh?.(); },
    async group(f){ const r=await post('/api/watchdesk/group',{id:f.dataset.id?+f.dataset.id:null, name:f.querySelector('input').value, color:f.querySelector('.on')?.dataset.c}); if(f.dataset.tk) await post('/api/watchdesk/member',{ticker:f.dataset.tk, group:r.id, on:true}); closePop(); await R.loadWatch(); },
    drop: f => drop(f.dataset.tk, f.dataset.r||null, f.querySelector('input').value),
  };
  document.addEventListener('submit', e => { const fn=FORM[e.target.dataset&&e.target.dataset.form]; if(!fn) return; e.preventDefault(); fn(e.target).catch(err=>toast(err.message,5000)); });

  // inline edits: click the cell, Enter saves, Esc backs out
  ACT.edit = el => {
    const {tk,k}=el.dataset, r=W.data.rows.find(x=>x.ticker===tk), td=el.closest('td'); if(!r) return;
    const was=String(k==='target'?(r.target??''):(r.note||''));
    td.innerHTML=`<input class="wd-in" ${k==='target'?'type="number" step="any" min="0" style="width:100px"':'maxlength="1000" style="width:100%;min-width:220px"'} value="${esc(was)}" aria-label="${k} for ${esc(tk)}">`;
    const i=td.firstChild; i.focus(); i.select(); let done=false;
    const end=async save=>{ if(done) return; done=true; const v=i.value.trim(), bad=i.validity&&i.validity.badInput; i.classList.remove('wd-in');
      if(save && !bad && v!==was){ try{ await post('/api/watchdesk/update',{ticker:tk,[k]:v}); }catch(e){ toast(e.message,5000); } }
      if(here('watch')) await R.loadWatch(); };
    i.onkeydown=e=>{ if(e.key==='Enter'){ e.preventDefault(); end(true); } else if(e.key==='Escape'){ e.stopPropagation(); end(false); } };
    i.onblur=()=>end(true);
  };

  // groups
  const swatches = cur => W.data.colors.map((c,i)=>`<button type="button" class="wd-sw ${c===cur?'on':''}" data-rl="sw" data-c="${c}" style="background:${c}" aria-label="Colour ${i+1}"></button>`).join('');
  const groupForm = (g, tk) => `<form data-form="group" ${g?`data-id="${g.id}"`:''} ${tk?`data-tk="${esc(tk)}"`:''} class="wd-gf"><input maxlength="30" required placeholder="Group name" value="${esc(g?g.name:'')}" aria-label="Group name"><div class="row">${swatches(g?g.color:W.data.colors[W.data.groups.length%W.data.colors.length])}</div><div class="row"><button class="sm primary" type="submit">${g?'Save':'Create'}</button>${g?btn('groupDel','Delete group',{id:g.id},'sm ghost danger'):''}</div></form>`;
  ACT.sw = el => { $$('.wd-sw',el.parentElement).forEach(b=>b.classList.toggle('on',b===el)); };
  ACT.groupNew = el => { pop(el, groupForm(null), 280); };
  ACT.groupEdit = el => { pop(el, groupForm(W.data.groups.find(g=>g.id===+el.dataset.id)), 280); };
  ACT.groupDel = async el => { closePop(); await post('/api/watchdesk/group_delete',{id:+el.dataset.id}); W.g=0; store.set('wdGroup',0); toast('Group deleted. The names stay on your watchlist.', 4000); await R.loadWatch(); };
  ACT.tags = el => { const tk=el.dataset.tk, r=W.data.rows.find(x=>x.ticker===tk);
    pop(el, `<div class="rl-h"><b>Groups for ${esc(tk)}</b></div>${W.data.groups.length?`<div class="wd-gl">${W.data.groups.map(g=>`<label><input type="checkbox" data-rf="member" data-tk="${esc(tk)}" data-id="${g.id}" ${r.groups.includes(g.id)?'checked':''}> ${gdot(g)} ${esc(g.name)}</label>`).join('')}</div>`:''}<div class="rl-h">New group</div>${groupForm(null, tk)}`, 280); };
  FIELD.member = async (el, t) => { if(t!=='change') return; try{ await post('/api/watchdesk/member',{ticker:el.dataset.tk, group:+el.dataset.id, on:el.checked}); await R.loadWatch(); }catch(e){ toast(e.message,5000); } };

  // paste a list
  ACT.bulkOpen = () => { openModal(`${ph('download','Paste a list','',`<button class="sm" onclick="closeModal()" aria-label="Close">✕</button>`)}<div class="pad">
      <textarea id="bkT" data-rf="bk" style="width:100%;min-height:130px" placeholder="NVDA, AMD, TSM&#10;$PLTR&#10;or a column copied from a spreadsheet" aria-label="Tickers"></textarea>
      <div id="bkOut" class="mutc" style="font-size:12.5px;min-height:40px;margin:8px 0">Commas, spaces, new lines and $cashtags all work.</div>
      <div class="row">${W.data.groups.length?`<select id="bkG" aria-label="Put them in a group">${opt('','No group','')}${W.data.groups.map(g=>opt(g.id,'Put in '+g.name,W.g)).join('')}</select>`:''}<span class="spacer"></span>${btn('bulkAdd','Add to watchlist',{},'primary')}</div></div>`); $('#bkT').focus(); };
  let bkT=null;
  FIELD.bk = () => { clearTimeout(bkT); bkT=setTimeout(async()=>{ const o=$('#bkOut'), t=$('#bkT'); if(!o) return; const text=t.value; if(!text.trim()){ o.textContent=''; return; }
    try{ const r=await rawApi('/api/watchdesk/bulk', jsonPost({text, dry:true})); if(t.value!==text) return;
      o.innerHTML=`${r.new.length?`Will add <b>${r.new.length}</b>: ${r.new.map(esc).join(', ')}.`:'Nothing new to add.'}${r.already.length?` Already there: ${r.already.map(esc).join(', ')}.`:''}${r.skipped.length?` Ignoring ${r.skipped.map(esc).join(', ')}.`:''}${r.over?` <span class="amb">${r.over} over the limit.</span>`:''}`; }
    catch(e){ o.textContent=e.message; } }, 200); };
  ACT.bulkAdd = async () => { const r=await post('/api/watchdesk/bulk',{text:$('#bkT').value, group:$('#bkG')?.value?+$('#bkG').value:null}); closeModal(); toast(r.new.length?`Added ${plural(r.new.length,'name')}`:'Those were all on your list already'); await R.loadWatch(); };

  // dropping a name, with a reason to learn from later
  ACT.dropMenu = el => { const tk=el.dataset.tk;
    pop(el, `<div class="rl-h"><b>Why drop ${esc(tk)}?</b>${btn('popClose','✕',{},'sm ghost','Close')}</div><div class="rl-list wrap">${Object.entries(W.data.reasons).map(([k,l])=>btn('dropWhy',esc(l),{k},'sm ghost')).join('')}</div>
      <form data-form="drop" data-tk="${esc(tk)}" class="wd-gf"><input maxlength="500" placeholder="In your own words (optional)" aria-label="Reason in your own words"><div class="row"><button class="sm primary" type="submit">Drop it</button><span class="mutc" style="font-size:12px">How it does from here stays on record.</span></div></form>`, 330); };
  ACT.dropWhy = el => { const f=popEl.querySelector('form'), on=!el.classList.contains('on'); $$('.rl-list .on',popEl).forEach(b=>b.classList.remove('on')); el.classList.toggle('on',on); f.dataset.r=on?el.dataset.k:''; };
  async function drop(tk, reason, detail){
    const r=await post('/api/watchdesk/archive',{ticker:tk, reason, detail}); closePop();
    window.SFS?.log?.(tk,'watch_remove',[reason&&W.data.reasons[reason],detail].filter(Boolean).join(': ')); await R.loadWatch(); window.SFS?.refresh?.();
    toast(tk+' dropped', 7000, {label:'Undo', run:async()=>{ try{ await post('/api/watchdesk/restore',{id:r.id}); toast(tk+' is back, with its history'); }catch(e){ toast(e.message,5000); } if(here('watch')) R.loadWatch(); window.SFS?.refresh?.(); }});
  }
  async function loadArch(){ try{ W.arch=await api('/api/watchdesk/archive'); if(here('watch')) archPanel(); }catch(e){ const b=$('#wdArch'); if(b) b.innerHTML=ph('rotate','Dropped names')+`<div class="note">${esc(e.message)}</div>`; } }
  const VER = {away:['Got away','amb'], dodged:['Dodged','pos'], flat:['About the same',''], early:['Too soon','']};
  function archPanel(){
    const b=$('#wdArch'), a=W.arch; if(!b||!a) return; const L=a.rows.filter(r=>!W.archFilter||r.verdict===W.archFilter), n=v=>a.rows.filter(r=>r.verdict===v).length;
    b.innerHTML = `${ph('rotate',T('got_away','Dropped names'),'how they did after you let them go',`<span class="segs sm">${[['','All',a.rows.length],['away','Got away',n('away')],['dodged','Dodged',n('dodged')]].map(([k,l,c])=>`<button type="button" class="seg ${W.archFilter===k?'on':''}" data-rl="archF" data-k="${k}">${l} ${c}</button>`).join('')}</span>`)}
      <div class="rl-scroll" style="max-height:340px"><table class="rl-tt"><thead><tr><th>Ticker</th><th>Dropped</th><th>Since</th><th>vs SPY</th><th></th><th>Why</th><th></th></tr></thead><tbody>${L.map(r=>{ const v=r.since.pct==null?['No price','']:VER[r.verdict]||VER.early; return `<tr><td>${tkLink(r.ticker)}</td><td class="mutc">${ago(r.removed_at)}</td><td class="num">${p1(r.since.pct)}</td><td class="num">${pts(r.since.vs_spy)}</td><td><span class="chip ${v[1]}">${v[0]}</span></td>
        <td class="wrap">${r.reason?esc(a.reasons[r.reason]||r.reason):''}${r.detail?`${r.reason?': ':''}<span class="mutc">${esc(r.detail)}</span>`:''}${!r.reason&&!r.detail?dash:''}</td><td style="text-align:right">${btn('addBack','Watch again',{id:r.id,tk:r.ticker},'sm ghost')}</td></tr>`; }).join('')||'<tr><td colspan="7" class="empty">None here.</td></tr>'}</tbody></table></div>
      ${a.by_reason.length?`<div class="pad" style="font-size:12.5px;line-height:1.7;border-top:1px solid var(--line)">${a.by_reason.map(g=>`<div><b>${g.reason?esc(a.reasons[g.reason]||g.reason):'No reason given'}</b> <span class="mutc">${plural(g.n,'name')}, ${g.away} got away, ${g.dodged} dodged${g.avg_vs_spy!=null?`, average ${sgn(g.avg_vs_spy,1)} pts vs SPY`:''}${g.n<10?' (small sample)':''}</span></div>`).join('')}</div>`:''}
      <div class="footnote">Judged against SPY once ${a.min_days} trading days have passed: more than ${a.band} points ahead got away, more than ${a.band} behind was dodged.</div>`;
  }
  ACT.archF = el => { W.archFilter=el.dataset.k; archPanel(); };
  ACT.addBack = async el => { await post('/api/watchdesk/restore',{id:+el.dataset.id, fresh:true}); toast(el.dataset.tk+' is on your watchlist again'); await R.loadWatch(); window.SFS?.refresh?.(); };

  function nudges(){
    const b=$('#wdNudge'); if(!b) return; const N=[], rows=W.data.rows;
    for(const r of rows){
      if(r.to_target!=null && Math.abs(r.to_target)<=3) N.push([0,r,`${money(r.price)} is ${Math.abs(r.to_target).toFixed(1)}% from your ${money(r.target)} target`, btn('quick',ic('alerts',12)+' Alert me',{tk:r.ticker,px:r.price},'sm ghost')]);
      if(r.events.earnings_days!=null && r.events.earnings_days<=5) N.push([1,r,`Reports ${inDays(r.events.earnings_days)}`,'']);
      if(r.note_info.state==='stale') N.push([2,r,`Note is ${plural(r.note_info.age,'day')} old${r.note_info.move!=null?` and the price has moved ${pct1(r.note_info.move)} since`:''}: "${esc(r.note.length>70?r.note.slice(0,70)+'…':r.note)}"`, btn('keepNote','Still right',{tk:r.ticker},'sm ghost')]);
    }
    N.sort((a,b)=>a[0]-b[0]);
    const bare=rows.filter(r=>!r.note&&!r.target);
    b.innerHTML = ph('flag',T('note_nudge','Needs a look'), N.length?plural(N.length,'item'):'')+`<div class="rl-scroll" style="max-height:340px">${N.slice(0,30).map(([,r,t,a])=>`<div class="wd-nu">${tkLink(r.ticker)}<span>${t}</span><span class="spacer"></span>${a}</div>`).join('')}
      ${bare.length?`<div class="wd-nu"><span class="mutc">${plural(bare.length,'name')} with no note or target: ${bare.slice(0,10).map(r=>tkLink(r.ticker)).join(' ')}${bare.length>10?` +${bare.length-10}`:''}. A line on why it's here makes the later decision easier.</span></div>`:''}
      ${!N.length&&!bare.length?'<div class="note">Nothing needs attention. Notes are current and no targets are close.</div>':''}</div>`;
  }
  ACT.keepNote = async el => { await post('/api/watchdesk/update',{ticker:el.dataset.tk, keep:true}); await R.loadWatch(); };

  // =================================================================== drawer ===
  async function drawerFill(){
    const box=$('#rlDrawer .rl-db'), tk=STATE.drawerTk; if(!box||!tk) return;
    let d; try{ d=await api('/api/rules/ticker/'+encodeURIComponent(tk)); }catch(e){ box.innerHTML=`<div class="mutc" style="font-size:12.5px">Couldn't load alerts: ${esc(e.message)}</div>`; return; }
    if(!box.isConnected || STATE.drawerTk!==tk) return;
    const live=d.rules.filter(r=>r.true).length;
    $('#rlDrawer summary .mutc').textContent=`· ${d.rules.length?plural(d.rules.length,'rule')+(live?`, ${live} true now`:''):'no rules'}${d.alerts.length?`, ${plural(d.alerts.length,'recent alert')}`:''}`;
    box.innerHTML = `${d.groups.length?`<div class="row" style="margin-bottom:8px;flex-wrap:wrap">${d.groups.map(g=>`<span class="chip">${gdot(g)}${esc(g.name)}</span>`).join('')}</div>`:''}
      ${d.rules.map(r=>`<div class="rl-dr"><a href="#" data-rl="editRule" data-id="${r.id}"><b>${esc(r.name)}</b></a> <span class="chip ${r.true?'pos':''}">${r.true?'True now':stat(r.status)[0]}</span><div class="mutc">${r.values.length?r.values.map(v=>`<span class="rl-v">${tick3(v.ok)} ${esc(v.text)}</span>`).join('')+` <small>${ago(r.last_eval)}</small>`:esc(r.sentence)}</div></div>`).join('')}
      ${d.alerts.length?`<table class="rl-tt" style="margin-top:8px"><tbody>${d.alerts.map(a=>`<tr class="${a.acknowledged?'dim':''}"><td class="mutc" style="padding-left:0">${ago(a.created_at)}</td><td class="wrap">${esc(a.message)}</td><td class="num" title="Move since it fired">${p1(a.since_pct)}</td></tr>`).join('')}</tbody></table>`:''}
      <div style="margin-top:10px">${btn('quick',ic('plus',12)+' Alert me when…',{tk,px:W.px??''})}</div>`;
  }
  SF.drawer.push(async (tk, d, body) => {
    if(!body || body.querySelector('#rlDrawer')) return;
    W.px=((d&&d.quote)||{}).price??((d&&d.signal)||{}).price??'';
    const el=document.createElement('details'); el.id='rlDrawer'; el.className='rl-d'; el.open=store.get('rlOpen',true);
    el.innerHTML=`<summary>${ic('alerts',14)}<b>Alerts and rules</b><span class="mutc"></span></summary><div class="rl-db"><span class="loader"></span></div>`;
    const slot=body.querySelector('#dmRisk'); if(slot) slot.after(el); else body.append(el);
    el.addEventListener('toggle',()=>store.set('rlOpen',el.open));
    await drawerFill();
  });

  // ============================================================ registrations ===
  SF.alertKinds.rule = {icon:'zap', tone:'violetc', label:'Your rule'};
  SF.cmds.push({label:'New alert rule', icon:'zap', hint:'action', run:()=>R.build()});
  SF.prefetch.push('/api/watchdesk','/api/alerts/inbox?days=30');
  SF.css(`
.violetc{color:var(--violet-txt)}.cyanc{color:var(--cyan)}
#alRoot .row,#wdRoot .row,.rl-pop .row,#sfModalBody .row,.rl-d .row{display:flex;align-items:center;gap:8px}#alRoot tr.dim>td,.rl-d tr.dim>td{opacity:.6}
.rl-more{display:grid;grid-template-columns:minmax(0,3fr) minmax(0,2fr);gap:18px;padding:14px 18px;border-top:1px solid var(--line)}@media (max-width:1250px){.rl-more{grid-template-columns:minmax(0,1fr)}}
.al-t button,.al-r .chip{vertical-align:middle}#alBody .toolbar select{max-width:190px}
.al-top{display:flex;align-items:center;gap:10px;margin-bottom:14px;flex-wrap:wrap}
.al-t td,.rl-t td{vertical-align:top}.al-t .al-g td{background:var(--s2);padding-top:6px;padding-bottom:6px;font-size:13px}.al-t .al-g button{margin-left:10px;padding:1px 8px}
.al-r.sev-high td:first-child{box-shadow:inset 3px 0 0 var(--loss)}.al-r.sev-medium td:first-child{box-shadow:inset 3px 0 0 var(--warn)}
.al-hi{color:var(--loss-txt);font-size:11px;font-weight:600;margin-left:6px}.al-t .ell{max-width:150px;overflow:hidden;text-overflow:ellipsis;display:inline-block;vertical-align:middle;white-space:nowrap}
.rl-note{font-size:12.5px;margin-top:3px;color:var(--violet-txt)}
.rl-tpl{display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:12px;padding:16px 18px}
.rl-card{background:var(--s2);border:1px solid var(--line);border-radius:12px;padding:12px 14px;display:flex;flex-direction:column;gap:6px}.rl-card p{margin:0;font-size:12.5px;line-height:1.5}.rl-card .row{margin-top:auto;padding-top:4px}
.rl-b{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.rl-form,.rl-out{padding:16px 18px;min-width:0}.rl-out{border-left:1px solid var(--line)}
.rl-form{display:grid;gap:10px;align-content:start}.rl-line{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.rl-w{width:52px;color:var(--mut);font-size:13px}
.rl-c{display:flex;align-items:center;gap:8px;flex-wrap:wrap;background:var(--s2);border:1px solid var(--line);border-radius:10px;padding:8px 10px}.rl-c>small{flex-basis:100%}.rl-c input,.rl-c select{background:var(--s1)}
.rl-f{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;color:var(--mut)}.rl-f input{width:86px}
.rl-set{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.rl-set.four{grid-template-columns:repeat(4,minmax(0,1fr))}.rl-set input,.rl-set select{width:100%}
@media (max-width:1500px){.rl-set.four{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:1250px){.rl-b{grid-template-columns:minmax(0,1fr)}.rl-out{border-left:0;border-top:1px solid var(--line)}}
.rl-chk{display:flex;gap:8px 22px;flex-wrap:wrap;font-size:13px}.rl-chk label,.wd-gl label{display:flex;align-items:center;gap:7px;cursor:pointer}.rl-chk input,.wd-gl input{width:auto;margin:0}
.rl-bt{display:inline-flex}.rl-bt button{border-radius:8px 0 0 8px}.rl-bt select{border-radius:0 8px 8px 0;border-left:0}
.rl-sum{font-size:13.5px;margin-bottom:8px}.rl-scroll{overflow:auto;max-height:420px}.rl-v{display:inline-flex;align-items:center;gap:4px;margin-right:14px;font-size:12.5px}.rl-tt tr.on td{background:var(--gain-t)}
.rl-tt th,.rl-tt td{padding:6px 10px;cursor:default}.rl-st{width:auto;min-width:min(100%,520px)}.rl-n{cursor:pointer;padding:2px 9px}.rl-n.on,.wd-g.on{background:var(--s3);color:var(--txt);border-color:var(--sec,var(--cyan))}
.rl-pop{position:fixed;z-index:84;background:var(--s2);border:1px solid var(--line2);border-radius:12px;box-shadow:0 20px 60px rgba(4,2,12,.7);max-height:calc(100vh - 16px);overflow:auto}
.rl-h{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:10px 12px 4px;font-size:13px}
.rl-q{display:flex;align-items:center;gap:8px;padding:4px 12px;font-size:13px}.rl-q span{width:84px;color:var(--mut)}.rl-q input{flex:1;min-width:0;background:var(--s1)}
.rl-list{display:grid;gap:2px;padding:8px}.rl-list button{border-color:transparent;justify-content:flex-start;text-align:left}.rl-list.wrap{display:flex;flex-wrap:wrap;gap:6px;padding:8px 12px}.rl-list.wrap button{border-color:var(--line2)}.rl-list button.on{background:var(--violet-t);border-color:var(--violet-b);color:var(--txt)}
.rl-have{font-size:12px;line-height:1.7;padding:8px 12px;border-top:1px solid var(--line)}
.wd-bar{display:flex;align-items:center;gap:10px 14px;padding:10px 18px;flex-wrap:wrap}.wd-gs{display:flex;gap:6px;flex-wrap:wrap;align-items:center}.wd-g{cursor:pointer;padding:3px 10px;font-size:12.5px}
.wd-dot{display:inline-block;width:9px;height:9px;border-radius:50%;flex:none}.wd-dot.none{background:none;border:1px dashed var(--dim)}
.wd-tags{background:none;border:0;padding:4px 6px;margin-left:4px;gap:3px;display:inline-flex;vertical-align:middle}.wd-tags:hover{background:var(--s2)}
.wd-heat{display:flex;flex-wrap:wrap;gap:4px;padding:0 18px 12px;align-items:center;max-height:98px;overflow:auto}.wd-hl{font-size:12px;margin-right:4px}.wd-t{border-radius:6px;padding:4px 9px;color:var(--txt);font-size:12.5px;font-variant-numeric:tabular-nums}.wd-t:hover{text-decoration:none;outline:1px solid var(--line2)}
.wd-tb tr>:last-child:not(:first-child){position:sticky;right:0;background:var(--s1)}.wd-tb tr:hover>:last-child{background:var(--s2)}.wd-tb td{padding-top:6px;padding-bottom:6px}.wd-ed{background:none;border:1px dashed transparent;padding:3px 6px;margin-left:-6px;font-variant-numeric:tabular-nums}.wd-ed:hover{border-color:var(--line2);background:var(--s2)}
.wd-note{max-width:clamp(170px,calc(100vw - 1385px),460px);display:inline-block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:middle;text-align:left}
.wd-rng{position:relative;width:150px;height:16px}.wd-rng .tr{position:absolute;left:0;right:0;top:6px;height:4px;border-radius:3px;background:var(--s3)}.wd-rng .sp{position:absolute;top:6px;height:4px;background:var(--violet);opacity:.55}
.wd-rng i{position:absolute;top:3px;width:10px;height:10px;margin-left:-5px;border-radius:50%;background:var(--cyan);border:2px solid var(--s1)}.wd-rng b{position:absolute;top:1px;width:3px;height:14px;margin-left:-1px;border-radius:2px;background:var(--gold)}.wd-rng b.out{opacity:.5}
.wd-gf{padding:8px 12px 12px;display:grid;gap:10px}.wd-gf input{background:var(--s1);width:100%}.wd-sw{width:22px;height:22px;min-width:0;padding:0;border-radius:50%;border:2px solid transparent}.wd-sw.on{border-color:var(--txt)}.wd-gl{display:grid;gap:8px;padding:6px 12px 10px;border-bottom:1px solid var(--line);font-size:13px}
.wd-low{display:grid;gap:var(--gap);margin-top:var(--gap);align-items:start}.wd-low.two{grid-template-columns:minmax(0,2fr) minmax(0,3fr)}@media (max-width:1300px){.wd-low.two{grid-template-columns:minmax(0,1fr)}}
.wd-nu{display:flex;align-items:center;gap:12px;padding:9px 18px;border-bottom:1px solid var(--line);font-size:13px;line-height:1.45}.wd-nu:last-child{border-bottom:0}.wd-nu>a{min-width:52px}
.rl-d{border:1px solid var(--line);border-radius:10px;margin-top:14px;padding:10px 14px}.rl-d summary{display:flex;align-items:center;gap:8px;cursor:pointer}.rl-db{padding-top:10px}.rl-dr{padding:6px 0;border-bottom:1px solid var(--line);font-size:13px}
`);

  // ------------------------------------------------------------------ glossary ---
  SF.terms.push(
{id:'alert_rule', term:'Alert rule', cat:'risk', short:'A condition you write down once, like "price crosses above $150 and volume is 1.5x normal", that StockFinder then watches for you.',
 body:'A rule has a <b>scope</b> (one ticker, your watchlist, a group, your holdings or the last scan), one or more <b>conditions</b> joined by all or any, and settings for how often it may fire. It is checked after every scan and about every 5 minutes while the market is open, as long as the app is running.',
 why:'Deciding in a calm moment what would change your mind, and what you will do then, beats staring at prices.', watch:'Data can be up to 5 minutes old, so rules are a tap on the shoulder, not a stop order. Too many rules and you start ignoring them.', where:['alerts','Alerts → Rules'], related:['edge_trigger','rule_cooldown','rule_backtest','stop_loss']},
{id:'edge_trigger', term:'Crossing (event) condition', cat:'risk', short:'True on the day something changes, like price moving from below a line to above it. Not true just because it is already above.',
 body:'"Price is above $150" is a <b>level</b>: it stays true for as long as it holds. "Price crosses above $150" is an <b>event</b>: the last time we looked it was below, and now it is above. The app remembers the last side for each rule and ticker, even across restarts, so the first look only takes a note. After a cross, the condition counts as true for the rest of that trading day while price holds the new side, so it can be combined with things like volume.',
 why:'Events tell you something new. Levels repeat what you already knew.', watch:'A price bouncing around a line crosses it many times. The cooldown keeps that from becoming a stream of alerts.', where:['alerts','Alerts → Rules'], related:['alert_rule','rule_cooldown']},
{id:'rule_cooldown', term:'Cooldown', cat:'risk', short:'The quiet time after a rule fires for a ticker before it may fire for that ticker again.',
 body:'If a rule fires and turns true again inside the cooldown, that second time is skipped, not saved up. Each ticker has its own cooldown.', why:'One useful alert beats five about the same wobble.', watch:'With a long cooldown you can miss a second, separate event.', where:['alerts','Alerts → Rules'], related:['alert_rule','edge_trigger']},
{id:'rule_backtest', term:'Rule backtest', cat:'stats', short:'Replays past daily bars through your rule to show when it would have fired, and what the price did over the next 5 and 20 trading days.',
 body:'Each day is judged using only the bars up to that day, by the same code that runs live. The result is shown next to <b>any day</b>: the average move of the same names over every day in the window. If a rule\'s average is about the same as any day, it found nothing special.',
 why:'It answers two questions before you save a rule: how noisy is it, and does anything different tend to follow?', watch:'It uses closing prices, so moves that came and went within a day are missed. It ignores costs. Testing many versions until one looks good is overfitting. And past results describe the past.', where:['alerts','Alerts → Rules'], related:['baseline','overfitting','separate_events','survivorship_bias']},
{id:'separate_events', term:'Separate events', cat:'stats', short:'How many of the outcomes don\'t overlap in time. Ten alerts in one week mostly measure the same week.',
 body:'A 20-day return that starts on Monday and one that starts on Tuesday share 19 days, so they are close to one observation, not two. The same goes for five names firing on the same day. This count keeps only outcomes at least one full window apart.', why:'It is the honest sample size. Averages from fewer than about 30 separate events swing a lot by luck.', watch:'Even separate events can sit in the same bull or bear market.', where:['alerts','Alerts → Rules'], related:['rule_backtest','statistical_significance']},
{id:'since_fired', term:'Move since the alert', cat:'stats', short:'How far the price has moved from the moment the alert fired until now.',
 body:'Calculated from the price stored with the alert and the latest price. If the stock split in between, the chart\'s adjusted price is used instead.', why:'It shows whether you missed something, or whether waiting cost nothing.', watch:'It keeps changing. For judging a kind of alert, use the fixed 5-day figure under Track record.', where:['alerts','Alerts'], related:['alert_quality']},
{id:'alert_quality', term:'Alert track record', cat:'stats', short:'For each kind of alert: how often it fired, how often you read it, and the median move over the next 5 trading days.',
 body:'The median is the middle outcome, so one huge move can\'t distort it. "vs SPY" takes off what the market did over the same days.', why:'Alerts compete for your attention. This shows which ones are worth it.', watch:'Whether up is good depends on the alert: after a stop-loss warning, a further drop means the warning was useful.', where:['alerts','Alerts → Track record'], related:['since_fired','excess_return']},
{id:'since_added', term:'Since added', cat:'stats', short:'How a watchlist name has done since the day you added it, and how that compares with SPY.',
 body:'The price is saved when you add a name. For names added before this was tracked, the close on the day you added them is used. "vs SPY" is the difference in percentage points over the same stretch.', why:'It keeps score of your eye for ideas, separate from what you actually bought.', watch:'A few names over a few weeks says little. Dropped names count too, which is why they are kept below the table.', where:['watch','Watchlist'], related:['got_away','excess_return','benchmark']},
{id:'got_away', term:'Got away / dodged', cat:'stats', short:'What dropped names did after you took them off your watchlist, compared with SPY.',
 body:'More than 5 points ahead of SPY since you dropped it: it <b>got away</b>. More than 5 behind: you <b>dodged</b> it. Under 5 trading days is too soon to say.', why:'Grouped by the reason you gave, it can show a habit, like dropping good companies because they looked expensive.', watch:'Hindsight is unfair. A sensible reason can be followed by a rally.', where:['watch','Watchlist'], related:['since_added','process_vs_outcome']},
{id:'note_nudge', term:'Needs a look', cat:'risk', short:'Names close to your target, about to report, or with a note that may be out of date.',
 body:'A note is flagged when it has aged, or sooner if the price has moved a lot since you wrote it. "Still right" resets the clock.', why:'A thesis written 40% ago may no longer describe the stock you are looking at.', watch:'Old isn\'t the same as wrong.', where:['watch','Watchlist'], related:['thesis','watch_target']},
{id:'range_position', term:'52-week range', cat:'macro', short:'Where the price sits between its lowest and highest point of the past year, with your target marked.',
 body:'The dot is the current price and the gold tick is your target. A target outside the year\'s range sits at the edge, faded.', why:'It puts a target in context at a glance: is it back to a level the stock has seen, or into new territory?', watch:'Near the low is not the same as cheap, and near the high is not the same as expensive.', where:['watch','Watchlist'], related:['watch_target','momentum']});
  // Indicator basics, only when no other page has already explained them.
  const have = (...ids) => SF.terms.some(t=>ids.includes(t.id));
  if(!have('rsi')) SF.terms.push({id:'rsi', term:'RSI', cat:'macro', short:'Relative Strength Index: 0 to 100, how much of the last 14 days\' movement was up.', body:'Above 70 is called overbought and under 30 oversold. It compares average gains with average losses.', why:'A quick read on whether a move is stretched.', watch:'Strong trends can stay above 70 for weeks. It is a description, not a turning point.', where:['watch','Watchlist → Technicals'], related:['momentum']});
  if(!have('sma','moving_average','ma')) SF.terms.push({id:'moving_average', term:'Moving average', cat:'macro', short:'The average closing price over the last N days, redrawn each day. Common ones are 20, 50 and 200.', body:'A simple average (SMA) weighs every day equally; an exponential one (EMA) leans on recent days. The 50-day crossing over the 200-day is called a golden cross, and under it a death cross.', why:'It smooths out daily noise so the trend is easier to see.', watch:'It lags. By the time an average turns, much of the move has happened.', where:['watch','Watchlist → Technicals'], related:['rsi','macd']});
  if(!have('macd')) SF.terms.push({id:'macd', term:'MACD', cat:'macro', short:'The gap between a fast and a slow moving average, compared with its own recent average.', body:'When the gap (12-day minus 26-day EMA) rises above its 9-day average, momentum is picking up: "bullish". Below it is "bearish".', why:'It catches changes in momentum earlier than price crossing a long average.', watch:'In sideways markets it flips back and forth constantly.', where:['watch','Watchlist → Technicals'], related:['moving_average','rsi']});
})();
