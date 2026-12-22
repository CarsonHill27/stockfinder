// book module: the Portfolio page (holdings table with sell-rule ladders, and the
// performance / risk / stress / what-if lab) plus planning tools on Long-term.
// app.js calls SFBook.page() after loading /api/portfolio. Repeat calls update the
// numbers in place, so the 2-minute price refresh doesn't close an open row or
// reset a slider. Everything is analysis: nothing here can place an order.
'use strict';
(function(){
  const B = window.SFBook = {};
  const S = {d:null, open:new Set(), sort:store0('boSort', {k:'value', dir:-1}), tab:store0('boTab', 'perf'), range:store0('boRange', '1y'),
    look:252, fp:null, seq:0, labSeq:0, ep:'covid', shock:{spy:-10, sector:'', sector_pct:0, ticker:'', ticker_pct:0},
    trade:{action:'add', ticker:'', other:'', unit:'dollars', amount:''}, rules:{on:false, method:'atr', amount:2, scope:'unprotected', target_r:''}, plan:null};
  // app.js (and its `store`) loads after this file
  function store0(k, d){ try{ const v=JSON.parse(localStorage.getItem('sf_'+k)); return v ?? d; }catch{ return d; } }
  const num = v => { const f=parseFloat(v); return isFinite(f) ? f : null; };
  const usd0 = n => n==null||isNaN(n) ? '—' : (n<0?'-':'')+'$'+Math.abs(Math.round(n)).toLocaleString();
  const usdK = n => { const a=Math.abs(n); return a>=1e4 ? (n<0?'-$':'$')+big(a) : usd0(n); };
  const p1 = n => n==null||isNaN(n) ? '—' : Number(n).toFixed(1)+'%';
  const n2 = n => n==null||isNaN(n) ? '—' : Number(n).toFixed(2);
  const day = d => d ? new Date(d+'T12:00:00').toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'}) : '—';
  const qs = o => new URLSearchParams(Object.entries(o).filter(([,v])=>v!=null&&v!=='')).toString();
  const get = (path, o={}) => rawApi('/api/book/'+path+(Object.keys(o).length?'?'+qs(o):''));
  const wait = msg => `<div class="note"><span class="loader"></span> ${esc(msg)}</div>`;
  const oops = e => `<div class="pad"><div class="warnbox">Couldn't work this out: ${esc(e.message)}</div></div>`;
  const segs = (name, list, on, sm=true) => `<div class="segs${sm?' sm':''}" role="group">${list.map(([k,l])=>`<button type="button" class="seg ${String(on)===String(k)?'on':''}" aria-pressed="${String(on)===String(k)}" data-${name}="${esc(k)}">${l}</button>`).join('')}</div>`;
  const kv = (l, v) => `<div class="bo-kv"><span>${l}</span><b class="num">${v}</b></div>`;
  const sub = (t, right='') => `<div class="bo-h">${t}<span class="spacer"></span><span>${right}</span></div>`;

  SF.css(`
.bo-2{display:grid;grid-template-columns:minmax(0,1.9fr) minmax(0,1fr)}.bo-2.even{grid-template-columns:minmax(0,1fr) minmax(0,1fr)}.bo-2.flip{grid-template-columns:minmax(0,1fr) minmax(0,1.55fr)}
.bo-3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr))}
.bo-2>div,.bo-3>div{padding:12px 18px 16px;min-width:0}.bo-2>div+div,.bo-3>div+div{border-left:1px solid var(--line)}
.bo-row{border-top:1px solid var(--line)}
@media(max-width:1250px){.bo-2,.bo-2.even,.bo-2.flip,.bo-3{grid-template-columns:minmax(0,1fr)}.bo-2>div+div,.bo-3>div+div{border-left:0;border-top:1px solid var(--line)}}
.bo-h{display:flex;align-items:baseline;gap:8px;font-size:12.5px;font-weight:600;margin:0 0 8px}.bo-h>span:last-child{color:var(--mut);font-weight:400;font-size:12px}
.bo-h .spacer{flex:1}*+.bo-h{margin-top:16px}.bo-2>div>.bo-h:first-child,.bo-3>div>.bo-h:first-child{margin-top:0}
.bo-kv{display:flex;justify-content:space-between;gap:12px;font-size:12.5px;padding:3px 0}.bo-kv>span{color:var(--mut)}.bo-kv>b{font-weight:600;text-align:right}
.bo-k{padding:12px 18px;grid-template-columns:repeat(6,minmax(0,1fr))}.bo-k.in{padding:0}.bo-k.c4{grid-template-columns:repeat(4,minmax(0,1fr))}.bo-k.c3{grid-template-columns:repeat(3,minmax(0,1fr))}.bo-k.c2{grid-template-columns:repeat(2,minmax(0,1fr))}
@media(max-width:1250px){.bo-k{grid-template-columns:repeat(3,minmax(0,1fr))}}
.bo-k .mbox small{display:block;font:400 11.5px/1.35 var(--f-ui);color:var(--mut);white-space:normal;margin-top:1px}
.bo-tb td{line-height:1.35;padding-left:7px;padding-right:7px}.bo-tb th{padding-left:7px;padding-right:7px}.bo-tb th:first-child,.bo-tb td:first-child{padding-left:12px}.bo-tb td small{color:var(--mut);font-size:11.5px}.bo-tb td small.pos{color:var(--gain)}.bo-tb td small.neg{color:var(--loss)}
.bo-tb th:last-child,.bo-tb td:last-child{padding-right:16px}.bo-tb .r{text-align:right}.bo-tb tr.x>td{white-space:normal;background:var(--bg2);padding:14px 18px 16px;cursor:default}.bo-tb tr.op>td{border-bottom-color:transparent;background:var(--s2)}
.bo-tb th[aria-sort] i{font-style:normal;color:var(--cyan)}.bo-tb .tw{border:0;background:none;color:var(--mut);padding:4px 6px 4px 0;font-size:11px}
.bo-tb .bk-src{max-width:150px;overflow:hidden;text-overflow:ellipsis;display:inline-block}
.bo-t{font-size:12.5px}.bo-t th,.bo-t td{padding:6px 8px;font-size:12.5px;background:none;position:static;cursor:default}.bo-t th{border-bottom:1px solid var(--line2);color:var(--mut)}.bo-t th:first-child,.bo-t td:first-child{padding-left:0}.bo-t th:last-child,.bo-t td:last-child{padding-right:0}
.bo-t .r{text-align:right}.bo-t tr.click{cursor:pointer}.bo-t tr.on td{background:var(--s3)}.bo-t td.wrap{white-space:normal}
.bo-wr{display:grid;gap:3px;min-width:92px}.bo-wr i{display:block;height:5px;border-radius:3px;background:var(--dim)}.bo-wr i+i{background:var(--c,#1FA3CC)}
.bo-lad{position:relative}.bo-lad text{font:11.5px var(--f-ui);fill:var(--txt)}.bo-lad text.s{fill:var(--mut);font-size:11px}
.bo-exp{display:grid;grid-template-columns:minmax(0,1.7fr) minmax(260px,1fr);gap:10px 26px;align-items:start;max-width:1500px}@media(max-width:1100px){.bo-exp{grid-template-columns:minmax(0,1fr)}}
.bo-facts{display:grid;grid-template-columns:1fr 1fr;gap:0 22px}.bo-act{display:flex;gap:8px;margin-top:10px;flex-wrap:wrap}
.bo-form{display:flex;gap:10px 12px;align-items:end;flex-wrap:wrap}.bo-form input[type=number],.bo-form input[type=text]{width:112px}
.bo-sl{display:grid;grid-template-columns:minmax(110px,150px) minmax(0,1fr) 54px;gap:10px;align-items:center;font-size:12.5px;padding:5px 0}.bo-sl select{width:100%;min-width:0}.bo-sl input{width:100%}.bo-sl b{text-align:right}
.bo-big{font:700 30px/1.1 var(--f-display);font-stretch:80%}
.bo-in{display:grid;grid-template-columns:repeat(auto-fit,minmax(118px,1fr));gap:8px 10px}.bo-in input{width:100%;min-width:0}
.bo-note{font-size:12px;color:var(--mut);line-height:1.5;margin-top:8px}.bo-scr{overflow-x:auto}
.bo-heat{max-width:900px}.bo-cl{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
.bo-lim{display:grid;gap:5px;margin-top:10px;font-size:12.5px}.bo-stale{opacity:.55;transition:opacity .15s}
`);

  // ================================================================ page ====
  B.page = async function(p){
    const v=V(); let root=$('#boRoot', v);
    if(!root){
      v.innerHTML=`<div id="boRoot"><div class="stats six" id="boStats"></div><div id="boSample"></div>
        <div class="panel" id="boHold">${ph('portfolio','Holdings','<span id="boSub"></span>',
          `<button class="sm" id="boRulesBtn">${ic('shield',13)} Set stops in bulk</button>
           <button class="sm" onclick="go('accounts')" title="Fidelity, SnapTrade and Alpaca links live on the Accounts page">${ic('sync',13)} Linked accounts</button>
           <button class="sm" onclick="location.href='/api/export/portfolio'">${ic('download',13)} CSV</button>`)}
          <form class="toolbar" onsubmit="return addHolding(event)" style="align-items:end">
            <label class="f">Ticker<input id="hT" placeholder="AAPL" required style="width:90px"></label>
            <label class="f">Shares<input id="hS" type="number" step="any" placeholder="10" required style="width:90px"></label>
            <label class="f">Avg cost<input id="hC" type="number" step="any" placeholder="185.50" style="width:100px"></label>
            <label class="f">Bought<input id="hD" type="date" style="width:140px"></label>
            <button class="primary" type="submit">${ic('plus',13)} Add</button><span class="spacer"></span>
            <input id="hCSV" type="file" accept=".csv" hidden onchange="importCSV()"><button type="button" onclick="$('#hCSV').click()" title="Columns: ticker/symbol, shares/qty, cost_basis/avg_cost/price, date">${ic('upload',13)} Import CSV</button></form>
          <div id="boRules" hidden></div>
          <div class="bo-scr" id="boTbl">${wait('measuring your holdings…')}</div>
          <div class="footnote" id="boFoot"></div></div>
        <div class="panel" id="boLab" style="margin-top:14px"></div></div>`;
      root=$('#boRoot', v); S.fp=null; S.d=null; S.rules.on=false;
      $('#boRulesBtn').onclick=()=>{ S.rules.on=!S.rules.on; rulesPanel(); };
      $('#boTbl').addEventListener('click', tableClick);
      stats(p.totals||{}, null);
    }
    const my=++S.seq;
    let d; try{ d=await get('holdings'); }
    catch(e){ if(my===S.seq && $('#boTbl')) $('#boTbl').innerHTML=oops(e); return; }
    if(my!==S.seq || !root.isConnected) return;
    S.d=d; const tot=d.sample ? sampleTotals(d) : (p.totals||{});
    stats(tot, d); table();
    $('#boSample').innerHTML = d.sample ? `<div class="infobox" style="margin-bottom:14px">${ic('flask',13)} <b>Demo sample book.</b> You have no holdings yet, so this page is showing a made-up portfolio with made-up prices. It isn't saved anywhere and disappears when you add a holding.</div>` : '';
    $('#boRulesBtn').hidden=!d.rows.length;
    const fp=JSON.stringify([d.sample, d.cash, d.rows.map(r=>[r.id, r.ticker, r.shares])]);
    if(fp!==S.fp){ const first=S.fp==null; S.fp=fp; S.st=null; lab(); if(!first && window.SFRisk) SFRisk.inject(true); }
  };
  function sampleTotals(d){ const s=k=>d.rows.reduce((a,r)=>a+(r[k]||0),0), v=s('market_value'), c=s('cost'), dc=s('day_change_val');
    return {market_value:v, cost:c, unrealized:v-c, unrealized_pct:(v/c-1)*100, day_change_val:dc, day_change_pct:dc/(v-dc)*100, positions:d.rows.length}; }

  function stats(t, d){
    const x=(d&&d.totals)||{}, w='<span class="mutc">…</span>', none=d&&d.empty, va=x.var;
    $('#boStats').innerHTML = stat('Value', money(t.market_value), '', `${t.positions??0} position${t.positions===1?'':'s'}${d&&d.cash!=null?` · ${usd0(d.cash)} cash`:''}`)
      + stat('Unrealized', money(t.unrealized), cls(t.unrealized), `${pct(t.unrealized_pct)} on ${usd0(t.cost)}`)
      + stat('Today', money(t.day_change_val), cls(t.day_change_val), pct(t.day_change_pct))
      + stat(T('open_risk','Open risk'), !d?w:none?'—':usd0(x.open_risk), none?'mutc':'', none?'add holdings to measure':d?`${p1(x.open_risk_pct)} if every stop hits${x.past_stop_tickers?.length?` · ${x.past_stop_tickers.length} already past`:''}`:'')
      + stat(T('volatility','Volatility'), !d?w:p1(x.vol), '', x.beta!=null?`a year · beta ${n2(x.beta)} vs SPY`:d?'needs price history':'')
      + stat(T('value_at_risk','1-day VaR 95%'), !d?w:va?usd0(va.var):'—', '', va?`${p1(va.var_pct)}, passed 1 day in 20`:d?'needs price history':'');
  }

  // ------------------------------------------------------------- table ----
  const COLS=[['ticker','Ticker'],['value','Value','r'],['price','Price · cost','r'],['spark','30 days'],['pl','Unrealized','r'],['day','Day · ext.','r'],
    ['risk','Money vs risk'],['stop','First stop','r'],['open','Open risk','r'],['r','Now in R','r'],['trend','Trend · signal'],['held','Held'],['earn','Earnings'],['','']];
  const HELP={risk:'risk_contribution', open:'open_risk', r:'r_multiple', stop:'trailing_stop', day:'extended_hours'};
  const VAL={ticker:h=>h.ticker, value:h=>h.market_value, price:h=>h.price, pl:h=>h.unrealized_pct, day:h=>h.day_change_pct, risk:h=>h.risk?.risk,
    stop:h=>h.ladder.active_price==null||!h.price?null:(h.ladder.active_price/h.price-1)*100, open:h=>h.ladder.open_risk, r:h=>h.ladder.r_now, trend:h=>h.tech?.trend, held:h=>h.days_held, earn:h=>h.earnings_days,
    spark:h=>h.spark?.length>1?h.spark.at(-1)/h.spark[0]:null};
  function table(){
    const d=S.d, el=$('#boTbl'); if(!el||!d) return;
    const x=d.totals||{};
    $('#boSub').innerHTML=d.rows.length?`click a row for its sell-rule ladder`:'';
    if(!d.rows.length){ el.innerHTML=`<div class="empty">No holdings yet. Add one above, import a CSV, or link a brokerage on the Accounts page.</div>`; $('#boFoot').hidden=true; return; }
    const f=VAL[S.sort.k]||VAL.value, mvm=STATE.mvMap||{};
    const rows=[...d.rows].sort((a,b)=>{ const u=f(a), w=f(b); if(u==null||w==null) return (u==null)-(w==null); return (u<w?-1:u>w?1:0)*S.sort.dir; });
    const maxW=Math.max(1,...d.rows.map(h=>Math.max(h.risk?.weight||0, h.risk?.risk||0)));
    const y=el.scrollLeft;
    el.innerHTML=`<table class="bo-tb"><thead><tr>${COLS.map(([k,l,c])=>k?`<th class="${c||''}" data-k="${k}" tabindex="0" ${S.sort.k===k?`aria-sort="${S.sort.dir>0?'ascending':'descending'}"`:''}>${l}${HELP[k]?' '+Q(HELP[k]):''}${S.sort.k===k?` <i>${S.sort.dir>0?'▲':'▼'}</i>`:''}</th>`:'<th></th>').join('')}</tr></thead>
      <tbody>${rows.map(h=>row(h, mvm[h.ticker], maxW)).join('')}</tbody></table>`;
    el.scrollLeft=y;
    el.querySelectorAll('[data-lad]').forEach(n=>drawLadder(n, d.rows.find(h=>h.id===+n.dataset.lad)));
    const ft=$('#boFoot'); ft.hidden=false;
    ft.innerHTML=`${x.no_own_stop_n?`<b>${usd0(x.no_own_stop)}</b> in ${x.no_own_stop_n} holding${x.no_own_stop_n===1?'':'s'} has no stop of its own and uses the defaults in Settings. `:'Every holding has its own stop. '}
      ${x.past_stop_tickers?.length?`<span class="amb">${x.past_stop_tickers.map(esc).join(', ')} ${x.past_stop_tickers.length===1?'is':'are'} already past a stop (${usd0(x.past_stop)}), so ${x.past_stop_tickers.length===1?'it isn\'t':'they aren\'t'} counted in open risk.</span> `:''}
      Stops here trigger alerts in StockFinder, not orders at your broker, and a gap can jump straight past one.${d.risk_n?` Risk share uses ${d.risk_n} days of prices.`:''}`;
  }
  function row(h, mv, maxW){
    const L=h.ladder, op=S.open.has(h.id), rk=h.risk, s=h.signal, tr=h.tech, stopPct=VAL.stop(h);
    const src=String(h.source||'').startsWith('broker:')?`<br><span class="bdg bk-src" style="margin:0" title="Synced from a linked account. Your sell rules survive every sync.">${esc(h.notes||'linked')}</span>`:'';
    const hot=rk&&rk.risk>rk.weight*1.25;
    return `<tr class="click ${op?'op':''}" data-id="${h.id}"><td><button class="tw" aria-expanded="${op}" aria-label="Details for ${esc(h.ticker)}">${op?'▼':'▶'}</button>${tkLink(h.ticker)}${src}</td>
      <td class="r"><b>${money(h.market_value)}</b><br><small>${p1(h.account_weight)} · ${fmtSh(h.shares)} sh</small></td>
      <td class="r">${money(h.price)}<br><small>${h.cost_basis?money(h.cost_basis):'no cost'}</small></td>
      <td>${miniSpark(h.spark)}</td>
      <td class="r ${cls(h.unrealized)}">${money(h.unrealized)}<br><small class="${cls(h.unrealized)}">${pct1(h.unrealized_pct)}</small></td>
      <td class="r"><span class="${cls(h.day_change_pct)}">${pct(h.day_change_pct)}</span>${extSub(mv)}</td>
      <td title="${rk?`${esc(h.ticker)} is ${p1(rk.weight)} of the invested money and ${p1(rk.risk)} of the volatility`:'Not enough price history to measure'}">${rk?`<div class="bo-wr"><i style="width:${Math.max(2,rk.weight/maxW*100)}%"></i><i style="width:${Math.max(2,rk.risk/maxW*100)}%;--c:${hot?'var(--warn)':'#1FA3CC'}"></i></div><small>${p1(rk.weight)} → <span class="${hot?'amb':''}">${p1(rk.risk)}</span></small>`:'<span class="mutc">—</span>'}</td>
      <td class="r">${L.active_price==null?'<span class="mutc">—</span>':`${money(L.active_price)}<br><small>${L.past_stop?'<span class="amb">past it</span>':pct1(stopPct)} · ${L.active==='trail'?'trailing':'stop'}${L.own_stop?'':' (default)'}</small>`}</td>
      <td class="r">${L.past_stop?'<span class="mutc">—</span>':usd0(L.open_risk)}</td>
      <td class="r ${cls(L.r_now)}">${L.r_now==null?'<span class="mutc">—</span>':sgn(L.r_now,1)+'R'}</td>
      <td>${tr?.trend_label?`<span class="${tr.trend>=2?'pos':tr.trend<=-2?'neg':'mutc'}">${esc(tr.trend_label)}</span>`:'<span class="mutc">—</span>'}<br><small>${s?`${esc(s.rating)} ${s.score??''}`:'no signal'}</small></td>
      <td>${h.days_held==null?'<span class="mutc">no date</span>':h.days_held+'d'}<br><small>${h.tax_free?'tax-sheltered':h.days_to_long==null?'':h.days_to_long?`long-term in ${h.days_to_long}d`:'long-term'}</small></td>
      <td>${h.earnings_days==null?'<span class="mutc">—</span>':`<span class="${h.earnings_days<=7?'amb':''}">${h.earnings_days<1?'today':h.earnings_days+'d'}</span>`}</td>
      <td><button class="sm" data-act="rules">Rules</button>${h.id>0?` <button class="sm danger" data-act="del" aria-label="Remove ${esc(h.ticker)}">✕</button>`:''}</td></tr>
      ${op?`<tr class="x"><td colspan="${COLS.length}">${detail(h)}</td></tr>`:''}`;
  }
  function detail(h){
    const L=h.ladder, t=h.tech||{}, rk=h.risk;
    const N={stop:'Stop loss', trail:'Trailing stop', cost:'Your cost', price:'Price now', target:'Take profit', peak:'Peak since buying'};
    const lv=[...L.levels].sort((a,b)=>b.price-a.price);
    return `<div class="bo-exp"><div><div class="bo-lad" data-lad="${h.id}"></div>
        <table class="bo-t"><thead><tr><th>Level</th><th class="r">Price</th><th class="r">From here</th><th class="r">Change from here</th><th class="r">Total P/L there</th><th class="r">${T('r_multiple','R')}</th></tr></thead>
        <tbody>${lv.map(x=>`<tr ${x.kind==='price'?'class="on"':''}><td>${N[x.kind]}${x.setting!=null?` <span class="mutc">${x.kind==='trail'?`${x.setting}% off peak`:`${sgn(x.setting,1)}% from cost`}${x.own?'':' · default'}</span>`:''}${x.kind===L.active?` <span class="chip ${L.past_stop?'amb':''}">${L.past_stop?'already past':'hits first'}</span>`:''}</td>
          <td class="r">${money(x.price)}</td><td class="r">${x.kind==='price'?'—':pct1(x.from_price)}</td><td class="r ${x.kind==='price'?'':cls(x.from_now)}">${x.kind==='price'?'—':usd0(x.from_now)}</td><td class="r ${cls(x.pnl)}">${usd0(x.pnl)}</td><td class="r">${x.r==null?'—':sgn(x.r,1)}</td></tr>`).join('')}</tbody></table></div>
      <div><div class="bo-facts">
        ${kv(T('atr','ATR'), h.atr?`${money(h.atr)} (${p1(h.atr_pct)})`:'—')}${kv('RSI', t.rsi??'—')}
        ${kv(T('volatility','Volatility'), rk?p1(rk.vol):t.vol30!=null?p1(t.vol30):'—')}${kv('vs 50-day avg', pct1(t.vs_sma50))}
        ${kv(T('risk_contribution','Share of risk'), rk?p1(rk.risk):'—')}${kv('vs 200-day avg', pct1(t.vs_sma200))}
        ${kv('Risk per $ held', rk?p1(rk.marginal):'—')}${kv('From 52-wk high', pct1(t.from_high))}
        ${kv('Bought', day(h.bought_at&&String(h.bought_at).slice(0,10)))}${kv(T('long_term_capital_gains','Long-term from'), h.tax_free?'n/a (sheltered)':day(h.long_term_date))}
        ${kv('Earnings', h.earnings_days==null?'not in scan':h.earnings_days<1?'today':`in ${h.earnings_days} days`)}${kv('Cost', money(h.cost))}</div>
        <div class="bo-act"><button class="sm" data-act="rules">${ic('shield',12)} Edit rules</button><button class="sm" data-act="trim">${ic('flask',12)} What if I trim it?</button><button class="sm" data-act="open">Open ${esc(h.ticker)}</button></div></div></div>`;
  }
  // Levels to scale. Labels stack into up to four lanes so close ones don't overlap.
  function drawLadder(el, h){
    if(!el||!h) return; const W=el.clientWidth||600, mid=52, L=h.ladder;
    const lv=L.levels.filter(x=>x.kind!=='peak'), ps=lv.map(x=>x.price), lo=Math.min(...ps), hi=Math.max(...ps), pad=(hi-lo)*.05||1;
    const X=p=>8+(p-lo+pad)/(hi-lo+2*pad)*(W-16), C={stop:'var(--loss)', trail:'var(--warn)', cost:'var(--mut)', price:'var(--txt)', target:'var(--gain)'};
    const N={stop:'stop', trail:'trailing', cost:'cost', price:'price', target:'target'}, lanes=[[],[],[],[]], Yl=[32,80,14,98];
    const px=X(h.price), ax=L.active_price!=null?X(L.active_price):null, tg=lv.find(x=>x.kind==='target');
    const labels=[...lv].sort((a,b)=>a.price-b.price).map(x=>{ const t=`${N[x.kind]} ${money(x.price)}`, w=t.length*6.4+10, x0=Math.min(W-w,Math.max(0,X(x.price)-w/2));
      const i=Math.max(0,lanes.findIndex(l=>!l.some(b=>x0<b[1]&&x0+w>b[0]))); lanes[i].push([x0,x0+w]); return {x, t, i, cx:x0+w/2}; });
    const lane=Math.max(...labels.map(l=>l.i)), top=lane<2?16:0, H=lane<1?48:lane<3?70:104;
    el.innerHTML=`<svg width="${W}" height="${H}" viewBox="0 ${top} ${W} ${H}" role="img" aria-label="Sell-rule ladder for ${esc(h.ticker)}"><rect x="0" y="${mid-5}" width="${W}" height="10" rx="5" fill="var(--s3)"/>
      ${ax!=null&&ax<px?`<rect x="${ax}" y="${mid-5}" width="${px-ax}" height="10" fill="var(--loss)" opacity=".4"/>`:''}
      ${tg&&X(tg.price)>px?`<rect x="${px}" y="${mid-5}" width="${X(tg.price)-px}" height="10" fill="var(--gain)" opacity=".3"/>`:''}
      ${labels.map(({x,t,i,cx})=>{ const up=i%2===0, y=Yl[i]; return `<line x1="${X(x.price)}" x2="${X(x.price)}" y1="${up?y+4:mid-7}" y2="${up?mid+7:y-11}" stroke="${C[x.kind]}" stroke-width="${x.kind==='price'?3:2}"/><text x="${cx}" y="${y}" text-anchor="middle" style="fill:${C[x.kind]};font-weight:${x.kind==='price'?700:500}">${esc(t)}</text>`; }).join('')}</svg>`;
  }
  function setSort(k){ if(!VAL[k]) return; S.sort=S.sort.k===k?{k, dir:-S.sort.dir}:{k, dir:k==='ticker'||k==='earn'?1:-1}; store.set('boSort', S.sort); table(); }
  function tableClick(e){
    const th=e.target.closest('th[data-k]'); if(th) return setSort(th.dataset.k);
    if(e.target.closest('a')) return;
    const tr=e.target.closest('tr'), main=tr?.classList.contains('x')?tr.previousElementSibling:tr, h=S.d?.rows.find(r=>r.id===+main?.dataset.id); if(!h) return;
    const act=e.target.closest('[data-act]')?.dataset.act;
    if(act==='rules') return h.id>0 ? editRules(h.id, h.ticker, h.take_profit_pct??null, h.stop_loss_pct??null, h.trailing_stop_pct??null) : toast('This is the demo sample book. Add a real holding to set rules.');
    if(act==='del') return delHolding(h.id);
    if(act==='open') return openTicker(h.ticker);
    if(act==='trim') return B.tryTrade({action:'trim', ticker:h.ticker, unit:'dollars', amount:Math.round(h.market_value/2)});
    if(tr.classList.contains('x')) return;
    S.open.has(h.id)?S.open.delete(h.id):S.open.add(h.id); table();
  }
  addEventListener('keydown', e=>{ const th=e.target.closest?.('#boTbl th[data-k]'); if(th && (e.key==='Enter'||e.key===' ')){ e.preventDefault(); const k=th.dataset.k; setSort(k); $(`#boTbl th[data-k="${k}"]`)?.focus(); } });

  // ---------------------------------------------------------- bulk rules ----
  function rulesPanel(){
    const el=$('#boRules'), r=S.rules; if(!el) return; el.hidden=!r.on; if(!r.on) return;
    el.innerHTML=`<div class="pad" style="border-bottom:1px solid var(--line)"><div class="bo-form">
        <label class="f">Distance below today's price${segs('meth',[['atr','ATR multiple'],['pct','Percent']],r.method)}</label>
        <label class="f">${r.method==='atr'?'How many ATRs':'Percent'}<input type="number" step="0.5" min="0.5" id="boRA" value="${r.amount}"></label>
        <label class="f">Apply to<select id="boRS"><option value="unprotected">Holdings without their own stop</option><option value="all">Every holding</option></select></label>
        <label class="f">Target in R (optional)<input type="number" step="0.5" min="0.25" id="boRT" value="${esc(r.target_r)}" placeholder="none"></label>
        <span class="spacer" style="flex:1"></span><button class="sm" id="boRX">Close</button></div>
      <div class="bo-note">A stop below your cost is saved as a stop loss. One above your cost is saved as a trailing stop, so it locks in gains and follows the price up. Nothing changes until you save.</div><div id="boRP"></div></div>`;
    $('#boRS').value=r.scope;
    el.querySelectorAll('[data-meth]').forEach(b=>b.onclick=()=>{ if(r.method!==b.dataset.meth){ r.method=b.dataset.meth; r.amount=r.method==='atr'?2:10; } rulesPanel(); });
    let t; const later=()=>{ r.amount=$('#boRA').value; r.scope=$('#boRS').value; r.target_r=$('#boRT').value; $('#boRG')?.setAttribute('disabled',''); clearTimeout(t); t=setTimeout(rulesPreview, 300); };
    ['#boRA','#boRS','#boRT'].forEach(s=>$(s).addEventListener('input', later));
    $('#boRX').onclick=()=>{ r.on=false; rulesPanel(); };
    rulesPreview();
  }
  async function rulesPreview(){
    const r=S.rules, box=$('#boRP'); if(!box) return; const my=r.seq=(r.seq||0)+1;
    let d; try{ d=await get('rules/preview', {method:r.method, amount:r.amount, scope:r.scope, target_r:r.target_r}); }
    catch(e){ if(my===r.seq && box.isConnected) box.innerHTML=`<div class="warnbox" style="margin-top:10px">${esc(e.message)}</div>`; return; }
    if(my!==r.seq || !box.isConnected) return;
    const skip=d.skipped.length?`<div class="bo-note">Left alone: ${d.skipped.map(s=>`${esc(s.ticker)} (${esc(s.why)})`).join(', ')}.</div>`:'';
    if(!d.changes.length){ box.innerHTML=`<div class="okbox" style="margin-top:10px">${r.scope==='unprotected'?'Every holding already has its own stop.':'Nothing to change.'}</div>${skip}`; return; }
    const F={stop_loss_pct:'stop loss', trailing_stop_pct:'trailing', take_profit_pct:'take profit'};
    box.innerHTML=`<div class="bo-scr" style="margin-top:10px"><table class="bo-t"><thead><tr><th></th><th>Ticker</th><th class="r">Price</th><th>New rule</th><th class="r">First stop now</th><th class="r">First stop after</th><th class="r">Open risk now</th><th class="r">After</th></tr></thead><tbody>
      ${d.changes.map((c,i)=>`<tr><td><input type="checkbox" checked data-i="${i}" aria-label="Include ${esc(c.ticker)}"></td><td><b>${esc(c.ticker)}</b></td><td class="r">${money(c.price)}</td><td>${Object.entries(c.set).map(([k,v])=>`${F[k]} ${v}%`).join(', ')}</td>
        <td class="r">${money(c.before.price)}</td><td class="r">${money(c.after.price)}</td><td class="r">${usd0(c.before.risk)}</td><td class="r">${usd0(c.after.risk)}</td></tr>`).join('')}</tbody></table></div>${skip}
      <div class="bo-act"><button class="primary sm" id="boRG" ${d.sample?'disabled':''}>${ic('check',12)} Save rules</button><span class="mutc" style="font-size:12.5px;align-self:center">${d.sample?'Demo sample book: preview only.':`Open risk on these goes from ${usd0(d.risk_before)} to ${usd0(d.risk_after)}.`}</span></div>`;
    $('#boRG').onclick=async()=>{ const pick=[...box.querySelectorAll('[data-i]:checked')].map(x=>d.changes[+x.dataset.i]).map(c=>({id:c.id, set:c.set})); if(!pick.length) return toast('Tick at least one holding.');
      $('#boRG').disabled=true;
      try{ const res=await post('/api/book/rules/apply', {changes:pick}); toast(`Rules saved on ${res.saved} holding${res.saved===1?'':'s'}`); r.on=false; rulesPanel(); await loadPortfolio(); }
      catch(e){ toast(e.message, 5000); if($('#boRG')) $('#boRG').disabled=false; } };
  }

  // ================================================================= lab ====
  const TABS=[['perf','Performance'],['risk','Risk'],['stress','Stress tests'],['trade','What if']];
  function lab(){
    const el=$('#boLab'); if(!el) return; const my=++S.labSeq;
    if(S.d && !S.d.rows.length){ el.innerHTML=''; el.hidden=true; return; } el.hidden=false;
    el.innerHTML=ph('perf','Portfolio lab', S.d?.demo?'<span class="chip amb">demo prices</span>':'', segs('tab',TABS,S.tab,false))+`<div id="boBody">${wait('crunching a year of prices…')}</div>`;
    el.querySelectorAll('[data-tab]').forEach(b=>b.onclick=()=>{ S.tab=b.dataset.tab; store.set('boTab',S.tab); lab(); });
    const ok=()=>my===S.labSeq && $('#boBody');
    ({perf:perfTab, risk:riskTab, stress:stressTab, trade:tradeTab}[S.tab]||perfTab)(ok).catch(e=>{ if(ok()) $('#boBody').innerHTML=oops(e); console.warn(e); });
  }
  const put = html => { const b=$('#boBody'); b.innerHTML=html; return b; };

  // -------------------------------------------------------- performance ----
  async function perfTab(ok){
    const d=await get('performance', {range:S.range}); if(!ok()) return;
    const head=`<div class="toolbar">${segs('rng',[['1m','1M'],['3m','3M'],['6m','6M'],['1y','1Y']],S.range)}<span class="mutc" style="font-size:12.5px">Today's holdings, as if you'd held these share counts all along. ${T('portfolio_backcast','Not your actual returns')}.</span></div>`;
    const bind=()=>$$('#boBody [data-rng]').forEach(b=>b.onclick=()=>{ S.range=b.dataset.rng; store.set('boRange',S.range); lab(); });
    if(d.error||d.empty){ put(head+`<div class="note">${esc(d.error||d.message)}</div>`+actual(d.actual)); bind(); drawActual(d.actual); return; }
    const s=d.stats, months=d.months;
    const box=(l,v,c,x)=>`<div class="mbox"><div class="l">${l}</div><div class="n ${c||''}">${v}</div>${x?`<small>${x}</small>`:''}</div>`;
    const dayRows=(a)=>a.map(x=>`<tr><td>${day(x.date)}</td><td class="r ${cls(x.pct)}">${pct(x.pct)}</td><td class="r">${usd0(x.dollars)}</td><td class="r">${pct(x.spy)}</td><td>${esc(x.driver)} <span class="mutc">${usd0(x.driver_dollars)}</span></td></tr>`).join('');
    put(head+`<div class="bo-2"><div>${sub('Growth against SPY', `${d.days} trading days, price only`)}<div id="boP1"></div>${sub(T('max_drawdown','Drawdown'), 'fall from the highest point so far')}<div id="boP2"></div></div>
      <div><div class="mgrid bo-k in c3">
        ${box('Return', pct1(s.ret), cls(s.ret), `SPY ${pct1(s.spy_ret)}`)}${box(T('volatility','Volatility'), p1(s.vol), '', `SPY ${p1(s.spy_vol)}`)}${box(T('max_drawdown','Worst drop'), p1(s.max_dd), 'neg', `SPY ${p1(s.spy_max_dd)}`)}
        ${box(T('beta','Beta'), n2(s.beta), '', s.r2!=null?`SPY explains ${Math.round(s.r2*100)}%`:'')}${box(T('alpha','Alpha')+' / yr', pct1(s.alpha), Math.abs(s.alpha_t||0)>=2?cls(s.alpha):'', s.alpha_t==null?'':Math.abs(s.alpha_t)>=2?`t = ${s.alpha_t}`:`t = ${s.alpha_t}, could be luck`)}${box(T('sharpe_ratio','Sharpe ratio'), n2(s.sharpe), '', s.sharpe_se!=null?`± ${(1.96*s.sharpe_se).toFixed(1)} margin`:'')}
        ${box(T('capture_ratio','Up capture'), s.up_capture==null?'—':s.up_capture+'%', '', 'of SPY\'s up days')}${box(T('capture_ratio','Down capture'), s.down_capture==null?'—':s.down_capture+'%', '', 'of SPY\'s down days')}${box('In dollars', usd0(s.dollars), cls(s.dollars), 'over the window')}</div>
        ${sub('Where it came from', 'points of return')}<div id="boP3"></div></div></div>
      <div class="bo-3 bo-row"><div>${sub('Best days')}<div class="bo-scr"><table class="bo-t"><thead><tr><th>Day</th><th class="r">Book</th><th class="r">$</th><th class="r">SPY</th><th>Biggest driver</th></tr></thead><tbody>${dayRows(d.best)}</tbody></table></div></div>
        <div>${sub('Worst days')}<div class="bo-scr"><table class="bo-t"><thead><tr><th>Day</th><th class="r">Book</th><th class="r">$</th><th class="r">SPY</th><th>Biggest driver</th></tr></thead><tbody>${dayRows(d.worst)}</tbody></table></div></div>
        <div>${sub('By month', months.length>1?'first and last are partial':'')}<div id="boP4"></div></div></div>
      ${actual(d.actual)}
      <div class="footnote">Risk-free rate ${(d.rf.rate*100).toFixed(2)}% (${esc(d.rf.source)}). Prices exclude dividends for both lines.${d.left_out.length?` <span class="amb">Left out because ${d.left_out.length===1?'it has':'they have'} no price at the start of this window: ${d.left_out.map(esc).join(', ')}.</span>`:''} These holdings were picked with hindsight, so expect the past to look better than what you'd have really earned.</div>`);
    bind();
    const zip=a=>d.dates.map((x,i)=>[x,a[i]]);
    SFViz.line($('#boP1'), {series:[{name:'Your holdings', pts:zip(d.book), area:true, base:0}, ...(d.spy?[{name:'SPY', pts:zip(d.spy), color:'#9B6BFF', dash:true}]:[])], height:230, fmtY:pct1, hlines:[{y:0}]});
    SFViz.line($('#boP2'), {series:[{name:'Your holdings', pts:zip(d.drawdown), color:'var(--loss)', area:true, base:0}, ...(d.spy_drawdown?[{name:'SPY', pts:zip(d.spy_drawdown), color:'#9B6BFF', dash:true}]:[])], height:130, fmtY:p1, yMax:0, legend:false});
    SFViz.bars($('#boP3'), {items:d.contribution.slice(0,12).map(c=>({label:c.ticker, value:c.points, tip:`<b>${esc(c.ticker)}</b><div>${pct1(c.ret)} on its own</div><div>${usd0(c.dollars)}, ${sgn(c.points,1)} points</div>`, onclick:()=>openTicker(c.ticker)})), fmt:v=>sgn(v,1)});
    SFViz.cols($('#boP4'), {items:months.map(m=>({label:new Date(m.month+'-15T12:00:00').toLocaleDateString(undefined,{month:'short'}), value:m.book, tip:`<b>${esc(m.month)}</b><div>Book ${pct1(m.book)}</div><div>SPY ${pct1(m.spy)}</div>`})), height:170, fmt:v=>v+'%'});
    drawActual(d.actual);
  }
  function actual(a){
    if(!a) return '';
    const t=T('time_weighted_return','Your actual record');
    if(!a.dates) return `<div class="bo-row pad" style="font-size:12.5px"><b>${t}.</b> <span class="mutc">${a.demo?'StockFinder saves the portfolio\'s value once per market day when running on live data. Demo mode doesn\'t record anything.':`${a.days} of ${a.need} days recorded${a.since?` since ${day(a.since)}`:''}. The chart appears at ${a.need}. StockFinder saves one value per market day while it's running.`}</span></div>`;
    return `<div class="bo-row" style="padding:12px 18px 16px">${sub(t, `${a.days} days since ${day(a.since)} · ${pct1(a.ret)} time-weighted · ${usd0(a.net_flow)} net added`)}<div class="bo-2 even" style="margin:0 -18px"><div><div id="boA1"></div></div><div><div id="boA2"></div></div></div>
      <div class="bo-note">Money you added or took out is estimated from changes in share counts and cost, then removed from the return. Dividends and cash aren't included.</div></div>`;
  }
  function drawActual(a){ if(!a?.dates) return; const zip=k=>a.dates.map((x,i)=>[x,a[k][i]]);
    SFViz.line($('#boA1'), {series:[{name:'Your return', pts:zip('book'), area:true, base:0}, ...(a.spy?[{name:'SPY', pts:zip('spy'), color:'#9B6BFF', dash:true}]:[])], height:190, fmtY:pct1});
    SFViz.line($('#boA2'), {series:[{name:'Holdings value', pts:zip('value'), color:'#17A673'}], height:190, fmtY:usdK, legend:true, vlines:a.flow.map((f,i)=>Math.abs(f)>1?{x:a.dates[i], label:usdK(f)}:null).filter(Boolean).slice(-8)}); }

  // --------------------------------------------------------------- risk ----
  async function riskTab(ok){
    const d=await get('risk', {look:S.look}); if(!ok()) return;
    const head=`<div class="toolbar">${segs('look',[['126','6 months'],['252','1 year'],['504','2 years']],S.look)}<span class="mutc" style="font-size:12.5px">${d.n?`Today's weights on ${d.n} shared days, ${day(d.from)} to ${day(d.to)}.`:''} ${d.excluded?.length?`<span class="amb">Too little history, left out: ${d.excluded.map(esc).join(', ')}${d.coverage!=null?`. Covers ${p1(d.coverage)} of your holdings`:''}.</span>`:''}</span></div>`;
    const bind=()=>$$('#boBody [data-look]').forEach(b=>b.onclick=()=>{ S.look=+b.dataset.look; lab(); });
    if(d.error||d.empty){ put(head+`<div class="note">${esc(d.error||d.message)}</div>`); bind(); return; }
    const v=d.var, box=(l,n,x)=>`<div class="mbox"><div class="l">${l}</div><div class="n">${n}</div><small>${x}</small></div>`;
    const top=d.rows[0], mx=Math.max(...d.rows.map(r=>Math.max(r.weight,r.risk)));
    const vr=(l,x,extra)=>`<tr><td class="wrap"><b>${l}</b><br><span class="mutc">${extra}</span></td><td class="r">${usd0(x.hist.var)}<br><span class="mutc">${p1(x.hist.var_pct)}</span></td><td class="r">${usd0(x.hist.cvar)}<br><span class="mutc">${p1(x.hist.cvar_pct)}</span></td><td class="r">${usd0(x.param.var)}<br><span class="mutc">${p1(x.param.var_pct)}</span></td><td class="r">${usd0(x.param.cvar)}<br><span class="mutc">${p1(x.param.cvar_pct)}</span></td></tr>`;
    const heavy=d.rows.filter(r=>r.risk>r.weight*1.25);
    put(head+`<div class="mgrid bo-k">
        ${box(T('volatility','Volatility')+' / yr', p1(d.vol), d.cash!=null?`holdings alone ${p1(d.vol_holdings)}`:'of your holdings')}
        ${box('Last 30 days', p1(d.vol_30d), d.vol_30d>d.vol*1.2?'busier than usual':d.vol_30d<d.vol*.8?'calmer than usual':'about normal')}
        ${box(T('beta','Beta'), n2(d.beta), 'measured against SPY')}
        ${box(T('effective_bets','Effective bets'), d.eff_bets, `from ${d.rows.length} holding${d.rows.length===1?'':'s'}`)}
        ${box(T('hhi','Concentration (HHI)'), d.hhi, `like ${d.eff_n} equal positions`)}
        ${box(T('correlation','Average correlation'), n2(d.avg_corr), d.avg_corr==null?'needs two holdings':'between pairs')}</div>
      <div class="bo-2 even bo-row"><div>${sub(T('risk_contribution','Money vs risk'), 'share of dollars, then share of volatility')}
          ${top?`<div class="bo-note" style="margin:0 0 8px">${esc(top.ticker)} is <b style="color:var(--txt)">${p1(top.weight)}</b> of the money and <b style="color:var(--txt)">${p1(top.risk)}</b> of the risk.${heavy.length>1?` ${heavy.length} holdings carry well over their weight (amber).`:''}</div>`:''}
          <div class="bo-scr"><table class="bo-t"><thead><tr><th>Ticker</th><th style="width:38%">Money / risk</th><th class="r">Weight</th><th class="r">Risk</th><th class="r" title="Its own yearly volatility">Vol</th><th class="r" title="Yearly volatility added per extra dollar">Marginal</th></tr></thead><tbody>
          ${d.rows.slice(0,20).map(r=>`<tr><td>${tkLink(r.ticker)}</td><td><div class="bo-wr"><i style="width:${Math.max(1,r.weight/mx*100)}%"></i><i style="width:${Math.max(1,Math.abs(r.risk)/mx*100)}%;--c:${r.risk<0?'var(--gain)':r.risk>r.weight*1.25?'var(--warn)':'#1FA3CC'}"></i></div></td><td class="r">${p1(r.weight)}</td><td class="r"><b>${p1(r.risk)}</b></td><td class="r">${p1(r.vol)}</td><td class="r">${p1(r.marginal)}</td></tr>`).join('')}</tbody></table></div>
          <div class="bo-note">Risk shares add up to 100%, and their points add up to the ${p1(d.vol)} total.${d.rows.length>20?` Showing 20 of ${d.rows.length}.`:''}</div></div>
        <div>${sub(T('value_at_risk','How bad is a bad day?'), '95% level')}
          <div class="bo-scr"><table class="bo-t"><thead><tr><th></th><th class="r">VaR, past</th><th class="r">${T('expected_shortfall','CVaR')}, past</th><th class="r">VaR, bell curve</th><th class="r">CVaR, bell curve</th></tr></thead><tbody>
          ${vr('1 day', v.day, `${v.day.n} days`)}${vr('1 month', v.month, `${v.month.n} overlapping windows, about ${v.month.independent} independent`)}</tbody></table></div>
          <div class="bo-note">On 1 day in 20 this book would have lost more than ${usd0(v.day.hist.var)}. When it did, the average loss was ${usd0(v.day.hist.cvar)}, and the worst single day was ${usd0(-d.worst_day)}. "Past" replays real days. "Bell curve" assumes a normal distribution, which understates crashes.</div>
          <div id="boR1" style="margin-top:12px"></div></div></div>
      <div class="bo-2 bo-row"><div>${sub(T('correlation','Correlation map'), `ordered so names that move together sit together${d.corr.hidden?` · ${d.corr.hidden} smallest hidden`:''}`)}<div id="boR2" class="bo-heat bo-scr"></div>
          <div class="bo-cl">${d.corr.clusters.length?d.corr.clusters.map((c,i)=>`<span class="chip amb">Cluster ${i+1}: ${c.map(esc).join(', ')}</span>`).join('')+`<span class="mutc" style="font-size:12px">average correlation of ${d.corr.cut} or more, so treat each as closer to one bet</span>`:`<span class="mutc" style="font-size:12px">No group averages ${d.corr.cut} or more, so nothing here behaves like a single bet.</span>`}</div></div>
        <div>${sub(T('liquidity_days','Days to exit'), 'at 10% of average volume')}<div class="bo-scr"><table class="bo-t"><thead><tr><th>Ticker</th><th class="r">Your shares</th><th class="r">Avg daily volume</th><th class="r">Days</th></tr></thead><tbody>
          ${d.liquidity.slice(0,16).map(l=>`<tr><td>${esc(l.ticker)}</td><td class="r">${fmtSh(l.shares)}</td><td class="r">${l.adv==null?'—':big(l.adv)}</td><td class="r ${l.days>1?'amb':''}">${l.days==null?'<span class="mutc" title="No volume data. Mutual funds trade once a day at NAV.">n/a</span>':l.days<.01?'&lt;0.01':l.days.toFixed(2)}</td></tr>`).join('')}</tbody></table></div></div></div>
      <div class="footnote">${esc(d.basis_note||'')} Percentages here are of ${usd0(d.base)}${d.cash!=null?', and cash counts as zero risk':''}. The Exposure panel below uses quoted betas where it has them, so its beta can differ from the measured one here. All of this describes the past ${d.n} days, and correlations tend to rise in a crash.</div>`);
    bind();
    SFViz.cols($('#boR1'), {items:d.histogram.map(h=>({label:usdK(h.x), value:h.n, color:h.x<=-v.day.hist.var?'var(--loss)':'#1FA3CC', tip:`around <b>${usd0(h.x)}</b><div>${h.n} day${h.n===1?'':'s'}</div>`})), height:150, xLabel:'daily gain or loss, red is past the VaR line', fmt:v=>String(Math.round(v))});
    SFViz.heat($('#boR2'), {rows:d.corr.tickers, cols:d.corr.tickers, values:d.corr.values.map((r,i)=>r.map((x,j)=>i===j?null:x)), fmt:n2, max:1});
  }

  // ------------------------------------------------------------- stress ----
  async function stressTab(ok){
    const d=S.st=await get('stress'); if(!ok()) return;
    if(d.empty){ put(`<div class="note">${esc(d.message)}</div>`); return; }
    if(!d.episodes.some(e=>e.id===S.ep)) S.ep=d.episodes[0].id;
    const k=S.shock; if(k.sector && !d.sectors.includes(k.sector)) k.sector=''; if(!d.holdings.some(h=>h.ticker===k.ticker)) k.ticker=d.holdings[0].ticker;
    if(!k.sector){ const by={}; d.holdings.forEach(h=>{ if(d.sectors.includes(h.sector)) by[h.sector]=(by[h.sector]||0)+h.value; }); k.sector=Object.keys(by).sort((a,b)=>by[b]-by[a])[0]||''; }
    const sl=(key,label,min,max)=>`<div class="bo-sl">${label}<input type="range" min="${min}" max="${max}" step="1" value="${k[key]}" data-s="${key}" aria-label="${key}"><b class="num" data-o="${key}">${k[key]?sgn(k[key],0):0}%</b></div>`;
    put(`<div class="bo-2 even"><div>${sub(T('stress_test','If history repeated'), `${usd0(d.base)} book · click one for the breakdown`)}<div class="bo-scr"><table class="bo-t" id="boS1"></table></div>
        <div class="bo-note">${d.demo?'Demo prices are made up, so every episode here uses beta.':'Where a holding\'s price history covers the dates, its real return is used. Otherwise it\'s today\'s beta times the S&P 500 move.'} No holding can lose more than 100%.</div></div>
      <div><div id="boS2"></div></div></div>
      <div class="bo-2 even bo-row"><div>${sub('Build your own shock')}
        ${sl('spy','S&P 500 moves',-60,40)}
        ${d.sectors.length?sl('sector_pct',`<select data-s="sector" aria-label="Sector">${d.sectors.map(s=>`<option ${s===k.sector?'selected':''}>${esc(s)}</option>`).join('')}</select>`,-60,40):''}
        ${sl('ticker_pct',`<select data-s="ticker" aria-label="Holding">${d.holdings.map(h=>`<option ${h.ticker===k.ticker?'selected':''}>${esc(h.ticker)}</option>`).join('')}</select>`,-100,50)}
        <div class="bo-act">${[['Market −10%',{spy:-10}],['Market −20%',{spy:-20}],['Sector −20%',{sector_pct:-20}],['One name −40%',{ticker_pct:-40}],['Reset',{}]].map(([l,o])=>`<button class="sm" data-pre='${JSON.stringify(o)}'>${l}</button>`).join('')}</div>
        <div class="bo-note">The market move goes through each holding's beta. The sector and single-name hits are added on top.${d.holdings.some(h=>h.beta_how==='assumed')?` <span class="amb">No history for ${d.holdings.filter(h=>h.beta_how==='assumed').map(h=>esc(h.ticker)).join(', ')}, so beta is assumed to be 1.</span>`:''}</div></div>
      <div id="boS3"></div></div>`);
    episodes();
    const body=$('#boBody'); let t;
    const sync=()=>body.querySelectorAll('input[data-s]').forEach(i=>{ i.value=k[i.dataset.s]; body.querySelector(`[data-o="${i.dataset.s}"]`).textContent=(k[i.dataset.s]?sgn(k[i.dataset.s],0):0)+'%'; });
    body.querySelectorAll('[data-s]').forEach(i=>i.addEventListener('input', ()=>{ k[i.dataset.s]=i.type==='range'?+i.value:i.value; sync(); clearTimeout(t); t=setTimeout(()=>shock(ok), 90); }));
    body.querySelectorAll('[data-pre]').forEach(b=>b.onclick=()=>{ Object.assign(k, {spy:0, sector_pct:0, ticker_pct:0}, JSON.parse(b.dataset.pre)); sync(); shock(ok); });
    shock(ok);
  }
  function episodes(){
    const d=S.st, mx=Math.max(...d.episodes.map(e=>Math.abs(e.pct)))||1;
    $('#boS1').innerHTML=`<thead><tr><th>Episode</th><th class="r">S&amp;P 500</th><th style="width:26%"></th><th class="r">Your book</th><th class="r">$</th></tr></thead><tbody>${d.episodes.map(e=>`<tr class="click ${e.id===S.ep?'on':''}" data-ep="${e.id}" tabindex="0"><td class="wrap" style="padding-left:6px">${esc(e.name)}<br><span class="mutc">${day(e.start)} to ${day(e.end)}</span></td><td class="r">${pct1(e.spy)}</td><td><i style="display:block;height:8px;border-radius:3px;width:${Math.max(2,Math.abs(e.pct)/mx*100)}%;background:${e.pct<0?'var(--loss)':'var(--gain)'}"></i></td><td class="r ${cls(e.pct)}"><b>${pct1(e.pct)}</b></td><td class="r" style="padding-right:6px">${usd0(e.dollars)}</td></tr>`).join('')}</tbody>`;
    $$('#boS1 [data-ep]').forEach(r=>{ const pick=()=>{ S.ep=r.dataset.ep; episodes(); }; r.onclick=pick; r.onkeydown=ev=>{ if(ev.key==='Enter'){ pick(); $(`#boS1 [data-ep="${S.ep}"]`)?.focus(); } }; });
    const e=d.episodes.find(x=>x.id===S.ep);
    $('#boS2').innerHTML=sub(esc(e.name), e.actual_share?`${e.actual_share}% of the book used real returns`:'all from beta')+`<div class="bo-scr"><table class="bo-t"><thead><tr><th>Holding</th><th>Method</th><th class="r">Return</th><th class="r">Gain or loss</th></tr></thead><tbody>${e.rows.slice(0,18).map(r=>`<tr><td>${tkLink(r.ticker)}</td><td><span class="chip ${r.how==='actual'?'pos':''}">${r.how==='actual'?'real prices':'beta estimate'}</span></td><td class="r ${cls(r.ret)}">${pct1(r.ret)}</td><td class="r">${usd0(r.dollars)}</td></tr>`).join('')}</tbody></table></div>`;
  }
  async function shock(ok){
    const my=S.shSeq=(S.shSeq||0)+1, box=$('#boS3'); let r;
    try{ r=await get('shock', S.shock); }catch(e){ if(ok()&&my===S.shSeq) box.innerHTML=oops(e); return; }
    if(!ok()||my!==S.shSeq||r.empty) return;
    box.innerHTML=`<div style="display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:10px"><span class="bo-big ${cls(r.dollars)}">${usd0(r.dollars)}</span><b class="${cls(r.pct)}">${pct1(r.pct)}</b><span class="mutc">leaves ${usd0(r.base+r.dollars)} of ${usd0(r.base)}</span></div><div id="boS4"></div>`;
    SFViz.bars($('#boS4'), {items:[...r.rows].sort((a,b)=>a.dollars-b.dollars).slice(0,14).map(x=>({label:x.ticker, value:x.dollars, tip:`<b>${esc(x.ticker)}</b> ${pct1(x.ret)}`})), fmt:usd0});
  }

  // ------------------------------------------------------------ what if ----
  B.tryTrade = t => { Object.assign(S.trade, {other:''}, t); S.tab='trade'; store.set('boTab','trade'); lab(); $('#boLab').scrollIntoView({behavior:'smooth', block:'start'}); };
  async function tradeTab(ok){
    const k=S.trade; if(!k.ticker){ k.ticker=S.d?.rows[0]?.ticker||''; k.amount=k.amount||Math.max(100,Math.round((S.d?.account||10000)*.05)); }
    put(`<div class="bo-2 flip"><div>${sub('Try a trade on paper', 'nothing is sent anywhere')}
        <form id="boTF" class="bo-form"><div>${segs('act',[['add','Add'],['trim','Trim'],['replace','Replace']],k.action)}</div>
          <label class="f">${k.action==='replace'?'Sell':'Ticker'}<input type="text" id="boTT" maxlength="12" spellcheck="false" autocomplete="off" value="${esc(k.ticker)}" list="boTL"></label>
          ${k.action==='replace'?`<label class="f">Buy instead<input type="text" id="boTO" maxlength="12" spellcheck="false" autocomplete="off" value="${esc(k.other)}" placeholder="KO"></label>`:''}
          <label class="f">Amount${k.action==='replace'?' (blank = all)':''}<input type="number" step="any" min="0" id="boTA" value="${esc(k.amount)}"></label>
          <div>${segs('unit',[['dollars','$'],['shares','Shares']],k.unit)}</div><button class="primary sm" type="submit">Compare</button>
          <datalist id="boTL">${[...new Set((S.d?.rows||[]).map(r=>r.ticker))].map(t=>`<option value="${esc(t)}">`).join('')}</datalist></form>
        <div id="boT1">${wait('running the numbers…')}</div></div>
      <div>${sub(T('diversification','What would calm this book?'), 'your watchlist and top signals, each at 5%')}<div id="boT2">${wait('testing up to 30 names…')}</div></div></div>
      <div class="footnote">This is arithmetic on past prices, not a recommendation. A stock that lowered volatility last year can still fall this year.</div>`);
    const body=$('#boBody');
    const read=()=>{ k.ticker=$('#boTT').value.trim().toUpperCase(); if($('#boTO')) k.other=$('#boTO').value.trim().toUpperCase(); k.amount=$('#boTA').value; };
    body.querySelectorAll('[data-act]').forEach(b=>b.onclick=()=>{ read(); if(b.dataset.act==='replace'&&k.action!=='replace') k.amount=''; k.action=b.dataset.act; lab(); });
    body.querySelectorAll('[data-unit]').forEach(b=>b.onclick=()=>{ read(); if(k.unit!==b.dataset.unit){ k.unit=b.dataset.unit; k.amount=''; } lab(); });
    $('#boTF').onsubmit=e=>{ e.preventDefault(); read(); trade(ok); };
    trade(ok); divers(ok);
  }
  async function trade(ok){
    const k=S.trade, box=$('#boT1'), my=S.trSeq=(S.trSeq||0)+1;
    const missing=k.action==='replace'?(!k.other&&'Pick a ticker to swap into.'):(!(num(k.amount)>0)&&'Enter an amount to compare.');
    if(!k.ticker||missing){ box.innerHTML=`<div class="note">${missing||'Enter a ticker.'}</div>`; return; }
    box.classList.add('bo-stale'); let r;
    try{ r=await get('whatif', {action:k.action, ticker:k.ticker, other:k.action==='replace'?k.other:'', [k.unit]:k.amount}); }
    catch(e){ if(ok()&&my===S.trSeq){ box.classList.remove('bo-stale'); box.innerHTML=`<div class="warnbox" style="margin-top:12px">${esc(e.message)}</div>`; } return; }
    if(!ok()||my!==S.trSeq) return; box.classList.remove('bo-stale');
    const b=r.before, a=r.after, n=r.name;
    const line=(l,x,y,f,good)=>{ if(x==null&&y==null) return ''; const dv=x!=null&&y!=null?y-x:null, c=dv==null||!good||Math.abs(dv)<.005?'mutc':dv*good>0?'pos':'amb'; return `<tr><td>${l}</td><td class="r">${f(x)}</td><td class="r"><b>${f(y)}</b></td><td class="r ${c}">${dv==null?'—':Math.abs(dv)<.005?'same':(dv>0?'+':'')+f(dv)}</td></tr>`; };
    const secs=[...new Set([...Object.keys(b.sectors),...Object.keys(a.sectors)])].filter(s=>Math.abs((a.sectors[s]||0)-(b.sectors[s]||0))>=.05);
    const what=r.action==='replace'?`Sell ${fmtSh(r.shares)} ${esc(r.ticker)}, buy ${fmtSh(r.other_shares)} ${esc(r.other)}`:`${r.action==='add'?'Buy':'Sell'} ${fmtSh(r.shares)} ${esc(r.ticker)} at ${money(r.prices[r.ticker])}`;
    const lim=(list,c,pre)=>list.map(x=>`<div class="${c}">${pre} ${esc(x.message)}</div>`).join('');
    box.innerHTML=`<div class="bo-note" style="margin:14px 0 6px"><b style="color:var(--txt)">${what}</b>, about ${usd0(r.dollars)}.</div><div class="bo-scr"><table class="bo-t"><thead><tr><th></th><th class="r">Now</th><th class="r">After</th><th class="r">Change</th></tr></thead><tbody>
      ${Object.keys(a.weights).map(t=>line(`${esc(t)} weight`, b.weights[t], a.weights[t], p1)).join('')}
      ${line(T('volatility','Volatility'), b.vol, a.vol, p1, -1)}${line(T('beta','Beta'), b.beta, a.beta, n2)}${line(T('value_at_risk','1-day VaR 95%'), b.var, a.var, usd0, -1)}${line(T('expected_shortfall','1-day CVaR 95%'), b.cvar, a.cvar, usd0, -1)}
      ${line(T('effective_bets','Effective bets'), b.eff_bets, a.eff_bets, n2, 1)}${line('Top 3 holdings', b.top3, a.top3, p1, -1)}${secs.map(s=>line(esc(s), b.sectors[s]||0, a.sectors[s]||0, p1)).join('')}${line('Cash', b.cash, a.cash, usd0)}</tbody></table></div>
      ${n?`<div class="bo-note">${esc(n.ticker)} runs at ${p1(n.vol)} volatility with a ${n2(n.beta)} beta.${n.corr!=null?` Its correlation with the rest of your book is <b style="color:var(--txt)">${n2(n.corr)}</b>.`:''}${n.risk_share!=null?` Afterwards it would carry ${p1(n.risk_share)} of the risk.`:''} Based on ${n.n} days.</div>`:''}
      <div class="bo-lim">${lim(r.new_breaches,'warnbox','New limit broken:')}${lim(r.fixed,'okbox','Back inside your limit:')}${r.still.length?`<div class="mutc">Already over before and after: ${r.still.map(x=>esc(x.key)).join(', ')}.</div>`:''}${!r.new_breaches.length&&!r.fixed.length&&!r.still.length?`<div class="okbox">Inside every limit you've set.</div>`:''}</div>
      ${r.action==='add'&&b.cash!=null?`<div class="bo-note">This buy spends cash, which has no volatility, so the total can rise even for a calming stock. The list of calmer names trims your other holdings instead.</div>`:''}
      ${r.notes.map(x=>`<div class="bo-note">${esc(x)}</div>`).join('')}`;
  }
  async function divers(ok){
    let d; try{ d=S.dv=await get('diversifiers'); }catch(e){ if(ok()) $('#boT2').innerHTML=oops(e); return; }
    if(!ok()) return; const el=$('#boT2');
    if(!d.rows?.length){ el.innerHTML=`<div class="note">${esc(d.message||'None of these names has enough price history to test.')}</div>`; return; }
    const mx=Math.max(...d.rows.map(r=>Math.abs(r.change)))||1;
    el.innerHTML=`<div class="bo-scr"><table class="bo-t"><thead><tr><th>Ticker</th><th class="r">Change in volatility</th><th style="width:20%"></th><th class="r">${T('correlation','Correlation')}</th><th class="r">Own vol</th><th class="r">Beta</th><th>Sector</th><th></th></tr></thead><tbody>
      ${d.rows.slice(0,15).map((r,i)=>`<tr><td>${tkLink(r.ticker)}${r.is_degen?'<span class="bdg new">degen</span>':''}${r.watching?'<span class="bdg watch">watch</span>':''}</td><td class="r ${r.change<0?'pos':'amb'}"><b>${pct1(r.change)}</b></td><td><i style="display:block;height:7px;border-radius:3px;width:${Math.max(2,Math.abs(r.change)/mx*100)}%;background:${r.change<0?'var(--gain)':'var(--warn)'}"></i></td><td class="r">${n2(r.corr)}</td><td class="r">${p1(r.vol)}</td><td class="r">${n2(r.beta)}</td><td class="mutc">${esc(r.sector||'—')}</td><td><button class="sm ghost" data-try="${i}">Try it</button></td></tr>`).join('')}</tbody></table></div>
      <div class="bo-note">Each row swaps 5% of the holdings into that name, trimming everything else evenly. ${d.tested} tested${d.skipped.length?`, ${d.skipped.length} skipped for short history`:''}. Differences under about 1% are noise.</div>`;
    el.querySelectorAll('[data-try]').forEach(b=>b.onclick=()=>B.tryTrade({action:'add', ticker:d.rows[+b.dataset.try].ticker, unit:'dollars', amount:Math.round(d.invested*.05)}));
  }

  // =========================================================== long-term ====
  const PER={weekly:52, biweekly:26, semimonthly:24, monthly:12};
  B.plan = function(el, d){
    if(!el) return;
    const s=d.settings||{}, t=d.totals||{};
    if(!S.plan){ const m=(s.dca_amount||0)*(PER[s.dca_frequency]||12)/12;
      S.plan={mc:{start:Math.round(t.value||10000), monthly:Math.round(m||500), years:25, growth:7, vol:16, inflation:2.5, raise_pct:0, fee:0.05, goal:500000}, method:'lognormal', real:true, fee_a:0.05, fee_b:0.75, short:24, long:15}; }
    const P=S.plan, f=(k,l,step=1,o=P.mc)=>`<label class="f">${l}<input type="number" step="${step}" data-p="${k}" value="${o[k]}"></label>`;
    el.innerHTML=`<div class="panel" style="margin-top:14px">${ph('perf',T('monte_carlo','Range of outcomes'),'1,500 simulated futures', segs('mth',[['lognormal','Assumed spread'],['bootstrap','Resample real months']],P.method)+' '+segs('real',[['1','Today\'s dollars'],['0','Future dollars']],P.real?'1':'0'))}
        <div class="pad bo-in" id="boMI">${f('start','Starting balance $',100)}${f('monthly','Each month $',50)}${f('raise_pct','Raise it yearly %',.5)}${f('years','Years')}${f('growth','Typical growth %/yr',.5)}${P.method==='lognormal'?f('vol','Volatility %/yr',1):''}${f('fee','Fund fees %/yr',.05)}${f('inflation','Inflation %/yr',.5)}${f('goal','Goal $',10000)}</div>
        <div id="boM">${wait('simulating…')}</div></div>
      <div class="grid g2" style="margin-top:14px"><div class="panel">${ph('scale',T('fee_drag','What fees cost'),'same plan, two funds')}<div class="pad bo-in" id="boFI">${f('fee_a','Fund A fee %/yr',.01,P)}${f('fee_b','Fund B fee %/yr',.01,P)}</div><div class="pad" id="boF" style="padding-top:0">${wait('…')}</div></div>
        <div class="panel">${ph('rotate',T('tax_loss_harvesting','Losses you could harvest'),'taxable accounts only')}<div class="pad bo-in" id="boHI">${f('short','Short-term tax rate %',1,P)}${f('long','Long-term tax rate %',1,P)}</div><div id="boH">${wait('checking your lots…')}</div></div></div>`;
    let t1, t2; const soon=(fn,ms=350)=>setTimeout(fn,ms);
    $$('#boMI input',el).forEach(i=>i.addEventListener('input',()=>{ P.mc[i.dataset.p]=i.value; clearTimeout(t1); t1=soon(()=>{ mc(); fees(); }); }));
    $$('#boFI input',el).forEach(i=>i.addEventListener('input',()=>{ P[i.dataset.p]=i.value; clearTimeout(t1); t1=soon(fees); }));
    $$('#boHI input',el).forEach(i=>i.addEventListener('input',()=>{ P[i.dataset.p]=i.value; clearTimeout(t2); t2=soon(harvest); }));
    el.querySelectorAll('[data-mth]').forEach(b=>b.onclick=()=>{ P.method=b.dataset.mth; B.plan(el, d); });
    el.querySelectorAll('[data-real]').forEach(b=>b.onclick=()=>{ P.real=b.dataset.real==='1'; B.plan(el, d); });
    mc(); fees(); harvest();
  };
  async function mc(){
    const P=S.plan, box=$('#boM'), my=P.s1=(P.s1||0)+1; let r;
    try{ r=await get('projection', {...P.mc, method:P.method, real:P.real?1:0}); }catch(e){ if(my===P.s1&&box?.isConnected) box.innerHTML=oops(e); return; }
    if(my!==P.s1||!box?.isConnected) return;
    const F=r.fan, last=r.years, x=k=>F[k].map((v,i)=>[i,v]), g=r.goal, cell=k=>usdK(F[k][last]), h=r.history;
    box.innerHTML=`<div class="bo-2 bo-row"><div><div id="boM1"></div></div><div>
        ${g?`<div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap"><span class="bo-big">${Math.round(g.prob)}%</span><span class="mutc">of runs reach ${usdK(g.amount)} within ${last} years (± ${g.margin} simulation error)</span></div>
          <div style="margin:8px 0 12px">${kv('Monthly amount for a 50% chance', usd0(g.monthly_50))}${kv('Monthly amount for an 80% chance', usd0(g.monthly_80))}</div>`:'<div class="bo-note" style="margin:0 0 12px">Set a goal to see how often the simulations reach it.</div>'}
        <table class="bo-t"><thead><tr><th>After ${last} years</th><th class="r">Balance${r.real?', today\'s $':''}</th></tr></thead><tbody>${[['p95','Lucky (1 in 20 do better)'],['p75','Good (1 in 4 do better)'],['p50','Middle'],['p25','Poor (1 in 4 do worse)'],['p5','Unlucky (1 in 20 do worse)']].map(([k,l])=>`<tr><td>${l}</td><td class="r"><b>${cell(k)}</b></td></tr>`).join('')}<tr><td>You put in</td><td class="r">${usdK(r.put_in[last])}</td></tr></tbody></table>
        <div style="margin-top:10px">${kv('Runs that end below what you put in', p1(r.below_put_in))}${kv('Deepest fall along the way, middle run', r.typical_drawdown+'%')}${kv('Deepest fall, unlucky run', r.bad_drawdown+'%')}</div></div></div>
      <div class="footnote">${h?`Resamples six-month stretches from ${h.months} real months of ${h.mix.map(esc).join(', ')} (${esc(h.from)} to ${esc(h.to)}, ${p1(h.vol)} volatility), shifted so typical growth matches your ${esc(P.mc.growth)}%. Five years is a short sample.${r.demo?' Demo prices are made up.':''}`:'Monthly returns are random draws from a bell curve on log returns with your growth and volatility. Real markets have fatter tails and long slumps.'} The growth rate is your assumption and drives most of the result. Taxes aren't included. This isn't a forecast.</div>`;
    const c='#1FA3CC';
    SFViz.line($('#boM1'), {xType:'num', xLabel:'year', height:330, fmtY:usdK, fmtX:v=>String(Math.round(v)), yMin:0, series:[{name:'Top 5%', pts:x('p95'), color:c, width:1, area:true, lower:x('p5')},{name:'Top 25%', pts:x('p75'), color:c, width:1, area:true, lower:x('p25')},{name:'Middle', pts:x('p50'), color:'var(--txt)', width:2.5},{name:'Bottom 25%', pts:x('p25'), color:c, width:1},{name:'Bottom 5%', pts:x('p5'), color:c, width:1},{name:'You put in', pts:r.put_in.map((v,i)=>[i,v]), color:'#D98A1F', dash:true}], hlines:g?[{y:g.amount, label:'goal'}]:[]});
  }
  async function fees(){
    const P=S.plan, box=$('#boF'), my=P.s2=(P.s2||0)+1; let r;
    try{ r=await get('fees', {start:P.mc.start, monthly:P.mc.monthly, years:P.mc.years, growth:P.mc.growth, fee_a:P.fee_a, fee_b:P.fee_b}); }catch(e){ if(my===P.s2&&box?.isConnected) box.innerHTML=`<div class="warnbox">${esc(e.message)}</div>`; return; }
    if(my!==P.s2||!box?.isConnected) return;
    box.innerHTML=`<div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin-bottom:8px"><span class="bo-big">${usd0(r.gap)}</span><span class="mutc">less after ${r.years} years in the pricier fund (${p1(r.gap_pct)} of the balance)</span></div><div id="boF1"></div>
      <div class="bo-note">Steady ${esc(P.mc.growth)}% growth before fees, in future dollars, using the plan above. Against a free fund, A costs ${usd0(r.cost_a)} and B costs ${usd0(r.cost_b)} over the whole period.</div>`;
    const y=a=>a.map((v,i)=>[i,v]);
    SFViz.line($('#boF1'), {xType:'num', xLabel:'year', height:200, fmtY:usdK, fmtX:v=>String(Math.round(v)), yMin:0, series:[{name:`A: ${P.fee_a}%`, pts:y(r.a), color:'#17A673'},{name:`B: ${P.fee_b}%`, pts:y(r.b), color:'#D98A1F'}]});
  }
  async function harvest(){
    const P=S.plan, box=$('#boH'), my=P.s3=(P.s3||0)+1; let r;
    try{ r=await get('harvest', {short:P.short, long:P.long}); }catch(e){ if(my===P.s3&&box?.isConnected) box.innerHTML=oops(e); return; }
    if(my!==P.s3||!box?.isConnected) return;
    const foot=`<div class="footnote">Rough value is loss × your rate. It assumes you have gains to offset. Beyond that, US rules let up to $3,000 a year of net losses offset ordinary income and carry the rest forward. ${r.sheltered?`${r.sheltered} losing position${r.sheltered===1?'':'s'} in an IRA or 401(k) left out, since losses there don't count. `:''}Not tax advice.</div>`;
    if(!r.rows.length){ box.innerHTML=`<div class="note">No taxable position is down by more than ${usd0(r.min_loss)}.</div>${foot}`; return; }
    box.innerHTML=`${r.sample?`<div class="pad" style="padding-top:0"><div class="infobox">${ic('flask',13)} From the demo sample book.</div></div>`:''}<div class="bo-scr"><table><thead><tr><th>Position</th><th>Held</th><th>Loss</th><th>Rough value</th><th>${T('wash_sale','Wash sale')} check</th></tr></thead><tbody>
      ${r.rows.slice(0,12).map(x=>`<tr><td>${tkLink(x.ticker)}<br><small class="mutc">${esc(x.where)}${x.account?' · '+esc(x.account):''}</small></td><td>${x.term?esc(x.term)+'-term':'<span class="mutc">unknown</span>'}${x.term==='short'&&x.days_to_long!=null?`<br><small class="mutc">${x.days_to_long}d to long</small>`:''}</td><td class="neg">${money(x.loss)}<br><small>${pct1(x.loss_pct)}</small></td><td>${money(x.value)}</td><td class="wrap">${x.flags.length?`<span class="amb">${x.flags.map(esc).join(' ')}</span>`:'<span class="mutc">No buys found in the last 30 days</span>'}</td></tr>`).join('')}</tbody></table></div>
      <div class="pad" style="font-size:12.5px">${kv('Losses with no wash-sale flag', money(r.clear_loss))}${kv('Rough tax value of those', money(r.value))}${kv('If sold today, wait to rebuy until', day(r.rebuy_after))}<div class="bo-note">The check covers lots you entered, linked accounts and your paycheck plan. It can't see a spouse's account, dividend reinvestment or lookalike funds.</div></div>${foot}`;
  }

  // ------------------------------------------------------- registrations ----
  SF.cmds.push({label:'Portfolio: try a trade (what if)', icon:'flask', hint:'action', run:()=>{ S.tab='trade'; store.set('boTab','trade'); go('portfolio'); }});
  SF.cmds.push({label:'Portfolio: stress test', icon:'shield', hint:'action', run:()=>{ S.tab='stress'; store.set('boTab','stress'); go('portfolio'); }});
  SF.cmds.push({label:'Portfolio: risk breakdown', icon:'scale', hint:'action', run:()=>{ S.tab='risk'; store.set('boTab','risk'); go('portfolio'); }});
  const W=['portfolio','Portfolio → Portfolio lab'], L=['invest','Long-term'];
  const terms=[
{id:'portfolio_backcast', term:'Back-cast (today\'s holdings, held all along)', cat:'risk', short:'Replays the shares you own now over past prices. It describes your current mix, not what you actually earned.',
 body:'StockFinder multiplies each holding\'s current share count by its price on every past day and adds them up. If you bought NVDA last week, the back-cast still pretends you held it all year.',
 why:'It shows how bumpy the book you own today is, how it moves with the market and which names drive it.', watch:'You chose these stocks partly because they went up, so the back-cast nearly always flatters you. Compare your actual record once enough days are saved.', where:W, related:['survivorship_bias','max_drawdown','time_weighted_return']},
{id:'time_weighted_return', term:'Time-weighted return', cat:'risk', short:'Your return with deposits and withdrawals taken out, so adding money doesn\'t look like a gain.',
 body:'Each day\'s return is worked out separately, adjusting for money that came in or out, then the days are chained together. Put $5,000 into a $10,000 account and the value jumps 50%, but the time-weighted return that day is only what the investments did.',
 why:'It\'s the fair way to compare yourself with SPY. StockFinder saves one value per market day and estimates deposits from changes in share counts and cost.', watch:'Deposits are estimates here. It also says nothing about whether you added money at good or bad times.', where:W, related:['benchmark','portfolio_backcast']},
{id:'sharpe_ratio', term:'Sharpe ratio', cat:'risk', short:'Return above cash, divided by volatility. How much you were paid for each unit of bumpiness.',
 body:'(Average yearly return − risk-free rate) ÷ yearly volatility. Earning 12% with cash at 4% and 16% volatility gives 0.5. The long-run figure for the US stock market is roughly 0.4 to 0.5.',
 why:'Two portfolios with the same return aren\'t equal if one swung twice as hard to get there.', watch:'One year of data gives a margin of about ±2, which is wider than most differences people argue about.', where:W, related:['volatility','alpha','benchmark']},
{id:'alpha', term:'Alpha', cat:'risk', short:'Return left over after accounting for how much market risk (beta) you took.',
 body:'If your book has a beta of 1.5 and the market beat cash by 10%, you\'d expect to beat cash by 15%. Anything above or below that is alpha. The <b>t-stat</b> says how far alpha is from zero compared with its noise. Below about 2 it could easily be luck.',
 why:'A high-beta book looks brilliant in a rising market. Alpha checks whether it was more than that.', watch:'On a back-cast, alpha mostly shows hindsight in what you picked.', where:W, related:['beta','t_stat','sharpe_ratio']},
{id:'capture_ratio', term:'Up and down capture', cat:'risk', short:'How much of the market\'s good days and bad days you got. 120% up and 90% down would be a nice pair.',
 body:'Add up your returns on days SPY rose and divide by SPY\'s total on those days. Do the same for days it fell. Above 100% means you moved more than the market in that direction.',
 why:'Beta gives one number for both directions. Capture shows whether you fall harder than you rise.', watch:'Uses single days and simple sums, so it differs a little from the monthly version funds publish.', where:W, related:['beta','max_drawdown']},
{id:'value_at_risk', term:'Value at risk (VaR)', cat:'risk', short:'A loss you\'d expect to exceed only 1 day in 20 (at the 95% level).',
 body:'<b>Past</b> applies the last year\'s real daily moves to today\'s holdings and reads off the worst 5%. <b>Bell curve</b> takes volatility × 1.645. If the past figure is larger, your losses have fatter tails than a bell curve.',
 why:'It turns "19% volatility" into dollars you can picture losing on an ordinary bad day.', watch:'VaR is the edge of the bad days, not the worst case. One day in 20 is about once a month, and a crash can be many times larger.', where:W, related:['expected_shortfall','volatility','stress_test']},
{id:'expected_shortfall', term:'CVaR (expected shortfall)', cat:'risk', short:'The average loss on the days that are worse than VaR.',
 body:'VaR says how often you cross a line. CVaR says how far past it you land on average. With a $500 VaR and a $900 CVaR, the 1-in-20 days cost about $900.',
 why:'Two books can share a VaR while one has far nastier worst days. CVaR separates them.', watch:'With a year of prices it averages only about 13 days.', where:W, related:['value_at_risk','max_drawdown']},
{id:'risk_contribution', term:'Risk contribution', cat:'risk', short:'The share of your portfolio\'s swings that comes from one holding. Often very different from its share of the money.',
 body:'It combines how big a position is, how volatile it is and how much it moves with everything else you own. The shares add up to 100%. A position can be 6% of the money and 19% of the risk. <b>Marginal</b> is how much yearly volatility one more dollar in it would add.',
 why:'It shows which position to look at first when the book feels too jumpy.', watch:'Built from past correlations, which shift. A negative share means the holding has been offsetting the others.', where:W, related:['correlation','volatility','effective_bets','concentration_risk']},
{id:'effective_bets', term:'Effective number of bets', cat:'risk', short:'How many truly separate bets your holdings add up to. Ten tech stocks might only be two or three.',
 body:'StockFinder uses the squared diversification ratio: the weighted average of each holding\'s volatility divided by the portfolio\'s, squared. Four unrelated, equally risky positions score 4. Four that move in lockstep score 1.',
 why:'Counting tickers overstates how spread out you are.', watch:'A broad fund counts as one holding here even though it owns hundreds of companies.', where:W, related:['correlation','hhi','diversification']},
{id:'hhi', term:'Concentration index (HHI)', cat:'risk', short:'Adds up the squared weights. 1.0 is everything in one stock; ten equal positions score 0.10.',
 body:'Squaring makes large positions count for much more than small ones. One divided by HHI gives the number of equal-sized positions that would be just as concentrated.',
 why:'A single number for how top-heavy the money is, before thinking about correlation.', watch:'It only looks at sizes. Ten equal chip stocks still get a good score.', where:W, related:['effective_bets','concentration_risk']},
{id:'liquidity_days', term:'Days to exit', cat:'risk', short:'How long selling would take if you stayed under 10% of the stock\'s daily volume, so you don\'t push the price.',
 body:'Your shares ÷ (10% × the average daily volume over the last 20 days). For large companies this is a tiny fraction of a day at personal account sizes.',
 why:'It flags small, thinly traded names where getting out could cost you.', watch:'Volume often dries up exactly when everyone wants out.', where:W, related:['dollar_volume','slippage','bid_ask_spread']},
{id:'stress_test', term:'Stress test', cat:'risk', short:'What your current holdings might lose if a past crash, or one you make up, happened now.',
 body:'If a holding has prices for those dates, its real return is used. If not, StockFinder multiplies its beta today by what the S&P 500 did. Each row says which method it used.',
 why:'Volatility describes normal times. This asks about the times that aren\'t.', watch:'A beta estimate misses company-specific trouble, and betas usually rise in a panic. No two crashes hit the same stocks.', where:W, related:['beta','value_at_risk','max_drawdown']},
{id:'diversification', term:'Diversification', cat:'risk', short:'Owning things that don\'t all fall together, so one bad story doesn\'t sink everything.',
 body:'Adding a stock lowers portfolio volatility when its own swings are small or don\'t line up with what you already own. That\'s why even a jumpy stock can calm a book if its correlation is low enough.',
 why:'The What if tab tests names from your watchlist and signals at a 5% weight and ranks them by how much they\'d have calmed your book.', watch:'Low past correlation can be chance, and it often disappears in a crash. This measures risk, not whether a stock is any good.', where:W, related:['correlation','effective_bets','risk_contribution']},
{id:'open_risk', term:'Open risk', cat:'risk', short:'What you\'d lose from today\'s prices if every stop were hit.',
 body:'For each holding: (price now − the first stop it would reach) × shares, added up. The first stop is whichever is higher, the stop loss or the trailing stop. Holdings without their own rule use your defaults from Settings.',
 why:'One number for how much you\'ve agreed to lose. Many traders cap it around 5% to 6% of the account.', watch:'A stop in StockFinder is an alert, not an order. Prices can also gap below it overnight.', where:['portfolio','Portfolio'], related:['stop_loss','trailing_stop','risk_per_trade','gap']},
{id:'monte_carlo', term:'Monte Carlo simulation', cat:'invest', short:'Runs your plan through 1,500 random futures to show a range of outcomes instead of one line.',
 body:'Each run draws a random return every month and tracks your balance. Sorting the runs gives the fan: half end above the middle line, and 1 in 20 ends below the bottom one. <b>Resample real months</b> uses six-month stretches of actual returns instead of a bell curve.',
 why:'A steady 7% line hides that the same plan can end far higher or lower depending on luck.', watch:'The result depends mostly on the growth you type in. Nobody knows what that number will be.', where:L, related:['compounding','volatility','dollar_cost_averaging']},
{id:'fee_drag', term:'Fee drag', cat:'invest', short:'What a fund\'s yearly fee costs you over decades, including the growth those fees would have earned.',
 body:'A 0.75% fee sounds small, but it comes out every year and the missing money stops compounding. Over 25 years it can take more than a tenth of the final balance.',
 why:'Fees are one of the few parts of a return you can know in advance.', watch:'A higher fee can be the only option in a 401(k). An employer match usually outweighs it.', where:L, related:['expense_ratio','compounding']},
{id:'tax_loss_harvesting', term:'Tax-loss harvesting', cat:'invest', short:'Selling something at a loss in a taxable account so the loss can offset gains or some income.',
 body:'Losses first cancel gains. In the US, up to $3,000 a year of what\'s left can offset ordinary income, and the rest carries forward. If you buy the same thing within 30 days before or after, the <a data-term="wash_sale">wash sale</a> rule blocks the loss for now.',
 why:'The Long-term page lists taxable positions at a loss and checks for buys that would trigger a wash sale, including your planned paycheck buys.', watch:'It mostly delays tax, because the replacement has a lower cost basis. Don\'t let the tax saving pick your investments.', where:L, related:['wash_sale','cost_basis','short_term_capital_gains']},
  ];
  // another module may define one of these too; first one in wins
  SF.terms.push(...terms.filter(t=>!SF.terms.some(x=>x.id===t.id)));
})();
