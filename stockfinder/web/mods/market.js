// Market lab: the Dashboard's regime panel, morning brief, sector drill-down and
// panel customising, plus the Crypto page's analysis panels. The Market map and
// Compare pages live in desk.js. Everything is on SF.market so app.js can call it.
'use strict';
(function(){
  const M = SF.market = {};
  const $q = (s, r) => (r || document).querySelector(s), $qa = (s, r) => [...(r || document).querySelectorAll(s)];
  const num = (v, d = 1, unit = '') => v == null || isNaN(v) ? '—' : Number(v).toFixed(d) + unit;
  const day = iso => { const d = new Date(String(iso).slice(0, 10) + 'T12:00:00'); return isNaN(d) ? '—' : d.toLocaleDateString(undefined, {month:'short', day:'numeric'}); };
  const dayY = iso => { const d = new Date(String(iso).slice(0, 10) + 'T12:00:00'); return isNaN(d) ? '—' : d.toLocaleDateString(undefined, {month:'short', day:'numeric', year:'numeric'}); };
  const demoChip = on => on ? '<span class="chip amb" title="Offline demo mode: made-up prices">demo</span>' : '';
  const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  const busy = '<div class="pad mutc"><span class="loader"></span></div>';
  M.fmt = {num, day, dayY};

  SF.icons.brief = '<path d="M4 5h13v14H6a2 2 0 0 1-2-2Z"/><path d="M17 9h3v8a2 2 0 0 1-2 2"/><path d="M8 9h5M8 13h5"/>';
  SF.icons.sliders = '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>';
  SF.icons.chev = '<path d="m6 9 6 6 6-6"/>';

  SF.css(`
.mk-top{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:var(--gap);margin-bottom:var(--gap);align-items:start}
/* ten tiles: shell.js's grid balancer settles on 4+4+2 at this width */
@media (min-width:1500px) and (max-width:2199px){.regime .tiles.idx{grid-template-columns:repeat(5,minmax(0,1fr))!important}}
.mk-top.one{grid-template-columns:minmax(0,1fr)}
.mk-top .td{margin-bottom:0}.mk-top .td-list{grid-template-columns:minmax(0,1fr)}
@media (max-width:1300px){.mk-top{grid-template-columns:minmax(0,1fr)}}
.mk-hid{display:none!important}
.mk-shut>*:not(.panel-h){display:none!important}
.mk-shut>.panel-h{border-bottom-color:transparent}
.panel-h:has(>.mk-tog){padding-right:42px;position:relative}
.mk-tog{position:absolute;right:10px;top:14px;border:0;background:transparent;color:var(--dim);padding:4px;min-width:0;line-height:0}
.mk-tog:hover{color:var(--txt);background:transparent}.mk-tog .ico{transition:transform .15s}
.mk-shut .mk-tog .ico{transform:rotate(-90deg)}
.mk-b{display:grid;grid-template-columns:3px minmax(0,1fr) auto;gap:11px;align-items:center;padding:7px 16px 7px 12px;border-bottom:1px solid var(--line);cursor:pointer}
.mk-b:last-child{border-bottom:0}.mk-b.flat{cursor:default}
.mk-b:not(.flat):hover,.mk-b:focus-visible{background:var(--s2)}
.mk-b>i{align-self:stretch;border-radius:2px;background:var(--line2)}.mk-b.up>i{background:var(--gain)}.mk-b.down>i{background:var(--loss)}
.mk-b .t{display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:13.5px;font-weight:600}
.mk-b .d{font-size:12px;color:var(--mut);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mk-b .d a{color:var(--cyan)}
.mk-own{font-size:11.5px;font-weight:400;color:var(--mut)}
.mk-att{width:150px}.mk-att .bar{position:relative;height:9px;background:var(--s3);border-radius:3px;overflow:hidden}
.mk-att .bar i{position:absolute;top:0;bottom:0}.mk-att .bar u{position:absolute;left:50%;top:0;bottom:0;width:1px;background:var(--mut)}
.mk-att small{display:block;text-align:right;font-size:11px;color:var(--mut);margin-top:2px;font-variant-numeric:tabular-nums}
.mk-key{display:inline-flex;gap:12px;flex-wrap:wrap}.mk-key i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px}
.mk-foot{display:flex;align-items:center;gap:6px 14px;flex-wrap:wrap;padding:8px 16px;border-top:1px solid var(--line);font-size:11.5px;color:var(--mut)}
.mk-reg{flex:0 1 330px;min-width:270px}
.mk-reg .now{display:flex;align-items:baseline;gap:10px}
.mk-reg .big{font:750 30px/1.1 var(--f-display);font-stretch:82%}
.mk-scale{position:relative;height:8px;border-radius:5px;margin:8px 0 7px;background:linear-gradient(90deg,color-mix(in srgb,var(--loss) 60%,var(--s2)) 0 32.5%,var(--s3) 32.5% 67.5%,color-mix(in srgb,var(--gain) 60%,var(--s2)) 67.5%)}
.mk-scale i{position:absolute;top:-3px;bottom:-3px;width:4px;margin-left:-2px;border-radius:2px;background:var(--txt);box-shadow:0 0 0 2px var(--s1)}
.mk-scale i.old{background:var(--mut);opacity:.6;width:2px;margin-left:-1px}
.mk-pips{display:flex;gap:4px;flex-wrap:wrap;margin-top:7px}
.mk-pip{font-size:11px;padding:1px 7px;border-radius:5px;border:1px solid var(--line);background:var(--s2);color:var(--mut)}
.mk-pip.up{color:var(--gain);border-color:var(--gain-b);background:var(--gain-t)}.mk-pip.dn{color:var(--loss-txt);border-color:var(--loss-b);background:var(--loss-t)}
.mk-rd{border-top:1px solid var(--line);padding:14px 18px 16px;display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:20px 26px}
@media (max-width:1300px){.mk-rd{grid-template-columns:minmax(0,1fr)}}
.mk-rd h3,.mk-h3{margin:0 0 8px;font-size:14px;font-weight:650;display:flex;align-items:center;gap:8px}
.mk-rd table td,.mk-rd table th{padding:6px 8px}.mk-rd table td:first-child{white-space:normal}.mk-rd td .term{white-space:normal}.mk-rd .o td:first-child{white-space:nowrap}.mk-rd .f td:first-child{min-width:230px}
.mk-why{font-size:11.5px;color:var(--mut);line-height:1.4}
.mk-pos{position:relative;display:inline-block;width:70px;height:6px;border-radius:3px;background:var(--s3);vertical-align:middle;margin-right:6px}
.mk-pos i{position:absolute;top:-3px;width:3px;height:12px;margin-left:-1px;border-radius:2px;background:var(--cyan)}
.mk-note{font-size:12px;color:var(--mut);line-height:1.5;margin-top:8px}
.hcell[data-etf]{cursor:pointer}.hcell[data-etf]:hover,.hcell[data-etf]:focus-visible{outline:2px solid var(--line2);outline-offset:-1px}
.modal:has(.mk-wide){width:min(1120px,95vw);max-height:90vh;overflow:auto}
.modal:has(.mk-mid){max-height:88vh;overflow:auto}
.mk-kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(108px,1fr));gap:8px;padding:14px 18px}
.mk-kv>div{background:var(--s2);border:1px solid var(--line);border-radius:8px;padding:8px 11px;min-width:0}
.mk-kv>div>span:not(.term){display:block;font-size:11.5px;color:var(--mut)}.mk-kv b{font:700 18px/1.3 var(--f-display);font-stretch:84%;font-variant-numeric:tabular-nums}
.mk-kv small{display:block;font-size:11px;color:var(--mut)}
.mk-sort th[data-k]{cursor:pointer}.mk-sort th[data-k]:hover{color:var(--txt)}.mk-sort th.on{color:var(--txt)}
.mk-cz{padding:4px 18px 16px}.mk-cz h4{margin:14px 0 6px;font-size:12.5px;color:var(--mut);font-weight:600}
.mk-czr{display:flex;align-items:center;gap:8px;padding:5px 8px;border:1px solid var(--line);border-radius:8px;background:var(--s2);margin-bottom:5px;font-size:13px}
.mk-czr.over{border-color:var(--cyan)}.mk-czr.off{opacity:.55}.mk-czr[draggable]{cursor:grab}
.mk-czr button{padding:2px 7px;min-width:0}.mk-czr .n{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mk-cgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--gap);margin-top:var(--gap)}
@media (max-width:1200px){.mk-cgrid{grid-template-columns:minmax(0,1fr)}}
.mk-rng{position:relative;width:90px;height:6px;border-radius:3px;background:linear-gradient(90deg,var(--loss),var(--s3) 60%,var(--gain));display:inline-block}
`);

  // ================================================================ regime ==
  const REGC = {'Risk-on':'var(--gain)', 'Risk-off':'var(--loss)', 'Mixed':'var(--gold)'};
  const voteCls = v => v == null ? '' : v > 0 ? 'up' : v < 0 ? 'dn' : '';
  const voteTxt = v => v == null ? 'no data' : v > 0 ? 'supportive' : v < 0 ? 'a drag' : 'neutral';
  const ARROW = {up:'rising', down:'falling', flat:'flat'};

  // The first paint uses the quick read that ships with /api/pulse; the full one replaces it.
  M.regimeQuick = (rg, fg) => `<div class="mk-reg" id="mkReg"><div class="mutc" style="font-size:12.5px">${T('regime', 'Market regime')} · quick read</div>
    <div class="now"><span class="big" style="color:${REGC[rg.label] || 'var(--gold)'}">${esc(rg.label || '—')}</span></div>
    <div class="mutc" style="font-size:12px">${esc((rg.notes || []).join(' · '))}</div></div>`;

  M.loadRegime = async () => {
    let r;
    try{ r = await api('/api/market/regime'); }catch(e){ r = {ready:false, note:e.message}; }
    const box = $q('#mkReg'); if(!box) return;
    if(!r.ready){ box.insertAdjacentHTML('beforeend', `<div class="mk-why" style="margin-top:4px">Full reading unavailable: ${esc(r.note || 'price history is missing')}</div>`); return; }
    M.regime = r;
    const x = s => Math.max(0, Math.min(100, (s + 100) / 2));
    box.innerHTML = `<div class="mutc" style="font-size:12.5px">${T('regime_score', 'Market regime')} ${demoChip(r.demo)}</div>
      <div class="now"><span class="big" style="color:${REGC[r.label] || 'var(--gold)'}">${esc(r.label)}</span><b class="num">${sgn(r.score, 0)}</b>
        <span class="mutc" style="font-size:12px">of ±100</span></div>
      <div class="mk-scale" title="Now ${sgn(r.score, 0)}, a month ago ${sgn(r.score_month_ago, 0)}"><i class="old" style="left:${x(r.score_month_ago ?? r.score)}%"></i><i style="left:${x(r.score)}%"></i></div>
      <div class="mutc" style="font-size:12px">${plural(r.days, 'session')} running${r.before ? `, was ${esc(r.before)}` : ''} · week ago ${sgn(r.score_week_ago, 0)}
        ${r.leaning ? ` · <span class="amb">leaning ${esc(r.leaning.label)} (${r.leaning.days} of ${r.leaning.need} closes)</span>` : ''}</div>
      <div class="mk-pips">${r.pillars.map(p => `<span class="mk-pip ${voteCls(p.vote)}" title="${esc(p.name)}: ${voteTxt(p.vote)}, weight ${p.weight}">${esc(p.name)}</span>`).join('')}</div>
      <button class="sm ghost" id="mkRegTog" style="margin-top:8px" aria-expanded="false"></button>`;
    const tog = $q('#mkRegTog'), paint = () => { const on = store.get('mkRegOpen', false); tog.textContent = on ? 'Hide the readings' : 'See the readings and past regimes'; tog.setAttribute('aria-expanded', on); drawRegime(on ? r : null); };
    tog.onclick = () => { store.set('mkRegOpen', !store.get('mkRegOpen', false)); paint(); };
    paint();
  };

  M.openRegime = () => { store.set('mkRegOpen', true); const p = $q('#pulseBox'); if(!p) return; dashPrefs(d => { d.shut = d.shut.filter(k => k !== 'pulseBox'); d.hidden = d.hidden.filter(k => k !== 'pulseBox'); }); arrange();
    const t = $q('#mkRegTog'); if(t && t.getAttribute('aria-expanded') !== 'true'){ store.set('mkRegOpen', false); t.click(); } p.scrollIntoView({behavior:'smooth', block:'start'}); };

  function valueOf(f){
    if(f.value == null) return '—';
    if(f.unit === '% of sectors') return num(f.value, 0, '%');
    if(f.unit === '% yield') return num(f.value, 2, '%');
    return f.unit.startsWith('%') ? pct1(f.value) : num(f.value, 1);
  }
  // One colour: for the VIX or the dollar, a falling line isn't bad news.
  const plainSpark = v => { v = (v || []).filter(x => x != null); if(v.length < 2) return ''; const a = Math.min(...v), r = Math.max(...v) - a || 1;
    return `<svg width="84" height="24" viewBox="0 0 84 24" aria-hidden="true"><path d="${v.map((x, i) => (i ? 'L' : 'M') + (i / (v.length - 1) * 82 + 1).toFixed(1) + ' ' + (22 - (x - a) / r * 20).toFixed(1)).join('')}" fill="none" stroke="var(--cyan)" stroke-width="1.5"/></svg>`; };
  function drawRegime(r){
    const host = $q('#mkRegBody'); if(!host) return;
    if(!r){ host.innerHTML = ''; return; }
    const sb = r.scan_breadth || {}, H = r.history, TONE = {'Risk-on':'var(--gain)', 'Risk-off':'var(--loss)', 'Mixed':'transparent'};
    host.innerHTML = `<div class="mk-rd"><div style="min-width:0"><h3>What each reading says</h3><div class="scroll"><table class="f"><thead><tr><th>Reading</th><th>Now</th>
        <th>${T('pct_1y', 'Position in its past year')}</th><th>Vote</th><th></th></tr></thead><tbody>
      ${r.factors.map(f => `<tr><td><b>${T(f.term, esc(f.name))}</b><div class="mk-why">${esc(f.why || '')}</div></td><td class="num" title="${esc(f.unit)}">${valueOf(f)}<div class="mk-why">${ARROW[f.dir] || ''}</div></td>
        <td class="num">${f.pct == null ? '—' : `<span class="mk-pos"><i style="left:${f.pct}%"></i></span>${Math.round(f.pct)}%`}</td>
        <td><span class="mk-pip ${voteCls(f.vote)}">${voteTxt(f.vote)}</span></td><td>${plainSpark(f.spark)}</td></tr>`).join('')}</tbody></table></div>
      <div class="mk-note">"Rising" and "falling" compare with a month ago. Seven groups, each voting supportive, neutral or a drag. Trend counts double. A score above ${r.cuts.on} is Risk-on, below ${r.cuts.off} Risk-off, and a new label needs three closes in a row.
        These cut-offs are fixed rules of thumb, not fitted to past returns.${sb.above50_n ? ` For context, ${Math.round(sb.above50)}% of the ${sb.above50_n} stocks in your last scan are above their 50-day average${sb.above200_n ? ` and ${Math.round(sb.above200)}% above their 200-day` : ''}; those were picked for buzz, so they don't vote.` : ''}
        ${(r.missing || []).length ? `No data for ${r.missing.map(esc).join(', ')}.` : ''}</div></div>
      <div style="min-width:0"><h3>Score over the past year ${demoChip(r.demo)}</h3><div id="mkRegCh"></div>
        <h3 style="margin-top:12px">S&amp;P 500 (SPY), shaded by regime</h3><div id="mkRegSpy"></div>
        <h3 style="margin-top:14px">How the S&amp;P behaved in each regime</h3><div class="scroll"><table class="o"><thead><tr><th>Regime</th><th title="Trading days, and how many separate stretches they came in">Days (stretches)</th><th>Annualised</th><th>Volatility</th><th>Next month</th><th>Next month up</th></tr></thead><tbody>
        ${r.outcomes.map(o => `<tr><td><b style="color:${REGC[o.label] || 'inherit'}">${esc(o.label)}</b></td><td class="num">${o.days} <span class="mutc">(${o.spells})</span></td>
          ${o.enough ? `<td class="num" title="Plus or minus one standard error">${pct1(o.ann_return)} <span class="mutc">±${num(o.ann_se, 0)}</span></td><td class="num">${num(o.vol, 0, '%')}</td><td class="num">${pct1(o.fwd21)}</td><td class="num">${num(o.fwd21_up, 0, '%')} <span class="mutc" title="Separate, non-overlapping months">n≈${o.fwd21_blocks}</span></td>` : '<td colspan="4" class="mutc">Not enough days to say</td>'}</tr>`).join('')}</tbody></table></div>
        <div class="mk-note">Since ${dayY(r.sample_from)}, ${r.sample_days} sessions. Each day is labelled using only data up to that close, and returns are counted from the next day. Where the ± ranges overlap, the difference between regimes could be luck. This describes the past; it isn't a forecast.</div></div></div>`;
    SFViz.line($q('#mkRegCh'), {height:190, legend:false, fmtY:v => sgn(v, 0), yMin:-105, yMax:105, series:[{name:'Score', pts:H.dates.map((d, i) => [d, H.score[i]])}],
      hlines:[{y:r.cuts.on, label:'Risk-on above', color:'var(--gain)'}, {y:r.cuts.off, label:'Risk-off below', color:'var(--loss)'}]});
    SFViz.line($q('#mkRegSpy'), {height:200, legend:false, fmtY:v => v.toFixed(0), series:[{name:'SPY', pts:H.dates.map((d, i) => [d, H.spy[i]])}],
      bands:H.spells.map((s, i) => ({x0:s.from, x1:H.spells[i + 1] ? H.spells[i + 1].from : s.to, label:`${s.label}, ${plural(s.days, 'session')}`, color:`color-mix(in srgb, ${TONE[s.label] || 'transparent'} 30%, transparent)`}))});
  }

  // ========================================================= morning brief ==
  const PARTS = [['market', 'Market', 0], ['sector', 'Sector', 1], ['specific', 'Its own', 2]];
  const partCol = i => SFViz.PAL[i];
  let visitAt = 0, briefAll = false, briefPeek = false;

  function attBar(p){
    if(!p || p.market == null) return '';
    const list = PARTS.map(([k, l, c]) => [l, p[k], partCol(c)]).filter(x => x[1] != null);
    const up = list.filter(x => x[1] > 0).reduce((s, x) => s + x[1], 0), dn = -list.filter(x => x[1] < 0).reduce((s, x) => s + x[1], 0);
    const k = 50 / (Math.max(up, dn) || 1); let r = 50, l = 50;
    const seg = list.map(([, v, c]) => { const w = Math.abs(v) * k; if(v >= 0){ const s = `<i style="left:${r}%;width:${w}%;background:${c}"></i>`; r += w; return s; } l -= w; return `<i style="left:${l}%;width:${w}%;background:${c}"></i>`; }).join('');
    const tip = list.map(([n, v]) => `${n} ${sgn(v, 1)} pts`).join(', ') + `. Beta ${num(p.beta, 2)} to the S&P, measured over ${p.n} days before the move.`;
    return `<div class="mk-att" title="${esc(tip)}"><div class="bar">${seg}<u></u></div><small><b class="${cls(p.total)}">${pct1(p.total)}</b> = ${list.map(([, v]) => sgn(v, 1)).join(' ')}</small></div>`;
  }

  function briefRow(it, i){
    const flat = !it.ticker && !it.go && !(it.tickers || []).length;
    const news = it.news ? ` · <a href="${safeUrl(it.news.url)}" target="_blank" rel="noopener noreferrer">${esc(it.news.title)}</a>` : '';
    const book = it.book_pts ? ` · moved your book ${sgn(it.book_pts, 2)} pts` : '';
    const d = esc(it.detail || '') + esc(book) + news;
    return `<div class="mk-b ${it.tone || ''}${flat ? ' flat' : ''}" data-i="${i}" ${flat ? '' : 'tabindex="0" role="button"'}><i></i><div style="min-width:0"><div class="t"><span>${esc(it.title)}</span>
      ${it.own ? `<span class="mk-own">${esc(it.own)}</span>` : ''}${(it.tags || []).map(t => `<span class="chip${/^reports/.test(t) ? ' amb' : ''}">${esc(t)}</span>`).join('')}</div>
      ${d ? `<div class="d" title="${esc([it.detail, it.news && it.news.title].filter(Boolean).join(' '))}">${d.replace(/^ · /, '')}</div>` : ''}</div>${attBar(it.parts)}</div>`;
  }

  M.loadBrief = async () => {
    let d;
    try{
      d = await api('/api/market/brief');
      const reg = SWR.m.get('/api/market/regime');           // both quote the last close; don't let one lag the other
      if(reg && reg.d.as_of && d.end && reg.d.as_of < d.end && Date.now() - reg.t > 60000) SWR.m.delete('/api/market/regime');
    }catch(e){ d = {ready:false, note:e.message}; }
    const box = $q('#dashBrief'); if(!box) return;
    M.brief = d; paintBrief();
    if(d.ready && Date.now() - visitAt > 300000 && !document.hidden){
      visitAt = Date.now();                                    // rawApi: a normal POST would empty the page cache
      rawApi('/api/market/brief/visit', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'}).catch(() => {});
    }
  };

  function paintBrief(){
    const box = $q('#dashBrief'), d = M.brief; if(!box || !d) return;
    const cz = `<button class="sm ghost" data-act="cz" title="Customise: reorder, collapse or hide dashboard panels" aria-label="Customise the dashboard">${ic('sliders', 13)}</button>`;
    if(!d.ready){ box.innerHTML = ph('brief', T('morning_brief', 'Morning brief'), '', cz) + `<div class="pad mutc">${esc(d.note || 'Not available right now.')}</div>`; bindBrief(box); return; }
    const items = d.items, max = 9, shown = briefAll ? items : items.slice(0, max);
    const span = d.sessions === 1 ? `${day(d.end)} against ${day(d.start)}` : `${day(d.start)} to ${day(d.end)}, ${plural(d.sessions, 'session')}`;
    const lead = d.first_visit ? 'First look, so this covers the latest session. Next time it starts from when you were last here.'
      : !d.fresh ? 'No session has closed since you last looked, so this is the latest one again.' : `You were last here ${ago(new Date(d.since * 1000).toISOString())}. Moves count from the last close before that.`;
    // Only "mark as read" can leave a starting point this recent (a visit ends after four quiet hours).
    const caught = !d.first_visit && Date.now() / 1000 - d.since < 4 * 3600;
    box.innerHTML = ph('brief', T('morning_brief', 'Morning brief'), `${esc(span)} · S&amp;P <span class="${cls(d.spy_pct)}">${pct1(d.spy_pct)}</span>`,
        `${demoChip(d.demo)}<button class="sm ghost" data-act="read" title="Start counting from now">${ic('check', 13)} Mark as read</button>${cz}`)
      + (caught && !briefPeek ? `<div class="pad" style="display:flex;align-items:center;gap:10px">${ic('check', 16)}<span><b>You're caught up.</b> <span class="mutc">Marked as read ${ago(new Date(d.since * 1000).toISOString())}. New changes show from your next visit.</span></span>${items.length ? '<span class="spacer" style="flex:1"></span><button class="sm ghost" data-act="peek">Show it again</button>' : ''}</div>` : (items.length ? `<div>${shown.map(briefRow).join('')}</div>` : `<div class="pad mutc">Nothing stood out. ${d.mine ? `None of your ${d.mine} names made an unusual move, crossed a key level or changed rating.` : ''}</div>`)
      + `<div class="mk-foot">${items.some(i => i.parts && i.parts.market != null) ? `<span class="mk-key">${T('attribution', 'What moved it')} ${PARTS.map(([, l, c]) => `<span><i style="background:${partCol(c)}"></i>${l}</span>`).join('')}</span>` : ''}
        <span>${lead}${d.mine ? '' : ' Add holdings or a watchlist to make it about your names.'}${d.no_prices.length ? ` No prices for ${d.no_prices.slice(0, 6).map(esc).join(', ')}.` : ''}</span>
        ${items.length > max ? `<span class="spacer" style="flex:1"></span><button class="sm ghost" data-act="all">${briefAll ? 'Show less' : `Show all ${items.length}`}</button>` : ''}</div>`);
    bindBrief(box);
  }
  function bindBrief(box){
    const open = it => { if(!it) return; if(it.ticker) openTicker(it.ticker); else if(it.go === 'regime') M.openRegime(); else if(it.go) go(it.go); };
    box.onclick = async e => {
      if(e.target.closest('a') || e.target.closest('.term')) return;
      const act = e.target.closest('[data-act]')?.dataset.act;
      if(act === 'cz') return M.customise();
      if(act === 'peek'){ briefPeek = true; return paintBrief(); }
      if(act === 'all'){ briefAll = !briefAll; return paintBrief(); }
      if(act === 'read'){
        try{ await rawApi('/api/market/brief/visit', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{"reset":true}'}); }catch(x){ return toast(x.message); }
        SWR.m.delete('/api/market/brief'); briefPeek = false; toast('Marked as read. The next brief starts from now.'); return M.loadBrief();
      }
      const r = e.target.closest('.mk-b:not(.flat)'); if(r) open(M.brief.items[+r.dataset.i]);
    };
    box.onkeydown = e => { if((e.key === 'Enter' || e.key === ' ') && e.target.matches('.mk-b')){ e.preventDefault(); open(M.brief.items[+e.target.dataset.i]); } };
  }

  // =================================================== customise the page ==
  // Works on whatever panels are in the page, including ones other modules insert later,
  // so nothing needs to register. Order is applied by moving nodes: the side column is a
  // CSS multi-column layout on wide screens, where `order` has no effect.
  const ZONES = {top:'Top row', page:'Full width', main:'Left column', side:'Right column'};
  const zoneEl = z => { const v = V(), g = $q(':scope > .dash-main', v); return z === 'top' ? $q(':scope > .mk-top', v) : z === 'page' ? v : g && g.children[z === 'main' ? 0 : 1]; };
  const NAMES = {pulseBox:'Market pulse', stats:'Totals', rcDash:'Report card line', columns:'The two columns below', top:'Morning brief and Today'};
  const slug = s => String(s || '').toLowerCase().replace(/[^a-z]+/g, '-').replace(/^-|-$/g, '');
  function keyOf(el){
    if(el.classList.contains('mk-top')) return 'top'; if(el.classList.contains('dash-main')) return 'columns';
    if(el.id) return el.id; if(el.classList.contains('stats')) return 'stats'; if(el.classList.contains('jdue')) return 'jdue';
    return slug($q('h2', el)?.textContent) || slug(el.className) || null;
  }
  const nameOf = el => { const k = keyOf(el); return NAMES[k] || $q('h2', el)?.textContent.trim() || (k === 'jdue' ? 'Journal reviews due' : k); };
  const FIXED = new Set(['top', 'columns']);                     // may move, can't be hidden: they hold other panels
  const parts = z => { const el = zoneEl(z); return el ? [...el.children].filter(c => !c.classList.contains('disclaimer') && !c.classList.contains('mk-cznote') && keyOf(c)) : []; };
  function dashPrefs(fn){
    const d = Object.assign({order:{}, zone:{}, hidden:[], shut:[]}, store.get('mkDash', {}));
    if(fn){ fn(d); store.set('mkDash', d); }
    return d;
  }
  // Panels with a saved place take it; anything new stays next to the neighbour it was inserted beside.
  function ordered(els, saved){
    if(!saved || !saved.length) return els;
    const at = new Map(saved.map((k, i) => [k, i]));
    const out = els.filter(e => at.has(keyOf(e))).sort((a, b) => at.get(keyOf(a)) - at.get(keyOf(b)));
    els.forEach((e, i) => { if(at.has(keyOf(e))) return; const p = i ? out.indexOf(els[i - 1]) : -1; out.splice(p + 1, 0, e); });
    return out;
  }
  function arrange(){
    if(STATE.view !== 'dashboard' || !zoneEl('main')) return;
    const p = dashPrefs();
    for(const z of ['main', 'side']) for(const el of parts(z)){ const w = p.zone[keyOf(el)]; if(w && w !== z && (w === 'main' || w === 'side')) zoneEl(w).append(el); }
    for(const z of Object.keys(ZONES)){
      const now = parts(z), want = ordered(now, p.order[z]), host = zoneEl(z);
      if(want.some((e, i) => e !== now[i])){ const end = now.at(-1).nextSibling; want.forEach(e => host.insertBefore(e, end && !now.includes(end) ? end : null)); }
      for(const el of want){
        const k = keyOf(el), h = $q(':scope > .panel-h', el), shut = p.shut.includes(k);
        el.classList.toggle('mk-hid', p.hidden.includes(k) && !FIXED.has(k)); el.classList.toggle('mk-shut', shut && !!h);
        if(h && !$q(':scope > .mk-tog', h)){
          const b = document.createElement('button'); b.className = 'mk-tog'; b.type = 'button'; b.innerHTML = ic('chev', 15);
          b.onclick = e => { e.stopPropagation(); dashPrefs(d => { d.shut = d.shut.includes(k) ? d.shut.filter(x => x !== k) : d.shut.concat(k); }); arrange(); };
          h.append(b);
        }
        const b = h && $q(':scope > .mk-tog', h); if(b){ b.setAttribute('aria-expanded', !shut); b.setAttribute('aria-label', `${shut ? 'Expand' : 'Collapse'} ${nameOf(el)}`); }
      }
    }
    const top = zoneEl('top'); if(top){ const vis = parts('top').filter(e => !e.classList.contains('mk-hid')); top.classList.toggle('one', vis.length < 2); top.style.display = vis.length ? '' : 'none'; }
    const n = Object.keys(ZONES).flatMap(parts).filter(e => e.classList.contains('mk-hid')).length;
    const c = $q('#mkCzN'), t = n ? `Customise this page (${n} hidden)` : 'Customise this page'; if(c && c.textContent !== t) c.textContent = t;
  }
  let queued = 0;
  M.arrange = () => {
    arrange();
    if(M._obs) return;
    M._obs = new MutationObserver(() => { if(STATE.view !== 'dashboard' || queued) return; queued = requestAnimationFrame(() => { queued = 0; arrange(); }); });
    M._obs.observe(V(), {childList:true, subtree:true});
  };

  M.customise = () => {
    const draw = () => {
      const p = dashPrefs(), wide = z => z === 'main' || z === 'side';
      $q('#sfModalBody').innerHTML = `<div class="mk-mid">${ph('sliders', 'Customise the dashboard', 'drag to reorder', '<button class="sm" data-c="reset">Reset</button><button class="sm" data-c="done">Done</button>')}<div class="mk-cz">
        ${Object.entries(ZONES).map(([z, l]) => `<h4>${l}</h4><div data-z="${z}">${parts(z).map(el => { const k = keyOf(el), off = p.hidden.includes(k), n = nameOf(el), fixed = FIXED.has(k);
          return `<div class="mk-czr${off ? ' off' : ''}" draggable="true" data-k="${esc(k)}"><span class="n">${esc(n)}</span>
            <button class="sm ghost" data-c="up" aria-label="Move ${esc(n)} up">↑</button><button class="sm ghost" data-c="down" aria-label="Move ${esc(n)} down">↓</button>
            ${wide(z) ? `<button class="sm ghost" data-c="side">${z === 'main' ? 'To the right' : 'To the left'}</button>` : ''}
            ${fixed ? '' : `<button class="sm" data-c="hide">${off ? 'Show' : 'Hide'}</button>`}</div>`; }).join('')}</div>`).join('')}
        <div class="mk-note">Panels that other features add show up here too. Saved in this browser only.</div></div></div>`;
      const root = $q('#sfModalBody .mk-mid');
      const save = (z, keys) => { dashPrefs(d => { d.order[z] = keys; }); arrange(); draw(); };
      const keys = z => parts(z).map(keyOf);
      root.onclick = e => {
        const c = e.target.closest('[data-c]')?.dataset.c; if(!c) return;
        if(c === 'done') return closeModal();
        if(c === 'reset'){ store.set('mkDash', {}); closeModal(); go('dashboard'); return toast('Dashboard layout reset'); }
        const row = e.target.closest('.mk-czr'), k = row.dataset.k, z = row.parentElement.dataset.z;
        if(c === 'hide'){ dashPrefs(d => { d.hidden = d.hidden.includes(k) ? d.hidden.filter(x => x !== k) : d.hidden.concat(k); }); arrange(); return draw(); }
        if(c === 'side'){ dashPrefs(d => { d.zone[k] = z === 'main' ? 'side' : 'main'; }); arrange(); return draw(); }
        const ks = keys(z), i = ks.indexOf(k), j = i + (c === 'up' ? -1 : 1); if(j < 0 || j >= ks.length) return;
        [ks[i], ks[j]] = [ks[j], ks[i]]; save(z, ks);
      };
      let drag = null;
      $qa('.mk-czr', root).forEach(r => {
        r.ondragstart = e => { drag = r; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', ''); };
        r.ondragover = e => { if(drag && drag !== r && drag.parentElement === r.parentElement){ e.preventDefault(); r.classList.add('over'); } };
        r.ondragleave = () => r.classList.remove('over');
        r.ondrop = e => { e.preventDefault(); if(!drag) return; const z = r.parentElement.dataset.z, all = keys(z), from = all.indexOf(drag.dataset.k), to = all.indexOf(r.dataset.k);
          if(from < 0 || to < 0) return; all.splice(to, 0, all.splice(from, 1)[0]); save(z, all); };
        r.ondragend = () => { drag = null; };
      });
    };
    openModal(''); draw();
  };
  SF.cmds.push({label:'Customise the dashboard', icon:'sliders', hint:'action', run:() => { if(STATE.view !== 'dashboard') go('dashboard'); setTimeout(M.customise, 300); }});

  // =================================================== sector drill-down ===
  const QTONE = {Leading:'pos', Improving:'', Weakening:'amb', Lagging:'neg'};
  M.sector = async etf => {
    openModal(`<div class="mk-wide">${ph('layers', esc(etf))}${busy}</div>`);
    let d;
    try{ d = await api('/api/market/sector/' + encodeURIComponent(etf)); }
    catch(e){ const b = $q('#sfModalBody .mk-wide'); if(b) b.innerHTML = ph('layers', esc(etf)) + `<div class="pad mutc">${esc(e.message)}</div>`; return; }
    const root = $q('#sfModalBody .mk-wide'); if(!root) return;
    const f = d.fund || {}, x = d.exposure || {}, r = d.rotation, sort = {k:'score', dir:-1};
    const kv = (l, v, s = '', c = '') => `<div><span>${l}</span><b class="num ${c}">${v}</b>${s ? `<small>${s}</small>` : ''}</div>`;
    const COLS = [['ticker', 'Name'], ['score', 'Signal'], ['d1', '1D'], ['w1', '1W'], ['m1', '1M'], ['rs_3m', 'vs S&amp;P, 3M'], ['vs50', 'vs 50-day'], ['rsi', 'RSI'], ['quality', 'Quality']];
    const body = () => {
      const rows = d.names.slice().sort((a, b) => { const p = a[sort.k], q = b[sort.k]; if(p == null) return 1; if(q == null) return -1; return (p < q ? -1 : p > q ? 1 : 0) * sort.dir; });
      return `<table class="mk-sort"><thead><tr>${COLS.map(([k, l]) => `<th data-k="${k}" class="${sort.k === k ? 'on' : ''}">${l}${sort.k === k ? (sort.dir < 0 ? ' ↓' : ' ↑') : ''}</th>`).join('')}<th>3 months</th></tr></thead><tbody>
        ${rows.map(n => `<tr class="click" data-tk="${esc(n.ticker)}"><td><b>${esc(n.ticker)}</b> <span class="mutc">${esc(n.name || '')}</span>${STATE.held.has(n.ticker) ? ' <span class="chip pos">held</span>' : ''}</td>
          <td>${n.rating ? `<span class="rating ${ratingClass(n.rating)}">${esc(n.rating)}</span> <span class="num">${n.score}</span>` : '—'}</td>${['d1', 'w1', 'm1'].map(k => `<td class="num ${cls(n[k])}">${pct1(n[k])}</td>`).join('')}
          <td class="num ${cls(n.rs_3m)}">${sgn(n.rs_3m, 1)}</td><td class="num ${cls(n.vs50)}">${pct1(n.vs50)}</td><td class="num">${num(n.rsi, 0)}</td><td class="num">${n.quality == null ? '—' : esc(n.grade || '') + ' ' + n.quality}</td><td>${miniSpark(n.spark)}</td></tr>`).join('')}</tbody></table>`;
    };
    root.innerHTML = ph('layers', `${esc(d.label)} <span class="mutc" style="font-weight:400;margin-left:6px">${esc(d.symbol)}</span>`, `${demoChip(d.demo)} ${r ? `<span class="chip ${QTONE[r.quadrant] || ''}">${esc(r.quadrant)}</span> ${plural(r.weeks_in, 'week')}${r.from ? `, was ${esc(r.from)}` : ''}` : ''}`,
        `<button class="sm" data-a="rrg">Rotation graph</button><button class="sm" data-a="cmp">Compare</button><button class="sm" data-a="etf">Open ${esc(d.symbol)}</button><button class="sm ghost" data-a="x" aria-label="Close">${ic('x', 13)}</button>`)
      + `<div class="mk-kv">${kv('Today', pct1(f.d1), '', cls(f.d1))}${kv('1 month', pct1(f.m1), f.rs_1m == null ? '' : `${sgn(f.rs_1m, 1)} pts vs S&amp;P`, cls(f.m1))}${kv('3 months', pct1(f.m3), f.rs_3m == null ? '' : `${sgn(f.rs_3m, 1)} pts vs S&amp;P`, cls(f.m3))}
        ${kv('vs 50-day', pct1(f.vs50), f.vs200 == null ? '' : `${pct1(f.vs200)} vs 200-day`, cls(f.vs50))}${kv('From 52-week high', pct1(f.from_high))}
        ${kv(T('breadth', 'Scanned names above 50-day'), d.breadth.n ? `${d.breadth.above50} of ${d.breadth.n}` : '—')}
        ${kv('Your exposure', x.names && x.names.length ? num(x.pct, 0, '%') : 'None', x.names && x.names.length ? `${money(x.value)}: ${x.names.slice(0, 4).map(n => esc(n.ticker)).join(', ')}` : 'no holdings here')}</div>`
      + (d.names.length ? `<div class="scroll" id="mkSecT">${body()}</div>` : '<div class="pad mutc">Nothing from this group is in your last scan or holdings.</div>')
      + `<div class="mk-foot"><span>${d.rule ? esc(d.rule) + ' ' : ''}Names come from your last scan and holdings, not the whole sector.${d.unknown_sector ? ` ${plural(d.unknown_sector, 'scanned name')} had no sector on file.` : ''}</span></div>`;
    root.onclick = e => {
      const a = e.target.closest('[data-a]')?.dataset.a, th = e.target.closest('th[data-k]'), tr = e.target.closest('tr[data-tk]');
      if(a === 'x') return closeModal();
      if(a === 'rrg'){ closeModal(); return go('map', 'rrg'); }
      if(a === 'cmp'){ closeModal(); return SF.desk.compare([d.symbol, 'SPY'].concat(d.names.slice(0, 3).map(n => n.ticker))); }
      if(a === 'etf'){ closeModal(); return openTicker(d.symbol); }
      if(th){ const k = th.dataset.k; sort.dir = sort.k === k ? -sort.dir : k === 'ticker' ? 1 : -1; sort.k = k; $q('#mkSecT').innerHTML = body(); return; }
      if(tr){ closeModal(); openTicker(tr.dataset.tk); }
    };
  };
  // Any element with data-etf opens the drill-down.
  document.addEventListener('click', e => { const c = e.target.closest('[data-etf]'); if(c && !e.target.closest('.term,.qh')) M.sector(c.dataset.etf); });
  document.addEventListener('keydown', e => { if((e.key === 'Enter' || e.key === ' ') && e.target.matches && e.target.matches('[data-etf]')){ e.preventDefault(); M.sector(e.target.dataset.etf); } });

  // ================================================================ crypto ==
  M.cryptoLab = async (host, base) => {
    let d;
    try{ d = await api('/api/market/crypto'); }catch(e){ d = {ready:false, notes:[e.message]}; }
    if(!host.isConnected) return;
    if(!d.ready){ host.innerHTML = `<div class="panel" style="margin-top:16px"><div class="pad mutc">Trend and correlation panels need daily price history, which isn't available right now. ${(d.notes || []).map(esc).join(' ')}</div></div>`; return; }
    M.crypto = d;
    const D = d.dominance, dd = d.drawdown, eb = d.ethbtc, ro = d.rolling, last = a => (a || []).filter(v => v != null).at(-1);
    const kv = (l, v, s = '', c = '') => `<div><span>${l}</span><b class="num ${c}">${v}</b>${s ? `<small>${s}</small>` : ''}</div>`;
    const top = $q('#cxKv');
    if(top) top.innerHTML = [
      D ? kv(T('btc_dominance', 'Bitcoin share'), num(D.btc, 1, '%'), `of the ${D.n} coins listed here`) : '',
      D && D.eth != null ? kv('Ether share', num(D.eth, 1, '%'), 'same basis') : '',
      dd ? kv(T('ath_drawdown', 'Bitcoin from its high'), pct1(dd.ath_pct ?? dd.now), dd.ath ? `${money(dd.ath)} on ${dayY(dd.ath_date)}` : `highest close since ${dayY(dd.since)}`, cls(dd.ath_pct ?? dd.now)) : '',
      eb ? kv(T('eth_btc', 'ETH/BTC'), num(eb.last, 4), `${pct1(eb.chg90)} in 90 days`, cls(eb.chg90)) : '',
      ro ? kv(T('correlation', 'Moves with QQQ'), num(last(ro.QQQ), 2), `past ${ro.win} sessions`) : '',
      d.btc_vol != null ? kv(T('volatility', 'Bitcoin volatility'), num(d.btc_vol, 0, '%'), 'a year, from the past 30 sessions') : '',
    ].join('');
    const co = d.coins || [], cell = v => `<td class="num ${cls(v)}">${pct1(v)}</td>`;
    host.innerHTML = `<div class="panel" style="margin-top:16px">${ph('trend', 'Momentum by coin', 'calendar days, because coins trade every day', demoChip(d.demo))}<div class="scroll" id="cxMom"></div>
        <div class="mk-foot"><span>30 and 90 days here are calendar days. Stock figures elsewhere use trading days, where a month is about 21.</span></div></div>
      <div class="mk-cgrid">
        <div class="panel">${ph('trend', T('max_drawdown', 'Bitcoin drawdown'), dd ? `worst ${pct1(dd.worst)} since ${dayY(dd.since)}` : '')}<div class="pad" id="cxDd"></div></div>
        <div class="panel">${ph('scale', T('eth_btc', 'ETH/BTC ratio'), eb ? `lower than on ${Math.round(100 - eb.pct)}% of days in the past year` : '')}<div class="pad" id="cxEb"></div></div>
        <div class="panel">${ph('layers', T('rolling_correlation', 'Bitcoin and stocks'), ro ? `rolling ${ro.win}-session correlation of daily returns` : '')}<div class="pad" id="cxCo"></div>
          <div class="mk-foot"><span>Near 1, Bitcoin and the index have good and bad days together. Near 0, they don't. It drifts, so treat today's number as recent history.</span></div></div>
        <div class="panel">${ph('signals', 'What moves with Bitcoin', 'on days both trade')}<div class="scroll"><table><thead><tr><th>Name</th><th>30 sessions</th><th>90</th><th>252</th><th>${T('beta', 'Beta to BTC')}</th><th>Volatility</th><th>1M</th></tr></thead><tbody>
          ${(d.links || []).map(l => `<tr ${/-USD$/.test(l.ticker) ? '' : `class="click" data-tk="${esc(l.ticker)}"`}><td><b>${esc(l.ticker)}</b>${(d.scanned || []).includes(l.ticker) ? ' <span class="chip">in your scan</span>' : ''}</td>${['c30', 'c90', 'c252'].map(k => `<td class="num">${corrPill(l[k])}</td>`).join('')}
            <td class="num">${num(l.beta, 2)}</td><td class="num">${num(l.vol, 0, '%')}</td>${cell(l.m1)}</tr>`).join('') || '<tr><td class="mutc" colspan="7">No linked stocks with enough history.</td></tr>'}
          <tr><td><b>BTC</b></td><td></td><td></td><td></td><td class="num">1.00</td><td class="num">${num(d.btc_vol, 0, '%')}</td>${cell(d.btc_m1)}</tr></tbody></table></div>
          <div class="mk-foot"><span>Beta 1.5 means the stock has moved about 1.5% for each 1% in Bitcoin, on average, over the past 90 sessions.</span></div></div></div>
      ${(d.notes || []).length ? `<div class="mk-note">${d.notes.map(esc).join(' ')}</div>` : ''}`;
    const srt = {k:'d30', dir:-1}, COLS = [['symbol', 'Coin'], ['d7', '7 days'], ['d30', '30 days'], ['d90', '90 days'], ['ytd', 'This year'], ['y1', '1 year'], ['vs50', 'vs 50-day'], ['vs200', 'vs 200-day'], ['rsi', 'RSI'], ['from_high', 'From 1-year high'], ['vol', 'Volatility']];
    const mom = () => { const rows = co.slice().sort((a, b) => { const p = a[srt.k], q = b[srt.k]; if(p == null) return 1; if(q == null) return -1; return (p < q ? -1 : p > q ? 1 : 0) * srt.dir; });
      $q('#cxMom').innerHTML = `<table class="mk-sort"><thead><tr>${COLS.map(([k, l]) => `<th data-k="${k}" class="${srt.k === k ? 'on' : ''}">${l}${srt.k === k ? (srt.dir < 0 ? ' ↓' : ' ↑') : ''}</th>`).join('')}<th>90 days</th></tr></thead><tbody>
        ${rows.map(c => `<tr><td><b>${esc(c.symbol)}</b> <span class="mutc">${esc(c.name || '')}</span></td>${c.history ? ['d7', 'd30', 'd90', 'ytd', 'y1', 'vs50', 'vs200'].map(k => cell(c[k])).join('') + `<td class="num">${num(c.rsi, 0)}</td>${cell(c.from_high)}<td class="num">${num(c.vol, 0, '%')}</td><td>${miniSpark(c.spark)}</td>`
          : `${cell(c.change_7d)}<td colspan="10" class="mutc">No daily history for this coin.</td>`}</tr>`).join('')}</tbody></table>`; };
    mom();
    $q('#cxMom').onclick = e => { const th = e.target.closest('th[data-k]'); if(!th) return; const k = th.dataset.k; srt.dir = srt.k === k ? -srt.dir : k === 'symbol' ? 1 : -1; srt.k = k; mom(); };
    host.addEventListener('click', e => { const tr = e.target.closest('tr[data-tk]'); if(tr) openTicker(tr.dataset.tk); });
    SFViz.line($q('#cxDd'), {height:230, legend:false, fmtY:v => v.toFixed(0) + '%', yMax:0, series:[{name:'Below its running high', pts:dd ? dd.pts : [], color:'var(--loss)', area:true, base:0}], empty:'No Bitcoin history yet.'});
    SFViz.line($q('#cxEb'), {height:230, legend:false, fmtY:v => v.toFixed(4), series:[{name:'ETH/BTC', pts:eb ? eb.pts : []}], hlines:eb ? [{y:eb.mean, label:'1-year average'}] : [], empty:'Needs both Bitcoin and Ether history.'});
    SFViz.line($q('#cxCo'), {height:230, fmtY:v => v.toFixed(2), series:ro ? [{name:'QQQ', pts:ro.dates.map((t, i) => [t, ro.QQQ[i]])}, {name:'SPY', pts:ro.dates.map((t, i) => [t, ro.SPY[i]])}] : [], hlines:[{y:0}], empty:'Not enough shared days yet.'});
  };
  const corrPill = v => v == null ? '<span class="mutc">—</span>' : `<span style="display:inline-block;min-width:44px;text-align:center;border-radius:5px;padding:1px 6px;background:color-mix(in srgb,${v < 0 ? 'var(--gold)' : 'var(--violet)'} ${Math.round(Math.min(1, Math.abs(v)) * 55)}%,var(--s2))">${v.toFixed(2)}</span>`;
  M.corrPill = corrPill;

  // ============================================================== glossary ==
  const D = ['dashboard', 'Dashboard'], C = ['compare', 'Compare'], MP = ['map', 'Market map'], CR = ['crypto', 'Crypto'];
  const t = (id, term, cat, short, body, why, watch, where, related) => SF.terms.push({id, term, cat, short, body:`<p>${body}</p>`, why, watch, where, related});
  t('regime_score', 'Regime score', 'macro', 'Ten market readings in seven groups, added up to a score from −100 (risk-off) to +100 (risk-on).',
    'Each group votes supportive, neutral or a drag: trend, breadth, volatility, credit, risk appetite, rates and the dollar. Trend counts double. The label only changes after three closes in a row on the other side, so one odd day doesn\'t flip it.',
    'A stock pick has better odds when the whole market isn\'t working against it. The readings show which parts agree.', 'It describes conditions now. Regimes have ended without warning, and returns in past regimes overlap a lot.', D, ['regime', 'trend_filter', 'breadth', 'credit_proxy']);
  t('trend_filter', 'Trend filter (50 and 200-day)', 'macro', 'Whether the S&P 500 is above its 50-day and 200-day average prices.',
    'The 200-day average is the mean close of roughly the past ten months. Above both averages the trend is up; below both it is down; in between is mixed.',
    'Most long, deep declines happened with the index below its 200-day average.', 'It reacts late by design, and gives false alarms in sideways markets.', D, ['regime_score', 'breadth']);
  t('breadth', 'Breadth', 'macro', 'How many groups or stocks are taking part in a move, usually the share above their 50-day average.',
    'The regime score uses the 11 S&P 500 sector funds, so 8 of 11 above their 50-day average is 73%. Your scanned names are shown next to it, but don\'t vote because they were picked for buzz.',
    'An index can rise on a few giants while most stocks fall. Breadth shows that.', 'With only 11 sectors, one fund is worth 9 points.', D, ['trend_filter', 'sector_etf']);
  t('credit_proxy', 'Credit appetite (HYG vs IEF and LQD)', 'macro', 'Junk-bond funds compared with safer bond funds. Rising means lenders are comfortable with risk.',
    'HYG holds high-yield company bonds, IEF Treasuries and LQD investment-grade bonds. The ratio is compared with its own 50-day average.',
    'Bond investors sometimes get nervous before stock investors do.', 'HYG and IEF also differ in how much they react to interest rates, so part of the ratio is about rates.', D, ['risk_appetite', 'yield10']);
  t('risk_appetite', 'Risk appetite ratios', 'macro', 'Riskier groups divided by safer ones: discretionary vs staples, small caps vs the S&P, semiconductors vs the S&P.',
    'Each ratio is compared with its own 50-day average. More than about half a percent above counts as supportive.',
    'It shows what investors choose to own, whatever the index is doing.', 'One big stock can drive a ratio: Amazon and Tesla are a large part of XLY.', D, ['credit_proxy', 'relative_strength']);
  t('dollar_index', 'US dollar index', 'macro', 'The dollar against a basket of six major currencies.',
    'A fast rise in the dollar tends to squeeze companies with foreign sales and tighten money worldwide.', 'A sharp dollar rally often comes with falling risk assets.', 'The link to stocks comes and goes, so this gets one ordinary vote.', D, ['yield10', 'regime_score']);
  t('pct_1y', 'Position in its past year (percentile)', 'stats', 'The share of days in the past year when the reading was lower than it is now.',
    'At 90%, the reading was lower on 90% of days in the past year. At 10%, it was higher on most of them.', 'A raw level like VIX 16 means little until you know what has been normal lately.', 'It compares with one year only. A calm year makes ordinary days look extreme.', D, ['vix', 'regime_score']);
  t('morning_brief', 'Morning brief', 'basics', 'What changed for your names since you last opened the app, most important first.',
    'It checks your holdings, watchlist and strongest signals for unusual moves (about 1.5 times the normal swing for that stock), crossed averages and 52-week levels, rating changes and earnings within a week. It is plain rules, with no AI involved.',
    'It saves clicking through every ticker to find the two that matter.', 'A headline shown beside a move came out around the same time. That doesn\'t prove it caused the move.', D, ['attribution', 'regime_score']);
  t('attribution', 'Move attribution', 'stats', 'Splits a stock\'s move into the part explained by the market, its sector, and the stock itself.',
    'Using the 120 or so days before the move, the app measures how strongly the stock follows the S&P 500 and its sector fund. The market part is that beta times the market\'s move, the sector part works the same way, and whatever is left is specific to the stock.',
    'A 3% drop when the whole sector fell 3% is a different story from a 3% drop alone.', 'Betas are estimates and shift over time, so small splits are noise.', D, ['beta', 'relative_strength']);
  t('beta', 'Beta', 'risk', 'How much a stock tends to move for each 1% move in the market.',
    'Beta 1.5 means the stock has moved about 1.5% on average when the S&P 500 moved 1%. It comes from daily returns.', 'It tells you how much of a position is really just a bet on the market.', 'It is an average of the past, and says nothing about moves the stock makes by itself.', C, ['correlation', 'volatility', 'attribution']);
  t('rrg', 'Relative rotation graph', 'macro', 'A map of which sectors are beating the S&P 500 and whether that lead is growing or fading.',
    'Right of centre means stronger than the S&P; above centre means that strength is improving. Sectors usually travel clockwise: Improving, Leading, Weakening, Lagging. The tail shows the past weeks. This uses an openly documented approximation of the original JdK method, so positions differ a little from paid charting tools.',
    'It puts rotation, which is hard to see in a table, into one picture.', 'Clockwise is a tendency, not a rule. Points can turn back at any time, and Lagging says nothing about future returns.', MP, ['rs_ratio', 'rs_momentum', 'rotation']);
  t('rs_ratio', 'RS-ratio', 'macro', 'How strong a sector\'s trend is against the S&P 500. 100 is average, above it is stronger.',
    'Take the sector fund divided by SPY each week, compare a faster average of that ratio with a slower one, then scale by the past year so sectors can share one chart.', 'It is the left-to-right position on the rotation graph.', 'It is relative: a sector can be above 100 while falling, if the S&P is falling faster.', MP, ['rrg', 'rs_momentum', 'relative_strength']);
  t('rs_momentum', 'RS-momentum', 'macro', 'Whether the RS-ratio is rising (above 100) or falling (below 100).',
    'It is the change in the RS-ratio over about four weeks, on the same scale.', 'It tends to turn before the RS-ratio does.', 'Being quicker also makes it noisier.', MP, ['rrg', 'rs_ratio']);
  t('cagr', 'Growth per year (CAGR)', 'stats', 'The steady yearly rate that would have produced the same total return.',
    'A stock that doubles in two years has a CAGR of about 41%, not 50%, because growth compounds.', 'It lets you compare periods of different length.', 'It hides the ride, and it is not shown for ranges under a year because scaling up a short run exaggerates it.', C, ['sharpe', 'max_drawdown']);
  t('sharpe', 'Return per unit of risk (Sharpe-like)', 'stats', 'Average return divided by volatility, both per year. Higher means more return for the bumps.',
    'A true Sharpe ratio subtracts what cash would have earned. This one doesn\'t, so call it Sharpe-like and use it to compare rows in the same table.', 'It puts a calm stock and a wild one on the same footing.', 'Over a year or less it is very uncertain, and one lucky run can dominate it.', C, ['sortino', 'volatility', 'cagr']);
  t('sortino', 'Sortino ratio', 'stats', 'Like the Sharpe ratio, but only downward swings count as risk.',
    'It divides the average return by the size of the losing days only.', 'Big jumps up shouldn\'t count against a stock.', 'With few losing days in the range, the number becomes unstable.', C, ['sharpe', 'max_drawdown']);
  t('capture', 'Up and down capture', 'stats', 'How much of the S&P 500\'s good and bad weeks a stock took part in.',
    'Up capture of 120 means it gained about 1.2 times the index in weeks the index rose. Down capture of 80 means it lost about 0.8 times as much in weeks it fell. High up and low down is the pleasant combination.', 'It splits beta into the half you like and the half you don\'t.', 'One or two huge weeks can distort it.', C, ['beta', 'sharpe']);
  t('recovery_time', 'Recovery time', 'risk', 'Trading days from the bottom of the worst drop back to the old high.',
    'If the price hasn\'t reached the old high yet, it says so.', 'A 40% fall needs a 67% gain to get back to even. How long that took is what holders lived through.', 'It covers only the selected range, so an older, higher peak may be missed.', C, ['max_drawdown']);
  t('rolling_correlation', 'Rolling correlation', 'risk', 'Correlation measured over a moving window, so you can see it change.',
    'With a 63-session window, each point uses the past three months or so of daily returns.', 'Two stocks can be unrelated for a year and then fall together in a sell-off.', 'Shorter windows jump around more. Wobbles of 0.2 are often noise.', C, ['correlation', 'volatility']);
  t('price_ratio', 'Price ratio and bands', 'stats', 'One price divided by another. Rising means the first is outperforming.',
    'The bands show one and two standard deviations around the average ratio for the selected range.', 'It removes the market and leaves the contest between the two.', 'The average uses the whole range, so the bands describe the past and could not have been known at the time. A ratio can also trend away for years and never come back.', C, ['relative_strength', 'correlation']);
  t('btc_dominance', 'Bitcoin share', 'macro', 'Bitcoin\'s market value as a share of the coins listed on the page.',
    'The usual "dominance" figure uses every coin. This one covers only the major coins the app loads, so it reads higher.', 'A falling share usually means money is moving into smaller, riskier coins.', 'Compare it with its own past, not with numbers from other sites.', CR, ['eth_btc', 'market_cap']);
  t('eth_btc', 'ETH/BTC', 'macro', 'The price of Ether measured in Bitcoin.', 'When it rises, Ether is beating Bitcoin, whichever way dollar prices go.', 'It is a quick gauge of appetite for coins other than Bitcoin.', 'It has trended for years at a time in both directions.', CR, ['btc_dominance', 'price_ratio']);
  t('ath_drawdown', 'Distance from the all-time high', 'risk', 'How far the price is below the highest it has ever been.',
    'Uses the all-time high from CoinGecko when it is available, otherwise the highest daily close in the loaded history, and says which.', 'Bitcoin has fallen more than 70% from a high several times.', 'Being far below a high doesn\'t make something cheap.', CR, ['max_drawdown', 'volatility']);
})();
