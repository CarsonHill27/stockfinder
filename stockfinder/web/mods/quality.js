// quality module (v2.5) — see /static/sf-registry.js
// Investor score (company quality) badges, drawer section, signals legend,
// dashboard "quality check" panel, leaderboard modal and glossary content.
'use strict';
(function(){
  const GRADE_TXT = {A:'High quality',B:'Solid',C:'Mixed',D:'Weak',F:'Poor'};
  const FLAG = {nano_cap:['Nano-cap','neg','micro_cap'], micro_cap:['Micro-cap','neg','micro_cap'], illiquid:['Illiquid','neg','dollar_volume'],
    unprofitable:['Unprofitable','neg','profit_margin'], cash_burn:['Burning cash','neg','free_cash_flow'], high_debt:['High debt','amb','debt_to_equity'],
    extreme_valuation:['Extreme valuation','amb','price_to_sales'], shrinking:['Shrinking sales','amb','revenue_growth'],
    low_coverage:['Patchy data','mutc','quality_score'], no_data:['No fundamentals','mutc','quality_score']};
  const PIL = [['profitability','Profitability','profit_margin'],['growth','Growth','revenue_growth'],['balance_sheet','Balance sheet','debt_to_equity'],
    ['valuation','Valuation','price_to_sales'],['cash_flow','Cash flow','free_cash_flow']];
  const gcls = g => g ? 'q-'+g.toLowerCase() : 'q-na';
  const tone = v => v==null ? 'mutc' : v>=65 ? 'pos' : v>=40 ? '' : v>=25 ? 'amb' : 'neg';
  const fp = (x,d=1) => (x==null||isNaN(x)) ? '—' : (x>=0?'':'')+(x*100).toFixed(d)+'%';
  const fx = (x,d=1) => (x==null||isNaN(x)) ? '—' : Number(x).toFixed(d)+'×';
  const capMoney = n => (n==null||isNaN(n)) ? '—' : capM(n);
  const topFlag = q => (q.flags||[]).map(f=>FLAG[f]&&FLAG[f][0]).filter(Boolean)[0];

  SF.css(`
.bdg.q{font-variant-numeric:tabular-nums;letter-spacing:.2px;text-transform:none}
.bdg.q-a{background:var(--gain-t);color:var(--gain)}.bdg.q-b{background:var(--gain-t);color:var(--green)}.bdg.q-c{background:var(--s3);color:var(--txt)}
.bdg.q-d{background:var(--warn-t);color:var(--amber)}.bdg.q-f{background:var(--loss-t);color:var(--red)}.bdg.q-na{background:var(--chip);color:var(--dim)}
.bdg.qcap{background:transparent;color:var(--amber);border:1px solid var(--warn-b);padding:0 4px;text-transform:lowercase}
.qhead{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:8px}
.qgrade{font-size:20px;font-weight:800;width:38px;height:38px;border-radius:9px;display:grid;place-items:center;flex:none}
.qgrade.q-a{background:var(--gain-t);color:var(--gain)}.qgrade.q-b{background:var(--gain-t);color:var(--green)}.qgrade.q-c{background:var(--s3);color:var(--txt)}
.qgrade.q-d{background:var(--warn-t);color:var(--amber)}.qgrade.q-f{background:var(--loss-t);color:var(--red)}.qgrade.q-na{background:var(--chip);color:var(--dim);font-size:16px}
.qhead .qs{font-size:20px;font-weight:700}.qhead .qs small{font-size:12px;color:var(--mut);font-weight:400}
.qflags{display:flex;flex-wrap:wrap;gap:5px;margin-top:10px}
.qflags .chip.neg{color:var(--red);border-color:var(--loss-b)}.qflags .chip.amb{color:var(--amber);border-color:var(--warn-b)}
.qlegend{display:flex;align-items:center;gap:6px 10px;flex-wrap:wrap;padding:7px 16px;border-bottom:1px solid var(--line);font-size:11.5px;color:var(--mut)}
.qlegend .lk{color:var(--txt);cursor:pointer}.qlegend .lk:hover{text-decoration:underline}
.qboard td .bdg{margin-left:0}
`);

  // ---------------------------------------------------------------- badges --
  SF.badges.push(r => {
    const q = r && r.quality; if(!q) return '';
    const g = q.grade, tf = topFlag(q);
    const tip = g ? `Investor score ${q.score}/100 (${g} · ${q.summary||GRADE_TXT[g]})${tf?' · '+tf:''} — company quality, not buzz`
                  : `Investor score: not enough fundamentals${tf?' · '+tf:''}`;
    let h = `<span class="bdg q ${gcls(g)}" title="${esc(tip)}">Q·${g||'?'}</span>`;
    if(r.rating_capped) h += `<span class="bdg qcap" title="${esc(`Rating capped: ${r.rating_capped.from} → ${r.rating_capped.to||'Watch'}. ${r.rating_capped.reason}`)}">capped</span>`;
    return h;
  });

  // ---------------------------------------------------------------- drawer --
  function metricsGrid(f){
    const fcfTxt = f.free_cash_flow!=null ? capMoney(f.free_cash_flow)+(f.fcf_margin!=null?` <span class="mutc" style="font-size:11px">${fp(f.fcf_margin,0)}</span>`:'') : '—';
    const pe = f.pe!=null ? Number(f.pe).toFixed(1) : (f.profit_margin!=null&&f.profit_margin<0 ? 'n/a' : '—');
    return `<div class="mgrid">
      ${mb(T('profit_margin','Net margin'), fp(f.profit_margin), tone(f.profit_margin==null?null:f.profit_margin*400))}
      ${mb(T('profit_margin','Op margin'), fp(f.operating_margin), tone(f.operating_margin==null?null:f.operating_margin*300))}
      ${mb(T('roe','ROE'), fp(f.roe), tone(f.roe==null?null:f.roe*300))}
      ${mb(T('revenue_growth','Rev growth'), fp(f.revenue_growth), cls(f.revenue_growth))}
      ${mb(T('revenue_growth','EPS growth'), fp(f.earnings_growth), cls(f.earnings_growth))}
      ${mb(T('debt_to_equity','Debt / equity'), f.debt_to_equity!=null?(f.debt_to_equity<0?'negative':fx(f.debt_to_equity,2)):'—', f.debt_to_equity!=null&&(f.debt_to_equity<0||f.debt_to_equity>2)?'amb':'')}
      ${mb(T('current_ratio','Current ratio'), f.current_ratio!=null?Number(f.current_ratio).toFixed(2):'—', f.current_ratio!=null&&f.current_ratio<1?'amb':'')}
      ${mb(T('free_cash_flow','Free cash flow'), fcfTxt, f.free_cash_flow!=null&&f.free_cash_flow<0?'neg':'')}
      ${mb(T('pe','P/E · fwd'), `${pe} <span class="mutc" style="font-size:11px">${f.forward_pe!=null?Number(f.forward_pe).toFixed(0):'—'}</span>`)}
      ${mb(T('price_to_sales','P/S'), f.price_to_sales!=null?fx(f.price_to_sales):'—', f.price_to_sales>30?'amb':'')}
      ${mb(T('peg','PEG'), f.peg!=null?Number(f.peg).toFixed(2):'—')}
      ${mb(T('dollar_volume','$ volume/day'), capMoney(f.avg_dollar_volume), f.avg_dollar_volume!=null&&f.avg_dollar_volume<5e6?'neg':'')}
    </div>`;
  }
  function qualitySection(d, sig){
    const q=d.quality||{}, f=d.fundamentals||{}, cap=(sig&&sig.rating_capped)||(d.signal&&d.signal.rating_capped);
    const g=q.grade, cov=q.coverage??0;
    const pill = PIL.map(([k,l,t])=>{ const v=(q.pillars||{})[k];
      return `<div style="display:flex;align-items:center;gap:8px;margin:3px 0"><span class="mutc" style="width:140px">${T(t,l)}</span><span class="scorebar" style="flex:1"><i style="width:${v??0}%;${v==null?'opacity:0':''}"></i></span><span class="num ${tone(v)}" style="width:28px;text-align:right">${v==null?'—':v}</span></div>`; }).join('');
    const flags=(q.flags||[]).map(fl=>{ const m=FLAG[fl]||[fl,'','']; return `<span class="chip ${m[1]}" style="font-size:11px">${m[2]?T(m[2],esc(m[0])):esc(m[0])}</span>`; }).join('');
    const covNote = cov>=1 ? 'All 13 core fundamentals available.' : cov>0 ? `${Math.round(cov*100)}% of the 13 core fundamentals available — missing numbers are left out, not counted as bad.` : 'No fundamentals available for this symbol.';
    return `<div id="qualitySec"><h4>${T('quality_score','Company quality')} <span class="mutc" style="text-transform:none;letter-spacing:0">Investor score — the business, not the buzz</span></h4>
      ${cap?`<div class="warnbox" style="margin-bottom:10px">${ic('shield',13)} <b>Rating capped: ${esc(cap.from)} → ${esc(cap.to||'Watch')}.</b> ${esc(cap.reason)}. The signal score itself is unchanged. ${T('rating_cap','Why?')}</div>`:''}
      <div class="qhead"><div class="qgrade ${gcls(g)}">${g||'?'}</div>
        <div><div class="qs num">${q.score!=null?q.score:'—'}<small> / 100</small></div><div class="mutc" style="font-size:12px">${esc(q.summary||'Not enough data')}</div></div>
        <span class="spacer" style="flex:1"></span><span class="mutc" style="font-size:11.5px;text-align:right">${T('market_cap','Mkt cap')} <b style="color:var(--txt)">${capMoney(f.market_cap)}</b>${f.beta!=null?` · ${T('beta','Beta')} <b style="color:var(--txt)">${Number(f.beta).toFixed(2)}</b>`:''}</span></div>
      ${pill}
      <div style="margin-top:10px">${metricsGrid(f)}</div>
      ${flags?`<div class="qflags">${flags}</div>`:''}
      ${(q.reasons||[]).length?`<ul class="reasons">${q.reasons.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:''}
      <div class="mutc" style="font-size:11px;margin-top:8px">${esc(covNote)} ${d.demo?'Demo fundamentals — made up.':'Source: Yahoo Finance (cached ~12h).'} Historical data, not a forecast.</div></div>`;
  }
  function placeAfterBreakdown(body, html){
    const old=$('#qualitySec', body); if(old) old.remove();
    const tmp=document.createElement('div'); tmp.innerHTML=html; const node=tmp.firstElementChild;
    const slot=$('#dmQuality', body); if(slot){ slot.appendChild(node); return; }
    const term=body.querySelector('h4 [data-term="signal_score"]');
    let anchor=term ? term.closest('h4') : null;
    if(anchor){ while(anchor.nextElementSibling && anchor.nextElementSibling.tagName==='DIV' && !anchor.nextElementSibling.id) anchor=anchor.nextElementSibling;
      anchor.after(node); return; }
    const ai=$('#aiBox', body); if(ai) ai.after(node); else body.appendChild(node);
  }
  SF.drawer.push(async (tk, d, body) => {
    const sig=(d&&d.signal)||null;
    // subtle "capped" marker beside the rating pill at the top of the drawer
    if(sig && sig.rating_capped){ const rp=body.querySelector('.rating');
      if(rp && !body.querySelector('.qcap')) rp.insertAdjacentHTML('afterend', `<span class="bdg qcap" style="margin-left:0" title="${esc(sig.rating_capped.reason)}">capped from ${esc(sig.rating_capped.from)}</span>`); }
    let q; try{ q=await api('/api/quality/'+encodeURIComponent(tk)); }catch(e){ return; }
    if(STATE.drawerTk!==tk || !q || q.error) return;
    if(q.config && q.config.enabled===false) return;
    placeAfterBreakdown(body, qualitySection(q, sig));
  });

  // ------------------------------------------------------- signals legend --
  function legendHtml(){
    const rows=(STATE.recs||[]); if(!rows.some(r=>r.quality)) return '';
    const capped=rows.filter(r=>r.rating_capped);
    return `<div class="qlegend" id="qLegend">${ic('shield',13)}<span><span class="bdg q q-a" style="margin-left:0">Q·A</span>–<span class="bdg q q-f" style="margin-left:0">F</span> = ${T('quality_score','Investor score')} from fundamentals (profit, growth, debt, valuation, cash flow).</span>
      <span>Buy ratings on low-quality names are ${T('rating_cap','capped at Watch')}${capped.length?` — <b class="amb">${capped.length}</b> this scan: ${capped.slice(0,6).map(r=>`<span class="lk" onclick='openTicker(${JSON.stringify(r.ticker)})'>${esc(r.ticker)}</span>`).join(', ')}`:' — none this scan'}.</span>
      <span class="spacer" style="flex:1"></span><button class="sm ghost" onclick="sfQualityBoard()">${ic('shield',12)} Leaderboard</button></div>`;
  }
  let obs=null;
  function ensureLegend(){
    if(STATE.view!=='signals') return;
    const view=V(); if(!view || $('#qLegend',view)) return;
    const bar=$('.chipbar',view); if(!bar) return;
    const h=legendHtml(); if(!h) return;
    bar.insertAdjacentHTML('afterend', h);
  }
  (SF.after.signals = SF.after.signals || []).push(async view => {
    ensureLegend();
    // renderSignals() rebuilds the panel on every filter keystroke — put the legend back
    if(!obs){ obs=new MutationObserver(()=>{ if(STATE.view==='signals' && !document.getElementById('qLegend')) ensureLegend(); });
      obs.observe(V(), {childList:true}); }
  });

  // ------------------------------------------------------ dashboard panel --
  (SF.after.dashboard = SF.after.dashboard || []).push(async view => {
    const anchor=$('#dashSmart',view)||$('#dashEarn',view); if(!anchor || $('#dashQuality',view)) return;
    anchor.insertAdjacentHTML('afterend', `<div class="panel" id="dashQuality">${ph('shield','Quality check')}<div class="pad mutc"><span class="loader"></span></div></div>`);
    let d; try{ d=await api('/api/quality'); }catch(e){ const b=$('#dashQuality'); if(b) b.remove(); return; }
    const box=$('#dashQuality'); if(!box) return;
    if(d.config && d.config.enabled===false){ box.remove(); return; }
    STATE.qualityCfg=d.config;
    const sigs=(d.rows||[]).filter(r=>!r.is_degen && r.quality_score!=null && ['Strong Buy','Buy','Watch'].includes(r.rating) || (r.rating_capped));
    const lead=sigs.filter(r=>!r.rating_capped).slice(0,5);
    const capped=d.capped||[];
    box.innerHTML = ph('shield','Quality check','',`<button class="sm" onclick="sfQualityBoard()">All</button>`)
      + (lead.length?`<table><tbody>${lead.map(r=>`<tr class="click" onclick='openTicker(${JSON.stringify(r.ticker)})'><td><b>${esc(r.ticker)}</b><span class="bdg q ${gcls(r.grade)}" title="${esc(r.summary||'')}">Q·${r.grade}</span></td>
          <td class="mutc ell" style="font-size:11.5px">${esc(r.summary||'')}${r.flags&&r.flags[0]&&FLAG[r.flags[0]]?' · '+esc(FLAG[r.flags[0]][0].toLowerCase()):''}</td>
          <td><span class="rating ${ratingClass(r.rating)}">${esc(r.rating)}</span></td><td class="num" style="text-align:right">${r.quality_score}</td></tr>`).join('')}</tbody></table>`
        : `<div class="pad mutc">${(d.rows||[]).length?'No graded signals yet.':'Run a scan to grade the signals.'}</div>`)
      + (capped.length?`<div class="footnote">${ic('shield',11)} ${capped.length} buzz-driven ${capped.length>1?'Buys':'Buy'} capped at Watch for weak fundamentals: ${capped.slice(0,5).map(r=>`<a href="#" onclick='openTicker(${JSON.stringify(r.ticker)});return false'>${esc(r.ticker)}</a>`).join(', ')}</div>`
        : `<div class="footnote">No Buy rating needed capping — every Buy has an Investor score ≥ ${d.config&&d.config.min_quality_for_buy||40}.</div>`);
  });

  // ------------------------------------------------------ leaderboard modal --
  window.sfQualityBoard = async function(){
    openModal(ph('shield','Quality leaderboard','latest scan','<button class="sm" onclick="closeModal()">✕</button>')+'<div class="pad mutc"><span class="loader"></span></div>');
    let d; try{ d=await api('/api/quality'); }catch(e){ $('#sfModalBody').innerHTML=ph('shield','Quality leaderboard','','<button class="sm" onclick="closeModal()">✕</button>')+`<div class="pad warnbox">${esc(e.message)}</div>`; return; }
    const g=d.grades||{};
    $('#sfModalBody').innerHTML = ph('shield','Quality leaderboard',`${d.graded} of ${d.count} graded`,'<button class="sm" onclick="closeModal()">✕</button>')
      + `<div class="pad" style="padding-bottom:6px">${['A','B','C','D','F'].map(k=>`<span class="bdg q ${gcls(k)}" style="margin:0 4px 0 0">${k} · ${g[k]||0}</span>`).join('')}</div>`
      + `<div class="scroll qboard" style="max-height:60vh"><table><thead><tr><th>Ticker</th><th>Q</th><th>Rating</th><th>Signal</th><th>Top flag</th></tr></thead><tbody>${(d.rows||[]).map(r=>`<tr class="click" onclick='closeModal();openTicker(${JSON.stringify(r.ticker)})'>
          <td><b>${esc(r.ticker)}</b>${r.is_degen?' <span class="chip">degen</span>':''}</td>
          <td><span class="bdg q ${gcls(r.grade)}">${r.grade||'?'}</span> <span class="num">${r.quality_score??'—'}</span></td>
          <td><span class="rating ${ratingClass(r.rating)}">${esc(r.rating||'')}</span>${r.rating_capped?` <span class="bdg qcap" title="${esc(r.rating_capped.reason)}">capped</span>`:''}</td>
          <td class="num">${r.score??'—'}</td><td class="mutc" style="font-size:11.5px">${esc(((r.flags||[]).map(f=>FLAG[f]&&FLAG[f][0]).filter(Boolean)[0])||'')}</td></tr>`).join('')||'<tr><td colspan="5" class="mutc">Run a scan first.</td></tr>'}</tbody></table></div>
      <div class="footnote">Sorted by Investor score. Grades describe the business from reported fundamentals — not a price forecast and not financial advice.</div>`;
  };
  SF.cmds.push({label:'Quality leaderboard (Investor scores)', icon:'shield', hint:'action', run:()=>window.sfQualityBoard()});
  SF.prefetch.push('/api/quality');

  // --------------------------------------------------------------- glossary --
  SF.learnCats.push(['quality','Company quality']);
  const W=['signals','Ticker drawer → Company quality'];
  SF.terms.push(
    {id:'quality_score', term:'Investor score (quality score)', cat:'quality', short:'0–100 grade of the business itself — profit, growth, debt, valuation, cash flow — separate from the buzz-driven signal score.',
     body:'Five pillars, each 0–100: <b>profitability</b> (net & operating margin, ROE), <b>growth</b> (revenue and earnings), <b>balance sheet</b> (debt/equity, current ratio, cash vs debt), <b>valuation</b> (P/E, forward P/E, price/sales, PEG) and <b>cash flow</b> (free-cash-flow margin and yield). They blend 25/15/20/15/25 into one score, minus penalties for tiny (micro/nano-cap) or thinly traded stocks. Grades: A ≥80, B ≥65, C ≥50, D ≥35, F below. A money-losing company tops out at D; one priced for perfection tops out at B.',
     why:'The signal score measures attention, which is exactly what a pump manufactures. The Investor score asks whether there is a real business underneath. Buy ratings on names scoring under 40 are capped at Watch.',
     watch:'Missing numbers are left out, not counted as bad — check the coverage note. A high grade says the company is healthy, not that the stock will go up.', where:W, related:['quality_pillars','rating_cap','pump']},
    {id:'quality_pillars', term:'Quality pillars', cat:'quality', short:'The five parts of the Investor score: profitability, growth, balance sheet, valuation, cash flow.',
     body:'Each input is mapped between a "bad" and a "good" anchor — e.g. net margin −10% → 0 and 20% → 100 — and averaged within its pillar. A pillar with no data shows "—" and is skipped in the total.',
     why:'Pillars show <i>why</i> a grade is what it is: a great business at a crazy price looks very different from a cheap business that is shrinking.', watch:'Banks and insurers don\'t fit the balance-sheet and cash-flow pillars well — read those with care.', where:W, related:['quality_score']},
    {id:'profit_margin', term:'Profit margin (net & operating)', cat:'quality', short:'How many cents of each sales dollar the company keeps as profit. Negative = it loses money.',
     body:'<b>Net margin</b> = net income ÷ revenue, after everything (interest, taxes, one-offs). <b>Operating margin</b> = operating income ÷ revenue — the core business before financing and taxes. Software and chip designers often run 25–50%; grocers 2–4%.',
     why:'Profitability is a quarter of the Investor score. A loss-making company is flagged <i>unprofitable</i> and can grade no higher than D.', watch:'Compare within an industry. A one-time gain can inflate a single year.', where:W, related:['roe','free_cash_flow','quality_score']},
    {id:'roe', term:'Return on equity (ROE)', cat:'quality', short:'Profit ÷ shareholders\' equity — how hard the owners\' money is working.',
     body:'15–25% is strong. Very high ROE can come from heavy debt or buybacks shrinking equity, so read it next to debt/equity.',
     why:'Part of the profitability pillar.', watch:'If equity is negative, ROE is meaningless (Yahoo often leaves it blank).', where:W, related:['profit_margin','debt_to_equity']},
    {id:'revenue_growth', term:'Revenue & earnings growth', cat:'quality', short:'How fast sales (and profits) grew versus a year earlier.',
     body:'Revenue growth is the cleanest sign the business is expanding; earnings growth is noisier (one-offs, tax changes, tiny prior-year bases). The growth pillar weights revenue twice as much as earnings.',
     why:'Shrinking sales (−10% or worse) are flagged — a hyped name with a shrinking business is a classic trap.', watch:'Huge earnings growth from a near-zero base (e.g. +300%) says little.', where:W, related:['quality_score','eps']},
    {id:'debt_to_equity', term:'Debt-to-equity', cat:'quality', short:'Total debt ÷ shareholders\' equity. 0.5× is light; above 2× is heavy.',
     body:'Debt magnifies results both ways and has to be refinanced. <b>Negative equity</b> (liabilities exceed assets) is treated as high debt — though some mature companies get there through buybacks.',
     why:'Main input of the balance-sheet pillar; D/E above 2× raises the <i>high debt</i> flag.', watch:'Banks and lenders naturally run high leverage — judge them against other banks.', where:W, related:['current_ratio','quality_pillars']},
    {id:'current_ratio', term:'Current ratio', cat:'quality', short:'Short-term assets ÷ bills due within a year. Below 1 = tight on near-term cash.',
     body:'Around 1.5–2 is comfortable. Big, steady companies (Apple, Coca-Cola) often run near 1 on purpose; for small, loss-making companies under 1 is a warning sign of a coming share sale.',
     why:'Part of the balance-sheet pillar.', watch:'Not reported for banks.', where:W, related:['debt_to_equity','dilution']},
    {id:'free_cash_flow', term:'Free cash flow (FCF)', cat:'quality', short:'Cash from operations minus capital spending — the cash a business actually throws off.',
     body:'<b>FCF margin</b> = FCF ÷ revenue; <b>FCF yield</b> = FCF ÷ market cap (like an earnings yield in cash). Negative FCF means the company is <i>burning cash</i> and will eventually need to borrow or sell new shares.',
     why:'A quarter of the Investor score. Cash burn is one of the most reliable warning signs on hyped small caps — it is usually followed by dilution.', watch:'Fast-growing lenders (e.g. SoFi) show negative FCF because loans count as cash out.', where:W, related:['dilution','profit_margin']},
    {id:'price_to_sales', term:'Price-to-sales (P/S)', cat:'quality', short:'Market cap ÷ yearly revenue. Works even when a company has no profit.',
     body:'Under ~2× is cheap for most industries; 10×+ assumes years of fast growth; 30×+ is priced for perfection. The <i>extreme valuation</i> flag fires at P/S above 30, P/E above 100 or forward P/E above 80.',
     why:'Part of the valuation pillar. An extreme valuation caps the Investor score at 70 (B) however strong the business.', watch:'High-margin software deserves a higher P/S than a retailer.', where:W, related:['pe','peg']},
    {id:'peg', term:'PEG ratio', cat:'quality', short:'P/E ÷ expected earnings growth. Around 1 = price in line with growth; 3+ = paying up.',
     body:'PEG tries to adjust P/E for growth: a 40 P/E with 40% growth (PEG 1) can be cheaper than a 20 P/E with 5% growth (PEG 4).',
     why:'A small part of the valuation pillar when Yahoo has it.', watch:'Built on analyst growth forecasts, which are often wrong.', where:W, related:['pe','price_to_sales']},
    {id:'beta', term:'Beta', cat:'quality', short:'How much a stock tends to swing versus the market. 1 = in step; 2 = twice as jumpy.',
     body:'Utilities and staples often have beta under 0.6; chip and meme stocks 2 or more. Negative beta means it has tended to move against the market.',
     why:'Shown for context in the quality section; it doesn\'t affect the score.', watch:'Beta is backward-looking and unstable for meme names.', where:W, related:['position_size']},
    {id:'micro_cap', term:'Micro-cap & nano-cap', cat:'quality', short:'Companies worth under $300M (micro) or under $50M (nano). The easiest stocks to pump.',
     body:'Market-cap tiers: mega >$200B, large $10–200B, mid $2–10B, small $300M–2B, <b>micro</b> under $300M, <b>nano</b> under $50M. The micro-cap line is set in Settings (<code>quality.min_market_cap</code>).',
     why:'Micro-caps lose 10 points of Investor score (nano 20). Micro-cap <i>and</i> illiquid together caps any Buy at Watch.', watch:'A low share price doesn\'t mean a small company — always check market cap.', where:W, related:['market_cap','dollar_volume','pump']},
    {id:'dollar_volume', term:'Liquidity / dollar volume', cat:'quality', short:'Average shares traded per day × price — how many dollars change hands daily.',
     body:'Below ~$5M a day (Settings: <code>quality.min_dollar_volume</code>) a stock is flagged <i>illiquid</i>: a few buyers can push the price up, and when you want out there may be nobody to sell to without dropping it.',
     why:'Illiquid names lose 10 Investor-score points; with micro-cap it triggers the rating cap.', watch:'Liquidity vanishes fastest exactly when everyone wants to sell.', where:W, related:['micro_cap','bid_ask_spread','rel_volume']},
    {id:'rating_cap', term:'Rating cap (buzz gate)', cat:'quality', short:'A Buy/Strong Buy on a low-quality company is lowered to Watch, so buzz alone can\'t make a Buy.',
     body:'After scoring, any non-degen signal rated Buy or Strong Buy is capped at <b>Watch</b> if its Investor score is under the threshold (default 40) or it is both micro-cap and illiquid. The signal score itself is untouched; the row shows a <span class="bdg qcap" style="margin:0">capped</span> marker with the reason. Degen plays keep their own risk tiers.',
     why:'Pump-and-dumps are built to max out attention signals. The gate stops them from ranking as Buys.', watch:'Unknown quality (no fundamentals) doesn\'t cap on its own — check the coverage note. Turn it off or move the threshold in config (<code>quality.gate_buzz</code>, <code>min_quality_for_buy</code>).', where:['signals','Signals → capped marker'], related:['quality_score','pump','rating']},
  );
  SF.guides.push({id:'quality', title:'Buzz vs. quality: why a hyped stock can still be a bad buy', mins:4, steps:[
    ['Two different questions','The <a data-term="signal_score">signal score</a> asks "is everyone talking about it?". The <a data-term="quality_score">Investor score</a> asks "is there a good business underneath?". The first moves prices for days; the second has historically mattered for years.'],
    ['Why attention is cheap','Mentions, sentiment and cashtag spam can be manufactured. A <a data-term="pump">pump-and-dump</a> picks a tiny, thinly traded stock, floods social media, and sells into the buyers it attracts.'],
    ['What a pump usually looks like','<a data-term="micro_cap">Micro-cap</a>, <a data-term="dollar_volume">illiquid</a>, <a data-term="profit_margin">losing money</a>, <a data-term="free_cash_flow">burning cash</a>, often a recent share sale (<a data-term="dilution">dilution</a>). The quality section in the ticker drawer shows each of these as a flag.'],
    ['The gate','If a non-degen name rates Buy but its Investor score is under 40 (or it is micro-cap and illiquid), the rating is <a data-term="rating_cap">capped at Watch</a>. Look for the small "capped" marker on the Signals list.'],
    ['Quality isn\'t a buy signal either','A great company can be a poor investment at the wrong price — that\'s what the <a data-term="price_to_sales">valuation</a> pillar and the extreme-valuation flag are for. Use the grade to filter junk, then check Performance to see whether the calls actually worked.'],
  ]});
})();
