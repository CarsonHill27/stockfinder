// journal module (v2.5) — decision journal, trade plans, pre-trade checklist,
// AI devil's advocate. See /static/sf-registry.js for the plug-in points.
'use strict';
(function(){
const ACCTS=[['real','Real'],['long_term','Long-term']];
// 'archived' = entries an older version filed under its practice (paper) account; they still load and count.
const ARCHIVED=['archived','Archived'];
const ACTS=[['buy','Buy'],['sell','Sell'],['pass','Pass'],['watch','Watch']];
const EMOS=[['calm','Calm','pos'],['confident','Confident','pos'],['bored','Bored','mutc'],['fomo','FOMO','neg'],['fear','Fear','neg'],['greed','Greed','neg'],['revenge','Revenge','neg']];
const EMO=Object.fromEntries(EMOS.map(e=>[e[0],e]));
const QUAD={deserved_success:['Deserved success','pos'],bad_break:['Bad break','blu'],dumb_luck:['Dumb luck','amb'],poetic_justice:['Poetic justice','neg']};
const HOT=new Set(['fomo','fear','greed','revenge']);
const J = window.SFJ = { f:{status:'',account:''}, ck:null, ctx:null, stats:null, bear:null, editId:null, entries:[] };
const TABS=[['decisions','Decisions','journal'],['analytics','Trade analytics','perf'],['weekly','Weekly review','clock']];

// --------------------------------------------------------------- helpers ---
const acctLbl=a=>([...ACCTS,ARCHIVED].find(x=>x[0]===a)||[a,a||'—'])[1];
const actLbl=a=>(ACTS.find(x=>x[0]===a)||[a,a||'—'])[1];
const n2=v=>(v==null||v==='')?null:(isFinite(+v)?+v:null);
const fmtD=ts=>{ try{ return new Date(ts).toLocaleDateString(undefined,{month:'short',day:'numeric'}); }catch{ return '—'; } };
const fmtDY=ts=>{ try{ return new Date(ts).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'}); }catch{ return '—'; } };
const vsTxt=v=>v==null?'—':sgn(v,1)+'%';
const md=s=>mdLite(String(s||'').replace(/(^|[\s(])_([^_\n]+?)_(?=$|[\s.,)])/gm,'$1*$2*'));
function rr(e,t,s){ e=n2(e); t=n2(t); s=n2(s); if(!e||t==null||s==null) return null; const rw=t-e, rk=e-s;
  if(!rw||!rk||(rw>0)!==(rk>0)) return null; return Math.abs(rw)/Math.abs(rk); }
const rrChip=v=>v==null?'<span class="mutc">—</span>':`<span class="${v>=2?'pos':v>=1?'amb':'neg'} num">${v.toFixed(1)}:1</span>`;
const emoChip=e=>{ const m=EMO[e]; return m?`<span class="jemo-chip" data-t="${m[2]}">${m[1]}</span>`:'<span class="mutc">—</span>'; };
function statusChip(e){
  if(e.status==='reviewed'){ const q=QUAD[e.outcome?.quadrant]; return q?`<span class="jq-chip" data-t="${q[1]}">${q[0]}</span>`:'<span class="chip">reviewed</span>'; }
  return `<span style="display:inline-flex;flex-wrap:wrap;gap:3px;justify-content:flex-start">${e.due?'<span class="chip amb">review due</span>':''}<span class="chip">${esc(e.status)}</span></span>`;
}
SF.icons.journal='<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/>';
SF.icons.bear='<path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0Z"/>';
function icons(){}   // icons now registered via SF.icons (merged before the nav renders)
async function checklist(){ if(!J.ck){ const d=await api('/api/journal/checklist'); J.ck=d.items||[]; } return J.ck; }

// ------------------------------------------------------------------ page ---
const demoNote='<div class="infobox" style="margin-bottom:14px">Demo journal: sample entries so the pages have something to show. They\'re wiped automatically once the app runs on live data.</div>';
function tabs(){ const on=store.get('journalTab','decisions');
  return `<div class="segs" id="jTabs" style="margin-bottom:14px;flex-wrap:wrap">${TABS.map(([id,l,i])=>`<button class="seg ${id===on?'on':''}" onclick="SFJ.tab('${id}')">${ic(i,13)} ${l}</button>`).join('')}</div>`; }
J.tab=id=>{ store.set('journalTab',id); render(); };
async function render(){
  icons();
  const tab=store.get('journalTab','decisions');
  if(tab==='analytics'||tab==='weekly'){
    V().innerHTML=tabs()+'<div id="jDemo"></div><div id="jPane"></div>';
    api('/api/journal/stats').then(s=>{ J.stats=s; const x=$('#jDemo'); if(x && s.demo) x.innerHTML=demoNote; }).catch(()=>{});
    return SFTrades[tab]($('#jPane')); }
  if(!SWR.m.has('/api/journal/entries')) loading('opening your journal…');
  let ent, st;
  try{ [ent, st]=await Promise.all([api('/api/journal/entries'), api('/api/journal/stats')]); }
  catch(e){ if(STATE.view==='journal') V().innerHTML=`<div class="panel"><div class="note">Couldn't load the journal: ${esc(e.message)}</div></div>`; return; }
  if(STATE.view!=='journal') return;
  J.entries=ent.entries||[]; J.stats=st; draw(ent, st);
}
function draw(ent, st){
  const all=ent.entries||[], due=ent.due||[];
  const rows=all.filter(e=>(!J.f.status || (J.f.status==='due'?e.due:e.status===J.f.status)) && (!J.f.account || e.account===J.f.account));
  STATE.ctx=[...new Set(rows.map(e=>e.ticker))];
  const bs=st.by_status||{};
  const tbl = rows.length ? rows.map(e=>{ const o=e.outcome||{}, r=e.reward_risk;
    return `<tr class="click" onclick="SFJ.open(${e.id})">
      <td><b class="tk">${esc(e.ticker)}</b><div class="mutc jsm" title="${esc(new Date(e.created_at).toLocaleString())}">${fmtD(e.created_at)}</div></td>
      <td><span class="jact" data-a="${esc(e.action)}">${actLbl(e.action)}</span><div class="mutc jsm">${acctLbl(e.account)}</div></td>
      <td class="num">${e.entry!=null?money(e.entry):'<span class="mutc">—</span>'}<div class="mutc jsm">${e.target!=null||e.stop!=null?`${e.target!=null?money(e.target):'—'} / ${e.stop!=null?money(e.stop):'—'}`:'no exits'}</div></td>
      <td>${rrChip(r)}</td>
      <td>${emoChip(e.emotion)}</td>
      <td class="num">${e.checklist_score.checked}/${e.checklist_score.total}</td>
      <td class="num"><span class="${e.process.good?'pos':'amb'}">${e.process.score}</span></td>
      <td class="num ${cls(o.decision_vs_spy_pct)}">${o.decision_vs_spy_pct!=null?vsTxt(o.decision_vs_spy_pct):'<span class="mutc">·</span>'}</td>
      <td style="white-space:normal;min-width:96px">${statusChip(e)}</td></tr>`; }).join('')
    : `<tr><td colspan="9" class="empty">${all.length?'Nothing matches these filters.':'No entries yet. Before your next buy, write a trade plan. It takes two minutes and it\'s the cheapest edge there is.'}
        ${all.length?'':`<div style="margin-top:12px"><button class="primary sm" onclick="SFJ.plan()">${ic('plus',12)} New trade plan</button></div>`}</td></tr>`;
  const seg=(k,opts)=>`<div class="segs sm">${opts.map(([v,l])=>`<button class="seg ${J.f[k]===v?'on':''}" onclick="SFJ.filter('${k}','${v}')">${l}</button>`).join('')}</div>`;
  V().innerHTML=`
    ${tabs()}${st.demo?demoNote:''}
    <div class="stats six">
      ${stat(`Entries${Q('trading_journal')}`, st.count||0, '', `${bs.open||0} open · ${bs.closed||0} closed · ${bs.reviewed||0} reviewed`)}
      ${stat('Due for review', st.due||0, st.due?'amb':'', st.due?'grade them while they\'re fresh':'nothing waiting')}
      ${stat(`Hit rate${Q('hit_rate_journal')}`, st.hit_rate==null?'—':st.hit_rate+'%', st.hit_rate==null?'':st.hit_rate>=50?'pos':'neg', `${st.graded||0} graded decision${st.graded===1?'':'s'}`)}
      ${stat(`Avg vs SPY${Q('benchmark')}`, st.avg_vs_spy==null?'—':sgn(st.avg_vs_spy,1)+' pts', cls(st.avg_vs_spy), st.avg_return==null?'per decision':`raw return ${pct1(st.avg_return)}`)}
      ${stat('Plan followed', st.plan_followed_rate==null?'—':st.plan_followed_rate+'%', st.plan_followed_rate==null?'':st.plan_followed_rate>=80?'pos':'amb', 'stops respected')}
      ${stat(`Process score${Q('process_vs_outcome')}`, st.avg_process==null?'—':Math.round(st.avg_process), st.avg_process==null?'':st.avg_process>=60?'pos':'amb', st.avg_checklist==null?'avg of 100':`checklist avg ${Number(st.avg_checklist).toFixed(1)}/${st.checklist_total}`)}
    </div>
    <div class="grid g-dash">
      <div class="grid" style="align-content:start">
        ${due.length?`<div class="panel">${ph('alerts','Due for review', `${due.length} decision${due.length===1?'':'s'} past the review date`)}
          <table><tbody>${due.map(e=>`<tr><td><b class="tk">${esc(e.ticker)}</b> <span class="jact" data-a="${esc(e.action)}">${actLbl(e.action)}</span></td>
            <td class="mutc">${acctLbl(e.account)} · planned ${fmtD(e.created_at)}${e.closed_at?' · closed '+fmtD(e.closed_at):''}</td>
            <td class="wrap mutc jsm">${esc((e.thesis||'').slice(0,90))}${(e.thesis||'').length>90?'…':''}</td>
            <td style="text-align:right"><button class="sm primary" onclick="SFJ.open(${e.id},'review')">Review</button></td></tr>`).join('')}</tbody></table></div>`:''}
        <div class="panel">${ph('journal','Decisions', rows.length!==all.length?`${rows.length} of ${all.length}`:'', `<button class="sm primary" onclick="SFJ.plan()">${ic('plus',12)} New trade plan</button>`)}
          <div class="toolbar">${seg('status',[['','All'],['open','Open'],['closed','Closed'],['due','Due'],['reviewed','Reviewed']])}
            ${seg('account',[['','All accounts'],...ACCTS,...(all.some(e=>e.account==='archived')?[ARCHIVED]:[])])}</div>
          <div class="scroll" style="max-height:620px"><table class="jtab"><thead><tr><th>Ticker</th><th>Action</th><th>Entry · target / stop</th><th>${T('reward_risk_ratio','R:R')}</th><th>Emotion</th><th>${T('pre_trade_checklist','Checklist')}</th><th>Process</th><th>vs SPY</th><th>Status</th></tr></thead><tbody>${tbl}</tbody></table></div>
          <div class="footnote">vs SPY is signed by the decision: a <b>pass</b> or <b>sell</b> scores well when the stock then lagged the S&P 500. Process is judged only on what you knew at the time: checklist, written plan, emotion and size.</div></div>
      </div>
      <div class="grid" style="align-content:start">
        <div class="panel">${ph('target',`Process vs outcome${Q('process_vs_outcome')}`, 'reviewed decisions')}${quad(st)}</div>
        <div class="panel">${ph('sparkles','What your journal says')}${insights(st)}</div>
      </div>
    </div>
    <div class="disclaimer"><b>Not financial advice.</b> The journal grades your own decisions against the S&P 500 so you can see your habits. Small samples mislead. A handful of reviews is an anecdote, not a pattern.</div>`;
}
function quad(st){
  const q=st.quadrants||{}, cell=k=>{ const d=q[k]||{n:0,tickers:[]}, [lab,t]=QUAD[k];
    return `<div class="jq-cell" data-t="${t}"><div class="lab">${lab}</div><div class="n num">${d.n}</div>
      <div class="chips">${(d.tickers||[]).slice(0,6).map(x=>`<span class="chip">${esc(x)}</span>`).join('')}</div>
      <div class="note2">${esc(d.note||'')}</div></div>`; };
  const empty=!(st.graded>0);
  return `<div class="jq"><span></span><span class="ax">Good outcome</span><span class="ax">Bad outcome</span>
    <span class="ax side">Good process</span>${cell('deserved_success')}${cell('bad_break')}
    <span class="ax side">Bad process</span>${cell('dumb_luck')}${cell('poetic_justice')}</div>
    <div class="footnote">${empty?'Fills in as you review decisions. ':''}Good process = score ≥ 60 (checklist, written plan, calm, sized within your rules). Good outcome = beat SPY over the same period.</div>`;
}
function bars(obj, label){
  const ks=Object.keys(obj||{}); if(!ks.length) return '';
  const mx=Math.max(1,...ks.map(k=>Math.abs(obj[k].avg_vs_spy||0)));
  return `<table class="jbars"><tbody>${ks.map(k=>{ const b=obj[k], v=b.avg_vs_spy, w=v==null?0:Math.abs(v)/mx*50;
    return `<tr><td>${label(k)}</td><td class="mutc num">n=${b.n}</td>
      <td style="width:46%"><div class="jbar"><i class="${v<0?'neg':'pos'}" style="${v<0?`right:50%`:`left:50%`};width:${w}%"></i></div></td>
      <td class="num ${cls(v)}" style="text-align:right">${vsTxt(v)}</td></tr>`; }).join('')}</tbody></table>`;
}
function insights(st){
  const lines=(st.insights||[]).map(x=>`<div class="jins"><span class="${esc(x.tone||'')}">${ic(x.tone==='pos'?'check':x.tone==='neg'?'flag':'help',13)}</span><span>${esc(x.text)}</span></div>`).join('');
  const emo=bars(st.by_emotion, k=>emoChip(k)), conf=bars(st.by_confidence, k=>`<span class="mutc">Confidence</span> ${'●'.repeat(+k)}<span class="dimc">${'●'.repeat(5-k)}</span>`),
        ck=bars(st.by_checklist, k=>({low:'Checklist < 50%',mid:'Checklist 50–79%',high:'Checklist ≥ 80%'})[k]);
  if(!lines && !emo) return `<div class="pad mutc">Review a few decisions and patterns show up here, e.g. how your ${T('fomo','FOMO')} trades did vs the calm ones.</div>`;
  return `${lines?`<div class="pad" style="padding-bottom:6px">${lines}</div>`:''}
    ${emo?`<div class="subhead">By emotion</div>${emo}`:''}${conf?`<div class="subhead">By confidence</div>${conf}`:''}${ck?`<div class="subhead">By ${T('pre_trade_checklist','checklist')}</div>${ck}`:''}
    <div class="footnote">Average return vs SPY per decision, from your reviewed entries.</div>`;
}
J.filter=(k,v)=>{ J.f[k]=v; render(); };

// ------------------------------------------------------- trade plan modal ---
J.plan = async function(tk, entry){
  icons();
  const items=await checklist().catch(()=>[]);
  J.ck=items; J.bear=null; J.ctx=null; J.editId=entry?entry.id:null;
  const e=entry||{account:'real', action:'buy', confidence:3, checklist:{}};
  J.form={account:e.account||'real', action:e.action||'buy', confidence:e.confidence||null, emotion:e.emotion||null, setup_tags:[...(e.setup_tags||[])]};
  if(!J.stats) api('/api/journal/stats').then(s=>{ J.stats=s; }).catch(()=>{});
  const segs=(k,opts)=>`<div class="segs" data-k="${k}">${opts.map(([v,l])=>`<button type="button" class="seg ${String(J.form[k])===String(v)?'on':''}" data-v="${v}">${l}</button>`).join('')}</div>`;
  const val=k=>e[k]==null?'':esc(e[k]);
  openModal(`<div class="jplan">`+ph('journal', entry?`Edit plan · ${esc(e.ticker)}`:'New trade plan', 'write it down before money moves', '<button class="sm" type="button" onclick="closeModal()">✕</button>')+`
    <form class="pad" id="jpForm" onsubmit="return SFJ.save(event)" autocomplete="off">
      <div class="jp-cols"><div class="jp-left">
        <div class="jp-top"><label class="f">Ticker<input id="jpT" required spellcheck="false" placeholder="NVDA" value="${esc(e.ticker||tk||'')}" style="width:110px"></label>
          <label class="f">Account${segs('account',e.account==='archived'?[...ACCTS,ARCHIVED]:ACCTS)}</label><label class="f">Action${segs('action',ACTS)}</label></div>
        <div id="jpCtx" class="jp-ctx mutc">${(e.ticker||tk)?'<span class="loader sm"></span> reading the latest scan…':'Type a ticker to pull its price, signal and earnings date.'}</div>
        <label class="f"><span>${T('thesis','Thesis')}: why am I doing this?</span><textarea id="jpThesis" maxlength="2000" placeholder="In one or two sentences, in my own words. Not 'it's trending'.">${val('thesis')}</textarea></label>
        <label class="f"><span>Catalyst: what should move it, and when?</span><input id="jpCat" maxlength="500" placeholder="e.g. earnings on the 24th, product launch, index inclusion" value="${val('catalyst')}"></label>
        <label class="f"><span>${T('invalidation','Invalidation')}: what would prove me wrong?</span><textarea id="jpInv" maxlength="1000" placeholder="A fact, not a price: e.g. 'data-centre revenue growth below 20%' or 'insiders start selling'.">${val('invalidation')}</textarea></label>
        <div class="jp-nums">
          <label class="f">Entry ($)<input id="jpE" type="number" step="any" min="0" value="${val('entry')}"></label>
          <label class="f">Target ($)<input id="jpTg" type="number" step="any" min="0" value="${val('target')}"></label>
          <label class="f">Stop ($)<input id="jpS" type="number" step="any" min="0" value="${val('stop')}"></label>
          <label class="f">Horizon (days)<input id="jpH" type="number" step="1" min="1" value="${val('horizon_days')}" placeholder="30"></label>
          <label class="f">Size ($)<input id="jpZ" type="number" step="any" min="0" value="${val('size_usd')}"></label></div>
        <div id="jpMath" class="jp-math"></div>
        <div id="jpOdds"></div>
        <label class="f"><span>${T('setup_tag','Setup')}: what kind of trade is this?</span></label><div id="jpTags" style="margin-top:-4px"></div>
        <div class="jp-row"><label class="f">Confidence${segs('confidence',[[1,'1'],[2,'2'],[3,'3'],[4,'4'],[5,'5']])}</label>
          <label class="f"><span>How do I feel right now? ${Q('fomo')}</span><div class="jemo" data-k="emotion">${EMOS.map(([v,l,t])=>`<button type="button" data-v="${v}" data-t="${t}" class="${J.form.emotion===v?'on':''}">${l}</button>`).join('')}</div></label></div>
        <div id="jpWarn"></div>
      </div>
      <div class="jp-right">
        <div class="jp-ckh"><b>${T('pre_trade_checklist','Pre-trade checklist')}</b><span class="spacer"></span><span id="jpScore" class="num"></span></div>
        <div class="jp-bar"><span class="scorebar" style="width:100%"><i id="jpBar" style="width:0%"></i></span></div>
        <div class="jp-ck">${items.map(c=>`<label class="chk"><input type="checkbox" data-ck="${esc(c.id)}" ${e.checklist&&e.checklist[c.id]?'checked':''}>
          <span><span class="ckl">${esc(c.label)}</span><small>${esc(c.help||'')}</small><span class="jhint" data-h="${esc(c.id)}"></span></span></label>`).join('')}</div>
        <div class="jp-bearh"><button type="button" class="sm" id="jpBearBtn" onclick="SFJ.askBear()">${ic('bear',13)} Ask the bear</button>
          <span class="mutc jsm">${T('devils_advocate','Devil\'s advocate')}: the strongest case <i>against</i></span></div>
        <div id="jpBear">${e.ai_bear_case?`<div class="panel md jbear">${md(e.ai_bear_case)}</div>`:''}</div>
      </div></div>
      <div class="jp-foot"><span class="mutc jsm">Saving snapshots today's signal, score and price so you can compare later.</span><span class="spacer"></span>
        <button type="button" class="ghost" onclick="closeModal()">Cancel</button><button type="submit" class="primary" id="jpSave">${ic('check',13)} ${entry?'Save changes':'Save plan'}</button></div>
    </form></div>`);
  if(e.ai_bear_case) J.bear=e.ai_bear_case;
  const f=$('#jpForm');
  SFTrades.picker($('#jpTags'),'setup',J.form.setup_tags);
  $$('.segs[data-k]',f).forEach(g=>g.querySelectorAll('.seg').forEach(b=>b.onclick=()=>{ J.form[g.dataset.k]=g.dataset.k==='confidence'?+b.dataset.v:b.dataset.v;
    g.querySelectorAll('.seg').forEach(x=>x.classList.toggle('on',x===b)); upd(); }));
  $$('.jemo button',f).forEach(b=>b.onclick=()=>{ const on=J.form.emotion===b.dataset.v; J.form.emotion=on?null:b.dataset.v;
    $$('.jemo button',f).forEach(x=>x.classList.toggle('on', !on && x===b)); upd(); });
  $$('input,textarea',f).forEach(i=>i.addEventListener('input',upd));
  const t=$('#jpT'); let tt=null;
  t.addEventListener('input',()=>{ const v=t.value.toUpperCase().replace(/[^A-Z0-9.\-]/g,''); if(v!==t.value) t.value=v; clearTimeout(tt); tt=setTimeout(()=>loadCtx(t.value, !entry),450); });
  if(t.value) loadCtx(t.value, !entry); else t.focus();
  upd();
};
async function loadCtx(tk, prefill){
  tk=(tk||'').trim().toUpperCase(); const box=$('#jpCtx'); if(!box) return;
  if(!tk){ J.ctx=null; box.textContent='Type a ticker to pull its price, signal and earnings date.'; upd(); return; }
  let d; try{ d=await api('/api/journal/checklist?ticker='+encodeURIComponent(tk)); }catch(e){ box.textContent=e.message; return; }
  if(($('#jpT')?.value||'').toUpperCase()!==tk) return;
  const c=d.context||{}; J.ctx=c;
  if(prefill && c.price && !$('#jpE').value){ $('#jpE').value=c.price; }
  const bits=[];
  if(c.price!=null) bits.push(`<b class="num">${money(c.price)}</b> <span class="${cls(c.day_change_pct)}">${pct1(c.day_change_pct)} today</span>`);
  if(c.rating) bits.push(`<span class="rating ${ratingClass(c.rating)}">${esc(c.rating)}</span> <span class="num">${Math.round(c.score)}</span>`);
  else bits.push('not in the latest scan');
  if(c.quality_score!=null) bits.push(`Quality <b class="num ${c.quality_score>=60?'pos':c.quality_score>=40?'amb':'neg'}">${Math.round(c.quality_score)}</b>`);
  if(c.days_to_earnings!=null && c.days_to_earnings>-1) bits.push(`<span class="${c.days_to_earnings<=14?'amb':''}">earnings in ${Math.max(0,Math.round(c.days_to_earnings))}d</span>`);
  if(c.is_degen) bits.push('<span class="amb">degen play</span>');
  const prev=(c.entries||[]).filter(x=>x.id!==J.editId);
  if(prev.length) bits.push(`<a href="#" onclick="SFJ.openFromModal(${prev[0].id});return false">${prev.length} earlier entr${prev.length===1?'y':'ies'}</a>`);
  box.innerHTML=bits.join('<span class="dot2s">·</span>');
  upd();
}
function upd(){
  const f=$('#jpForm'); if(!f) return;
  const e=n2($('#jpE').value), t=n2($('#jpTg').value), s=n2($('#jpS').value), z=n2($('#jpZ').value), c=J.ctx||{}, risk=c.risk||{};
  const r=rr(e,t,s), bits=[];
  bits.push(`<span class="jm"><span class="mutc">${T('reward_risk_ratio','Reward : risk')}</span> ${rrChip(r)}</span>`);
  if(r!=null) bits.push(`<span class="jm"><span class="mutc">${T('breakeven_win_rate','break-even win rate')}</span> <b class="num">${Math.round(100/(1+r))}%</b></span>`);
  if(e&&t) bits.push(`<span class="jm"><span class="mutc">to target</span> <b class="${cls(t-e)} num">${pct1((t/e-1)*100)}</b></span>`);
  if(e&&s) bits.push(`<span class="jm"><span class="mutc">to stop</span> <b class="${cls(s-e)} num">${pct1((s/e-1)*100)}</b></span>`);
  let within=null;
  if(e&&s&&z){ const rk=z/e*Math.abs(e-s), acct=risk.account_size;
    if(acct){ const rp=rk/acct*100, pp=z/acct*100; within=rp<=risk.risk_per_trade_pct*1.0001 && (!risk.max_position_pct || pp<=risk.max_position_pct*1.0001);
      bits.push(`<span class="jm"><span class="mutc">at risk</span> <b class="num ${within?'pos':'neg'}">${money(rk)}</b> <span class="mutc">= ${rp.toFixed(2)}% of account</span></span>`); }
    else bits.push(`<span class="jm"><span class="mutc">at risk</span> <b class="num">${money(rk)}</b> <span class="mutc">· set your account size to check vs your ${risk.risk_per_trade_pct||1}% rule</span></span>`); }
  if(r!=null && r<1) bits.push('<span class="jm neg">risking more than you hope to make</span>');
  else if(e&&t&&s&&r==null) bits.push('<span class="jm neg">stop and target are on the same side of entry</span>');
  $('#jpMath').innerHTML=bits.join('');
  SFTrades.plan({ticker:($('#jpT').value||'').trim().toUpperCase(), action:J.form.action, entry:e, target:t, stop:s, horizon:n2($('#jpH').value)});
  // checklist score + hints
  const boxes=$$('[data-ck]',f), n=boxes.filter(b=>b.checked).length, tot=boxes.length||1;
  $('#jpScore').innerHTML=`<span class="${n>=tot*0.8?'pos':n>=tot*0.5?'amb':'neg'}">${n}/${tot}</span>`; $('#jpBar').style.width=(n/tot*100)+'%';
  const hint=(id,txt,tone)=>{ const h=$(`.jhint[data-h="${id}"]`,f); if(h) h.innerHTML=txt?`<span class="${tone||'mutc'}">${txt}</span>`:''; };
  hint('not_chasing', c.day_change_pct!=null?(c.chasing?`Up ${c.day_change_pct.toFixed(1)}% today. That\'s chasing`:`Today: ${pct1(c.day_change_pct)}`):'', c.chasing?'neg':'pos');
  hint('earnings_checked', J.ctx?(c.days_to_earnings!=null&&c.days_to_earnings>-1?`Reports in ${Math.max(0,Math.round(c.days_to_earnings))} days`:'No earnings date on file. Look it up'):'', c.days_to_earnings!=null&&c.days_to_earnings<=14?'amb':'mutc');
  hint('quality_checked', c.quality_score!=null?`Quality score ${Math.round(c.quality_score)}/100`:(J.ctx?'No quality score in the latest scan':''), c.quality_score!=null&&c.quality_score<40?'neg':'mutc');
  hint('has_exit', (t&&s)?'Stop and target filled in':'Fill in the stop and target', (t&&s)?'pos':'amb');
  hint('size_ok', within===true?'Within your rules':within===false?'Over your risk rules':'', within===false?'neg':'pos');
  hint('read_bear', J.bear?'Bear case is below':'', 'pos');
  // nudges — never blocking
  const w=[]; const emo=J.form.emotion, act=J.form.action;
  if(HOT.has(emo) && (act==='buy'||act==='sell')){ const b=(J.stats?.by_emotion||{})[emo];
    w.push(`${EMO[emo][1]} is a hot emotion. ${b&&b.n?`Your journal: ${EMO[emo][1]} decisions n=${b.n}, ${vsTxt(b.avg_vs_spy)} vs SPY. `:''}Consider sleeping on it, or halving the size.`); }
  if(act==='buy' && c.chasing) w.push(`It's up ${c.day_change_pct.toFixed(1)}% today. Buying the green candle is the classic retail mistake.`);
  if(act==='buy' && (!t||!s)) w.push('No exit plan yet. Decide the stop and target now, while you\'re calm.');
  $('#jpWarn').innerHTML=w.length?`<div class="warnbox">${w.map(esc).join('<br>')}</div>`:'';
}
J.askBear = async function(tkArg, boxSel){
  const inModal=!boxSel, tk=(tkArg||$('#jpT')?.value||'').trim().toUpperCase();
  const box=$(boxSel||'#jpBear'); if(!box) return;
  if(!tk){ toast('Type a ticker first'); return; }
  const btn=inModal?$('#jpBearBtn'):null; if(btn){ btn.disabled=true; }
  box.innerHTML='<div class="infobox jbear"><span class="loader"></span> the bear is building the case against '+esc(tk)+'…</div>';
  try{ const r=await rawApi('/api/journal/bear/'+encodeURIComponent(tk),{method:'POST'});
    if(!r.ok){ box.innerHTML=`<div class="warnbox jbear">${esc(r.error)}</div>`; }
    else { if(inModal) J.bear=r.markdown;
      box.innerHTML=`<div class="panel md jbear">${md(r.markdown)}${r.source==='ai'?`<div class="mutc jsm" style="margin-top:6px">Claude${r.model?' · '+esc(r.model):''} · ${ago(r.at)}</div>`:''}</div>`;
      if(inModal){ const c=$('[data-ck="read_bear"]'); if(c) c.closest('label').classList.add('jflash'); } }
  }catch(e){ box.innerHTML=`<div class="warnbox jbear">${esc(e.message)}</div>`; }
  if(btn) btn.disabled=false;
  upd();
};
J.save = async function(ev){
  ev.preventDefault();
  const tk=($('#jpT').value||'').trim().toUpperCase(); if(!tk){ toast('Type a ticker first'); $('#jpT').focus(); return false; }
  const body={ticker:tk, account:J.form.account, action:J.form.action, thesis:$('#jpThesis').value.trim(), catalyst:$('#jpCat').value.trim(),
    invalidation:$('#jpInv').value.trim(), entry:$('#jpE').value, target:$('#jpTg').value, stop:$('#jpS').value, horizon_days:$('#jpH').value,
    size_usd:$('#jpZ').value, confidence:J.form.confidence, emotion:J.form.emotion, setup_tags:J.form.setup_tags,
    checklist:Object.fromEntries($$('[data-ck]').map(b=>[b.dataset.ck,b.checked]))};
  if(J.bear) body.ai_bear_case=J.bear;
  const b=$('#jpSave'); b.disabled=true;
  try{ const r=await post(J.editId?'/api/journal/entries/'+J.editId:'/api/journal/entries', body);
    closeModal(); toast(J.editId?'Plan updated':`Plan saved for ${tk}. Review due ${fmtD(r.entry.review_at)}`, 4200);
    afterChange(tk);
  }catch(e){ toast('Couldn\'t save: '+e.message, 5000); b.disabled=false; }
  return false;
};
function afterChange(tk){
  J.stats=null;
  if(STATE.view==='journal') render();
  if(STATE.drawerTk && (!tk || STATE.drawerTk===tk) && $('#jdList')) drawerList(STATE.drawerTk);
}

// --------------------------------------------------------- entry modal ---
J.openFromModal=id=>J.open(id);
J.open = async function(id, mode){
  icons();
  let e; try{ e=(await rawApi('/api/journal/entries/'+id)).entry; }catch(err){ toast(err.message); return; }
  J.cur=e;
  const o=e.outcome||{}, s=e.signal_snapshot||{}, q=QUAD[o.quadrant];
  const box=(l,v,c='')=>`<div class="mbox"><div class="l">${l}</div><div class="n ${c}">${v}</div></div>`;
  const txt=(l,v)=>v?`<div class="jtxt"><div class="l">${l}</div><div>${esc(v)}</div></div>`:'';
  const graded=e.status==='reviewed' && o.graded_at;
  openModal(`<div class="jplan jentry">`+ph('journal', `${esc(e.ticker)} · ${actLbl(e.action)}`, `${acctLbl(e.account)} · ${fmtDY(e.created_at)}`, statusChip(e)+'<button class="sm" type="button" onclick="closeModal()">✕</button>')+`
    <div class="pad">
      <div class="mgrid jgrid">
        ${box('Entry', e.entry!=null?money(e.entry):'—')}${box('Target', e.target!=null?money(e.target):'—')}${box('Stop', e.stop!=null?money(e.stop):'—')}${box(T('reward_risk_ratio','R:R'), rrChip(e.reward_risk))}
        ${box('Size', e.size_usd!=null?money(e.size_usd):'—')}${box('Horizon', e.horizon_days?e.horizon_days+'d':'—')}${box('Confidence', e.confidence?e.confidence+'/5':'—')}${box('Emotion', emoChip(e.emotion))}
        ${box(T('pre_trade_checklist','Checklist'), `${e.checklist_score.checked}/${e.checklist_score.total}`, e.checklist_score.pct>=80?'pos':e.checklist_score.pct>=50?'amb':'neg')}
        ${box(T('process_vs_outcome','Process'), e.process.score, e.process.good?'pos':'amb')}
        ${box('Signal then', s.rating?`<span class="rating ${ratingClass(s.rating)}">${esc(s.rating)}</span> ${s.score!=null?Math.round(s.score):''}`:'<span class="mutc">not scanned</span>')}
        ${box('Quality then', s.quality_score!=null?Math.round(s.quality_score):'—')}
      </div>
      ${e.process.notes.length?`<div class="mutc jsm" style="margin-top:8px">Process notes: ${e.process.notes.map(esc).join(' · ')}</div>`:''}
      <div id="jeTags" class="tl-tags" style="margin-top:8px"></div>
      ${txt('Thesis',e.thesis)}${txt('Catalyst',e.catalyst)}${txt('What would prove me wrong',e.invalidation)}
      ${graded?`<div class="jgrade" data-t="${q?q[1]:''}">
        <div class="jg-h">${q?`<b>${q[0]}</b> <span class="mutc">— ${esc(o.quadrant_note||'')}</span>`:'<b>Graded</b>'}</div>
        <div class="mgrid jgrid">${box(o.end_kind==='exit'?'Return to exit':'Return so far', pct1(o.return_pct), cls(o.return_pct))}${box('S&P 500 same period', pct1(o.spy_return_pct), cls(o.spy_return_pct))}
          ${box('Decision vs SPY', vsTxt(o.decision_vs_spy_pct), cls(o.decision_vs_spy_pct))}${box('Hit first', o.hit_first?({target:'Target',stop:'Stop',neither:'Neither'})[o.hit_first]:'—', o.hit_first==='target'?'pos':o.hit_first==='stop'?'neg':'')}</div>
        <div class="mutc jsm" style="margin-top:8px">${esc(o.hit_note||'')} ${o.plan_followed!=null?`Plan followed: <b class="${o.plan_followed?'pos':'neg'}">${o.plan_followed?'yes':'no'}</b>${o.plan_note?' ('+esc(o.plan_note)+')':''}.`:''} ${o.days!=null?`Over ${o.days} days.`:''}</div>
        ${e.lesson?`<div class="jtxt"><div class="l">Lesson</div><div>${esc(e.lesson)}</div></div>`:''}</div>`
      : (e.status==='closed'?`<div class="infobox" style="margin-top:12px">Closed at <b>${money(e.exit_price)}</b> on ${fmtD(e.closed_at)} (${pct1(e.entry?(e.exit_price/e.entry-1)*100:null)}). Review it now while you still remember why you sold.</div>`:'')}
      ${e.ai_bear_case?`<details class="jdet"><summary>${ic('bear',13)} Bear case you read</summary><div class="md">${md(e.ai_bear_case)}</div></details>`:''}
      <div id="jeAct"></div>
    </div></div>`);
  actions(e, mode);
  SFTrades.tags().then(()=>{ const x=$('#jeTags'); if(x && J.cur===e) x.innerHTML=(e.setup_tags||[]).map(t=>`<span class="chip">${esc(SFTrades.name('setup',t))}</span>`).join('')+(e.mistake_tags||[]).map(t=>`<span class="chip amb">${esc(SFTrades.name('mistake',t))}</span>`).join(''); }).catch(()=>{});
};
function actions(e, mode){
  const a=$('#jeAct'); if(!a) return;
  const canClose=e.status==='open' && (e.action==='buy'||e.action==='sell');
  if(mode==='review'){
    a.innerHTML=`<form class="jform" onsubmit="return SFJ.review(event,${e.id})">
      <div class="jf-h">${ic('check',13)} Review this decision ${e.status==='open'?'<span class="mutc jsm">— still open, so it\'s graded at today\'s price</span>':''}</div>
      <label class="f">Lesson: what would you do the same or differently?<textarea id="jeL" maxlength="2000" placeholder="Be specific. 'Bought a green candle because a thread said so' beats 'be careful'.">${esc(e.lesson||'')}</textarea></label>
      <div><span class="mutc jsm">${T('mistake_cost','Mistakes')}: tag any that apply. Some are also spotted from the numbers.</span><div id="jeMis" style="margin-top:6px"></div></div>
      <div style="display:flex;gap:10px;align-items:center;margin-top:8px;flex-wrap:wrap"><span class="mutc jsm">Did you follow your plan?</span>
        <div class="segs sm" id="jePF">${[['','Let the data decide'],['true','Yes'],['false','No']].map(([v,l])=>`<button type="button" class="seg ${v===''?'on':''}" data-v="${v}">${l}</button>`).join('')}</div>
        <span class="spacer"></span><button type="button" class="ghost sm" onclick="SFJ.open(${e.id})">Cancel</button><button class="primary sm" type="submit">Grade it</button></div></form>`;
    $$('#jePF .seg').forEach(b=>b.onclick=()=>$$('#jePF .seg').forEach(x=>x.classList.toggle('on',x===b)));
    J.mis=[...(e.mistake_tags||[])]; SFTrades.picker($('#jeMis'),'mistake',J.mis);
    $('#jeL').focus(); return;
  }
  if(mode==='close'){
    a.innerHTML=`<form class="jform" onsubmit="return SFJ.close(event,${e.id})"><div class="jf-h">${ic('portfolio',13)} Close position</div>
      <div style="display:flex;gap:10px;align-items:end;flex-wrap:wrap"><label class="f">Exit price ($)<input id="jeX" type="number" step="any" min="0" placeholder="current price" style="width:150px"></label>
      <span class="mutc jsm" style="padding-bottom:8px">Leave blank to use the current price.</span><span class="spacer"></span>
      <button type="button" class="ghost sm" onclick="SFJ.open(${e.id})">Cancel</button><button class="primary sm" type="submit">Close</button></div></form>`;
    $('#jeX').focus(); return;
  }
  if(mode==='delete'){
    a.innerHTML=`<div class="jform jdel"><span>Delete this ${esc(e.ticker)} entry for good? Your stats lose it too.</span><span class="spacer"></span>
      <button class="ghost sm" onclick="SFJ.open(${e.id})">Keep it</button><button class="dangerfill sm" onclick="SFJ.del(${e.id})">Delete</button></div>`; return;
  }
  a.innerHTML=`<div class="jp-foot">
    <button class="sm danger" onclick="SFJ.mode('delete')">Delete…</button><span class="spacer"></span>
    ${e.status!=='reviewed'?`<button class="sm" onclick="SFJ.edit()">Edit plan</button>`:''}
    ${e.action==='buy'&&e.entry!=null?`<button class="sm" onclick="SFTrades.replay(${e.id})">Replay</button>`:''}
    ${canClose?`<button class="sm" onclick="SFJ.mode('close')">Close position…</button>`:''}
    <button class="sm ${e.due||e.status==='closed'?'primary':''}" onclick="SFJ.mode('review')">${e.status==='reviewed'?'Re-grade':'Review now'}</button>
    <button class="sm" onclick="closeModal();openTicker(${JSON.stringify(e.ticker).replace(/"/g,'&quot;')})">Open ${esc(e.ticker)}</button></div>`;
}
J.mode=m=>actions(J.cur, m);
J.edit=()=>J.plan(J.cur.ticker, J.cur);
J.review = async function(ev, id){
  ev.preventDefault();
  const pf=($$('#jePF .seg.on')[0]||{}).dataset?.v;
  try{ if(JSON.stringify(J.mis)!==JSON.stringify(J.cur?.mistake_tags||[])) await post('/api/journal/entries/'+id, {mistake_tags:J.mis});
    const r=await post(`/api/journal/entries/${id}/review`, {lesson:$('#jeL').value.trim(), plan_followed:pf===''?null:pf==='true'});
    const g=r.grades||{}; toast(g.quadrant_label?`Graded: ${g.quadrant_label} · ${vsTxt(g.decision_vs_spy_pct)} vs SPY`:'Reviewed', 4500);
    afterChange(r.entry.ticker); J.open(id);
  }catch(e){ toast('Review failed: '+e.message, 5000); }
  return false;
};
J.close = async function(ev, id){
  ev.preventDefault();
  try{ const r=await post(`/api/journal/entries/${id}/close`, {exit_price:$('#jeX').value||null});
    toast(`Closed at ${money(r.entry.exit_price)}. Now review it`); afterChange(r.entry.ticker); J.open(id,'review');
  }catch(e){ toast('Close failed: '+e.message, 5000); }
  return false;
};
J.del = async function(id){
  const tk=J.cur?.ticker;
  try{ await api('/api/journal/entries/'+id,{method:'DELETE'}); closeModal(); toast('Entry deleted'); afterChange(tk); }
  catch(e){ toast('Delete failed: '+e.message, 5000); }
};

// ------------------------------------------------------------ drawer ------
async function drawerList(tk){
  const box=$('#jdList'); if(!box) return;
  let d; try{ d=await rawApi('/api/journal/entries?ticker='+encodeURIComponent(tk)); }catch{ box.innerHTML=''; return; }
  if(STATE.drawerTk!==tk || !$('#jdList')) return;
  const rows=d.entries||[];
  box.innerHTML=rows.length?`<table class="jdtab"><tbody>${rows.slice(0,6).map(e=>{ const o=e.outcome||{};
    return `<tr class="click" onclick="SFJ.open(${e.id})"><td class="mutc">${fmtD(e.created_at)}</td><td><span class="jact" data-a="${esc(e.action)}">${actLbl(e.action)}</span> <span class="mutc jsm">${acctLbl(e.account)}</span></td>
      <td>${emoChip(e.emotion)}</td><td class="num ${cls(o.decision_vs_spy_pct)}">${o.decision_vs_spy_pct!=null?vsTxt(o.decision_vs_spy_pct)+' vs SPY':''}</td><td style="text-align:right">${statusChip(e)}</td></tr>`; }).join('')}</tbody></table>`
    : '<div class="mutc jsm" style="padding:4px 0">No journal entries for this ticker yet.</div>';
}
SF.drawer.push(async (tk, d, body)=>{
  icons();
  if(!body || body.querySelector('.jdraw')) return;
  const el=document.createElement('div'); el.className='jdraw';
  el.innerHTML=`<h4>${T('trading_journal','Trade journal')}</h4>
    <div style="display:flex;gap:6px;flex-wrap:wrap"><button class="sm" onclick='SFJ.plan(${esc(JSON.stringify(tk))})'>${ic('journal',13)} Plan a trade</button>
      <button class="sm" onclick='SFJ.askBear(${esc(JSON.stringify(tk))},"#jdBear")'>${ic('bear',13)} Ask the bear</button></div>
    <div id="jdBear"></div><div id="jdList"><span class="loader sm"></span></div>`;
  const slot=body.querySelector('#dmJournal'), anchor=body.querySelector('#aiBox');
  if(slot) slot.appendChild(el); else if(anchor) anchor.insertAdjacentElement('afterend', el); else body.appendChild(el);
  drawerList(tk);
});

// -------------------------------------------------------- dashboard nudge ---
(SF.after.dashboard=SF.after.dashboard||[]).push(async view=>{
  let d; try{ d=await api('/api/journal/entries?status=due'); }catch{ return; }
  const due=d.due||[]; if(!due.length || STATE.view!=='dashboard' || view.querySelector('.jdue')) return;
  icons();
  const tks=[...new Set(due.map(e=>e.ticker))];
  const el=document.createElement('div'); el.className='jdue';
  el.innerHTML=`${ic('journal',14)}<span><b>${due.length}</b> journal review${due.length===1?'':'s'} due: ${tks.slice(0,4).map(esc).join(', ')}${tks.length>4?'…':''}</span>
    <span class="spacer"></span><button class="sm" onclick="${due.length===1?`SFJ.open(${due[0].id},'review')`:`go('journal')`}">Review</button>`;
  const p=view.querySelector('#pulseBox'); if(p) p.insertAdjacentElement('afterend', el); else view.prepend(el);
});

// ------------------------------------------------------------- registry ---
SF.views.journal={icon:'journal', label:'Journal', section:'Yours', after:'portfolio', title:'Decision journal',
  sub:'Trade plans, a pre-trade checklist, the bear case, and a grade once the trade is over', live:true, render};
SF.alertKinds.journal_review={icon:'journal', tone:'amb', label:'Journal review'};
SF.cmds.push({label:'New trade plan', icon:'journal', hint:'action', run:()=>J.plan()});
SF.cmds.push({label:'Weekly trade review', icon:'journal', hint:'action', run:()=>{ store.set('journalTab','weekly'); go('journal'); }});
SF.cmds.push({label:'Open journal', icon:'journal', hint:'page', run:()=>go('journal')});
SF.prefetch.push('/api/journal/entries','/api/journal/stats');

SF.css(`
.jsm{font-size:11.5px}.jtab td,.jtab th{padding:8px 10px}.jtab .chip+.chip,.jdtab .chip+.chip{margin-left:4px}.dimc{color:var(--dim)}
.jact{font-size:10px;font-weight:700;padding:1px 6px;border-radius:4px;background:var(--chip);color:var(--mut)}
.jact[data-a=buy]{background:var(--gain-t);color:var(--green)}.jact[data-a=sell]{background:var(--loss-t);color:var(--red)}.jact[data-a=watch]{background:var(--cyan-t);color:var(--info-txt)}
.jemo-chip,.jq-chip{font-size:10.5px;padding:1px 8px;border-radius:20px;border:1px solid var(--line);background:var(--chip);color:var(--mut);white-space:nowrap}
td .jq-chip{white-space:normal;display:inline-block;line-height:1.3;text-align:center;max-width:92px}
.jemo-chip[data-t=pos],.jq-chip[data-t=pos]{color:var(--green);border-color:var(--gain-b);background:var(--gain-t)}
.jemo-chip[data-t=neg],.jq-chip[data-t=neg]{color:var(--red);border-color:var(--loss-b);background:var(--loss-t)}
.jq-chip[data-t=amb]{color:var(--amber);border-color:var(--warn-b);background:var(--warn-t)}.jq-chip[data-t=blu]{color:var(--info-txt);border-color:var(--cyan-b);background:var(--cyan-t)}
.jq{display:grid;grid-template-columns:22px minmax(0,1fr) minmax(0,1fr);gap:8px;padding:12px 16px 14px}
.jq .ax{font-size:10px;color:var(--mut);text-align:center}
.jq .ax.side{writing-mode:vertical-rl;transform:rotate(180deg);align-self:center}
.jq-cell{border:1px solid var(--line);border-radius:10px;padding:9px 11px;background:var(--bg2);min-height:104px;min-width:0}
.jq-cell .lab{font-size:12px;font-weight:600}.jq-cell .n{font-size:22px;font-weight:700;line-height:1.2}
.jq-cell .note2{font-size:11px;color:var(--mut);line-height:1.35;margin-top:4px}
.jq-cell[data-t=pos]{border-color:var(--gain-b)}.jq-cell[data-t=pos] .lab{color:var(--green)}
.jq-cell[data-t=neg]{border-color:var(--loss-b)}.jq-cell[data-t=neg] .lab{color:var(--red)}
.jq-cell[data-t=amb]{border-color:var(--warn-b)}.jq-cell[data-t=amb] .lab{color:var(--amber)}
.jq-cell[data-t=blu]{border-color:var(--cyan-b)}.jq-cell[data-t=blu] .lab{color:var(--info-txt)}
.jins{display:flex;gap:8px;align-items:flex-start;font-size:12.5px;line-height:1.45;padding:3px 0}.jins .ico{margin-top:2px}
.jbars td{padding:5px 12px;border-bottom:none}.jbars td:first-child{padding-left:16px}
.jbar{position:relative;height:8px;background:var(--panel2);border-radius:6px}
.jbar:after{content:'';position:absolute;left:50%;top:-2px;bottom:-2px;width:1px;background:var(--line2)}
.jbar i{position:absolute;top:0;bottom:0;border-radius:6px}.jbar i.pos{background:var(--green)}.jbar i.neg{background:var(--red)}
.jdue{display:flex;align-items:center;gap:10px;margin:0 0 14px;padding:8px 14px;border:1px solid var(--line);border-radius:10px;background:var(--panel);font-size:12.5px;color:var(--mut)}
.jdue b{color:var(--txt)}.jdue .ico{color:var(--amber)}
#sfModalBody:has(.jplan){width:min(980px,95vw);max-height:92vh;overflow:auto}
#sfModalBody:has(.jentry){width:min(760px,95vw)}
.jplan .panel-h{position:sticky;top:0;background:var(--panel);z-index:2}
.jp-cols{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(0,1fr);gap:18px}
@media (max-width:880px){.jp-cols{grid-template-columns:1fr}}
.jp-left{display:grid;gap:10px;align-content:start}
.jplan textarea{font-family:inherit;font-size:13px;min-height:56px}
.jp-top{display:flex;gap:12px;flex-wrap:wrap;align-items:end}
.jp-top .segs .seg{padding:5px 10px}
.jp-ctx{font-size:12px;min-height:30px;padding:6px 10px;border:1px solid var(--line);border-radius:8px;background:var(--s2);display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center}
.jp-ctx .dot2s{color:var(--dim)}
.jp-nums{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px}.jp-nums input{width:100%;min-width:0}
.jp-math{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;min-height:18px}
.jp-row{display:flex;gap:16px;flex-wrap:wrap;align-items:start}
.jemo{display:flex;flex-wrap:wrap;gap:5px}
.jemo button{padding:3px 10px;font-size:12px;border-radius:20px;background:var(--chip)}
.jemo button.on[data-t=pos]{border-color:var(--green);color:var(--green);background:var(--gain-t)}
.jemo button.on[data-t=neg]{border-color:var(--red);color:var(--red);background:var(--loss-t)}
.jemo button.on[data-t=mutc]{border-color:var(--amber);color:var(--amber);background:var(--warn-t)}
.jp-right{display:grid;gap:8px;align-content:start;min-width:0}
.jp-ckh{display:flex;align-items:center;font-size:13px}.jp-bar .scorebar{height:6px}
.jp-ck{border:1px solid var(--line);border-radius:10px;padding:2px 12px;background:var(--bg2)}
.jp-ck label.chk{align-items:flex-start;padding:7px 0;border-bottom:1px solid var(--line);gap:10px;font-size:12.5px}
.jp-ck label.chk:last-child{border-bottom:none}.jp-ck input{margin-top:2px;flex:none}
.jp-ck small{display:block;color:var(--mut);font-size:11px;line-height:1.35}
.jhint{display:block;font-size:11px;margin-top:1px}.jhint:empty{display:none}
.jflash{animation:jfl 1.2s ease 1}@keyframes jfl{30%{background:var(--cyan-t)}}
.jp-bearh{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:4px}
.jbear{margin-top:2px;padding:10px 14px;font-size:12.5px}
.jp-foot{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:14px;padding-top:12px;border-top:1px solid var(--line)}
.jgrid{grid-template-columns:repeat(4,minmax(0,1fr))}
.jtxt{margin-top:10px;font-size:13px;line-height:1.5}.jtxt .l{font-size:10.5px;color:var(--mut)}
.jgrade{margin-top:14px;border:1px solid var(--line);border-radius:10px;padding:12px 14px;background:var(--bg2)}
.jgrade[data-t=pos]{border-color:var(--gain-b)}.jgrade[data-t=neg]{border-color:var(--loss-b)}.jgrade[data-t=amb]{border-color:var(--warn-b)}.jgrade[data-t=blu]{border-color:var(--cyan-b)}
.jgrade[data-t=pos] .jg-h b{color:var(--green)}.jgrade[data-t=neg] .jg-h b{color:var(--red)}.jgrade[data-t=amb] .jg-h b{color:var(--amber)}.jgrade[data-t=blu] .jg-h b{color:var(--info-txt)}
.jg-h{font-size:13px;margin-bottom:8px}
.jdet{margin-top:12px;border:1px solid var(--line);border-radius:10px;padding:8px 12px}.jdet summary{cursor:pointer;font-size:12.5px;color:var(--mut)}
.jform{margin-top:14px;padding-top:12px;border-top:1px solid var(--line);display:grid;gap:8px}
.jform.jdel{display:flex;align-items:center;gap:8px;font-size:12.5px}
.jf-h{font-size:13px;font-weight:600;display:flex;align-items:center;gap:6px}
.jdraw #jdBear .jbear{margin-top:8px}.jdtab{margin-top:6px}.jdtab td{padding:6px 8px}
@media (max-width:700px){.jp-nums{grid-template-columns:repeat(3,minmax(0,1fr))}.jgrid{grid-template-columns:repeat(2,minmax(0,1fr))}}
`);

// ------------------------------------------------------------- glossary ---
SF.learnCats.push(['psych','Psychology & journaling','journal']);
SF.terms.push(
{id:'trading_journal', term:'Trading journal', cat:'psych', short:'A written record of each decision (why, the plan, how you felt), graded later against what actually happened.',
 body:'Before a trade you write the thesis, what would prove you wrong, entry/target/stop, size, confidence and your emotion. Afterwards you review it: return vs the S&P 500, whether the stop or target came first, and whether you followed your own plan.',
 why:'Memory is kind to us: we remember the wins and the "reasons", and forget the impulse buys. A journal is the only honest record of your habits. The Journal page turns it into stats by emotion, confidence and checklist completeness.',
 watch:'A few entries prove nothing. Patterns need 20–30 reviewed decisions.', where:['journal','Journal'], related:['thesis','process_vs_outcome','pre_trade_checklist']},
{id:'thesis', term:'Thesis', cat:'psych', short:'Your reason for the trade, in your own words: what you expect to happen and why.',
 body:'A good thesis names a cause ("data-centre demand is still supply-constrained and guidance should rise"), not a symptom ("it\'s trending", "it\'s up a lot"). It should be specific enough that you could be clearly wrong.',
 why:'Writing it forces you to notice when you don\'t really have one.', watch:'"Everyone is talking about it" is the crowd\'s thesis, not yours.', where:['journal','Trade plan'], related:['invalidation','confirmation_bias']},
{id:'invalidation', term:'Invalidation', cat:'psych', short:'The fact that would prove your thesis wrong, decided before you buy.',
 body:'Usually a fact rather than a price: "next quarter\'s Azure growth below 30%", "insiders start selling", "the contract is cancelled". The stop-loss handles price; invalidation handles the story.',
 why:'Once you own something, every piece of news looks like a reason to keep holding. Deciding the "I was wrong" condition in advance beats that bias.',
 watch:'If you can\'t think of anything that would change your mind, you\'re not investing, you\'re hoping.', where:['journal','Trade plan'], related:['thesis','confirmation_bias','stop_loss']},
{id:'reward_risk_ratio', term:'Reward : risk ratio (R:R)', cat:'psych', short:'(Target − entry) ÷ (entry − stop). 2:1 means you aim to make twice what you\'d lose if the stop hits.',
 body:'Buy at $100, target $120, stop $90 → reward $20, risk $10 → 2:1. With 2:1 you can be wrong more than half the time and still come out ahead; below 1:1 you need to be right most of the time.',
 why:'The trade-plan modal computes it live. A plan with R:R under 1 is flagged.', watch:'A far-away target makes any R:R look great. The target has to be realistic for the horizon.',
 where:['journal','Trade plan'], related:['stop_loss','take_profit','position_size']},
{id:'fomo', term:'FOMO (fear of missing out)', cat:'psych', short:'Buying because it\'s moving and everyone is talking about it, not because of a plan.',
 body:'FOMO usually shows up after a big green day or a viral thread. It feels like urgency: "if I don\'t buy now it\'s gone." You end up buying from the people who got in early.',
 why:'The journal tags every decision with an emotion, then shows how each emotion performed for you vs SPY. Most people\'s FOMO trades lag.',
 watch:'If you feel you <i>have</i> to buy right now, that\'s the signal to wait a day.', where:['journal','Trade plan → emotion'], related:['revenge_trading','pre_trade_checklist','crowded']},
{id:'confirmation_bias', term:'Confirmation bias', cat:'psych', short:'Noticing the evidence that agrees with you and skimming past the evidence that doesn\'t.',
 body:'Once you like a stock, bullish posts feel smart and bearish ones feel dumb. Social feeds make it worse because they show you more of what you already engage with.',
 why:'"Ask the bear" exists to fight this: it argues the opposite case from the same data before you commit.', watch:'If every source you read agrees with you, you\'re reading the wrong sources.',
 where:['journal','Ask the bear'], related:['devils_advocate','invalidation']},
{id:'process_vs_outcome', term:'Process vs outcome ("resulting")', cat:'psych', short:'Judging a decision by how it was made, not just by whether it made money. Mixing the two up is called "resulting".',
 body:'Good process + good outcome = <b>deserved success</b>. Good process + bad outcome = <b>bad break</b> (keep doing it). Bad process + good outcome = <b>dumb luck</b> (the dangerous one). Bad process + bad outcome = <b>poetic justice</b>.',
 why:'StockFinder scores process 0–100 from what you knew at the time: checklist (40), written plan (30), emotion (15) and sizing within your risk rules (15). ≥ 60 counts as good. Outcome = beat SPY over the same period.',
 watch:'Dumb-luck wins teach the wrong lesson. Bad breaks are the price of a sound process in a noisy market.', where:['journal','Journal → 2×2'], related:['trading_journal','benchmark']},
{id:'hit_rate_journal', term:'Hit rate (journal)', cat:'psych', short:'Share of your reviewed decisions that beat the S&P 500 over the same period.',
 body:'Signed by the decision: a buy scores when the stock beat SPY; a pass or sell scores when the stock then lagged SPY (so avoiding a loser counts as a hit).',
 why:'SPY is the bar to beat. Making 5% while the index made 9% was a worse decision than an index fund.', watch:'Read it next to average vs SPY: a high hit rate with a few huge losses is still a bad record.',
 where:['journal','Journal stats'], related:['win_rate','benchmark']},
{id:'devils_advocate', term:'Devil\'s advocate (bear case)', cat:'psych', short:'Deliberately arguing against your own idea to find its weak points before the market does.',
 body:'"Ask the bear" sends the data StockFinder holds on a ticker (score, components, sentiment, price action, risk and quality fields) to Claude with one instruction: argue against buying. You get the strongest bear arguments, what bulls miss, red flags in the data, three questions to answer, and what would prove the bear wrong.',
 why:'It\'s the cheapest stress test there is. If you can\'t answer its questions, you don\'t have a thesis yet.',
 watch:'It only sees StockFinder\'s data, not the whole world. Needs an Anthropic key; demo mode shows a template instead.', where:['journal','Trade plan / ticker drawer'], related:['confirmation_bias','thesis']},
{id:'pre_trade_checklist', term:'Pre-trade checklist', cat:'psych', short:'Nine yes/no questions to answer before you buy. The score is how many you can honestly tick.',
 body:'Do you know why it\'s moving? Did you check the quality score and read the bear case? Is the size within your risk rule, the earnings date checked, an exit set? Are you chasing? Is it money you can afford to lose? Would you buy it if nobody online were talking about it?',
 why:'Pilots and surgeons use checklists because skipping one step is how disasters happen. Your journal stats compare full-checklist trades against skimpy ones.',
 watch:'Ticking boxes you didn\'t actually do just makes the stats lie to you.', where:['journal','Trade plan'], related:['position_size','fomo','trading_journal']},
{id:'revenge_trading', term:'Revenge trading', cat:'psych', short:'Jumping into a new trade, often bigger, to "win back" a loss quickly.',
 body:'After a loss the urge is to get even fast: bigger size, weaker setup, less patience. It turns one loss into two, and it\'s one of the most common ways small accounts blow up.',
 why:'Tag it honestly in the journal. Revenge entries usually show up as oversized, low-checklist "poetic justice" in the 2×2.',
 watch:'After a big loss, the best trade is often no trade until the next day.', where:['journal','Trade plan → emotion'], related:['fomo','position_size','stop_loss']},
);
SF.guides.push({id:'trade_plan', title:'Writing a trade plan that protects you from yourself', mins:4, steps:[
 ['Write the why','Open <b>Journal → New trade plan</b> (or "Plan a trade" in any ticker drawer). Write the <a data-term="thesis">thesis</a> in your own words. If all you can write is "it\'s trending", that\'s your answer.'],
 ['Decide how you\'d be wrong','Fill in <a data-term="invalidation">invalidation</a>: the fact that would kill the idea. Then a stop and a target. Aim for a <a data-term="reward_risk_ratio">reward:risk</a> of 2:1 or better.'],
 ['Size it by the stop','Pick a size where hitting the stop costs at most your risk rule (1% of the account by default). The modal shows the dollars at risk live.'],
 ['Ask the bear','Hit "Ask the bear" and actually answer its three questions. It\'s a <a data-term="devils_advocate">devil\'s advocate</a> against your <a data-term="confirmation_bias">confirmation bias</a>.'],
 ['Be honest about the mood','Tick the <a data-term="pre_trade_checklist">checklist</a> truthfully and tag the emotion. <a data-term="fomo">FOMO</a> or <a data-term="revenge_trading">revenge</a>? Sleep on it or halve the size.'],
 ['Review, then learn','When the review date comes (an alert appears), grade it. Judge the <a data-term="process_vs_outcome">process separately from the outcome</a>, and write one specific lesson.'],
]});
})();
