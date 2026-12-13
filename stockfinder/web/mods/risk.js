// risk module (v2.5) — see /static/sf-registry.js
// Position-size calculator (ticker drawer + command palette modal), Exposure &
// limits panel on Portfolio and Paper, risk_limit alerts, glossary + guide.
// Everything is advisory: nothing here places or blocks an order.
'use strict';
(function(){
  const R = window.SFRisk = {};
  const num = v => { const f=parseFloat(v); return isFinite(f) ? f : null; };
  const f1 = n => n==null||isNaN(n) ? '—' : Number(n).toFixed(1)+'%';
  const qs = o => Object.entries(o).filter(([,v])=>v!=null&&v!=='').map(([k,v])=>encodeURIComponent(k)+'='+encodeURIComponent(v)).join('&');
  const VERD = {ok:['pos','check','Within your limits'], caution:['amb','flag','Caution'], blocked:['neg','shield','Breaks your rules']};
  const planLink = () => (window.SF && SF.views && SF.views.journal)
    ? ` <a href="#" onclick="closeModal();closeDrawer();go('journal');return false">Write a trade plan →</a>` : '';

  SF.css(`
.rkd{margin-top:12px;background:var(--panel2);border:1px solid var(--line);border-radius:8px;min-width:0}
.rkd>summary{display:flex;align-items:center;gap:8px;padding:8px 12px;cursor:pointer;font-size:12.5px}
.rkd>summary .ico{color:var(--accent)}
.rkd[open]>summary{border-bottom:1px solid var(--line)}
.rkd .rkbody{padding:10px 12px 12px}
.rkin{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px}
.rkin input{min-width:0;width:100%;padding:5px 8px}
.rkin label.f>span{display:flex;gap:4px;align-items:baseline;white-space:nowrap;overflow:hidden}
.rkctl{display:flex;align-items:center;gap:8px;margin-top:8px;flex-wrap:wrap;font-size:11.5px}
.rkout{margin-top:10px}
.rkout .mgrid .mbox .n small{font-size:11px;font-weight:400;color:var(--mut)}
.rktg{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:8px;font-size:11.5px}
.rktg .chip{font-size:11px;padding:2px 8px}
.rktg .chip b{color:var(--txt)}
.rkw{margin-top:8px;padding:7px 12px;font-size:12px}
.rkchk{margin-top:10px;padding:9px 12px;border-radius:8px;border:1px solid var(--line);background:var(--panel);font-size:12.5px;line-height:1.5}
.rkchk .vh{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.rkchk ul{margin:6px 0 0;padding-left:18px;color:var(--mut);font-size:12px}
.rkchk ul li.b{color:var(--red)} .rkchk ul li.c{color:var(--amber)}
.rkchk .imp{display:flex;gap:6px 14px;flex-wrap:wrap;margin-top:6px;font-size:11.5px;color:var(--mut)}
.rkchk .imp b{color:var(--txt);font-weight:600}
#rkExp .rkcols{grid-template-columns:repeat(2,minmax(0,1fr));gap:0}
#rkExp .rkcols>div{min-width:0;padding:4px 16px 12px}
#rkExp .rkcols>div+div{border-left:1px solid var(--line)}
@media (max-width:900px){#rkExp .rkcols{grid-template-columns:1fr}#rkExp .rkcols>div+div{border-left:none;border-top:1px solid var(--line)}}
.rkh{font-size:10.5px;text-transform:uppercase;letter-spacing:.5px;color:var(--mut);padding:8px 0 6px;display:flex;gap:8px;align-items:baseline}
.rkh .spacer{flex:1}
.rkrow{display:grid;grid-template-columns:minmax(64px,128px) minmax(0,1fr) 52px;gap:10px;align-items:center;padding:3px 0;font-size:12.5px}
.rkrow .rkl{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rkrow .rkv{text-align:right}
.rkt{position:relative;height:8px;background:var(--panel2);border-radius:6px}
.rkt>i{position:absolute;left:0;top:0;bottom:0;border-radius:6px;background:linear-gradient(90deg,var(--accent),var(--accent2))}
.rkt>i.over{background:var(--amber)} .rkt>i.ex{background:var(--line2)}
.rkt>b{position:absolute;top:-3px;bottom:-3px;width:0;border-left:1.5px dashed var(--mut)}
.rkbr{padding:10px 16px 0;display:grid;gap:6px}
.rkbr .warnbox{padding:7px 12px}
#rkExp .mgrid{padding:12px 16px 0}
#rkExp .rkset{border-top:1px solid var(--line)}
.rkm .rkin,.rkm .mgrid{grid-template-columns:repeat(2,minmax(0,1fr))}
`);

  // ------------------------------------------------------------ calculator ---
  // mount(root, {ticker, price}) renders the calculator into root and keeps it
  // live. Sizing runs server-side via GET /api/risk/size (rawApi: no client
  // cache, and a GET doesn't wipe the app cache the way a POST would).
  R.mount = function(root, opt){
    const st = {tk:opt.ticker, src:'portfolio', touched:{}, seq:0, atrStop:null};
    root.innerHTML = `<div class="rkin">
        <label class="f"><span>Entry $</span><input data-k="entry" type="number" step="any" min="0" value="${opt.price??''}"></label>
        <label class="f"><span>${T('stop_loss','Stop')} $</span><input data-k="stop" type="number" step="any" min="0"></label>
        <label class="f"><span>Account $</span><input data-k="account" type="number" step="any" min="0"></label>
        <label class="f"><span>${T('risk_per_trade','Risk')} %</span><input data-k="risk_pct" type="number" step="any" min="0" max="10"></label></div>
      <div class="rkctl"><div class="segs sm"><button type="button" class="seg on" data-src="portfolio">Real account</button><button type="button" class="seg" data-src="paper">Paper</button></div>
        <span class="mutc rkatr"></span><span class="spacer" style="flex:1"></span></div>
      <div class="rkout"><span class="loader sm"></span> <span class="mutc">sizing…</span></div>`;
    const inp = k => root.querySelector(`[data-k="${k}"]`);
    let t=null;
    const run = async () => {
      const my = ++st.seq, out = root.querySelector('.rkout');
      const q = {ticker:st.tk, source:st.src, entry:inp('entry').value};
      for(const k of ['stop','account','risk_pct']) if(st.touched[k]) q[k]=inp(k).value;
      let d;
      try{ d = await rawApi('/api/risk/size?'+qs(q)); }
      catch(e){ if(my===st.seq) out.innerHTML=`<div class="warnbox rkw">${esc(e.message)}</div>`; return; }
      if(my!==st.seq || !root.isConnected) return;
      if(!st.touched.stop && d.stop!=null) inp('stop').value=d.stop;
      if(!st.touched.account && d.account!=null) inp('account').value=d.account;
      if(!st.touched.risk_pct) inp('risk_pct').value=d.risk_pct;
      if(!inp('entry').value && d.entry) inp('entry').value=d.entry;
      const a=d.atr_info||{};
      st.atrStop=a.suggested_stop;
      root.querySelector('.rkatr').innerHTML = a.atr!=null
        ? `${T('atr','ATR')} ${money(a.atr)} (${Number(a.atr_pct).toFixed(1)}%/day) · 2×ATR stop <b>${money(a.suggested_stop)}</b>`
          + (st.touched.stop ? ` <a href="#" data-reset="1">use it</a>` : '') : (a.note?esc(a.note):'');
      out.innerHTML = R.result(d);
    };
    const later = () => { clearTimeout(t); t=setTimeout(run, 320); };
    root.querySelectorAll('[data-k]').forEach(el=>el.addEventListener('input', ()=>{ st.touched[el.dataset.k]=true; later(); }));
    root.querySelectorAll('[data-src]').forEach(b=>b.onclick=()=>{ st.src=b.dataset.src;
      root.querySelectorAll('[data-src]').forEach(x=>x.classList.toggle('on', x===b));
      st.touched.account=false; inp('account').value=''; run(); });
    root.addEventListener('click', e=>{ if(e.target.closest('[data-reset]')){ e.preventDefault();
      st.touched.stop=false; if(st.atrStop!=null) inp('stop').value=st.atrStop; run(); } });
    run();
  };

  R.result = function(d){
    const warn = (d.warnings||[]).map(w=>`<div class="warnbox rkw">${esc(w)}</div>`).join('');
    if(!d.ok && !d.shares) return warn || '<div class="warnbox rkw">Nothing to size.</div>';
    const tg = (d.targets||[]).map(x=>`<span class="chip">${x.r}R <b class="num">${money(x.price)}</b> <span class="pos">+${Number(x.pct).toFixed(1)}%</span> · ${money(x.gain)}</span>`).join('');
    return `<div class="mgrid">
        ${mb('Shares', `<span class="num">${Number(d.shares).toLocaleString()}</span>`)}
        ${mb(T('position_size','Position'), `<span class="num">${money(d.dollars)}</span>`)}
        ${mb('% of account', `<span class="num ${d.cap_binding?'amb':''}">${f1(d.pct_of_account)}</span>`)}
        ${mb('$ at risk', `<span class="num neg">${money(d.dollars_at_risk)}</span> <small>${Number(d.risk_pct_actual).toFixed(2)}%</small>`)}</div>
      <div class="rktg"><span class="mutc">${T('r_multiple','Targets')}</span>${tg}<span class="mutc">· stop ${Number(d.stop_distance_pct).toFixed(1)}% below</span></div>
      ${d.account_note?`<div class="mutc" style="font-size:11.5px;margin-top:6px">${esc(d.account_note)}</div>`:''}
      ${warn}${d.check&&!d.check.error?R.checkHtml(d.check):''}`;
  };

  R.checkHtml = function(c){
    const [tone, icon, lbl] = VERD[c.verdict]||VERD.caution;
    const items = [...(c.breaches||[]).map(x=>`<li class="b">${esc(x)}</li>`), ...(c.cautions||[]).map(x=>`<li class="c">${esc(x)}</li>`),
      ...(c.notes||[]).map(x=>`<li>${esc(x)}</li>`)].join('');
    const p=c.position||{}, s=c.sector_weight||{}, ca=c.cash||{};
    return `<div class="rkchk"><div class="vh"><span class="${tone}">${ic(icon,14)}</span><b class="${tone}">${lbl}</b>
        <span class="mutc">pre-trade check · ${c.source==='paper'?'paper account':'real portfolio'} · advisory only</span></div>
      <div class="imp"><span>${esc(c.ticker)} <b>${f1(p.before_pct)} → ${f1(p.after_pct)}</b> / ${p.limit}%</span>
        <span>${esc(c.sector)} <b>${f1(s.before_pct)} → ${f1(s.after_pct)}</b>${s.exempt?' (no limit)':' / '+s.limit+'%'}</span>
        ${ca.after_pct!=null?`<span>Cash <b>${f1(ca.before_pct)} → ${f1(ca.after_pct)}</b> / min ${ca.limit}%</span>`:''}
        ${c.max_buy!=null?`<span>Max that fits <b>${money(c.max_buy)}</b></span>`:''}</div>
      ${items?`<ul>${items}</ul>`:''}
      ${c.require_plan && c.verdict!=='blocked'?`<div class="mutc" style="font-size:11.5px;margin-top:6px">Your rules ask for a written plan before a buy: entry, stop, target, and why.${planLink()}</div>`:''}</div>`;
  };

  // ticker drawer box
  SF.drawer.push(async (tk, d, body) => {
    if(!body || body.querySelector('.rkd')) return;
    const price = (d.quote||{}).price ?? (d.signal||{}).price;
    const box = document.createElement('details');
    box.className='rkd'; box.open = store.get('rkOpen', true);
    box.innerHTML = `<summary>${ic('scale',14)}<b>Position size</b><span class="mutc">· how many shares fit your risk rules</span></summary><div class="rkbody"></div>`;
    const slot = body.querySelector('#dmRisk');
    const anchor = body.querySelector('#aiBox') || body.querySelector('#pbBox');
    if(slot) slot.appendChild(box); else if(anchor) anchor.after(box); else body.appendChild(box);
    let mounted=false;
    const go_ = () => { if(!mounted && box.open){ mounted=true; R.mount(box.querySelector('.rkbody'), {ticker:tk, price}); } };
    box.addEventListener('toggle', ()=>{ store.set('rkOpen', box.open); go_(); });
    go_();
  });

  // command-palette modal: calculator for any ticker
  R.openCalc = function(tk){
    openModal(ph('scale','Position size calculator','fixed-fractional sizing','<button class="sm" onclick="closeModal()">✕</button>')+`
      <div class="pad rkm"><form class="rkctl" style="margin:0 0 10px" onsubmit="SFRisk.modalLoad(event)" autocomplete="off">
        <label class="f" style="flex:1">Ticker<input id="rkTk" placeholder="NVDA" required spellcheck="false" value="${esc(tk||STATE.drawerTk||'')}"></label>
        <button class="primary" type="submit" style="align-self:end">Size it</button></form>
        <div id="rkMount"><div class="mutc" style="font-size:12px">Type a ticker. Entry starts at the current price and the stop at 2× its ${T('atr','ATR')} below; change either and everything updates.</div></div>
        <div class="footnote" style="padding:10px 0 0;margin-top:12px">Shares = (account × risk %) ÷ (entry − stop), capped by your max-position %. ${T('position_size','Learn the 1% rule')}</div></div>`);
    const i=$('#rkTk'); i.focus(); i.select();
    i.addEventListener('input', e=>{ const v=e.target.value.toUpperCase().replace(/[^A-Z0-9.\-]/g,''); if(v!==e.target.value) e.target.value=v; });
    if(i.value) R.modalLoad();
  };
  R.modalLoad = async function(e){
    e && e.preventDefault();
    const tk=($('#rkTk').value||'').trim().toUpperCase(); if(!tk) return false;
    R.mount($('#rkMount'), {ticker:tk, price:null});   // server fills entry from the live quote
    return false;
  };

  // ---------------------------------------------------------- exposure panel ---
  const bars = (list, limit, label, opts={}) => {
    if(!list.length) return `<div class="mutc" style="font-size:12px;padding:6px 0">${opts.empty||'Nothing here yet.'}</div>`;
    const mx = Math.min(100, Math.max(limit, ...list.map(x=>x.weight_pct))*1.12) || 100;
    return list.map(x=>{ const ex=x.exempt, over=x.over_limit;
      return `<div class="rkrow" title="${esc(money(x.value))}${ex?' · no sector limit for '+esc(x.sector):''}"><span class="rkl">${label(x)}</span>
        <span class="rkt"><i class="${ex?'ex':over?'over':''}" style="width:${Math.max(1,x.weight_pct/mx*100).toFixed(1)}%"></i>${ex?'':`<b style="left:${(limit/mx*100).toFixed(1)}%"></b>`}</span>
        <span class="num rkv ${over?'amb':''}">${Number(x.weight_pct).toFixed(1)}%</span></div>`; }).join('');
  };

  R.expHtml = function(d){
    const s=d.settings||{}, pos=d.positions||[], secs=d.sectors||[], b=d.beta;
    const isPaper=d.source==='paper', noAcct=!isPaper && !(s.account_size>0);
    const lg=d.largest;
    const brs=(d.breaches||[]).length ? `<div class="warnbox">${d.breaches.map(x=>`<div>${ic('shield',13)} ${esc(x.message)}</div>`).join('')}</div>` : '';
    const sub = isPaper ? 'share of paper equity' : noAcct ? 'share of holdings · no account size set' : `share of your $${Number(s.account_size).toLocaleString()} account`;
    const field=(k,lbl,sub,step,w)=>`<div class="setrow"><div class="h">${lbl}${sub?`<small>${sub}</small>`:''}</div><div><input type="number" step="${step}" min="0" data-rs="${k}" value="${s[k]??''}" style="width:${w||100}px"></div></div>`;
    const showSet = noAcct || store.get('rkSet', false);
    return `${ph('shield', isPaper?'Paper exposure & limits':'Exposure & limits', `<span title="${esc(d.basis_note||'')}">${sub}</span>`,
        `<button class="sm" onclick="SFRisk.openCalc()">${ic('scale',13)} Position size</button><button class="sm" onclick="SFRisk.toggleSet()">${ic('settings',13)} Limits</button>`)}
      <div class="mgrid">
        ${mb('Largest position', lg?`${esc(lg.ticker)} <span class="${lg.weight_pct>s.max_position_pct?'amb':''}">${f1(lg.weight_pct)}</span>`:'—')}
        ${mb(T('concentration_risk','Top 3'), pos.length?`<span class="${d.top3_pct>=60?'amb':''}">${f1(d.top3_pct)}</span>`:'—')}
        ${mb(T('cash_buffer','Cash'), d.cash_pct==null?'<span class="mutc">set account</span>':`<span class="${d.cash_pct<s.cash_buffer_pct?'amb':''}">${f1(d.cash_pct)}</span> <small class="mutc" style="font-size:11px;font-weight:400">min ${s.cash_buffer_pct}%</small>`)}
        ${mb(T('beta','Beta'), b?`${Number(b.holdings).toFixed(2)}${b.account!=null&&Math.abs(b.account-b.holdings)>0.005?` <small class="mutc" style="font-size:11px;font-weight:400">acct ${Number(b.account).toFixed(2)}</small>`:''}`:'—')}</div>
      ${noAcct?`<div class="rkbr"><div class="infobox">Set your real account size below so position, sector and cash limits are measured against your whole account — not just what's invested.</div></div>`:''}
      ${brs?`<div class="rkbr">${brs}</div>`:(pos.length?`<div class="rkbr"><div class="okbox">${ic('check',13)} Inside every limit you've set.</div></div>`:'')}
      <div class="grid rkcols" style="margin-top:6px">
        <div><div class="rkh">${T('position_size','Positions')}<span class="spacer"></span><span>limit ${s.max_position_pct}% ┆</span></div>
          ${bars(pos, s.max_position_pct, x=>`${tkLink(x.ticker)}${x.is_degen?'<span class="bdg new" title="Degen play">degen</span>':''}`, {empty:isPaper?'No open paper positions.':'No holdings yet — add some above.'})}</div>
        <div><div class="rkh">${T('sector_exposure','Sectors')}<span class="spacer"></span><span>limit ${s.max_sector_pct}% ┆</span></div>
          ${bars(secs, s.max_sector_pct, x=>esc(x.sector), {empty:'No sectors yet.'})}</div></div>
      ${(d.notes||[]).length?`<div class="footnote">${d.notes.map(esc).join(' ')}</div>`:''}
      <div class="pset rkset" id="rkSet" ${showSet?'':'hidden'}>
        <div class="pad mutc" style="font-size:12px;padding-bottom:6px">Your rules. They drive the calculator, this panel, the pre-trade check and risk alerts — advisory only, nothing is ever blocked.</div>
        ${field('account_size','Account size ($)','Your real trading account, cash included. 0 = not set','any',130)}
        ${field('risk_per_trade_pct',`Risk per trade %${Q('risk_per_trade')}`,'Max you lose if the stop hits. 0.5–1% is typical','any')}
        ${field('max_position_pct',`Max position %${Q('concentration_risk')}`,'Largest share of the account in one stock','any')}
        ${field('max_sector_pct',`Max sector %${Q('sector_exposure')}`,'Broad index funds are exempt','any')}
        ${field('cash_buffer_pct',`Cash buffer %${Q('cash_buffer')}`,'Keep at least this much in cash','any')}
        <div class="setrow"><div class="h">Ask for a trade plan<small>Nudge for a written plan before buys</small></div><div><input type="checkbox" data-rs="require_plan" ${s.require_plan?'checked':''}></div></div>
        <div class="pad" style="display:flex;gap:8px;border-top:1px solid var(--line)"><button class="sm primary" onclick="SFRisk.saveSet()">${ic('check',12)} Save limits</button>
          <a href="#" class="mutc" style="font-size:11.5px;align-self:center" onclick="go('learn','risk_per_trade');return false">How to pick these</a></div></div>`;
  };

  R.toggleSet = function(){ const el=$('#rkSet'); if(!el) return; el.hidden=!el.hidden; store.set('rkSet', !el.hidden); };
  R.saveSet = async function(){
    const body={};
    for(const el of $$('#rkSet [data-rs]')){ const k=el.dataset.rs;
      if(el.type==='checkbox') body[k]=el.checked;
      else { if(el.value===''&&k!=='account_size'){ toast('Fill in every limit first'); el.focus(); return; } body[k]=el.value===''?0:Number(el.value); } }
    try{ await post('/api/risk/settings', body); toast('Risk limits saved'); R.inject(true); }
    catch(e){ toast('Couldn\'t save: '+e.message, 5000); }
  };

  // build (or rebuild) the panel on Portfolio / Paper
  R.inject = async function(force){
    const v=STATE.view; if(v!=='portfolio' && v!=='paper') return;
    const view=V(); if(!view || !view.querySelector('.stats')) return;   // still loading
    let el=$('#rkExp', view);
    if(el && !force) return;
    if(!el){ el=document.createElement('div'); el.className='panel'; el.id='rkExp'; el.style.marginTop='14px';
      el.innerHTML=`<div class="note"><span class="loader"></span> measuring exposure…</div>`;
      const disc=view.querySelector(':scope > .disclaimer'); if(disc) disc.before(el); else view.appendChild(el); }
    const keepOpen = !$('#rkSet')?.hidden;
    let d; try{ d=await api('/api/risk/exposure?source='+(v==='paper'?'paper':'portfolio')); }
    catch(e){ if(el.isConnected) el.innerHTML=`<div class="note">Couldn't measure exposure: ${esc(e.message)}</div>`; return; }
    if(!el.isConnected || STATE.view!==v) return;
    el.innerHTML=R.expHtml(d);
    if(force && keepOpen && $('#rkSet')) $('#rkSet').hidden=false;
  };
  SF.after.portfolio=(SF.after.portfolio||[]); SF.after.portfolio.push(()=>R.inject());
  SF.after.paper=(SF.after.paper||[]); SF.after.paper.push(()=>R.inject());
  // Portfolio/Paper also re-render without go() (after a trade or adding a
  // holding) — put the panel back whenever the view is redrawn.
  let obsT=null;
  const watch=()=>{ const v=document.getElementById('view'); if(!v) return setTimeout(watch, 200);
    new MutationObserver(()=>{ clearTimeout(obsT); obsT=setTimeout(()=>{ try{ R.inject(); }catch(e){} }, 60); }).observe(v,{childList:true}); };
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded', watch); else watch();

  // ----------------------------------------------------------- registrations ---
  SF.alertKinds.risk_limit = {icon:'shield', tone:'amb', label:'Risk limit'};
  SF.cmds.push({label:'Position size calculator', icon:'scale', hint:'action', run:()=>R.openCalc()});
  SF.prefetch.push('/api/risk/exposure?source=portfolio');

  SF.terms.push(
{id:'risk_per_trade', term:'Risk per trade', cat:'risk', short:'The % of your whole account you accept losing if a trade hits its stop. 1% is the classic rule.',
 body:'Not the amount you <i>invest</i> — the amount you <i>lose</i> if you\'re wrong. With a $20,000 account and 1% risk, a stopped-out trade costs $200, whether the position was $1,000 or $5,000. The stop distance decides how many shares that buys.',
 why:'The Position size calculator (ticker drawer, or Ctrl K → "Position size calculator") turns this % plus your entry and stop into a share count.',
 watch:'It only works if you actually sell at the stop. Moving the stop down "to give it room" quietly raises your risk.', where:['portfolio','Portfolio → Exposure → Limits'], related:['position_size','stop_loss','r_multiple','risk_of_ruin']},
{id:'atr', term:'ATR (average true range)', cat:'risk', short:'How much a stock typically moves in one day, in dollars — averaged over the last 14 days.',
 body:'Each day\'s <b>true range</b> is the biggest of: high − low, high − yesterday\'s close, yesterday\'s close − low (so overnight gaps count). ATR(14) is a smoothed average of those. NVDA with ATR $7 at $180 moves about 4% on a normal day; KO might move 1%.',
 why:'The calculator suggests a stop 2× ATR below your entry: far enough that ordinary noise shouldn\'t hit it, close enough to cap the loss.',
 watch:'ATR measures size of moves, not direction. It jumps around earnings and in panics, so a stop set from a calm-week ATR can be too tight later.', where:['portfolio','Ticker drawer → Position size'], related:['stop_loss','risk_per_trade','iv']},
{id:'r_multiple', term:'R-multiple (1R / 2R / 3R)', cat:'risk', short:'Profit or loss measured in units of what you risked. Risk $200 and make $400 = +2R.',
 body:'<b>1R</b> = entry − stop, per share. The 1R/2R/3R targets are the prices where you\'d have made one, two or three times what you risked. Thinking in R makes trades of different sizes comparable.',
 why:'With a 2R average winner you can be wrong more than half the time and still come out ahead: 4 wins × 2R − 6 losses × 1R = +2R.',
 watch:'Targets are arithmetic, not predictions — nothing says the stock will get there.', where:['portfolio','Ticker drawer → Position size'], related:['risk_per_trade','win_rate','stop_loss']},
{id:'concentration_risk', term:'Concentration risk', cat:'risk', short:'Too much of your money in one stock (or a few). One bad headline then hurts the whole account.',
 body:'If one stock is 40% of your account and it falls 50% on an earnings miss, you\'re down 20%. Spread over 10 positions at 10% each, the same miss costs 5%. "Top 3" shows how much of the account rides on your three biggest positions.',
 why:'The Exposure panel flags any position above your max-position % and warns before a buy would push one over.',
 watch:'Ten stocks in the same sector aren\'t really ten bets — see sector exposure.', where:['portfolio','Portfolio → Exposure'], related:['sector_exposure','position_size','beta']},
{id:'sector_exposure', term:'Sector exposure', cat:'risk', short:'How much of your account sits in one industry group — tech, banks, energy… They tend to move together.',
 body:'Stocks in a sector share the same drivers (rates, regulation, chip demand), so NVDA, AMD and AAPL can all drop on the same day. Sector weight = the value of all your holdings in that sector ÷ your account.',
 why:'The Exposure panel sums your holdings per sector and compares each to your max-sector %. Broad index funds (VTI, VOO…) are exempt — they already hold every sector.',
 watch:'Sector labels come from Yahoo or the latest scan. Unknown ones aren\'t counted toward the limit.', where:['portfolio','Portfolio → Exposure'], related:['concentration_risk','rotation','sector_etf']},
{id:'cash_buffer', term:'Cash buffer', cat:'risk', short:'Money you deliberately keep uninvested — for emergencies, opportunities, or just to sleep at night.',
 body:'Being 100% invested means every dip hurts in full and you can\'t buy one without selling something. A small buffer (5–10%) gives you options. Cash % = (account size − holdings) ÷ account size.',
 why:'Shown in the Exposure panel when your account size is set; the pre-trade check warns if a buy would push cash below your buffer.',
 watch:'Your emergency fund should live outside your trading account entirely.', where:['portfolio','Portfolio → Exposure'], related:['concentration_risk','risk_per_trade']},
{id:'beta', term:'Beta', cat:'risk', short:'How much a stock tends to move when the whole market moves. 1.0 = like the S&P 500; 2.0 = twice as much.',
 body:'Beta comes from comparing daily returns with the S&P 500 (SPY) over the last ~6 months. A 1.8 beta stock tends to drop ~18% when the market drops 10%. Portfolio beta is the value-weighted average of your holdings; "acct" also counts cash as 0, which damps it.',
 why:'Shown in the Exposure panel so you know how hard a market sell-off would hit you.',
 watch:'Beta is backward-looking and noisy, and says nothing about company-specific blow-ups.', where:['portfolio','Portfolio → Exposure'], related:['concentration_risk','benchmark','regime']},
{id:'risk_of_ruin', term:'Risk of ruin', cat:'risk', short:'The chance a string of losses wipes out so much of the account that you can\'t recover.',
 body:'Losing streaks are normal: with a 50% win rate, 6 losers in a row happens regularly over a year of trading. At 1% risk per trade, ten straight losers cost about 10%. At 10% per trade, they cost about 65% — and you\'d need +185% just to get back to even.',
 why:'This is why the calculator caps risk per trade and warns above 2%: small, fixed bets keep any streak survivable.',
 watch:'Confidence is not a reason to bet bigger. The trades you feel surest about lose too.', where:['learn','Learn'], related:['risk_per_trade','max_drawdown','position_size']}
  );
  SF.guides.push({id:'one_stock', title:'How much should I put in one stock?', mins:3, steps:[
    ['Start from the loss, not the buy','Decide how much of your account you\'re willing to lose if this one idea is wrong. Most pros use 0.5–1% — the "1% rule" (<a data-term="risk_per_trade">risk per trade</a>).'],
    ['Pick the stop first','Where would the chart prove you wrong? The calculator suggests 2× <a data-term="atr">ATR</a> below the price so normal daily wiggles don\'t knock you out.'],
    ['Do the math','Example: $20,000 account × 1% = <b>$200</b> you can lose. Buy at $50 with a stop at $46 = $4 risk per share. $200 ÷ $4 = <b>50 shares</b> ($2,500, 12.5% of the account). If the stop hits, you lose $200 — exactly 1%.'],
    ['Then apply the caps','If that position would break your max-position % (say 10% = $2,000), take the smaller number: 40 shares. Check <a data-term="sector_exposure">sector exposure</a> too — five chip stocks are one bet.'],
    ['Write it down, then stick to it','Note the entry, stop and a 2R–3R target (<a data-term="r_multiple">R-multiples</a>) before you buy. Sell at the stop. The math only protects you if you follow it — that\'s what keeps <a data-term="risk_of_ruin">risk of ruin</a> near zero.'],
  ]});
})();
