// invest module (v2.5) — Long-term investing: the "core" of a core/satellite setup.
// Lot-based accounts, target allocation & drift, cash-only rebalancing, a paycheck
// DCA planner and tax-lot awareness. Educational bookkeeping only — never orders,
// never fund recommendations. See /static/sf-registry.js for the hooks used here.
'use strict';
(function(){
  const PIE='<path d="M21 12A9 9 0 1 1 12 3v9Z"/><path d="M15 2.6A9 9 0 0 1 21.4 9H15Z"/>';
  if(SF.icons) SF.icons.pie=PIE;     // merged into ICONS by app.js before the nav is drawn

  const S = {d:null, dca:null, reb:null, rebMode:'cash', projMode:'new', sell:null, pvT:null};
  const ACCT_SHORT = {taxable:'Taxable', roth_ira:'Roth IRA', trad_ira:'Trad IRA', '401k':'401(k)', hsa:'HSA'};
  const FREQ = [['weekly','Weekly'],['biweekly','Every 2 weeks'],['semimonthly','Twice a month (15th & last)'],['monthly','Monthly']];
  const RATE_COL = {'4':'var(--cyan)','7':'var(--gold)','10':'var(--violet)'};
  const fd = (iso, y=true) => { try{ return new Date(iso+'T12:00:00').toLocaleDateString(undefined, y?{month:'short',day:'numeric',year:'numeric'}:{month:'short',day:'numeric'}); }catch{ return iso; } };
  const pts = n => n==null||isNaN(n) ? '—' : (n>0?'+':'')+Number(n).toFixed(1)+' pts';
  const todayIso = () => (S.d&&S.d.today) || new Date().toISOString().slice(0,10);
  const termBdg = (t, days) => t==='long'
    ? `<span class="bdg iv-lt" title="Held more than 1 year">${T('long_term_capital_gains','long')}</span>`
    : `<span class="bdg iv-st" title="Held 1 year or less${days!=null?` · long-term in ${days} day${days===1?'':'s'}`:''}">${T('short_term_capital_gains','short')}</span>`;
  const acctChip = a => `<span class="chip ${['roth_ira','trad_ira','401k','hsa'].includes(a)?'iv-adv':''}">${esc(ACCT_SHORT[a]||a)}</span>`;

  SF.css(`
.iv-alloc{padding:6px 16px 12px}
.iv-arow{display:grid;grid-template-columns:64px minmax(0,1fr) 128px 78px;gap:12px;align-items:center;padding:7px 0;border-bottom:1px solid var(--line)}
.iv-arow:last-child{border-bottom:none}
.iv-track{position:relative;height:12px;background:var(--panel2);border-radius:6px}
.iv-band{position:absolute;top:0;bottom:0;background:var(--cyan-t);border-left:1px dashed var(--cyan-b);border-right:1px dashed var(--cyan-b)}
.iv-fill{position:absolute;left:0;top:2px;bottom:2px;border-radius:5px;background:var(--accent)}
.iv-fill.out{background:var(--amber)}.iv-fill.none{background:var(--dim)}
.iv-tgt{position:absolute;top:-4px;bottom:-4px;width:2px;margin-left:-1px;background:var(--txt);border-radius:1px}
.iv-pct{font-size:12.5px;text-align:right;white-space:nowrap}.iv-pct small{color:var(--mut)}
.iv-legend{display:flex;gap:16px;flex-wrap:wrap;font-size:11.5px;color:var(--mut);padding:0 16px 10px}
.iv-legend i{display:inline-block;vertical-align:middle;margin-right:6px}
.bdg.iv-lt{background:var(--gain-t);color:var(--green)}.bdg.iv-st{background:var(--warn-t);color:var(--amber)}
.bdg.iv-wash{background:var(--loss-t);color:var(--loss-txt)}
.chip.iv-adv{color:var(--info-txt);border-color:var(--cyan-b);background:var(--cyan-t)}
.iv-plan{padding:4px 16px 12px}
.iv-buy{display:flex;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid var(--line);font-size:13px}
.iv-buy:last-child{border-bottom:none}
.iv-buy .amt{margin-left:auto;font-weight:700}
.iv-buy .bar{flex:1;height:6px;background:var(--panel2);border-radius:4px;overflow:hidden;min-width:40px}
.iv-buy .bar i{display:block;height:100%;background:var(--green);border-radius:4px}
.iv-kv{display:flex;justify-content:space-between;gap:10px;font-size:12.5px;padding:3px 0}
.iv-kv>span:first-child{color:var(--mut)}
.iv-dates{padding:2px 16px 10px}
.iv-date{display:grid;grid-template-columns:92px minmax(0,1fr);gap:10px;align-items:center;padding:7px 0;border-bottom:1px solid var(--line);font-size:12.5px}
.iv-date:last-child{border-bottom:none}
.iv-date .chips{gap:4px}
.iv-sbar{display:flex;height:6px;border-radius:4px;overflow:hidden;background:var(--panel2);margin-top:4px}
.iv-sbar i{display:block;height:100%}
.iv-form{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:8px}
.iv-form input,.iv-form select{min-width:0;width:100%}
.iv-trow{display:grid;grid-template-columns:minmax(0,1fr) 92px 30px;gap:8px;align-items:center;margin-bottom:6px}
.iv-trow input{min-width:0;width:100%}
.iv-sum{font-size:12px;margin-top:4px}
.iv-tgwrap{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px 24px}
@media (max-width:700px){.iv-tgwrap{grid-template-columns:1fr}}
.iv-lots td{font-size:12.5px}.iv-lots th,.iv-lots td{padding-left:10px;padding-right:10px}.iv-lots .rsn{max-width:120px}
.iv-mlots{max-height:200px;overflow:auto;border:1px solid var(--line);border-radius:8px;margin-top:10px}
.iv-mlots table td{padding:6px 10px;font-size:12px}
.iv-mlots input[type=number]{width:84px;padding:3px 6px;min-width:0}
.iv-pv{margin-top:12px;padding:10px 12px;border-radius:8px;background:var(--panel2);border:1px solid var(--line);font-size:12.5px;line-height:1.55}
.iv-proj table td,.iv-proj table th{text-align:right}.iv-proj table td:first-child,.iv-proj table th:first-child{text-align:left}
.iv-dash .iv-kv{padding:4px 16px}
.iv-dash .iv-kv:last-child{padding-bottom:12px}
@media (max-width:1250px){.iv-arow{grid-template-columns:56px minmax(0,1fr) 112px 70px;gap:8px}}
`);

  // ------------------------------------------------------------ render --
  async function render(){
    if(!SWR.m.has('/api/invest/summary')) loading('opening your long-term accounts…');
    let d, dca;
    try{ [d, dca] = await Promise.all([api('/api/invest/summary'), api(dcaUrl())]); }
    catch(e){ if(STATE.view==='invest') V().innerHTML=`<div class="panel"><div class="note">Couldn't load long-term investing: ${esc(e.message)}</div></div>`; return; }
    if(STATE.view!=='invest') return;
    S.d=d; S.dca=dca; draw();
    loadReb();
  }
  function dcaUrl(){ return '/api/invest/dca'; }

  function draw(){
    const d=S.d, t=d.totals||{}, s=d.settings||{}, al=d.allocation||{}, nc=d.next_contribution;
    STATE.ctx=(d.holdings||[]).map(h=>h.ticker);
    const empty=!d.lots.length;
    const up=(d.upcoming_long_term||[])[0];
    const driftStat = !al.has_targets ? stat(`Drift${Q('drift')}`, '—', 'mutc', 'no targets set yet')
      : empty ? stat(`Drift${Q('drift')}`, '—', 'mutc', 'add lots to measure')
      : stat(`Drift${Q('drift')}`, al.needs_rebalance?'Rebalance':'In band', al.needs_rebalance?'amb':'pos', `max ${Number(al.max_drift||0).toFixed(1)} pts · band ±${s.rebalance_band_pct}`);
    V().innerHTML = `
      ${d.demo?`<div class="infobox" style="margin-bottom:14px">${ic('flask',13)} <b>Demo accounts.</b> Sample lots at made-up prices${s.targets_sample?', plus a textbook sample allocation':''}. Everything created in demo mode is wiped automatically the first time the app runs live.</div>`:''}
      <div class="stats six">
        ${stat('Total value', money(t.value), '', `${t.positions||0} fund${t.positions===1?'':'s'} · ${t.lots||0} lot${t.lots===1?'':'s'}`)}
        ${stat(`Cost basis${Q('cost_basis')}`, money(t.cost), '', `realized this year ${money(t.realized_this_year)}`)}
        ${stat('Unrealized gain', money(t.gain), cls(t.gain), pct(t.gain_pct))}
        ${stat(`Long-term${Q('long_term_capital_gains')}`, t.pct_long_term==null?'—':Number(t.pct_long_term).toFixed(0)+'%', '', up?`next lot turns long-term in ${up.days}d`:'of value held > 1 year')}
        ${driftStat}
        ${stat(`Next contribution${Q('dollar_cost_averaging')}`, nc&&s.dca_amount?fd(nc.date,false):'—', '', nc&&s.dca_amount?`${money(s.dca_amount)} · ${esc((FREQ.find(f=>f[0]===s.dca_frequency)||[0,''])[1].toLowerCase())}`:'set a paycheck plan below')}
      </div>
      ${t.missing_prices&&t.missing_prices.length?`<div class="warnbox" style="margin-bottom:14px">No current price for ${t.missing_prices.map(esc).join(', ')}. Valued at cost basis until a quote comes in.</div>`:''}
      <div class="grid g-dash">
        <div class="grid" style="align-content:start">
          <div class="panel" id="ivAlloc">${allocPanel()}</div>
          <div class="panel">${ph('layers',`${T('tax_lot','Tax lots')}`, empty?'':`${d.lots.length} open · ${T('short_term_capital_gains','short-term')} = held 1 year or less`)}
            ${lotsTable()}</div>
          <div class="panel">${ph('portfolio','Accounts', 'lots you enter here (linked brokerage accounts are on the Accounts page)')}${acctTable()}</div>
          <div class="panel" id="ivTargets">${targetsPanel()}</div>
          ${(d.sales||[]).length?`<div class="panel">${ph('rotate','Recorded sales', 'realized gains · newest first')}${salesTable()}</div>`:''}
        </div>
        <div class="grid" style="align-content:start">
          <div class="panel" id="ivReb">${ph('scale',T('rebalancing','Rebalance'))}<div class="pad mutc"><span class="loader"></span></div></div>
          <div class="panel" id="ivDca">${dcaPanel()}</div>
          <div class="panel">${ph('plus','Add a buy', 'one purchase = one tax lot')}${addForm()}</div>
        </div>
      </div>
      <div class="panel iv-proj" id="ivProj" style="margin-top:14px">${projPanel()}</div>
      <div id="boPlan"></div>
      <div class="disclaimer"><b>Educational tracking, not financial or tax advice.</b> StockFinder never places orders and doesn't recommend funds. Any example allocation is a textbook illustration. Tax rules here (holding periods, wash sales, account types) are simplified, and limits and rules change every year: verify with the IRS or a tax professional before acting. Projections are illustrative, not forecasts.</div>`;
    bindAfterDraw();
  }

  // ------------------------------------------------------- allocation --
  function allocPanel(){
    const d=S.d, al=d.allocation||{}, s=d.settings||{}, rows=al.rows||[];
    const head=ph('pie',`${T('asset_allocation','Allocation')}&nbsp;vs target`, al.has_targets?`band ±${s.rebalance_band_pct} pts ${Q('drift')}`:'',
      al.has_targets&&!d.lots.length?'':al.has_targets?(al.needs_rebalance?'<span class="chip amb">rebalance suggested</span>':'<span class="chip pos">in band</span>'):'');
    if(!rows.length) return head+`<div class="empty">No holdings yet. Add your first buy on the right${al.has_targets?'':' and set target percentages'}, and this chart will show where each fund sits against your target mix.</div>`;
    const scale=Math.min(100, Math.max(...rows.map(r=>Math.max(r.current_pct, r.target_pct||0)+(al.has_targets?s.rebalance_band_pct:0)))*1.08) || 100;
    const X=v=>Math.max(0,Math.min(100, v/scale*100));
    const band=s.rebalance_band_pct||5;
    const body=rows.map(r=>{
      const tg=r.target_pct, out=r.out_of_band, none=r.status==='no_target'||r.status==='untracked';
      return `<div class="iv-arow">
        <div>${tkLink(r.ticker)}</div>
        <div class="iv-track" title="${esc(r.ticker)}: ${r.current_pct.toFixed(1)}% now${tg!=null?`, target ${tg}% (band ${Math.max(0,tg-band)}–${tg+band}%)`:''}">
          ${tg!=null?`<span class="iv-band" style="left:${X(Math.max(0,tg-band))}%;width:${X(tg+band)-X(Math.max(0,tg-band))}%"></span>`:''}
          <span class="iv-fill ${out?'out':none?'none':''}" style="width:${X(r.current_pct)}%"></span>
          ${tg!=null?`<span class="iv-tgt" style="left:${X(tg)}%"></span>`:''}</div>
        <div class="iv-pct num"><b>${r.current_pct.toFixed(1)}%</b> <small>${tg!=null?'/ '+tg+'%':al.has_targets?'/ no target':''}</small><br><small>${money(r.value)}</small></div>
        <div class="num" style="text-align:right">${r.drift==null?'<span class="mutc">—</span>':`<span class="chip ${out?'amb':''}">${pts(r.drift)}</span>`}</div></div>`; }).join('');
    const leg=al.has_targets?`<div class="iv-legend"><span><i style="width:14px;height:8px;border-radius:3px;background:var(--accent)"></i>current weight</span>
      <span><i style="width:2px;height:12px;background:var(--txt)"></i>target</span>
      <span><i style="width:14px;height:8px;background:var(--cyan-t);border:1px dashed var(--cyan-b)"></i>±${band}-pt band</span>
      <span><i style="width:14px;height:8px;border-radius:3px;background:var(--amber)"></i>outside the band</span></div>`
      :`<div class="infobox" style="margin:0 16px 12px">No target mix set yet, so these are just current weights. Set targets below to see ${T('drift','drift')} and rebalancing plans.</div>`;
    return head+`<div class="iv-alloc">${body}</div>`+leg;
  }

  // ------------------------------------------------------------- tables --
  function lotsTable(){
    const lots=[...(S.d.lots||[])].sort((a,b)=>b.date.localeCompare(a.date)||b.id-a.id);
    if(!lots.length) return `<div class="empty">No lots yet. Every buy you add becomes a ${T('tax_lot','tax lot')} with its own date and ${T('cost_basis','cost basis')}, so you can see what's short- vs long-term before selling.</div>`;
    return `<div class="scroll" style="max-height:460px"><table class="iv-lots"><thead><tr><th>Fund</th><th>Account</th><th>Bought</th><th>Shares</th><th>Value</th><th>Gain</th><th>Term</th><th></th></tr></thead><tbody>
      ${lots.map(l=>`<tr>
        <td>${tkLink(l.ticker)}${l.note?`<span class="rsn">${esc(l.note)}</span>`:''}</td>
        <td>${acctChip(l.account)}</td>
        <td class="mutc" title="${l.days_held} days held">${fd(l.date)}</td>
        <td class="num">${fmtSh(l.shares)}<br><small class="mutc">@ ${money(l.price)}</small></td>
        <td class="num">${money(l.value)}<br><small class="mutc">basis ${money(l.cost_basis)}</small></td>
        <td class="num ${cls(l.gain)}">${money(l.gain)}<br><small>${pct(l.gain_pct)}</small></td>
        <td>${l.tax_advantaged?`<span class="bdg signal" style="margin-left:0" title="Holding period doesn't matter for taxes inside a ${esc(l.account_label)}">n/a</span><br><small class="mutc">${l.term}-term</small>`
          :termBdg(l.term, l.days_to_long)+(l.term==='short'?`<br><small class="mutc" title="first long-term sale date ${esc(l.long_term_date)}">${l.days_to_long}d to long</small>`:'')}</td>
        <td style="text-align:right;white-space:nowrap;padding-left:4px"><button class="sm" onclick='SFI.sellAsk(${esc(JSON.stringify(l.account))},${esc(JSON.stringify(l.ticker))},${l.id})'>Sell</button>
          <button class="sm ghost" title="Remove this lot (entered by mistake)" onclick="SFI.delAsk(${l.id})">${ic('x',12)}</button></td></tr>`).join('')}
      </tbody></table></div>
      <div class="footnote">${T('short_term_capital_gains','Short-term')} = held 1 year or less; ${T('long_term_capital_gains','long-term')} starts the day after the 1-year anniversary. Holding period only matters for taxable accounts. Trades inside a 401(k)/IRA/HSA aren't taxed when you sell.</div>`;
  }
  function acctTable(){
    const a=S.d.accounts||[];
    if(!a.length) return `<div class="empty">Accounts appear as you add lots: taxable brokerage, ${T('roth_ira','Roth IRA')}, ${T('traditional_ira','traditional IRA')}, 401(k) or HSA.</div>`;
    return `<div style="overflow-x:auto"><table><thead><tr><th>Account</th><th>Funds</th><th>Value</th><th>Cost basis</th><th>Gain</th><th>Share</th></tr></thead><tbody>
      ${a.map(x=>`<tr><td><b>${esc(x.label)}</b> ${x.tax_advantaged?'<span class="chip iv-adv" title="Taxes are deferred or skipped inside this account">tax-advantaged</span>':'<span class="chip">taxable</span>'}</td>
        <td class="mutc">${x.tickers.map(esc).join(', ')}</td><td class="num">${money(x.value)}</td><td class="num">${money(x.cost)}</td>
        <td class="num ${cls(x.gain)}">${money(x.gain)} <small>${pct(x.gain_pct)}</small></td><td class="num">${Number(x.weight).toFixed(1)}%</td></tr>`).join('')}
      </tbody></table></div>`;
  }
  function salesTable(){
    return `<div class="scroll" style="max-height:300px"><table><thead><tr><th>Date</th><th>Fund</th><th>Account</th><th>Shares</th><th>Realized</th><th>Term</th></tr></thead><tbody>
      ${S.d.sales.map(x=>`<tr><td class="mutc">${fd(x.date)}</td><td>${tkLink(x.ticker)}${x.wash_sale?`<span class="bdg iv-wash" title="${esc(x.wash_message||'')}">wash sale?</span>`:''}</td>
        <td>${acctChip(x.account)}</td><td class="num">${fmtSh(x.shares)} <span class="mutc">@ ${money(x.price)}</span></td>
        <td class="num ${cls(x.gain)}">${money(x.gain)}</td><td>${x.term==='mixed'?'<span class="bdg signal">mixed</span>':termBdg(x.term)}</td></tr>`).join('')}
      </tbody></table></div>`;
  }

  // ---------------------------------------------------------- rebalance --
  async function loadReb(){
    const box=$('#ivReb'); if(!box) return;
    const cash=S.rebCash;
    try{ S.reb=await api('/api/invest/rebalance'+(cash!=null?'?cash='+encodeURIComponent(cash):'')); }
    catch(e){ box.innerHTML=ph('scale','Rebalance')+`<div class="pad mutc">Couldn't build a plan (${esc(e.message)}).</div>`; return; }
    if($('#ivReb')) $('#ivReb').innerHTML=rebPanel();
  }
  function rebPanel(){
    const r=S.reb, al=r.allocation||{}, s=r.settings||{};
    const head=ph('scale',T('rebalancing','Rebalance'), al.needs_rebalance?'drift past your band':al.has_targets?'within your band':'');
    if(!al.has_targets) return head+`<div class="pad mutc" style="font-size:12.5px">Set a target mix below and this card shows where new money should go to keep it on track, without selling anything.</div>`;
    if(!(S.d.lots||[]).length) return head+`<div class="pad mutc" style="font-size:12.5px">Add your holdings to compare them with your targets.</div>`;
    const seg=`<div class="segs sm" style="margin:12px 16px 4px">${[['cash','Cash only'],['full','Full rebalance']].map(([k,l])=>`<button class="seg ${S.rebMode===k?'on':''}" onclick="SFI.rebMode('${k}')">${l}</button>`).join('')}</div>`;
    const cashRow=`<form class="pad" style="padding-top:8px;padding-bottom:6px;display:flex;gap:8px;align-items:end" onsubmit="return SFI.rebCash(event)">
      <label class="f" style="flex:1">New money to invest ($)<input id="ivRebCash" type="number" step="any" min="0" value="${r.cash}"></label>
      <button class="sm" type="submit" style="margin-bottom:2px">Update</button></form>`;
    let body='';
    if(S.rebMode==='cash'){
      const c=r.cash_only, mx=Math.max(1,...c.buys.map(b=>b.amount));
      body = c.cash>0 ? `<div class="iv-plan">${c.buys.map(b=>`<div class="iv-buy">${tkLink(b.ticker)}<span class="bar"><i style="width:${b.amount/mx*100}%"></i></span>
          <span class="amt num">${money(b.amount)}</span><span class="mutc num" style="width:74px;text-align:right;font-size:11.5px">${b.shares_est!=null?'≈ '+fmtSh(Number(b.shares_est).toFixed(2))+' sh':''}</span></div>`).join('')||'<div class="mutc" style="padding:8px 0">Nothing to buy.</div>'}</div>
        <div class="pad" style="padding-top:0">
          <div class="iv-kv"><span>Largest drift</span><span class="num">${Number(c.max_drift_before).toFixed(1)} → <b>${Number(c.max_drift_after).toFixed(1)}</b> pts</span></div>
          ${c.cash_to_full!=null?`<div class="iv-kv"><span>New money to fully rebalance (no selling)</span><span class="num">${money(c.cash_to_full)}</span></div>`:''}
          ${c.untargeted&&c.untargeted.length?`<div class="iv-kv"><span>Not in your targets</span><span>${c.untargeted.map(esc).join(', ')}</span></div>`:''}</div>`
        : `<div class="pad mutc" style="font-size:12.5px">Enter an amount of new money to see how to split it.${c.cash_to_full!=null?` About <b>${money(c.cash_to_full)}</b> of new money would bring everything back to target without selling.`:''}</div>`;
      body += `<div class="footnote">${esc(c.note)} New money goes to the most underweight funds first, which is the tax-friendly way to rebalance a taxable account.</div>`;
    } else {
      const f=r.full, tr=f.trades||[];
      body = tr.length ? `<div class="iv-plan">${tr.map(x=>`<div class="iv-buy"><span class="bdg ${x.action==='buy'?'held':'iv-wash'}" style="margin-left:0">${x.action}</span>${tkLink(x.ticker)}
          <span class="amt num">${money(x.amount)}</span><span class="mutc num" style="width:74px;text-align:right;font-size:11.5px">${x.shares_est!=null?'≈ '+fmtSh(Number(x.shares_est).toFixed(2))+' sh':''}</span></div>`).join('')}</div>
        ${(f.sell_lots||[]).length?`<div class="subhead mutc">Lots it would sell · tax-aware order</div>
        <div style="overflow-x:auto"><table><tbody>${f.sell_lots.map(p=>`<tr><td>${tkLink(p.ticker)} ${acctChip(p.account)}</td><td class="num">${fmtSh(p.shares)} sh</td>
          <td class="num ${cls(p.est_gain)}">${money(p.est_gain)}</td><td>${p.tax_advantaged?'<span class="mutc" style="font-size:11px">no tax</span>':termBdg(p.term,p.days_to_long)}</td></tr>
          ${p.short_term_flag?`<tr><td colspan="4" class="wrap amb" style="font-size:11.5px;padding-top:0">${esc(p.note)}</td></tr>`:''}`).join('')}</tbody></table></div>`:''}
        ${(f.notes||[]).length?`<div class="pad" style="padding-top:6px">${f.notes.map(n=>`<div class="iv-kv"><span style="color:var(--txt)">${esc(n)}</span></div>`).join('')}</div>`:''}`
        : `<div class="pad mutc">Already on target. Nothing to trade.</div>`;
      body += `<div class="footnote">Puts every fund exactly back on target. Sells come from tax-advantaged accounts first, then taxable losses, then long-term gains, and ${T('short_term_capital_gains','short-term gains')} last. Usually the cash-only route is gentler.</div>`;
    }
    return head+seg+cashRow+body;
  }

  // ---------------------------------------------------------------- DCA --
  function dcaPanel(){
    const p=S.dca, s=S.d.settings||{};
    const freqSel=`<select id="ivFreq">${FREQ.map(([k,l])=>`<option value="${k}" ${p.frequency===k?'selected':''}>${l}</option>`).join('')}</select>`;
    const tick=p.targets||[];
    const cols=['var(--cyan)','var(--violet)','var(--gold)','var(--pink)','var(--jade)','var(--orange)','var(--mut)'];
    const colOf=tk=>cols[Math.max(0,tick.findIndex(t=>t.ticker===tk))%cols.length];
    const rows=p.amount>0 ? (p.dates||[]).map(r=>`<div class="iv-date"><div><b>${fd(r.date,false)}</b><br><small class="mutc">${money(r.amount)}</small></div>
        <div>${r.split.length?`<div class="chips">${r.split.map(x=>`<span class="chip"><i style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${colOf(x.ticker)}"></i>${esc(x.ticker)} ${money(x.amount)}</span>`).join('')}</div>
          <div class="iv-sbar">${r.split.map(x=>`<i style="width:${x.amount/r.amount*100}%;background:${colOf(x.ticker)}"></i>`).join('')}</div>`
          :'<span class="mutc" style="font-size:11.5px">set targets to see a split</span>'}</div></div>`).join('')
      : '<div class="mutc" style="font-size:12.5px;padding:8px 0">Enter how much you plan to invest each paycheck.</div>';
    return ph('earnings',`Paycheck plan ${Q('dollar_cost_averaging')}`, 'next 6 contributions')+
      `<form class="pad" style="padding-bottom:6px" onsubmit="return SFI.dcaSave(event)" autocomplete="off">
        <div class="iv-form"><label class="f">Each contribution ($)<input id="ivAmt" type="number" step="any" min="0" value="${p.amount||''}" placeholder="500"></label>
          <label class="f">How often${freqSel}</label></div>
        <div class="iv-form" style="margin-top:8px;align-items:end"><label class="f">First payday · optional<input id="ivStart" type="date" value="${esc(p.start||'')}"></label>
          <div style="display:flex;gap:8px;justify-content:flex-end"><button type="button" class="sm" onclick="SFI.dcaPreview()">Preview</button><button class="sm ${(+s.dca_amount!==+p.amount||s.dca_frequency!==p.frequency||(s.dca_start||'')!==(p.start||''))?'primary':''}" id="ivDcaSave" type="submit">${ic('check',12)} Save plan</button></div></div>
      </form>
      <div class="iv-dates">${rows}</div>
      <div class="footnote">${esc(p.split_note)} Weekly/every-2-weeks dates count from your first payday (default: the next Friday); twice-a-month uses the 15th and last day.</div>`;
  }

  function projPanel(){
    const p=S.dca, pr=p.projection||{}, mode=S.projMode, k=mode==='new'?'values':'with_current';
    const head=ph('trend',`What steady contributions could grow to ${Q('compounding')}`, 'illustrative, not a forecast',
      `<div class="segs sm">${[['new','New money only'],['all','Including current holdings']].map(([m,l])=>`<button class="seg ${mode===m?'on':''}" onclick="SFI.projMode('${m}')">${l}</button>`).join('')}</div>`);
    if(!(pr.amount>0)) return head+`<div class="pad mutc">Set a contribution amount in the paycheck plan to see an illustrative projection.</div>`;
    const rates=pr.rates||[];
    const tbl=`<div style="overflow-x:auto"><table><thead><tr><th>After</th><th>You put in</th>${rates.map(r=>`<th>at ${r}%/yr</th>`).join('')}</tr></thead><tbody>
      ${pr.rows.map(r=>`<tr><td><b>${r.years} year${r.years===1?'':'s'}</b></td><td class="num">${money(mode==='new'?r.contributed:r.contributed+pr.start_value)}</td>
        ${rates.map(x=>`<td class="num">${money(r[k][x])}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
    return head+`<div class="grid g2" style="gap:0">
        <div class="pad">${projChart(pr, mode)}</div>
        <div style="border-left:1px solid var(--line)">${tbl}
          <div class="pad" style="font-size:12.5px;line-height:1.6"><b>${money(pr.amount)}</b> ${esc((FREQ.find(f=>f[0]===pr.frequency)||[0,''])[1].toLowerCase())} = <b>${money(pr.per_year)}</b> a year.
          ${mode==='all'?` Includes today's <b>${money(pr.start_value)}</b> growing at the same rate.`:''}</div></div></div>
      <div class="footnote">${esc(pr.note)} 4%, 7% and 10% are round numbers for comparison only, not expected returns. Contributions are assumed at the end of each period.</div>`;
  }
  function projChart(pr, mode){
    const ser=pr.series, yrs=ser.years, rates=pr.rates, sv=pr.start_value||0;
    const add=(r,i)=>mode==='new'?0:sv*Math.pow(1+r/100, yrs[i]);
    const lines=rates.map(r=>({r, v:ser.rates[r].map((x,i)=>x+add(+r,i))}));
    const contrib=ser.contributed.map(x=>x+(mode==='new'?0:sv));
    const W=600, H=190, hi=Math.max(...lines.flatMap(l=>l.v), 1)*1.06, n=yrs.length-1;
    const X=i=>i/n*W, Y=v=>H-v/hi*H;
    const path=v=>v.map((y,i)=>(i?'L':'M')+X(i).toFixed(1)+' '+Y(y).toFixed(1)).join(' ');
    const grid=[0.25,0.5,0.75].map(f=>`<line x1="0" x2="${W}" y1="${(H*f).toFixed(1)}" y2="${(H*f).toFixed(1)}" stroke="var(--line)" stroke-width="1" vector-effect="non-scaling-stroke"/>`).join('');
    const labs=[0.08,0.5,0.92].map(f=>`<span style="top:${f*100}%">${usd(hi*(1-f))}</span>`).join('');
    S.proj={lines, contrib, yrs, n};
    return `<div class="eqleg">${lines.map(l=>`<span><i style="background:${RATE_COL[l.r]||'var(--accent)'}"></i>${l.r}%/yr</span>`).join('')}<span><i class="dash"></i>You put in</span></div>
      <div class="eqwrap"><div class="eqplot" id="ivPj"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" width="100%" height="100%" style="display:block;overflow:visible">
        ${grid}<path d="${path(contrib)}" fill="none" style="stroke:var(--mut)" stroke-width="1.5" stroke-dasharray="5 4" vector-effect="non-scaling-stroke"/>
        ${lines.map(l=>`<path d="${path(l.v)}" fill="none" stroke="${RATE_COL[l.r]||'var(--accent)'}" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>`).join('')}</svg>
        <div class="eqx" hidden></div><div class="eqtip" hidden></div></div><div class="eqlabs">${labs}</div></div>
      <div class="eqdates mutc"><span>now</span><span>${Math.round(yrs[n]/3)} yrs</span><span>${Math.round(yrs[n]*2/3)} yrs</span><span>${yrs[n]} yrs</span></div>`;
  }
  function bindProj(){
    const w=$('#ivPj'), c=S.proj; if(!w||!c) return;
    const x=$('.eqx',w), tip=$('.eqtip',w);
    w.onmousemove=e=>{ const r=w.getBoundingClientRect(), i=Math.round(Math.min(1,Math.max(0,(e.clientX-r.left)/r.width))*c.n), px=i/c.n*r.width;
      x.hidden=tip.hidden=false; x.style.left=px+'px';
      tip.innerHTML=`<div class="mutc">after ${c.yrs[i]} year${c.yrs[i]===1?'':'s'}</div>`+c.lines.map(l=>`<div><i style="background:${RATE_COL[l.r]}"></i>${l.r}%/yr <b class="num">${money(l.v[i])}</b></div>`).join('')
        +`<div><i style="background:var(--mut)"></i>put in <b class="num">${money(c.contrib[i])}</b></div>`;
      const tw=tip.offsetWidth; tip.style.left=Math.min(r.width-tw, Math.max(0, px+(px>r.width/2?-tw-10:10)))+'px'; };
    w.onmouseleave=()=>{ x.hidden=tip.hidden=true; };
  }

  // ------------------------------------------------------- add / targets --
  function addForm(){
    const ac=S.d.accounts_meta||[];
    return `<form class="pad" onsubmit="return SFI.addLot(event)" autocomplete="off">
      <div class="iv-form"><label class="f">Account<select id="ivAcct">${ac.map(a=>`<option value="${a.id}" ${a.id===(S.lastAcct||'taxable')?'selected':''}>${esc(a.label)}</option>`).join('')}</select></label>
        <label class="f">Fund ticker<input id="ivTk" placeholder="ticker" required spellcheck="false"></label>
        <label class="f">Shares<input id="ivSh" type="number" step="any" min="0" required></label>
        <label class="f">Price per share<input id="ivPx" type="number" step="any" min="0" placeholder="blank = current"></label>
        <label class="f">Date bought<input id="ivDt" type="date" max="${todayIso()}" value="${todayIso()}"></label>
        <label class="f">Note · optional<input id="ivNote" maxlength="200" placeholder="e.g. paycheck"></label></div>
      <div style="display:flex;gap:8px;margin-top:10px;align-items:center"><button class="primary" type="submit">${ic('plus',13)} Add lot</button>
        <span class="mutc" style="font-size:11.5px">Bookkeeping only. No order is placed.</span></div></form>`;
  }
  function targetsPanel(){
    const s=S.d.settings||{}, tg=S.editTargets||s.targets||[];
    return ph('target',`Target mix ${Q('asset_allocation')}`, s.targets_sample?'<span class="chip amb">sample</span>':'')+
      `<div class="pad iv-tgwrap" id="ivTg">
        <div>
          ${tg.length?'':`<div class="mutc" style="font-size:12.5px;margin-bottom:10px">No targets yet (that's the default). Add each fund you hold for the long term and the share of the portfolio you want in it.</div>`}
          <div id="ivTgRows">${tg.map((t,i)=>tRow(t,i)).join('')}</div>
          <div style="display:flex;gap:8px;align-items:center"><button class="sm" type="button" onclick="SFI.tAdd()">${ic('plus',12)} Add fund</button><span class="spacer" style="flex:1"></span><span class="iv-sum num" id="ivTgSum"></span></div>
        </div>
        <div>
          ${s.targets_sample?`<div class="infobox" style="margin-bottom:10px">Sample: a common textbook "three-fund" split (US stocks / international stocks / bonds). It's an illustration, not advice. Replace it with your own.</div>`:''}
          <div class="iv-kv" style="align-items:center"><span>Rebalance band ${Q('drift')}</span><span style="display:flex;align-items:center;gap:6px">± <input id="ivBand" type="number" step="0.5" min="0.5" max="50" value="${s.rebalance_band_pct}" style="width:72px;min-width:0"> pts</span></div>
          <div class="iv-kv" style="align-items:center;margin-top:6px"><label class="chk" style="font-size:12.5px"><input type="checkbox" id="ivNotify" ${s.notify_rebalance?'checked':''}> Alert me when drift passes the band</label></div>
          <div style="display:flex;justify-content:flex-end;margin-top:10px"><button class="sm" id="ivTgSave" onclick="SFI.tSave()">${ic('check',12)} Save targets</button></div>
        </div>
      </div>
      <div class="footnote">Targets must add up to 100%. A holding with no target counts as 0% target. The band is how far a fund can wander (in percentage points) before a ${T('rebalancing','rebalance')} is suggested.</div>`;
  }
  const tRow=(t,i)=>`<div class="iv-trow"><input data-tk="${i}" value="${esc(t.ticker||'')}" placeholder="ticker" spellcheck="false"><input data-pc="${i}" type="number" step="any" min="0" max="100" value="${t.pct??''}" placeholder="%">
    <button class="sm ghost" type="button" title="Remove" onclick="SFI.tDel(${i})">${ic('x',12)}</button></div>`;
  function readTargets(){ return $$('#ivTgRows .iv-trow').map(r=>({ticker:(r.querySelector('[data-tk]').value||'').trim().toUpperCase(), pct:r.querySelector('[data-pc]').value})); }
  function tSum(){ const el=$('#ivTgSum'); if(!el) return; const tg=readTargets().filter(t=>t.ticker||t.pct!=='');
    if(!tg.length){ el.innerHTML='<span class="mutc">empty</span>'; return; }
    const s=tg.reduce((a,t)=>a+(parseFloat(t.pct)||0),0), ok=Math.abs(s-100)<=0.5;
    el.innerHTML=`<span class="${ok?'pos':'amb'}">${+s.toFixed(2)}%</span> <span class="mutc">of 100%</span>`; }

  function bindAfterDraw(){
    tSum();
    $$('#ivTg input').forEach(el=>el.addEventListener('input', ()=>{ tSum(); $('#ivTgSave')?.classList.add('primary'); }));
    $$('#ivTgRows [data-tk], #ivTk').forEach(el=>el.addEventListener('input', e=>{ const v=e.target.value.toUpperCase().replace(/[^A-Z0-9.\-$]/g,''); if(v!==e.target.value) e.target.value=v; }));
    $$('#ivAmt, #ivFreq, #ivStart').forEach(el=>el.addEventListener('change', ()=>{ $('#ivDcaSave')?.classList.add('primary'); dcaPreview(); }));
    bindProj();
    window.SFBook?.plan($('#boPlan'), S.d);     // Monte Carlo, fees, tax losses (mods/book.js)
  }

  // ------------------------------------------------------------ actions --
  async function dcaPreview(){
    const a=$('#ivAmt')?.value, f=$('#ivFreq')?.value, st=$('#ivStart')?.value;
    try{ const q=new URLSearchParams({amount:a||0, frequency:f}); if(st) q.set('start', st);
      S.dca=await rawApi('/api/invest/dca?'+q.toString());
      const keep={a, f, st}; $('#ivDca').innerHTML=dcaPanel(); $('#ivProj').innerHTML=projPanel();
      $('#ivAmt').value=keep.a; $('#ivFreq').value=keep.f; $('#ivStart').value=keep.st||''; $('#ivDcaSave').classList.add('primary');
      $$('#ivAmt, #ivFreq, #ivStart').forEach(el=>el.addEventListener('change', dcaPreview)); bindProj();
    }catch(e){ toast(e.message, 4500); }
  }
  async function dcaSave(e){
    e&&e.preventDefault();
    const a=parseFloat($('#ivAmt').value||'0');
    if(!(a>=0)){ toast('Enter a contribution amount of $0 or more'); return false; }
    try{ await post('/api/invest/settings',{dca_amount:a, dca_frequency:$('#ivFreq').value, dca_start:$('#ivStart').value||null});
      toast('Paycheck plan saved'); await render(); }catch(err){ toast('Couldn\'t save: '+err.message, 5000); }
    return false;
  }
  async function addLot(e){
    e.preventDefault();
    const body={account:$('#ivAcct').value, ticker:$('#ivTk').value.trim(), shares:$('#ivSh').value, price:$('#ivPx').value||null,
      date:$('#ivDt').value||null, note:$('#ivNote').value.trim()};
    try{ const r=await post('/api/invest/lot', body); S.lastAcct=body.account;
      toast(`Added ${fmtSh(r.lot.shares)} ${r.lot.ticker} to ${ACCT_SHORT[r.lot.account]||r.lot.account} @ ${money(r.lot.price)}`);
      await render();
      if(r.wash_sale) openModal(ph('alerts','Possible wash sale','informational','<button class="sm" onclick="closeModal()">✕</button>')+
        `<div class="pad"><div class="warnbox">${esc(r.wash_sale.message)}</div><div style="display:flex;justify-content:flex-end;margin-top:12px"><button class="primary" onclick="closeModal()">Got it</button></div></div>`);
    }catch(err){ toast('Couldn\'t add: '+err.message, 5000); }
    return false;
  }
  function delAsk(id){
    const l=(S.d.lots||[]).find(x=>x.id===id); if(!l) return;
    openModal(ph('x',`Remove ${esc(l.ticker)} lot`,'','<button class="sm" onclick="closeModal()">✕</button>')+`<div class="pad">
      <div style="font-size:12.5px;line-height:1.55">Remove the ${fmtSh(l.shares)}-share ${esc(l.ticker)} lot bought ${fd(l.date)} in your ${esc(l.account_label)}? Use this for entries made by mistake. It also removes any sales recorded against it. To record selling it, use <b>Sell</b> instead.</div>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px"><button class="ghost" onclick="closeModal()">Cancel</button><button class="dangerfill" onclick="SFI.delGo(${id})">${ic('x',13)} Remove lot</button></div></div>`);
  }
  async function delGo(id){ try{ await api('/api/invest/lot/'+id,{method:'DELETE'}); closeModal(); toast('Lot removed'); await render(); }catch(err){ toast(err.message, 5000); } }

  function tAdd(){ const tg=readTargets(); tg.push({ticker:'',pct:''}); S.editTargets=tg; redrawTargets(); $$('#ivTgRows [data-tk]').pop()?.focus(); }
  function tDel(i){ const tg=readTargets(); tg.splice(i,1); S.editTargets=tg; redrawTargets(); $('#ivTgSave')?.classList.add('primary'); }
  function redrawTargets(){ const band=$('#ivBand')?.value, nt=$('#ivNotify')?.checked; $('#ivTargets').innerHTML=targetsPanel();
    if(band!=null) $('#ivBand').value=band; if(nt!=null) $('#ivNotify').checked=nt; bindAfterDraw(); }
  async function tSave(){
    const tg=readTargets().filter(t=>t.ticker||t.pct!=='');
    if(tg.some(t=>!t.ticker||!(parseFloat(t.pct)>0))){ toast('Each target needs a ticker and a percent above 0'); return; }
    try{ await post('/api/invest/settings',{targets:tg.map(t=>({ticker:t.ticker, pct:parseFloat(t.pct)})), rebalance_band_pct:parseFloat($('#ivBand').value), notify_rebalance:$('#ivNotify').checked});
      S.editTargets=null; toast('Targets saved'); await render(); }catch(err){ toast(err.message, 5500); }
  }

  // ------------------------------------------------------------- sell --
  function sellAsk(account, ticker, lotId){
    const lots=(S.d.lots||[]).filter(l=>l.account===account&&l.ticker===ticker).sort((a,b)=>a.date.localeCompare(b.date)||a.id-b.id);
    if(!lots.length) return;
    const tot=lots.reduce((a,l)=>a+l.shares,0), px=lots[0].current_price;
    S.sell={account, ticker, lots, method:lotId&&lots.length>1?'specific':'fifo', pick:new Set(lotId?[lotId]:[])};
    openModal(ph('portfolio',`Record a sale · ${esc(ticker)}`, esc(lots[0].account_label),'<button class="sm" onclick="closeModal()">✕</button>')+`
      <form class="pad" onsubmit="return SFI.sellGo(event)" autocomplete="off">
        <div style="font-size:12.5px">You hold <b>${fmtSh(tot)}</b> shares in ${lots.length} ${T('tax_lot',lots.length===1?'lot':'lots')}${px?` · now ${money(px)}`:''}. This records a sale you made at your broker. It doesn't place one.</div>
        <div style="margin-top:12px" class="segs" id="ivMeth">${[['fifo','First in, first out'],['hifo','Highest cost first'],['specific','Pick lots']].map(([k,l])=>`<button type="button" class="seg ${S.sell.method===k?'on':''}" data-m="${k}">${l}</button>`).join('')}</div>
        <div id="ivSellLots"></div>
        <div class="iv-form" style="margin-top:10px;grid-template-columns:repeat(3,minmax(0,1fr))">
          <label class="f">Shares<input id="ivSlSh" type="number" step="any" min="0" max="${tot}" value="${lotId&&lots.length>1?'':+tot.toFixed(4)}"></label>
          <label class="f">Price per share<input id="ivSlPx" type="number" step="any" min="0" value="${px??''}"></label>
          <label class="f">Sale date<input id="ivSlDt" type="date" max="${todayIso()}" value="${todayIso()}"></label></div>
        <div id="ivSellPv" class="iv-pv mutc">Working out the gain…</div>
        <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px"><button type="button" class="ghost" onclick="closeModal()">Cancel</button>
          <button type="submit" class="primary" id="ivSlGo">Record sale</button></div></form>`);
    $$('#ivMeth .seg').forEach(b=>b.onclick=()=>{ S.sell.method=b.dataset.m; $$('#ivMeth .seg').forEach(x=>x.classList.toggle('on',x===b)); sellLots(); sellPv(); });
    ['#ivSlSh','#ivSlPx','#ivSlDt'].forEach(s=>$(s).addEventListener('input', sellPvSoon));
    sellLots(); sellPv();
  }
  function sellLots(){
    const box=$('#ivSellLots'), s=S.sell; if(!box) return;
    if(s.method!=='specific'){ box.innerHTML=''; $('#ivSlSh').disabled=false; return; }
    $('#ivSlSh').disabled=true;
    box.innerHTML=`<div class="iv-mlots"><table><tbody>${s.lots.map(l=>`<tr><td><input type="checkbox" data-lot="${l.id}" ${s.pick.has(l.id)?'checked':''}></td>
      <td>${fd(l.date)}<br><small class="mutc">@ ${money(l.price)}</small></td><td>${termBdg(l.term,l.days_to_long)}</td>
      <td class="num ${cls(l.gain)}">${money(l.gain)}</td><td><input type="number" step="any" min="0" max="${l.shares}" data-lsh="${l.id}" value="${+l.shares.toFixed(4)}"></td></tr>`).join('')}</tbody></table></div>`;
    $$('#ivSellLots [data-lot]').forEach(c=>c.onchange=()=>{ const id=+c.dataset.lot; c.checked?s.pick.add(id):s.pick.delete(id); sellPv(); });
    $$('#ivSellLots [data-lsh]').forEach(c=>c.oninput=()=>{ const id=+c.dataset.lsh; if(+c.value>0){ s.pick.add(id); $(`#ivSellLots [data-lot="${id}"]`).checked=true; } sellPvSoon(); });
  }
  function sellBody(){
    const s=S.sell, b={account:s.account, ticker:s.ticker, method:s.method, price:$('#ivSlPx').value||null, date:$('#ivSlDt').value||null};
    if(s.method==='specific'){ b.lots=[...s.pick].map(id=>({id, shares:$(`#ivSellLots [data-lsh="${id}"]`)?.value||null}));
      $('#ivSlSh').value=+b.lots.reduce((a,x)=>a+(parseFloat(x.shares)||0),0).toFixed(4); }
    else b.shares=$('#ivSlSh').value;
    return b;
  }
  function sellPvSoon(){ clearTimeout(S.pvT); S.pvT=setTimeout(sellPv, 250); }
  async function sellPv(){
    const box=$('#ivSellPv'); if(!box) return;
    const b=sellBody();
    if(b.method==='specific' && !b.lots.length){ box.className='iv-pv mutc'; box.innerHTML='Tick the lots you sold.'; return; }
    try{ const r=await rawApi('/api/invest/sell/preview',{method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(b)});
      if(!$('#ivSellPv')) return;
      box.className='iv-pv';
      box.innerHTML=`<div class="iv-kv"><span>Proceeds</span><span class="num">${money(r.proceeds)} <span class="mutc">for ${fmtSh(r.shares)} sh</span></span></div>
        <div class="iv-kv"><span>Cost basis of those shares</span><span class="num">${money(r.cost)}</span></div>
        <div class="iv-kv"><span>Realized ${r.gain<0?'loss':'gain'}</span><span class="num ${cls(r.gain)}"><b>${money(r.gain)}</b> ${r.term==='mixed'?'<span class="bdg signal">mixed</span>':termBdg(r.term)}</span></div>
        ${r.lots.length>1?`<div class="mutc" style="font-size:11.5px">${r.lots.map(p=>`${fmtSh(p.shares)} from ${fd(p.buy_date)} (${p.term})`).join(' · ')}</div>`:''}
        ${(r.notes||[]).map(n=>`<div style="font-size:12px;margin-top:4px">${esc(n)}</div>`).join('')}
        ${r.wash_sale?`<div class="warnbox" style="margin-top:8px">${ic('alerts',13)} ${esc(r.wash_sale.message)}</div>`:''}`;
    }catch(e){ if($('#ivSellPv')){ box.className='iv-pv amb'; box.textContent=e.message; } }
  }
  async function sellGo(e){
    e.preventDefault();
    const b=sellBody();
    try{ const r=await post('/api/invest/sell', b); closeModal();
      toast(`Recorded: sold ${fmtSh(r.shares)} ${r.ticker} · ${r.gain<0?'loss':'gain'} ${money(r.gain)} (${r.term})`+(r.wash_sale?' · possible wash sale':''), 5500);
      await render(); }
    catch(err){ toast('Couldn\'t record: '+err.message, 5500); }
    return false;
  }

  window.SFI = {sellAsk, sellGo, delAsk, delGo, addLot, tAdd, tDel, tSave, dcaSave, dcaPreview,
    rebMode(m){ S.rebMode=m; if(S.reb) $('#ivReb').innerHTML=rebPanel(); },
    rebCash(e){ e.preventDefault(); const v=parseFloat($('#ivRebCash').value); if(!(v>=0)){ toast('Enter $0 or more'); return false; } S.rebCash=v; loadReb(); return false; },
    projMode(m){ S.projMode=m; $('#ivProj').innerHTML=projPanel(); bindProj(); },
    planNext(){ go('invest'); setTimeout(()=>{ const el=$('#ivDca'); if(el){ el.scrollIntoView({block:'center'}); $('#ivAmt')?.focus(); } }, 450); }};

  // ------------------------------------------------------- registration --
  SF.views.invest = {icon:SF.icons?'pie':'target', label:'Long-term', section:'Yours', after:'portfolio', live:true,
    title:'Long-term investing', sub:'Your core: target mix, paycheck plan, rebalancing and tax lots', render};
  SF.alertKinds.rebalance = {icon:'target', tone:'amb', label:'Rebalance'};
  SF.cmds.push({label:'Open Long-term investing', icon:SF.icons?'pie':'target', hint:'page', run:()=>go('invest')});
  SF.cmds.push({label:'Plan my next contribution', icon:'earnings', hint:'action', run:()=>SFI.planNext()});
  SF.prefetch.push('/api/invest/summary');

  // Dashboard: a compact tile in the right column, only once you track something.
  (SF.after.dashboard = SF.after.dashboard || []).push(async viewEl => {
    if(!viewEl) return;
    let d; try{ d=await api('/api/invest/summary'); }catch{ return; }
    if(STATE.view!=='dashboard' || !d || !(d.lots||[]).length || document.getElementById('ivDash')) return;
    const anchor=viewEl.querySelector('#dashMovers'); if(!anchor) return;
    const t=d.totals||{}, al=d.allocation||{}, s=d.settings||{}, nc=d.next_contribution;
    anchor.insertAdjacentHTML('beforebegin', `<div class="panel iv-dash" id="ivDash">${ph(SF.icons?'pie':'target','Long-term', d.demo?'demo':'', `<button class="sm" onclick="go('invest')">Open</button>`)}
      <div class="iv-kv" style="padding-top:10px"><span>Value</span><span class="num"><b>${money(t.value)}</b> <span class="${cls(t.gain)}">${pct(t.gain_pct)}</span></span></div>
      <div class="iv-kv"><span>Target mix</span><span>${!al.has_targets?'<span class="mutc">not set</span>':al.needs_rebalance?`<span class="amb">rebalance · ${Number(al.max_drift).toFixed(1)} pts</span>`:'<span class="pos">in band</span>'}</span></div>
      <div class="iv-kv"><span>Next contribution</span><span>${nc&&s.dca_amount?`${esc(fd(nc.date,false))} · ${money(s.dca_amount)}`:'<span class="mutc">no plan yet</span>'}</span></div></div>`);
  });

  // ------------------------------------------------------------ glossary --
  SF.learnCats.push(['invest','Long-term investing']);
  const W=['invest','Long-term'];
  SF.terms.push(
  {id:'core_satellite', term:'Core / satellite', cat:'invest', short:'Most money in a boring, diversified "core"; a small "satellite" slice for individual picks and experiments.',
   body:'The <b>core</b> (often 80–95%) sits in low-cost, broad funds held for years and topped up from every paycheck. The <b>satellite</b> is a small, capped slice for the stocks you research here, so a bad pick can\'t sink the plan.',
   why:'StockFinder\'s Signals and Portfolio pages are satellite tools; the Long-term page tracks the core.', watch:'Decide the satellite cap in advance and don\'t refill it from the core after losses.', where:W, related:['index_fund','asset_allocation','position_size']},
  {id:'index_fund', term:'Index fund', cat:'invest', short:'A fund that simply holds everything in a market index instead of picking stocks.',
   body:'An index fund tracks a list such as the whole US market or the S&P 500. Because nobody is paid to pick stocks, fees are usually very low. Over long periods most actively managed funds have trailed comparable index funds after fees.',
   why:'Broad index funds are the textbook building block of a long-term core.', watch:'"Index" doesn\'t mean diversified. A narrow sector index is still a concentrated bet. Check what the index actually holds.', where:W, related:['etf','expense_ratio','core_satellite']},
  {id:'etf', term:'ETF (exchange-traded fund)', cat:'invest', short:'A fund that trades on the stock exchange like a single stock.',
   body:'An ETF holds a basket of investments (often an index) and you buy or sell shares of it during market hours. Mutual funds do the same job but trade once a day at the closing price; many 401(k) plans offer mutual funds instead.',
   why:'Prices for ETFs come from the same quote feeds as stocks, so the Long-term page can value them automatically.', watch:'Compare the expense ratio and what it holds, not just the ticker or the name.', where:W, related:['index_fund','expense_ratio']},
  {id:'expense_ratio', term:'Expense ratio', cat:'invest', short:'The yearly fee a fund charges, as a % of what you hold in it.',
   body:'A 0.05% expense ratio costs $5 a year per $10,000; 1% costs $100. It comes out of the fund automatically, so you never see a bill, but over decades the difference compounds into a large amount.',
   why:'Cost is one of the few things about a fund you control and know in advance.', watch:'Check the fund\'s own page or your 401(k) plan documents; the cheapest option in a plan can differ from what\'s cheapest elsewhere.', where:W, related:['index_fund','compounding']},
  {id:'asset_allocation', term:'Asset allocation', cat:'invest', short:'How your money is split between kinds of investments, e.g. US stocks, international stocks, bonds.',
   body:'Your target mix decides most of a long-term portfolio\'s ups and downs. More stocks: higher expected growth and bigger drops; more bonds: smoother but slower. There is no single right mix. It depends on your timeline and how much of a drop you can sit through.',
   why:'Set your targets on the Long-term page; it measures every holding against them.', watch:'A sample split shown in demo mode is a textbook illustration, not a recommendation.', where:W, related:['rebalancing','drift','core_satellite']},
  {id:'rebalancing', term:'Rebalancing', cat:'invest', short:'Nudging your holdings back toward your target mix after markets move them.',
   body:'If stocks rally, they grow past their target share and your risk quietly rises. Rebalancing restores the mix. The gentlest way is to send new contributions to whatever is underweight (no selling, so no tax). A full rebalance also sells what\'s overweight.',
   why:'The Rebalance card shows the cash-only plan first and a full buy/sell plan with tax notes.', watch:'Selling in a taxable account can realize gains. Rebalance inside 401(k)/IRA accounts or with new money when you can.', where:W, related:['drift','asset_allocation','short_term_capital_gains']},
  {id:'drift', term:'Drift', cat:'invest', short:'How far a holding\'s current share is from its target, in percentage points.',
   body:'Target 60%, currently 65.4% → drift +5.4 points. A <b>rebalance band</b> (say ±5 points) sets how much drift you tolerate before acting, which avoids constant tiny trades.',
   why:'StockFinder can alert you once when a holding drifts past your band.', watch:'Drift is measured across all your long-term accounts combined.', where:W, related:['rebalancing','asset_allocation']},
  {id:'dollar_cost_averaging', term:'Dollar-cost averaging (DCA)', cat:'invest', short:'Investing a fixed amount on a schedule (every paycheck, say), whatever the market is doing.',
   body:'You buy more shares when prices are low and fewer when they\'re high, and you never have to decide when to get in. Investing from each paycheck is DCA by default.',
   why:'The paycheck plan shows your next contribution dates and how to split each one toward your target mix.', watch:'With a lump sum already in hand, investing it all at once has historically come out ahead more often than spreading it out. DCA\'s main benefit is habit and nerves.', where:W, related:['compounding','rebalancing']},
  {id:'tax_lot', term:'Tax lot', cat:'invest', short:'One purchase: the shares, the price you paid and the date. Each lot has its own gain and holding period.',
   body:'Buy VTI three times and you own three lots. When you sell, which lots you sell decides your gain and whether it\'s short- or long-term. Common methods: <b>FIFO</b> (oldest first, the usual default), highest cost first, or picking specific lots.',
   why:'The Long-term page tracks lots so you can see before selling what each choice would realize.', watch:'Your broker\'s lot method is what counts for taxes, so set it there before you sell.', where:W, related:['cost_basis','short_term_capital_gains','long_term_capital_gains']},
  {id:'cost_basis', term:'Cost basis', cat:'invest', short:'What you paid for an investment. Gains and losses are measured from it.',
   body:'For a lot, cost basis = shares × price paid (fees can be included). Gain = what you sell for minus cost basis. A wash sale can add a disallowed loss to the replacement shares\' basis.',
   why:'Shown per lot and per account so you can see unrealized gains before selling.', watch:'Reinvested dividends create new lots with their own basis.', where:W, related:['tax_lot','wash_sale']},
  {id:'short_term_capital_gains', term:'Short-term capital gains', cat:'invest', short:'Profit on something held one year or less. In the US it\'s usually taxed like ordinary income.',
   body:'Holding period starts the day after you buy. Sell on or before the one-year anniversary and the gain is short-term. In a taxable account that can mean a noticeably higher tax rate than long-term.',
   why:'Each taxable lot shows how many days until it turns long-term.', watch:'Doesn\'t apply inside 401(k)s, IRAs and HSAs. Rules are simplified here, so check current IRS guidance.', where:W, related:['long_term_capital_gains','tax_lot']},
  {id:'long_term_capital_gains', term:'Long-term capital gains', cat:'invest', short:'Profit on something held more than one year. Usually taxed at lower rates than short-term.',
   body:'Long-term starts the day after the one-year anniversary of the purchase. Rates depend on income and change over time.',
   why:'The "% long-term" figure and lot badges show how much of your taxable money already qualifies.', watch:'Verify current rates and thresholds each year.', where:W, related:['short_term_capital_gains','tax_lot']},
  {id:'wash_sale', term:'Wash sale', cat:'invest', short:'Selling at a loss and buying the same (or substantially identical) investment within 30 days before or after. The loss can\'t be claimed yet.',
   body:'The window is 61 days: 30 before the sale, the sale day, 30 after. Purchases in any of your accounts count, including IRAs, where the loss may be lost for good. "Substantially identical" isn\'t precisely defined, so two funds tracking the same index may count.',
   why:'StockFinder flags possible wash sales when you record a loss sale or a nearby buy. It\'s informational only.', watch:'Automatic reinvestment of dividends can trigger it too. The rules are nuanced, so ask a tax professional.', where:W, related:['cost_basis','tax_lot']},
  {id:'roth_ira', term:'Roth IRA', cat:'invest', short:'A retirement account funded with after-tax money; qualified withdrawals later are tax-free.',
   body:'You don\'t get a deduction now, but growth and qualified withdrawals in retirement aren\'t taxed. Yearly contribution limits and income limits apply and change, so check the current IRS numbers.',
   why:'Trades inside a Roth don\'t create taxable gains, so it\'s a tax-friendly place to rebalance.', watch:'Early withdrawals of earnings can be taxed and penalized.', where:W, related:['traditional_ira','401k_match']},
  {id:'traditional_ira', term:'Traditional IRA', cat:'invest', short:'A retirement account where contributions may be tax-deductible and withdrawals are taxed later.',
   body:'Growth is tax-deferred: no tax while it stays in the account, ordinary income tax when you withdraw in retirement. Whether contributions are deductible depends on income and workplace-plan coverage.',
   why:'Like a Roth, selling inside it doesn\'t trigger capital-gains tax.', watch:'Limits and deduction rules change yearly, so verify them.', where:W, related:['roth_ira','401k_match']},
  {id:'401k_match', term:'401(k) match', cat:'invest', short:'Money your employer adds to your 401(k) when you contribute, e.g. 50% of what you put in, up to 6% of pay.',
   body:'If your employer matches, contributing at least enough to get the full match is often described as the highest "return" available, since it\'s an immediate bonus on your contribution. Matches can have a vesting schedule.',
   why:'Order-of-operations guides usually put the match right after an emergency fund.', watch:'Check your plan\'s match formula, vesting and fund fees in your benefits documents.', where:W, related:['roth_ira','core_satellite']},
  {id:'compounding', term:'Compounding', cat:'invest', short:'Growth on top of earlier growth. It\'s why time in the market matters so much.',
   body:'If $1,000 grows 7% it becomes $1,070; next year 7% applies to $1,070. Over decades this snowballs: most of a long-term balance can end up being growth rather than contributions.',
   why:'The projection on the Long-term page shows contributions vs illustrative growth at 4%, 7% and 10%.', watch:'Real returns aren\'t steady, and some years are sharply negative. Projections are illustrations, not forecasts.', where:W, related:['dollar_cost_averaging','expense_ratio']}
  );
  SF.guides.push({id:'first_paycheck', title:'Your first paycheck: a core/satellite starting plan', mins:4, steps:[
    ['Emergency fund first','Before investing, many guides suggest keeping a few months of expenses in plain savings, so a surprise bill never forces you to sell investments at a bad time.'],
    ['Grab the employer match','If your job offers a <a data-term="401k_match">401(k) match</a>, contributing enough to get all of it is commonly treated as the first investing step. It\'s extra pay you only get by contributing.'],
    ['Use tax-advantaged accounts','After the match, guides typically look at a <a data-term="roth_ira">Roth</a> or <a data-term="traditional_ira">traditional IRA</a>, more 401(k), or an HSA if eligible. Contribution and income limits change every year, so check the current IRS figures.'],
    ['Build a low-cost broad core','Pick a target <a data-term="asset_allocation">asset allocation</a> you can stick with through a big drop, then fill it with broad, low-<a data-term="expense_ratio">cost</a> <a data-term="index_fund">index funds</a>. StockFinder doesn\'t recommend specific funds. Compare what your accounts offer.'],
    ['Automate it','Set a fixed amount per paycheck (<a data-term="dollar_cost_averaging">DCA</a>) and enter it in the Long-term page\'s paycheck plan. New money goes to whatever is underweight, which keeps <a data-term="rebalancing">rebalancing</a> tax-friendly.'],
    ['Keep the satellite small','Use a small, capped slice for individual picks from Signals, and check the strategy report card (Performance) before trusting the signals. If the satellite loses, the core plan doesn\'t change (<a data-term="core_satellite">core/satellite</a>).'],
    ['Check yearly, not daily','Review your mix once or twice a year or when a drift alert fires. Before selling in a taxable account, look at <a data-term="tax_lot">tax lots</a> and the <a data-term="wash_sale">wash-sale</a> window. This is general education, not advice. A fee-only planner or tax pro can tailor it to you.'],
  ]});
})();
