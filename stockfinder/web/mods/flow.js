// Smart money and Earnings pages: confluence board, options lab with a payoff
// tool, insider and Congress records, and the earnings calendar with a dossier
// per company. app.js calls SFFlow.smart() and SFFlow.earnings().
// Read-only: the payoff tool draws arithmetic and places nothing.
'use strict';
(function(){
  const F = window.SFFlow = {};
  const S = {sec: null, cf: {kind: 'all', mine: false, q: ''}, opt: {tk: null, exp: null, metric: 'oi', scope: 'one', wide: false, d: null},
    ins: {tk: null, side: 'all', plan: false, min: 0, q: '', people: false}, con: {who: null, side: 'all', chamber: '', sector: '', days: 0, min: 0, q: ''},
    pay: {strat: null, legs: [], fill: 'mid', fwd: 0, shift: 0, spot: null, days: null, iv: null, key: null}, earn: {week: null, open: null}};
  const D = {};                                   // last payloads, by name
  const num = v => v == null || isNaN(v) ? '—' : Number(v).toLocaleString(undefined, {maximumFractionDigits: Math.abs(v) >= 100 ? 0 : Math.abs(v) >= 10 ? 1 : 2});
  const n1 = (v, s = '') => v == null || isNaN(v) ? '—' : Number(v).toFixed(1) + s;
  const n2 = v => v == null || isNaN(v) ? '—' : Number(v).toFixed(2).replace(/^-(0\.00)$/, '$1');
  const day = d => d ? new Date(d + 'T12:00:00').toLocaleDateString(undefined, {month: 'short', day: 'numeric'}) : '—';
  const dayY = d => d ? new Date(d + 'T12:00:00').toLocaleDateString(undefined, {month: 'short', day: 'numeric', year: '2-digit'}) : '—';
  const oc = tk => `onclick='event.stopPropagation();openTicker(${esc(JSON.stringify(tk))})'`;
  const tkA = tk => `<a href="#" class="tk" onclick='event.preventDefault();event.stopPropagation();openTicker(${esc(JSON.stringify(tk))})'>${esc(tk)}</a>`;
  const segs = (name, cur, opts, sm = true) => `<div class="segs${sm ? ' sm' : ''}" role="group">${opts.map(([k, l]) => `<button class="seg ${String(cur) === String(k) ? 'on' : ''}" data-act="${name}" data-v="${esc(k)}">${l}</button>`).join('')}</div>`;
  const usdS = n => n == null ? '—' : (n > 0 ? '+' : '') + usd(n);
  const demoChip = d => d ? '<span class="chip amb">demo data</span>' : '';
  const spin = msg => `<div class="note"><span class="loader"></span> ${esc(msg)}</div>`;
  const fail = (msg, e) => `<div class="note">${esc(msg)}: ${esc(e.message)}</div>`;
  // a statistic with its sample size; faded when there's too little behind it
  const rec = (r, min) => !r || !r.n ? '<span class="mutc">—</span>' : `<span class="${r.n < min ? 'fl-thin' : ''}" title="Median ${pct1(r.median)}, average ${pct1(r.mean)}, ${r.hit}% ahead of SPY, ${r.n} trades${r.n < min ? '. Too few to mean much' : ''}"><b class="${cls(r.median)}">${pct1(r.median)}</b> <small class="mutc">n=${r.n}</small></span>`;

  // draw custom SVG at real size and again when the width changes
  const obs = new WeakMap();
  function draw(el, fn){
    if(!el) return; obs.get(el)?.disconnect(); let w = 0;
    const ro = new ResizeObserver(() => { const n = el.clientWidth; if(n && Math.abs(n - w) > 1){ w = n; el.innerHTML = fn(n); } });
    obs.set(el, ro); ro.observe(el); w = el.clientWidth; if(w) el.innerHTML = fn(w);
  }

  SF.css(`
.fl-nav{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:0 0 var(--gap)}
.fl-gap>*+*{margin-top:var(--gap)}
.fl-thin{opacity:.55}
table.fl-c td,table.fl-c th{padding-left:8px;padding-right:8px;font-size:12.5px}table.fl-c td:first-child,table.fl-c th:first-child{padding-left:16px}
.fl-k{display:grid;grid-template-columns:repeat(auto-fit,minmax(118px,1fr));gap:8px}
.fl-k .mbox .n small{font:400 11px var(--f-ui);color:var(--mut)}
.fl-ch{padding:12px 16px 14px;min-width:0}
.fl-ch>.t{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:13px;font-weight:600;margin-bottom:8px}
.fl-ch>.t small{font-weight:400;color:var(--mut);font-size:12px}
.fl-ch>p,.fl-p{margin:8px 0 0;font-size:12px;line-height:1.5;color:var(--mut)}
.fl-cf td{vertical-align:top}.fl-cf td.c{white-space:normal;min-width:120px;max-width:230px;font-size:11.5px;line-height:1.35;color:var(--mut)}
.fl-cf td.c b{display:block;font-size:12.5px}
.fl-cf tr:hover td{background:var(--s2)}
.fl-net{position:relative;width:84px;height:8px;background:var(--s3);border-radius:4px;margin-top:5px}
.fl-net i{position:absolute;top:0;bottom:0;border-radius:4px}.fl-net u{position:absolute;left:50%;top:-2px;bottom:-2px;width:1px;background:var(--mut)}
.fl-split{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.15fr);gap:var(--gap);align-items:start}
.fl-3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:var(--gap)}
.fl-2w{display:grid;grid-template-columns:minmax(0,1.38fr) minmax(0,1fr);gap:var(--gap);align-items:start}
@media (max-width:1400px){.fl-split,.fl-2w{grid-template-columns:minmax(0,1fr)}}
@media (max-width:1150px){.fl-3{grid-template-columns:minmax(0,1fr)}}
tr.fl-on td{background:var(--s3)!important}
.fl-chain td,.fl-chain th{padding:4px 8px;font-size:12.5px;text-align:right}.fl-chain th{font-size:11.5px}
.fl-chain td.k,.fl-chain th.k{text-align:center;font-weight:700;background:var(--s2)}
.fl-chain td.itm{background:color-mix(in srgb,var(--cyan) 7%,transparent)}
.fl-chain tr.atm td{border-top:1px solid var(--warn);}
.fl-chain button{padding:0 5px;font-size:12.5px;background:transparent;border-color:transparent;color:inherit;font-variant-numeric:tabular-nums}
.fl-chain button:hover{border-color:var(--cyan)}
.fl-chain .stale{color:var(--dim)}
.fl-oi{position:relative}.fl-oi::before{content:"";position:absolute;inset:2px 0;width:var(--w);background:var(--c);opacity:.18;border-radius:3px}
.fl-legs td{padding:5px 8px}.fl-legs input,.fl-legs select{padding:4px 7px;font-size:13px;min-width:0}.fl-legs input{width:84px}
.fl-pay{display:grid;grid-template-columns:minmax(380px,1fr) minmax(0,1.5fr);gap:0}
.fl-pay>div{min-width:0;padding:14px 18px}.fl-pay>div+div{border-left:1px solid var(--line)}
@media (max-width:1250px){.fl-pay{grid-template-columns:minmax(0,1fr)}.fl-pay>div+div{border-left:0;border-top:1px solid var(--line)}}
.fl-sl{display:grid;grid-template-columns:130px 1fr 92px;gap:10px;align-items:center;font-size:12.5px;margin-top:8px}
.fl-sl input{width:100%}.fl-sl b{text-align:right;font-variant-numeric:tabular-nums}
.fl-notes{margin:10px 0 0;padding-left:18px;font-size:12.5px;line-height:1.5;color:var(--mut)}.fl-notes li+li{margin-top:4px}
.fl-wk{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px;padding:12px 16px 16px}
.fl-d{background:var(--s2);border:1px solid var(--line);border-radius:10px;min-width:0;overflow:hidden}
.fl-d.today{border-color:var(--cyan)}.fl-d.shut{opacity:.55}
.fl-d>h4{margin:0;padding:8px 10px;font-size:13px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;gap:6px;white-space:nowrap}
.fl-d>h4 small{font-weight:400;color:var(--mut)}
.fl-hf{display:grid;grid-template-columns:1fr 1fr}.fl-hf>div{padding:6px;min-width:0}.fl-hf>div+div{border-left:1px solid var(--line)}
.fl-hf .l{font-size:10.5px;color:var(--mut);margin:0 2px 4px;white-space:nowrap}
.fl-e{display:flex;flex-direction:column;align-items:flex-start;gap:0;width:100%;padding:4px 7px;margin-bottom:4px;background:var(--s1);border:1px solid var(--line);border-radius:7px;font-size:12px;line-height:1.3;text-align:left;overflow:hidden}
.fl-e b{font-family:var(--f-display);font-size:14px}.fl-e small{color:var(--mut);white-space:nowrap}
.fl-e.held{border-color:var(--gain-b)}.fl-e.watch{border-color:var(--cyan-b)}.fl-e.on{background:var(--s3);border-color:var(--cyan)}
@media (max-width:900px){.fl-wk{grid-template-columns:repeat(2,minmax(0,1fr))}}
.fl-svg text{font:11px var(--f-ui);fill:var(--mut);font-variant-numeric:tabular-nums}
.fl-svg .gl{stroke:var(--line)}.fl-svg .rf{stroke:var(--dim);stroke-dasharray:3 4}
.fl-spark{display:inline-flex;align-items:center;gap:1px;height:22px}.fl-spark i{width:4px;border-radius:1px}
.fl-dr{margin-top:12px;border:1px solid var(--line);border-radius:10px;background:var(--s2)}.fl-dr>h4{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:9px 12px;font-weight:600;font-size:13px;border-bottom:1px solid var(--line)}
.drawer .fl-dr>h4{margin:0}.fl-dr>.bd{padding:10px 12px}.fl-dr .mbox{background:var(--s1)}
`);

  // ============================================================ smart money ===
  const SECS = [['overview', 'Confluence'], ['options', 'Options lab'], ['insiders', 'Insiders'], ['congress', 'Congress']];
  const onSmart = sec => STATE.view === 'smart' && $('#flBody') && S.sec === sec;

  F.smart = async function(){
    if(STATE.sub && SECS.some(s => s[0] === STATE.sub)) S.sec = STATE.sub;
    S.sec = S.sec || store.get('flSec', 'overview');
    if(!SECS.some(s => s[0] === S.sec)) S.sec = 'overview';
    V().innerHTML = `<div class="stats six" id="flStats">${[0, 1, 2, 3, 4, 5].map(() => stat('&nbsp;', '<span class="loader sm"></span>', '')).join('')}</div>
      <div class="fl-nav">${segs('sec', S.sec, SECS, false)}<span class="mutc" id="flNote" style="font-size:12.5px"></span></div>
      <div id="flBody" class="fl-gap"></div>${disclaimer()}`;
    $('.fl-nav', V()).onclick = e => { const b = e.target.closest('[data-act="sec"]'); if(!b) return;
      S.sec = b.dataset.v; store.set('flSec', S.sec); STATE.sub = S.sec; history.replaceState(null, '', '#smart/' + S.sec);
      $$('.fl-nav .seg').forEach(x => x.classList.toggle('on', x === b)); section(); };
    section(); topStats();
  };
  const SECTION = {overview, options, insiders, congress};
  const NOTE = {overview: 'Four separate groups of informed money, side by side. Where they agree is interesting; where they disagree is worth reading.',
    options: 'What option prices imply about moves, volatility and positioning, for one ticker.',
    insiders: 'Open-market trades by executives, directors and 10% owners.', congress: 'Trades by members of Congress, and what following them would have done.'};
  function section(){ const b = $('#flBody'); if(!b) return; $('#flNote').textContent = NOTE[S.sec]; SECTION[S.sec](b); }

  async function topStats(){
    const get = (u, k) => api(u).then(d => D[k] = d).catch(() => null);
    const [c, i, g, m] = await Promise.all([get('/api/flow/confluence', 'cf'), get('/api/flow/insiders', 'ins'), get('/api/flow/congress', 'con'), get('/api/smartmoney', 'sm')]);
    const el = $('#flStats'); if(!el || STATE.view !== 'smart') return;
    const t = i?.totals, net = t ? t.bought90 - t.sold90 : null;
    el.innerHTML = stat(T('confluence', 'Channels agree'), c ? c.counts.bull + c.counts.bear : '—', '', c ? `${c.counts.bull} bullish, ${c.counts.bear} bearish` : 'unavailable')
      + stat(T('confluence', 'Channels conflict'), c ? c.counts.conflict : '—', c?.counts.conflict ? 'amb' : '', c ? `of ${c.rows.length} names with data` : 'unavailable')
      + stat(T('insider_cluster', 'Insider clusters'), t ? t.clusters : '—', t?.clusters ? 'pos' : '', '2+ insiders bought within 30 days')
      + stat(T('insider', 'Insider net, 90 days'), net == null ? '—' : usdS(net), cls(net), t ? `${usd(t.bought90)} bought, ${usd(t.sold90)} sold` : 'unavailable')
      + stat(T('disclosure_lag', 'Congress lag'), g?.lag != null ? g.lag + 'd' : '—', '', g?.lag_n ? `median, ${g.late} of ${g.lag_n} filed late` : 'needs both dates')
      + stat(T('unusual_options', 'Unusual flow'), m ? (m.flow || []).length : '—', '', 'names with fresh option volume');
  }

  // ------------------------------------------------------------- confluence ---
  const CH = [['insider', 'Insiders', 'insider'], ['congress', 'Congress', 'congress'], ['options', 'Options', 'flow_skew'], ['analyst', 'Analysts', 'analyst']];
  const KIND = {bull: ['pos', 'Agree, bullish'], bear: ['neg', 'Agree, bearish'], conflict: ['amb', 'Conflict'], single: ['', 'One channel'], flat: ['', 'Neutral']};
  const netBar = x => `<div class="fl-net"><u></u><i style="${x >= 0 ? 'left:50%' : `left:${50 + x * 50}%`};width:${Math.abs(x) * 50}%;background:var(--${x >= 0 ? 'gain' : 'loss'})"></i></div>`;
  async function overview(el){
    if(!D.cf) el.innerHTML = `<div class="panel">${spin('lining up the channels…')}</div>`;
    let c, m, i;
    try{ [c, m, i] = await Promise.all([api('/api/flow/confluence'), api('/api/smartmoney'), api('/api/flow/insiders').catch(() => null)]); D.cf = c; D.sm = m; if(i) D.ins = i; }
    catch(e){ if(onSmart('overview')) el.innerHTML = `<div class="panel">${fail("Couldn't load smart money", e)}</div>`; return; }
    if(!onSmart('overview')) return;
    const f = S.cf, clus = (i?.companies || []).filter(x => x.cluster);
    const lead = (l, sign) => `<tr class="click" ${oc(l.ticker)}><td class="tk">${esc(l.ticker)}</td><td class="num ${sign}">${sgn(l.smart_money)}</td><td class="wrap mutc" style="font-size:11.5px">${esc((l.notes || []).join(' · '))}</td></tr>`;
    el.innerHTML = `<div class="panel">${ph('layers', `Confluence board ${Q('confluence')}`, 'each channel votes only when it leans clearly; missing data never counts against a name', demoChip(c.demo))}
        <div class="toolbar">${segs('kind', f.kind, [['all', `All ${c.rows.length}`], ['bull', `Bullish ${c.counts.bull}`], ['bear', `Bearish ${c.counts.bear}`], ['conflict', `Conflict ${c.counts.conflict}`], ['single', `One channel ${c.counts.single}`]])}
          <label class="chk"><input type="checkbox" id="cfMine" ${f.mine ? 'checked' : ''}> Only mine</label><input type="search" id="cfQ" placeholder="Ticker or sector…" value="${esc(f.q)}" style="width:170px"></div>
        <div class="scroll" style="max-height:620px"><table class="fl-cf"><thead><tr><th>Ticker</th><th>Agreement</th>${CH.map(x => `<th>${T(x[2], x[1])}</th>`).join('')}<th title="Average of the channels that have data, −1 to +1">Net lean</th><th title="Price trend, for context. It isn't one of the votes">Trend</th><th>Signal</th></tr></thead><tbody id="cfB"></tbody></table></div></div>
      <div class="fl-3">
        <div class="panel">${ph('trend', `Composite leaders ${Q('smart_money')}`, 'the number the signal score uses')}<div class="scroll" style="max-height:360px"><table class="tight"><tbody>
          ${(m.leaders || []).filter(l => l.smart_money > 0).map(l => lead(l, 'pos')).join('') || '<tr><td class="mutc">No bullish reads in the last scan.</td></tr>'}
          ${(m.laggards || []).length ? `<tr><td colspan="3" class="mutc" style="font-size:12px;padding-top:12px">Leaning bearish</td></tr>${m.laggards.map(l => lead(l, 'neg')).join('')}` : ''}</tbody></table></div></div>
        <div class="panel">${ph('zap', `Unusual options flow ${Q('unusual_options')}`, 'click a row to open it in the lab')}<div class="scroll" style="max-height:360px"><table class="tight"><thead><tr><th>Ticker</th><th>${T('cp_ratio', 'C/P')}</th><th>Prints</th><th>Call $</th><th>Put $</th><th>${T('flow_skew', 'Skew')}</th></tr></thead><tbody>
          ${(m.flow || []).map(x => `<tr class="click" data-lab="${esc(x.ticker)}"><td>${tkA(x.ticker)}</td><td class="num">${x.call_put_ratio ?? '—'}</td><td class="num">${x.unusual_count}</td><td class="num pos">${usd(x.unusual_call_premium)}</td><td class="num neg">${usd(x.unusual_put_premium)}</td><td class="num ${cls(x.flow_skew)}">${sgn(x.flow_skew)}</td></tr>`).join('') || '<tr><td colspan="6" class="empty">Nothing unusual in the scanned names.</td></tr>'}</tbody></table></div></div>
        <div class="panel">${ph('user', `Active insider clusters ${Q('insider_cluster')}`, 'still fresh in the last 45 days')}<div class="scroll" style="max-height:360px"><table class="tight"><thead><tr><th>Ticker</th><th>Insiders</th><th>Total</th><th>Window</th></tr></thead><tbody>
          ${clus.map(x => `<tr class="click" data-ins="${esc(x.ticker)}" title="${esc(x.cluster.who.join(', '))}"><td>${tkA(x.ticker)}</td><td class="num">${x.cluster.n}</td><td class="num pos">${usd(x.cluster.usd)}</td><td class="mutc">${day(x.cluster.start)} to ${day(x.cluster.end)}</td></tr>`).join('') || '<tr><td colspan="4" class="empty">No clusters right now. They are rare by nature.</td></tr>'}</tbody></table></div></div>
      </div>`;
    const rows = () => { const q = f.q.toUpperCase();
      const l = c.rows.filter(r => (f.kind === 'all' || r.kind === f.kind) && (!f.mine || r.held || r.watched) && (!q || r.ticker.includes(q) || (r.name || '').toUpperCase().includes(q) || (r.sector || '').toUpperCase().includes(q)));
      STATE.ctx = l.map(r => r.ticker);
      $('#cfB').innerHTML = l.map(r => `<tr class="click" ${oc(r.ticker)}><td><span class="tk">${esc(r.ticker)}</span>${r.held ? '<span class="bdg held">held</span>' : ''}${r.watched ? '<span class="bdg watch">watch</span>' : ''}<div class="mutc" style="font-size:11.5px">${r.price != null ? money(r.price) : ''}</div></td>
        <td><span class="chip ${KIND[r.kind][0]}">${KIND[r.kind][1]}</span><div class="mutc" style="font-size:11.5px;margin-top:3px">${r.covered} of 4 have data</div></td>
        ${CH.map(([k]) => { const v = r.ch[k]; return v ? `<td class="c"><b class="${v.lean === 'bull' ? 'pos' : v.lean === 'bear' ? 'neg' : 'mutc'}">${v.lean === 'bull' ? '▲ Bullish' : v.lean === 'bear' ? '▼ Bearish' : 'Neutral'} <span class="num" style="font-weight:400">${sgn(v.x)}</span></b>${esc(v.why)}</td>` : '<td class="c"><span title="No data from this channel">—</span></td>'; }).join('')}
        <td><span class="num ${cls(r.net)}">${sgn(r.net)}</span>${netBar(r.net)}</td><td class="mutc">${esc(r.trend || '—')}</td><td>${r.rating ? `<span class="rating ${ratingClass(r.rating)}">${esc(r.rating)}</span>` : '<span class="mutc">not scanned</span>'}</td></tr>`).join('')
        || `<tr><td colspan="9" class="empty">${c.rows.length ? 'Nothing matches these filters.' : 'No smart-money data yet. Run a scan first.'}</td></tr>`; };
    rows();
    el.onclick = e => { const b = e.target.closest('[data-act="kind"]'); if(b){ f.kind = b.dataset.v; $$('[data-act="kind"]', el).forEach(x => x.classList.toggle('on', x === b)); rows(); return; }
      const lab = e.target.closest('[data-lab]'); if(lab){ F.openLab(lab.dataset.lab); return; }
      const ins = e.target.closest('[data-ins]'); if(ins){ S.ins.tk = ins.dataset.ins; jump('insiders'); } };
    $('#cfMine').onchange = e => { f.mine = e.target.checked; rows(); }; $('#cfQ').oninput = e => { f.q = e.target.value; rows(); };
  }
  function jump(sec){ S.sec = sec; store.set('flSec', sec); if(STATE.view !== 'smart') return go('smart', sec);
    STATE.sub = sec; history.replaceState(null, '', '#smart/' + sec); $$('.fl-nav .seg').forEach(x => x.classList.toggle('on', x.dataset.v === sec)); $('#content').scrollTop = 0; section(); }
  F.openLab = tk => { S.opt.tk = String(tk).toUpperCase(); S.opt.exp = null; store.set('flTk', S.opt.tk); closeDrawer(); jump('options'); };
  F.openInsider = tk => { S.ins.tk = String(tk).toUpperCase(); closeDrawer(); jump('insiders'); };

  // ============================================================ options lab ===
  const memo = new Map();        // chains change by the minute, so these skip the page cache and its re-renders
  function chain(tk, exp){ const u = '/api/flow/options/' + encodeURIComponent(tk) + (exp ? '?expiry=' + exp : ''), h = memo.get(u);
    if(h && Date.now() - h.t < 120000) return h.p;
    const p = rawApi(u); memo.set(u, {t: Date.now(), p}); p.catch(() => memo.delete(u)); return p; }

  function options(el){
    const o = S.opt; o.tk = o.tk || store.get('flTk', null) || (D.sm?.flow || [])[0]?.ticker || [...STATE.held][0] || 'SPY';
    const quick = [...new Set([...STATE.held, ...STATE.watched, ...((D.sm?.flow || []).map(f => f.ticker))])].slice(0, 14);
    el.innerHTML = `<div class="panel"><div class="toolbar" style="border-bottom:0"><form id="olF" style="display:flex;gap:6px"><input id="olT" value="${esc(o.tk)}" maxlength="8" aria-label="Ticker" style="width:96px;text-transform:uppercase"><button class="sm primary">Load</button></form>
        <span id="olE"></span><span class="spacer"></span>${quick.map(t => `<button class="sm ghost" data-q="${esc(t)}">${esc(t)}</button>`).join('')}</div></div><div id="olB" class="fl-gap"></div>`;
    $('#olF').onsubmit = e => { e.preventDefault(); const t = $('#olT').value.trim().toUpperCase().replace('$', ''); if(!t) return; o.tk = t; o.exp = null; load(); };
    $('.toolbar', el).addEventListener('click', e => { const q = e.target.closest('[data-q]'); if(q){ o.tk = q.dataset.q; o.exp = null; $('#olT').value = o.tk; load(); } });
    load();
  }
  let seq = 0;
  async function load(){
    const o = S.opt, my = ++seq, b = $('#olB'); if(!b) return;
    if(o.d?.ticker !== o.tk) b.innerHTML = `<div class="panel">${spin(`reading the ${o.tk} option chain…`)}</div>`;
    let d; try{ d = await chain(o.tk, o.exp); }catch(e){ if(my === seq && onSmart('options')) b.innerHTML = `<div class="panel">${fail(`Couldn't load options for ${o.tk}`, e)}</div>`; return; }
    if(my !== seq || !onSmart('options') || !$('#olB')) return;
    o.d = d; store.set('flTk', o.tk); STATE.ctx = [];
    if(!d.available){ $('#olE').innerHTML = ''; b.innerHTML = `<div class="panel"><div class="note">${esc(d.note)}</div></div><div class="panel" id="olPay"></div>`; S.pay.key = null; payPanel(); return; }
    o.exp = d.selected.expiry; lab(b, d);
  }
  const kv = (l, v, c = '', s = '') => `<div class="mbox"><div class="l">${l}</div><div class="n ${c}">${v}</div>${s ? `<div class="mutc" style="font-size:11px;line-height:1.35">${s}</div>` : ''}</div>`;
  function lab(b, d){
    const o = S.opt, x = d.selected, rk = d.iv_rank, e = d.earnings, before = e && e.date <= x.expiry;
    $('#olE').innerHTML = `<label class="chk">Expiry <select id="olX">${d.expirations.map(v => { const n = Math.round((Date.parse(v + 'T21:00:00Z') - Date.now()) / 864e5); return `<option value="${v}" ${v === x.expiry ? 'selected' : ''}>${dayY(v)} (${n}d)${e && v >= e.date && !(d.expirations.some(w => w < v && w >= e.date)) ? ' · first after earnings' : ''}</option>`; }).join('')}</select></label>`;
    $('#olX').onchange = ev => { o.exp = ev.target.value; load(); };
    const ivhv = d.iv_hv, ivTone = ivhv == null ? '' : ivhv >= 1.25 ? 'amb' : ivhv <= .85 ? 'pos' : '';
    b.innerHTML = `${(d.warnings || []).map(w => `<div class="warnbox">${esc(w)}</div>`).join('')}
      <div class="panel">${ph('flask', `${esc(d.ticker)} options, ${dayY(x.expiry)} expiry`, `${n1(x.days)} days left · stock at ${money(d.spot)} · 13-week T-bill rate ${n1(d.rate)}%`, demoChip(d.demo) + `<button class="sm" ${oc(d.ticker)}>${ic('right', 12)} Ticker</button>`)}
        <div class="pad"><div class="fl-k">
        ${kv(T('expected_move', 'Expected move'), x.move_pct != null ? '±' + n1(x.move_pct, '%') : '—', '', x.straddle ? `${money(d.spot - x.straddle)} to ${money(d.spot + x.straddle)}` : 'no quotes near the money')}
        ${kv(T('iv', 'IV, 30 day'), n1(d.iv30, '%'), '', `this expiry ${n1(x.atm_iv, '%')}`)}
        ${kv(T('realised_vol', 'Realised, 30 day'), n1(d.hv30, '%'), '', d.hv_n ? `past year ${n1(d.hv_low)} to ${n1(d.hv_high)}` : 'short price history')}
        ${kv(T('iv_hv', 'IV ÷ realised'), n2(ivhv) + (ivhv == null ? '' : '×'), ivTone, ivhv == null ? '' : ivhv >= 1.25 ? 'options price more movement than lately' : ivhv <= .85 ? 'options price less movement than lately' : 'about in line')}
        ${kv(T('iv_rank', 'IV rank'), rk.rank != null ? Math.round(rk.rank) : '—', '', rk.days < rk.needed ? `${rk.days} of ${rk.needed} days recorded` : `${rk.days} days recorded${rk.days < rk.full ? ', still short of a year' : ''}`)}
        ${kv(T('vol_smile', '25Δ skew'), x.skew25 != null ? sgn(x.skew25, 1) + ' pts' : '—', '', x.skew25 == null ? 'not enough strikes' : x.skew25 > 0 ? 'puts cost more than calls' : 'calls cost more than puts')}
        ${kv(T('put_call', 'Put/call, OI'), n2(x.pc_oi), '', `${big(x.put_oi)} puts, ${big(x.call_oi)} calls`)}
        ${kv(T('put_call', 'Put/call, volume'), n2(x.pc_vol), '', `${big(x.put_vol)} puts, ${big(x.call_vol)} calls`)}
        ${kv(T('max_pain', 'Max pain'), x.max_pain != null ? money(x.max_pain) : '—', '', x.max_pain != null ? pct1((x.max_pain / d.spot - 1) * 100) + ' from here' : 'no open interest')}
        ${kv(T('oi_wall', 'OI walls'), x.put_wall == null && x.call_wall == null ? '—' : `${x.put_wall ?? '—'} / ${x.call_wall ?? '—'}`, '', 'most puts below, most calls above')}
        </div>${e ? `<p class="fl-p">${esc(d.ticker)} reports ${dayY(e.date)}${e.when ? ' ' + esc(e.when) : ''}. ${before ? 'This expiry covers the report, so its IV includes that one-day jump and will drop once the news is out' : 'This expiry ends before the report'} (${T('iv_crush', 'IV crush')}).</p>` : ''}</div></div>
      <div class="fl-3">
        <div class="panel fl-ch"><div class="t">${T('expected_move', 'Expected range')} <small>price so far, then the straddle range at each expiry</small></div><div id="olCone"></div></div>
        <div class="panel fl-ch"><div class="t">${T('term_structure', 'IV by expiry')} <small>a hump marks the window holding an event</small></div><div id="olTerm"></div></div>
        <div class="panel fl-ch"><div class="t">${T('vol_smile', 'IV by strike')} <small>${day(x.expiry)} expiry</small></div><div id="olSmile"></div></div></div>
      <div class="fl-2w">
        <div class="panel fl-ch"><div class="t">${T('open_interest', 'Contracts by strike')} ${segs('metric', o.metric, [['oi', 'Open interest'], ['vol', 'Volume today']])}${segs('scope', o.scope, [['one', 'This expiry'], ['all', `All ${d.loaded.length} loaded`]])}<span class="spacer"></span><small><span class="pos">■</span> calls up, <span class="neg">■</span> puts down</small></div><div id="olOI"></div></div>
        <div class="panel fl-ch"><div class="t">${T('gamma_exposure', 'Dealer gamma estimate')} <span class="chip amb">assumption</span></div><div id="olGex"></div><p id="olGexT"></p></div></div>
      <div class="panel" id="olPay"></div>
      <div class="fl-2w">
        <div class="panel">${ph('layers', 'Option chain', 'click a price to add it to the payoff tool: ask to buy, bid to sell', segs('wide', o.wide ? 1 : 0, [[0, 'Near the money'], [1, 'All strikes']]))}<div class="scroll" style="max-height:860px" id="olChain"></div></div>
        <div class="fl-gap"><div class="panel">${ph('clock', `Every loaded expiry ${Q('term_structure')}`)}<div class="scroll" style="max-height:330px"><table class="tight fl-c"><thead><tr><th>Expiry</th><th>Move</th><th>IV</th><th title="IV for only the days between this expiry and the previous one">Window IV</th><th>25Δ</th><th>P/C OI</th><th>Max pain</th></tr></thead><tbody>
            ${d.expiries.map(v => `<tr class="click ${v.expiry === x.expiry ? 'fl-on' : ''}" data-x="${v.expiry}"><td>${dayY(v.expiry)} <small class="mutc">${Math.round(v.days)}d</small></td><td class="num">${v.move_pct != null ? '±' + n1(v.move_pct, '%') : '—'}</td><td class="num">${n1(v.atm_iv, '%')}</td><td class="num ${v.fwd_iv && v.atm_iv && v.fwd_iv > 1.25 * (d.iv30 || v.atm_iv) ? 'amb' : ''}">${n1(v.fwd_iv, '%')}</td><td class="num">${v.skew25 != null ? sgn(v.skew25, 1) : '—'}</td><td class="num">${n2(v.pc_oi)}</td><td class="num">${v.max_pain ?? '—'}</td></tr>`).join('')}</tbody></table></div></div>
          <div class="panel">${ph('zap', `Unusual contracts ${Q('unusual_options')}`, "volume at least 3× yesterday's open interest")}<div class="scroll" style="max-height:290px"><table class="tight"><thead><tr><th>Contract</th><th>Vol</th><th>OI</th><th>×</th><th>IV</th><th>Premium</th></tr></thead><tbody>
            ${d.unusual.map(u => `<tr><td><b class="${u.side === 'call' ? 'pos' : 'neg'}">${money(u.strike)} ${u.side}</b> <small class="mutc">${day(u.expiry)}</small></td><td class="num">${big(u.volume)}</td><td class="num">${big(u.open_interest)}</td><td class="num">${u.vol_oi}</td><td class="num">${n1(u.iv, '%')}</td><td class="num">${usd(u.premium)}</td></tr>`).join('') || '<tr><td colspan="6" class="empty">None in the loaded expiries.</td></tr>'}</tbody></table></div>
            <div class="pad fl-p" style="padding-top:0">Volume doesn't say who started the trade. A large call print can be someone selling.</div></div>
          ${ivHist(d)}</div></div>`;
    b.onclick = ev => { const t = ev.target.closest('[data-act],[data-x],[data-leg]'); if(!t) return;
      if(t.dataset.x){ o.exp = t.dataset.x; load(); return; }
      if(t.dataset.leg){ const [kind, side, k] = t.dataset.leg.split(':'); addLeg(kind, +side, +k); return; }
      if(!['metric', 'scope', 'wide'].includes(t.dataset.act)) return;
      o[t.dataset.act] = t.dataset.act === 'wide' ? t.dataset.v === '1' : t.dataset.v; $$(`[data-act="${t.dataset.act}"]`, b).forEach(z => z.classList.toggle('on', z === t)); t.dataset.act === 'wide' ? chainTable(d) : oiChart(d); };
    const cone = d.expiries.filter(v => v.move_pct != null && v.days <= 100), last = d.closes.at(-1), at0 = last ? [[last[0], d.spot]] : [];
    SFViz.line($('#olCone'), {height: 210, legend: false, fmtY: v => '$' + num(v), series: [{name: 'Price', pts: d.closes}, {name: 'Upper', color: SFViz.PAL[2], dash: 1, pts: at0.concat(cone.map(v => [v.expiry, d.spot * (1 + v.move_pct / 100)]))}, {name: 'Lower', color: SFViz.PAL[2], dash: 1, pts: at0.concat(cone.map(v => [v.expiry, d.spot * (1 - v.move_pct / 100)]))}],
      vlines: e && e.date > last?.[0] && cone.length && e.date <= cone.at(-1).expiry ? [{x: e.date, label: 'earnings'}] : []});
    SFViz.line($('#olTerm'), {height: 210, xType: 'num', fmtX: v => Math.round(v) + 'd', fmtY: v => Math.round(v) + '%', series: [{name: 'At-the-money IV', pts: d.expiries.map(v => [v.days, v.atm_iv])}, {name: 'Window IV', dash: 1, color: SFViz.PAL[2], pts: d.expiries.map(v => [v.days, v.fwd_iv])}],
      hlines: d.hv30 ? [{y: d.hv30, label: 'realised, 30 day'}] : []});
    const sm = x.rows.filter(r => r.iv && (r.c?.delta == null || (Math.abs(r.c.delta) > .02 && Math.abs(r.c.delta) < .98)));
    SFViz.line($('#olSmile'), {height: 210, xType: 'num', fmtX: v => '$' + num(v), fmtY: v => Math.round(v) + '%', legend: false, series: [{name: 'IV', pts: sm.map(r => [r.k, r.iv])}], vlines: [{x: d.spot, label: 'now'}], empty: 'Not enough priced strikes.'});
    const g = d.gamma;
    if(g){ SFViz.line($('#olGex'), {height: 190, xType: 'num', fmtX: v => '$' + num(v), fmtY: v => usd(v), legend: false, series: [{name: 'Net gamma per 1% move', color: SFViz.PAL[1], area: true, base: 0, pts: g.profile}], hlines: [{y: 0}], vlines: [{x: d.spot, label: 'now'}]});
      $('#olGexT').innerHTML = `${g.net_per_1pct >= 0 ? `If the assumption holds, dealers would trade about ${usd(Math.abs(g.net_per_1pct))} of stock against each 1% move, which tends to calm the price.` : `If the assumption holds, dealers would trade about ${usd(Math.abs(g.net_per_1pct))} of stock with each 1% move, which tends to amplify it.`}${g.flip ? ` The sign flips near ${money(g.flip)}.` : ''} ${esc(g.assumption)}`; }
    else { $('#olGex').innerHTML = '<div class="vz-empty">No open interest to work with.</div>'; }
    oiChart(d); chainTable(d); payPanel();
  }
  function ivHist(d){ const h = d.iv_history || [], r = d.iv_rank;
    const txt = r.days < r.needed ? `${r.days} daily reading${r.days === 1 ? '' : 's'} saved so far. Yahoo doesn't offer past IV, so the app records one a day for names you hold, watch or open here. A rank appears after ${r.needed} days and settles after about ${r.full}.`
      : `Today's IV is higher than ${Math.round(r.percentile)}% of the ${r.days} recorded days (range ${n1(r.low)} to ${n1(r.high)}%).${r.days < r.full ? ' With less than a year recorded, this can shift a lot.' : ''}`;
    if(h.length > 1) setTimeout(() => SFViz.line($('#olHist'), {height: 120, legend: false, fmtY: v => Math.round(v) + '%', series: [{name: 'IV, 30 day', pts: h.map(x => [x[0], x[1]])}]}));
    return `<div class="panel fl-ch"><div class="t">${T('iv_rank', 'Recorded IV')} <small>one reading a day</small></div><div id="olHist"></div><p>${txt}</p></div>`; }

  function oiChart(d){
    const o = S.opt, vol = o.metric === 'vol', one = o.scope === 'one', x = d.selected;
    let rows = one ? x.rows.map(r => [r.k, r.c?.[vol ? 'vol' : 'oi'] || 0, r.p?.[vol ? 'vol' : 'oi'] || 0]) : d.by_strike.map(r => [r[0], r[vol ? 3 : 1], r[vol ? 4 : 2]]);
    const w = Math.max(.12, (x.sd_pct || 10) / 100 * (one ? 3 : 4)); rows = rows.filter(r => Math.abs(r[0] / d.spot - 1) <= w);
    const el = $('#olOI'); if(!rows.some(r => r[1] || r[2])){ el.innerHTML = `<div class="vz-empty">No ${vol ? 'volume' : 'open interest'} reported.</div>`; return; }
    const mx = Math.max(...rows.map(r => Math.max(r[1], r[2])));
    draw(el, W => { const H = 260, T0 = 16, B = 20, mid = (H - B + T0) / 2, hh = mid - T0 - 2, bw = W / rows.length, X = k => { let i = rows.findIndex(r => r[0] >= k); if(i < 0) i = rows.length; if(i === 0) return bw / 2; const a = rows[i - 1][0], b = rows[i]?.[0] ?? a + 1; return (i - .5 + (k - a) / (b - a)) * bw; };
      const ev = Math.max(1, Math.ceil(rows.length / (W / 58))), ln = (k, t, y) => k != null && k >= rows[0][0] && k <= rows.at(-1)[0] ? `<line class="rf" x1="${X(k)}" x2="${X(k)}" y1="${T0}" y2="${H - B}"/><text x="${X(k) + (X(k) > W - 90 ? -4 : 4)}" y="${y}" text-anchor="${X(k) > W - 90 ? 'end' : 'start'}">${t}</text>` : '';
      return `<svg class="fl-svg" width="${W}" height="${H}" role="img" aria-label="Calls and puts by strike"><line class="gl" x1="0" x2="${W}" y1="${mid}" y2="${mid}"/>
        ${rows.map((r, i) => `<g><title>${esc(money(r[0]))}: ${r[1].toLocaleString()} calls, ${r[2].toLocaleString()} puts</title><rect x="${i * bw}" y="${T0}" width="${bw}" height="${H - B - T0}" fill="transparent"/><rect x="${i * bw + bw * .14}" y="${mid - r[1] / mx * hh}" width="${bw * .72}" height="${r[1] / mx * hh}" rx="2" fill="var(--gain)" opacity=".85"/><rect x="${i * bw + bw * .14}" y="${mid + 1}" width="${bw * .72}" height="${r[2] / mx * hh}" rx="2" fill="var(--loss)" opacity=".85"/></g>${i % ev === 0 ? `<text x="${(i + .5) * bw}" y="${H - 5}" text-anchor="middle">${+r[0]}</text>` : ''}`).join('')}
        ${ln(d.spot, 'now', 11)}${one && !vol ? ln(x.max_pain, 'max pain', H - B - 4) : ''}</svg>`; });
  }

  function chainTable(d){
    const x = d.selected; let rows = x.rows; const near = rows.reduce((b, r, i) => Math.abs(r.k - d.spot) < Math.abs(rows[b].k - d.spot) ? i : b, 0);
    if(!S.opt.wide) rows = rows.slice(Math.max(0, near - 14), near + 15);
    const mx = Math.max(1, ...rows.flatMap(r => [r.c?.oi || 0, r.p?.oi || 0])), atm = x.rows[near].k;
    const px = (s, side, k, v, b) => !s || !(v > 0) ? '—' : `<button data-leg="${side}:${b}:${k}" class="${s.stale ? 'stale' : ''}" title="${b > 0 ? 'Buy' : 'Sell'} this ${side} in the payoff tool">${n2(v)}</button>`;
    const cell = (s, itm, h) => `<td class="${itm ? 'itm' : ''}">${h}</td>`;
    const half = (r, k, side, itm) => { const s = r[k], c = [cell(s, itm, s?.delta != null ? n2(s.delta) : '—'), cell(s, itm, s?.theta != null ? n2(s.theta) : '—'),
      `<td class="${itm ? 'itm' : ''}"><div class="fl-oi" style="--w:${(s?.oi || 0) / mx * 100}%;--c:var(--${side === 'call' ? 'gain' : 'loss'})">${s ? big(s.oi) : '—'}</div></td>`, cell(s, itm, s ? big(s.vol) : '—'), cell(s, itm, px(s, side, r.k, s?.bid || (s?.stale ? s.last : 0), -1)), cell(s, itm, px(s, side, r.k, s?.ask || (s?.stale ? s.last : 0), 1))];
      return (side === 'call' ? c : [c[4], c[5], c[3], c[2], c[1], c[0]]).join(''); };
    const h = [`${T('delta', 'Δ')}`, `${T('theta', 'Θ/day')}`, 'OI', 'Vol', 'Bid', 'Ask'];
    $('#olChain').innerHTML = `<table class="fl-chain"><thead><tr><th colspan="6" style="text-align:center" class="pos">Calls</th><th class="k">Strike</th><th style="text-align:center">IV</th><th colspan="6" style="text-align:center" class="neg">Puts</th></tr><tr>${h.map(v => `<th style="top:26px">${v}</th>`).join('')}<th class="k" style="top:26px"></th><th style="top:26px"></th>${[h[4], h[5], h[3], h[2], h[1], h[0]].map(v => `<th style="top:26px">${v}</th>`).join('')}</tr></thead><tbody>
      ${rows.map(r => `<tr class="${r.k === atm ? 'atm' : ''}">${half(r, 'c', 'call', r.k < d.spot)}<td class="k num">${n2(r.k)}</td><td style="text-align:center" class="num">${n1(r.iv, '%')}</td>${half(r, 'p', 'put', r.k > d.spot)}</tr>`).join('')}</tbody></table>
      <div class="pad fl-p" style="padding-top:0">Tinted cells are in the money. Faded prices are last trades without a live quote. IV comes from the out-of-the-money side of each strike.</div>`;
  }

  // ------------------------------------------------------------ payoff tool ---
  const STRATS = [['long_call', 'Long call'], ['long_put', 'Long put'], ['covered', 'Covered call'], ['protect', 'Protective put'], ['bull_call', 'Bull call spread'], ['bear_put', 'Bear put spread'],
    ['bull_put', 'Bull put spread'], ['bear_call', 'Bear call spread'], ['straddle', 'Straddle'], ['strangle', 'Strangle'], ['condor', 'Iron condor']];
  const chainRows = () => { const d = S.opt.d; return d?.available ? d.selected.rows : []; };
  const quote = (kind, k, side) => { const r = chainRows().find(r => r.k === k), s = r?.[kind === 'call' ? 'c' : 'p']; if(!s) return null;
    const p = S.pay.fill === 'mid' || s.stale ? s.mid : side > 0 ? s.ask : s.bid; return p > 0 ? {price: +p.toFixed(2), iv: r.iv} : null; };
  function leg(kind, side, k){ const q = quote(kind, k, side) || {price: 0, iv: S.pay.iv}; return {kind, side, qty: 1, strike: k, price: q.price, iv: q.iv, auto: true}; }
  function template(name){
    const spot = S.pay.spot, rows = chainRows().filter(r => r.c?.mid && r.p?.mid);
    const st = () => ({kind: 'stock', side: 1, qty: 1, strike: null, price: spot, iv: null, auto: true});
    if(rows.length < 6){       // typed mode: round strikes around the price, prices left for the user
      const g = spot >= 200 ? 10 : spot >= 50 ? 5 : spot >= 10 ? 1 : .5, a = Math.round(spot / g) * g, K = i => +(a + i * g).toFixed(2);
      return build(name, {atm: K(0), c30: K(1), c15: K(2), p30: K(-1), p15: K(-2)}, st);
    }
    const ks = rows.map(r => r.k), near = (s, t) => rows.reduce((b, r) => Math.abs(Math.abs(r[s].delta ?? 9) - t) < Math.abs(Math.abs(b[s].delta ?? 9) - t) ? r : b).k;
    const atm = ks.reduce((b, k) => Math.abs(k - spot) < Math.abs(b - spot) ? k : b), up = (k, m) => k > m ? k : ks.find(x => x > m) ?? k, dn = (k, m) => k < m ? k : ks.filter(x => x < m).at(-1) ?? k;
    const c30 = up(near('c', .3), atm), c15 = up(near('c', .13), c30), p30 = dn(near('p', .3), atm), p15 = dn(near('p', .13), p30);
    return build(name, {atm, c30, c15, p30, p15}, st);
  }
  const build = (n, k, st) => ({long_call: () => [leg('call', 1, k.atm)], long_put: () => [leg('put', 1, k.atm)], covered: () => [st(), leg('call', -1, k.c30)], protect: () => [st(), leg('put', 1, k.p30)],
    bull_call: () => [leg('call', 1, k.atm), leg('call', -1, k.c30)], bear_put: () => [leg('put', 1, k.atm), leg('put', -1, k.p30)], bull_put: () => [leg('put', -1, k.p30), leg('put', 1, k.p15)],
    bear_call: () => [leg('call', -1, k.c30), leg('call', 1, k.c15)], straddle: () => [leg('call', 1, k.atm), leg('put', 1, k.atm)], strangle: () => [leg('call', 1, k.c30), leg('put', 1, k.p30)],
    condor: () => [leg('put', 1, k.p15), leg('put', -1, k.p30), leg('call', -1, k.c30), leg('call', 1, k.c15)]})[n]();
  function addLeg(kind, side, k){ if(S.pay.legs.length >= 8){ toast('Up to 8 legs'); return; } S.pay.strat = null; S.pay.legs.push(leg(kind, side, k)); payDraw(); $('#olPay').scrollIntoView({behavior: 'smooth', block: 'nearest'}); toast(`${side > 0 ? 'Bought' : 'Sold'} ${money(k)} ${kind} added to the payoff tool`); }

  function payPanel(){
    const d = S.opt.d, p = S.pay, key = d?.available ? d.ticker + d.selected.expiry : 'typed:' + S.opt.tk;
    if(p.key !== key){            // new ticker or expiry: same strategy, new prices
      p.key = key; p.fwd = 0;
      if(d?.available) Object.assign(p, {spot: d.spot, days: +Math.max(.1, d.selected.days).toFixed(1), iv: d.selected.atm_iv || d.iv30});
      else Object.assign(p, {spot: 100, days: 30, iv: 40});
      p.legs = template(p.strat || 'bull_call'); p.strat = p.strat || 'bull_call';
    }
    payDraw();
  }
  function payDraw(){
    const el = $('#olPay'), p = S.pay, d = S.opt.d, rows = chainRows(), typed = !rows.length; if(!el) return;
    const strikes = k => rows.some(r => r.k === k) ? `<select data-f="strike">${rows.map(r => `<option ${r.k === k ? 'selected' : ''}>${r.k}</option>`).join('')}</select>` : `<input type="number" step="any" min="0" data-f="strike" value="${k ?? ''}">`;
    el.innerHTML = `${ph('scale', `Payoff tool ${Q('payoff')}`, typed ? 'no chain loaded, so type the prices yourself' : 'educational: it draws outcomes and sends nothing anywhere', typed ? '' : segs('fill', p.fill, [['mid', 'Fill at mid'], ['natural', 'Pay the spread']]))}
      <div class="chipbar">${STRATS.map(([k, l]) => `<button class="sm ${p.strat === k ? '' : 'ghost'}" data-st="${k}">${l}</button>`).join('')}</div>
      <div class="fl-pay"><div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px"><label class="f">Stock price<input type="number" step="any" id="pySpot" value="${p.spot}" style="width:104px"></label><label class="f">Days to expiry<input type="number" step="any" id="pyDays" value="${p.days}" style="width:104px"></label><label class="f">${T('iv', 'Volatility %')}<input type="number" step="any" id="pyIv" value="${p.iv ?? ''}" style="width:104px"></label></div>
        <div style="overflow-x:auto"><table class="fl-legs"><thead><tr><th>Side</th><th>What</th><th>Strike</th><th title="1 = one contract, or 100 shares">Qty</th><th>Price</th><th></th></tr></thead><tbody>${p.legs.map((l, i) => `<tr data-i="${i}"><td><select data-f="side"><option value="1" ${l.side > 0 ? 'selected' : ''}>Buy</option><option value="-1" ${l.side < 0 ? 'selected' : ''}>Sell</option></select></td>
          <td><select data-f="kind">${['call', 'put', 'stock'].map(k => `<option value="${k}" ${l.kind === k ? 'selected' : ''}>${k}</option>`).join('')}</select></td><td>${l.kind === 'stock' ? '<span class="mutc">—</span>' : strikes(l.strike)}</td><td><input type="number" min="1" step="1" data-f="qty" value="${l.qty}" style="width:58px"></td><td><input type="number" min="0" step="any" data-f="price" value="${l.price}"></td><td><button class="sm ghost" data-rm aria-label="Remove leg">${ic('x', 12)}</button></td></tr>`).join('') || '<tr><td colspan="6" class="mutc">Pick a strategy above or add a leg.</td></tr>'}</tbody></table></div>
        <button class="sm" id="pyAdd" style="margin-top:8px">${ic('plus', 12)} Add leg</button>
        <div class="fl-sl"><span>Look ahead</span><input type="range" id="pyF" min="0" max="${Math.max(1, Math.floor(p.days))}" value="${Math.min(p.fwd, Math.floor(p.days))}"><b id="pyFt"></b></div>
        <div class="fl-sl"><span>${T('iv_crush', 'Volatility change')}</span><input type="range" id="pyS" min="-70" max="100" step="5" value="${p.shift}"><b id="pySt"></b></div>
        <ul class="fl-notes" id="pyN"></ul></div>
      <div><div id="pyK"></div><div id="pyC" style="margin-top:12px"></div><p class="fl-p" id="pyT"></p></div></div>`;
    const relabel = () => { $('#pyFt').textContent = p.fwd ? `in ${p.fwd} day${p.fwd == 1 ? '' : 's'}` : 'today'; $('#pySt').textContent = p.shift ? (p.shift > 0 ? '+' : '') + p.shift + '%' : 'unchanged'; }; relabel();
    el.onclick = e => { const st = e.target.closest('[data-st]'), rm = e.target.closest('[data-rm]'), f = e.target.closest('[data-act="fill"]');
      if(st){ p.strat = st.dataset.st; p.legs = template(p.strat); payDraw(); if(typed) toast('Type the option prices to see the payoff'); }
      else if(rm){ p.legs.splice(+rm.closest('tr').dataset.i, 1); p.strat = null; payDraw(); }
      else if(f){ p.fill = f.dataset.v; p.legs.forEach(l => { if(l.auto && l.kind !== 'stock'){ const q = quote(l.kind, l.strike, l.side); if(q) l.price = q.price; } }); payDraw(); }
      else if(e.target.closest('#pyAdd')){ if(p.legs.length >= 8) return toast('Up to 8 legs'); const near = rows.length ? rows.reduce((b, r) => Math.abs(r.k - p.spot) < Math.abs(b.k - p.spot) ? r : b).k : Math.round(p.spot); p.legs.push(leg('call', 1, near)); p.strat = null; payDraw(); } };
    el.onchange = e => { const f = e.target.dataset.f; if(!f) return; const l = p.legs[+e.target.closest('tr').dataset.i], v = e.target.value; if(!l) return;
      if(f === 'kind'){ l.kind = v; if(v === 'stock'){ l.strike = null; l.price = p.spot; l.iv = null; } else l.strike = l.strike ?? (rows.length ? rows.reduce((b, r) => Math.abs(r.k - p.spot) < Math.abs(b.k - p.spot) ? r : b).k : Math.round(p.spot)); }
      else l[f] = f === 'price' && v === '' ? null : +v;
      if(f === 'price'){ l.auto = false; l.iv = null; }          // a typed price sets its own volatility
      else if(f !== 'qty' && l.kind !== 'stock'){ const q = quote(l.kind, l.strike, l.side); if(q) Object.assign(l, q, {auto: true}); else l.iv = null; }
      p.strat = null; f === 'price' || f === 'qty' ? run() : payDraw(); };
    for(const [id, k] of [['pySpot', 'spot'], ['pyDays', 'days'], ['pyIv', 'iv']]) $('#' + id).onchange = e => { p[k] = e.target.value === '' ? null : +e.target.value; if(k === 'days'){ const r = $('#pyF'); r.max = Math.max(1, Math.floor(p.days || 1)); p.fwd = Math.min(p.fwd, +r.max); r.value = p.fwd; relabel(); }
      if(k !== 'spot') p.legs.forEach(l => { if(!l.auto) l.iv = null; }); run(); };
    $('#pyF').oninput = e => { p.fwd = +e.target.value; relabel(); run(); }; $('#pyS').oninput = e => { p.shift = +e.target.value; relabel(); run(); };
    run(0);
  }
  let payT, paySeq = 0;
  function run(wait = 140){ clearTimeout(payT); payT = setTimeout(async () => {
    const p = S.pay, my = ++paySeq, d = S.opt.d, k = $('#pyK'), bad = m => { if(k?.isConnected){ k.innerHTML = `<div class="note">${esc(m)}</div>`; $('#pyC').innerHTML = $('#pyT').innerHTML = $('#pyN').innerHTML = ''; } };
    if(!k) return; if(!p.legs.length) return bad('Add a leg to see its payoff.');
    if(p.legs.some(l => l.kind !== 'stock' && !(l.price > 0))) return bad('Type a price for each option.');
    let r; try{ r = await rawApi('/api/flow/payoff', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({spot: p.spot, days: p.days, iv: p.iv, hv: d?.hv30, rate: d?.rate, q: d?.available ? d.selected.q : null, legs: p.legs, forward_days: p.fwd, iv_shift: p.shift})}); }
    catch(e){ if(my === paySeq) bad(e.message); return; }
    if(my !== paySeq || !k.isConnected) return;
    const g = r.greeks, later = p.fwd || p.shift;
    k.innerHTML = `<div class="t" style="font-weight:600;margin-bottom:8px">${esc(r.name)}</div><div class="fl-k">
      ${kv(r.cost >= 0 ? 'You pay' : 'You receive', money(Math.abs(r.cost)), '', r.cost >= 0 ? 'up front' : 'up front, as credit')}
      ${kv(T('payoff', 'Most you can make'), r.gain_unlimited ? 'No limit' : money(r.max_gain), 'pos', 'held to expiry')}
      ${kv(T('payoff', 'Most you can lose'), r.loss_unlimited ? 'No limit' : money(Math.abs(Math.min(0, r.max_loss))), 'neg', r.loss_unlimited ? 'grows as the stock rises' : 'held to expiry')}
      ${kv(T('breakeven', 'Breakeven'), r.breakevens.length ? r.breakevens.slice(0, 2).map(money).join(' / ') : 'none', '', r.breakevens.map(b => pct1((b / p.spot - 1) * 100)).slice(0, 2).join(' / '))}
      ${kv(T('prob_profit', 'Chance of profit'), r.pop != null ? Math.round(r.pop) + '%' : '—', '', `model, at ${n1(r.pop_iv)}% vol${r.pop_hv != null ? `; ${Math.round(r.pop_hv)}% at realised` : ''}`)}
      ${kv(T('delta', 'Delta'), sgn(g.delta, 0), '', 'like owning this many shares')}
      ${kv(T('theta', 'Theta'), (g.theta < 0 ? '-' : '+') + '$' + Math.abs(g.theta).toFixed(2), cls(g.theta), 'per day, if nothing moves')}
      ${kv(T('vega', 'Vega'), (g.vega < 0 ? '-' : '+') + '$' + Math.abs(g.vega).toFixed(2), cls(g.vega), 'per point of IV')}</div>`;
    SFViz.line($('#pyC'), {height: 270, xType: 'num', xLabel: 'Stock at', fmtX: v => '$' + num(v), fmtY: v => (v < 0 ? '-$' : '$') + big(Math.abs(v)), hlines: [{y: 0}], series: [{name: 'At expiry', pts: r.curve.map(c => [c[0], c[1]])}, {name: later ? `${p.fwd ? `In ${p.fwd}d` : 'Today'}${p.shift ? `, IV ${p.shift > 0 ? '+' : ''}${p.shift}%` : ''}` : 'Today', color: SFViz.PAL[2], dash: 1, pts: r.curve.map(c => [c[0], c[2]])}],
      bands: [{x0: r.sd_low, x1: r.sd_high, label: 'one standard deviation'}], vlines: [{x: p.spot, label: 'now'}, ...r.breakevens.map(b => ({x: b, label: ''}))]});
    $('.vz-leg', $('#pyC'))?.querySelectorAll('b').forEach(b => b.remove());        // the last point's value means nothing here
    $('#pyT').innerHTML = `${later ? `With the stock unchanged, the position would be ${r.value_now >= 0 ? 'up' : 'down'} about <b>${money(Math.abs(r.value_now))}</b>. ` : ''}The shaded area is one standard deviation (${money(r.sd_low)} to ${money(r.sd_high)}). Chance of profit assumes a bell curve of returns with no drift beyond interest, held to expiry, before commissions. Real stocks gap and have fatter tails, so treat it as a rough guide.`;
    $('#pyN').innerHTML = r.notes.map(x => `<li>${esc(x)}</li>`).join('');
  }, wait); }

  // =============================================================== insiders ===
  const mspark = m => { const mx = Math.max(1, ...m.flatMap(x => [x[1], x[2]])); return `<span class="fl-spark" title="Bought and sold each month, last 12 months">${m.map(([k, b, s]) => { const n = b - s, h = Math.max(n ? 3 : 1, Math.sqrt(Math.abs(n) / mx) * 20); return `<i style="height:${h}px;background:${n ? `var(--${n > 0 ? 'gain' : 'loss'})` : 'var(--line2)'}"></i>`; }).join('')}</span>`; };
  const convB = v => v == null ? '<span class="mutc" title="No trades in the last 90 days">—</span>' : `<span class="num ${cls(v)}">${sgn(v, 0)}</span>${netBar(v / 100)}`;
  const evFlags = e => (e.plan ? `<span class="chip" title="The filing says this was scheduled in advance">${T('plan_10b5_1', 'planned')}</span>` : '') + (e.with_exercise ? '<span class="chip" title="Options were exercised in the same filing">exercise</span>' : '') + (e.new_position ? '<span class="chip pos">first buy</span>' : '');
  const insRow = (e, tk) => `<tr><td class="mutc">${dayY(e.date)}</td>${tk ? `<td>${tkA(e.ticker)}</td>` : ''}<td class="${e.side === 'buy' ? 'pos' : 'neg'}"><b>${e.side === 'buy' ? 'Buy' : 'Sell'}</b></td><td>${e.url ? `<a href="${safeUrl(e.url)}" target="_blank" rel="noopener">${esc(e.who)}</a>` : esc(e.who)}<div class="mutc" style="font-size:11.5px">${esc(e.role || '—')}</div></td>
    <td class="num">${e.usd ? usd(e.usd) : '—'}<div class="mutc" style="font-size:11.5px">${e.shares ? `${big(e.shares)} at ${money(e.price)}` : ''}</div></td><td class="num ${cls(e.stake_change_pct)}">${e.stake_change_pct != null ? pct1(e.stake_change_pct) : '—'}</td>
    <td title="${esc((e.why || []).join(' · '))}">${tk ? convB(e.score) : `<span class="num ${cls(e.score)}">${sgn(e.score, 0)}</span>`}</td><td class="num ${cls(e.since)}">${pct1(e.since)}</td><td class="num ${cls(e.since_x)}">${pct1(e.since_x)}</td><td>${evFlags(e)}</td></tr>`;
  const insHead = tk => `<tr><th>Date</th>${tk ? '<th>Ticker</th>' : ''}<th>Side</th><th>Who</th><th>Amount</th><th title="Change in the shares they hold">Stake</th><th>${T('conviction', 'Conviction')}</th><th>Since</th><th title="Return since the trade minus SPY over the same days">vs SPY</th><th></th></tr>`;

  async function insiders(el){
    if(!D.ins) el.innerHTML = `<div class="panel">${spin('reading insider filings and pricing each trade…')}</div>`;
    let d; try{ d = D.ins = await api('/api/flow/insiders'); }catch(e){ if(onSmart('insiders')) el.innerHTML = `<div class="panel">${fail("Couldn't load insiders", e)}</div>`; return; }
    if(!onSmart('insiders')) return;
    if(!d.companies.length){ el.innerHTML = `<div class="panel"><div class="note">No insider trades yet. They come from SEC Form 4 filings on the names in your scans, so run a scan, or type a ticker here.<form id="inF" style="margin-top:12px"><input id="inT" placeholder="Ticker" maxlength="8" style="width:110px"> <button class="sm primary">Look up</button></form></div></div><div id="inD"></div>`; }
    else el.innerHTML = `<div class="fl-split"><div class="panel">${ph('user', `Companies by insider conviction ${Q('conviction')}`, '', demoChip(d.demo) + `<form id="inF" style="display:flex;gap:6px"><input id="inT" placeholder="Any ticker" maxlength="8" style="width:104px;padding:4px 8px"><button class="sm">Look up</button></form>`)}
        <div class="scroll" style="max-height:760px"><table class="tight"><thead><tr><th>Ticker</th><th>Conviction</th><th title="Different people, last 90 days">Buying</th><th>Selling</th><th>Net 90d</th><th>Net 1y</th><th>12 months</th></tr></thead><tbody id="inC">${d.companies.map(c => `<tr class="click" data-c="${esc(c.ticker)}"><td>${tkA(c.ticker)}${c.cluster ? `<span class="bdg held" title="${c.cluster.n} insiders bought between ${day(c.cluster.start)} and ${day(c.cluster.end)}">cluster</span>` : ''}</td><td>${convB(c.conviction)}</td><td class="num">${c.buyers || '·'}</td><td class="num">${c.sellers || '·'}${c.planned ? ` <small class="mutc" title="${c.planned} pre-planned">(${c.planned}p)</small>` : ''}</td><td class="num ${cls(c.net90)}">${c.net90 ? usdS(c.net90) : '—'}</td><td class="num ${cls(c.net365)}">${c.net365 ? usdS(c.net365) : '—'}</td><td>${mspark(c.months)}</td></tr>`).join('')}</tbody></table></div></div>
        <div id="inD"></div></div>
      <div class="panel" id="inA"></div>`;
    $('#inF').onsubmit = e => { e.preventDefault(); const t = $('#inT').value.trim().toUpperCase().replace('$', ''); if(t){ S.ins.tk = t; company(); } };
    $('#inC')?.addEventListener('click', e => { const r = e.target.closest('[data-c]'); if(r){ S.ins.tk = r.dataset.c; company(); } });
    S.ins.tk = S.ins.tk || d.companies[0]?.ticker; if(S.ins.tk) company();
    if(d.companies.length) insAll(d);
  }
  let insSeq = 0;
  async function company(){
    const tk = S.ins.tk, my = ++insSeq, el = $('#inD'); if(!el) return;
    $$('#inC tr').forEach(r => r.classList.toggle('fl-on', r.dataset.c === tk));
    el.innerHTML = `<div class="panel">${spin(`reading two years of ${tk} filings…`)}</div>`;
    let d; try{ d = await rawApi('/api/flow/insiders/' + encodeURIComponent(tk)); }catch(e){ if(my === insSeq && el.isConnected) el.innerHTML = `<div class="panel">${fail(`Couldn't load ${tk}`, e)}</div>`; return; }
    if(my !== insSeq || !el.isConnected) return;
    el.innerHTML = `<div class="panel">${ph('user', `${esc(tk)} insider record`, `${d.n} trade${d.n === 1 ? '' : 's'} on file`, demoChip(d.demo) + `<button class="sm" ${oc(tk)}>${ic('right', 12)} Ticker</button>`)}
      ${d.n ? `<div class="pad" style="padding-bottom:8px"><div class="fl-k">${kv(T('conviction', 'Conviction'), d.conviction != null ? sgn(d.conviction, 0) : '—', cls(d.conviction), '−100 to +100, last 90 days')}${kv('Buying / selling', `${d.buyers} / ${d.sellers}`, '', 'people, last 90 days')}${kv('Net, 90 days', d.net90 ? usdS(d.net90) : '—', cls(d.net90))}${kv('Net, 1 year', d.net365 ? usdS(d.net365) : '—', cls(d.net365))}</div>
        ${d.clusters.length ? `<p class="fl-p"><b style="color:var(--txt)">${T('insider_cluster', 'Clusters')}:</b> ${d.clusters.map(c => `${c.n} insiders, ${dayY(c.start)} to ${dayY(c.end)} (${usd(c.usd)})`).join('; ')}.</p>` : ''}</div>
      <div class="fl-ch" style="padding-top:0"><div class="t">Price with each trade marked <small>▲ buys, ▼ sells, bigger means more money</small></div><div id="inP"></div></div>
      <div class="fl-ch" style="padding-top:0"><div class="t">Net bought by month</div><div id="inM"></div></div>
      <div class="scroll" style="max-height:330px"><table class="tight fl-c"><thead>${insHead(false)}</thead><tbody>${d.events.map(e => insRow(e, false)).join('')}</tbody></table></div>` : `<div class="note">${esc(d.note || `No open-market insider trades on file for ${tk}. Grants and option exercises aren't counted.`)}</div>`}</div>`;
    if(!d.n) return;
    SFViz.cols($('#inM'), {height: 130, fmt: v => usdS(v), items: d.months.map(m => ({label: new Date(m[0] + '-15').toLocaleDateString(undefined, {month: 'short'}), value: m[1] - m[2], tip: `<b>${esc(m[0])}</b><div>Bought ${usd(m[1])}</div><div>Sold ${usd(m[2])}</div>`}))});
    marks($('#inP'), d.closes, d.events);
  }
  function marks(el, cl, evs){
    if(!cl || cl.length < 2){ el.innerHTML = '<div class="vz-empty">No price history available.</div>'; return; }
    draw(el, W => { const H = 210, R = 52, B = 20, T0 = 14, iw = W - R, ih = H - B - T0, ys = cl.map(c => c[1]), lo = Math.min(...ys) * .96, hi = Math.max(...ys) * 1.04, X = i => i / (cl.length - 1) * iw, Y = v => T0 + (1 - (v - lo) / (hi - lo)) * ih;
      const at = e => { let i = cl.findIndex(c => c[0] >= e.date); return i; }, tick = [0, 1, 2, 3].map(i => lo + (hi - lo) * (i + .5) / 4);
      const m = evs.filter(e => e.date >= cl[0][0]).map(e => { const i = at(e); if(i < 0) return ''; const r = 4 + Math.min(6, Math.max(0, Math.log10((e.usd || 1e4) / 1e4)) * 2.4), x = X(i), y = Y(cl[i][1]) + (e.side === 'buy' ? r + 6 : -r - 6), s = e.side === 'buy' ? 1 : -1;
        return `<path d="M${x} ${y - s * r}L${x + r} ${y + s * r * .8}L${x - r} ${y + s * r * .8}Z" fill="var(--${e.side === 'buy' ? 'gain' : 'loss'})" stroke="var(--s1)" stroke-width="1.5" opacity="${e.plan ? .45 : .95}"><title>${esc(`${dayY(e.date)}: ${e.who} ${e.side === 'buy' ? 'bought' : 'sold'} ${usd(e.usd)}${e.plan ? ' (planned)' : ''}, ${pct1(e.since)} since`)}</title></path>`; }).join('');
      return `<svg class="fl-svg" width="${W}" height="${H}" role="img" aria-label="Price with insider trades marked">${tick.map(t => `<line class="gl" x1="0" x2="${iw}" y1="${Y(t)}" y2="${Y(t)}"/><text x="${iw + 6}" y="${Y(t) + 4}">$${num(t)}</text>`).join('')}
        ${[0, .25, .5, .75, 1].map(f => { const i = Math.round(f * (cl.length - 1)); return `<text x="${X(i)}" y="${H - 4}" text-anchor="${f === 0 ? 'start' : f === 1 ? 'end' : 'middle'}">${dayY(cl[i][0])}</text>`; }).join('')}
        <path d="${cl.map((c, i) => (i ? 'L' : 'M') + X(i).toFixed(1) + ' ' + Y(c[1]).toFixed(1)).join('')}" fill="none" stroke="${SFViz.PAL[0]}" stroke-width="1.6"/>${m}</svg>`; });
  }
  function insAll(d){
    const f = S.ins, el = $('#inA'), min = d.min_record;
    el.innerHTML = `<div class="panel-h">${segs('tab', f.people ? 1 : 0, [[0, `All trades ${d.total}`], [1, 'People and their records']])}<span class="sub" id="inS"></span></div><div class="toolbar" id="inTb">${segs('side', f.side, [['all', 'All'], ['buy', 'Buys'], ['sell', 'Sells']])}
        <label class="chk"><input type="checkbox" id="inPl" ${f.plan ? 'checked' : ''}> Hide pre-planned</label><label class="chk">At least <select id="inMin">${[[0, 'any size'], [1e5, '$100K'], [5e5, '$500K'], [1e6, '$1M']].map(([v, l]) => `<option value="${v}" ${f.min == v ? 'selected' : ''}>${l}</option>`).join('')}</select></label><input type="search" id="inQ" placeholder="Person, role or ticker…" value="${esc(f.q)}" style="width:200px"><span class="mutc" id="inN"></span>${d.waiting ? `<span class="mutc">${d.waiting} tickers still to be priced</span>` : ''}</div><div class="scroll" id="inL" style="max-height:560px"></div>`;
    const list = () => { const q = f.q.toUpperCase(), hit = (...s) => !q || s.some(x => String(x || '').toUpperCase().includes(q)); $('#inTb').hidden = false;
      if(f.people){ const l = d.people.filter(p => hit(p.who, p.role, p.tickers.join(' '))); $('#inN').textContent = `${l.length} people`; $$('#inTb .segs,#inTb label').forEach(x => x.style.display = 'none');
        $('#inS').textContent = `the record counts buys only, measured vs SPY; under ${min} trades is an anecdote`;
        $('#inL').innerHTML = `<table class="tight"><thead><tr><th>Who</th><th>Company</th><th>Buys</th><th>Sells</th><th>Bought</th><th>Sold</th><th title="Median excess return over the three months after each buy became public">${T('track_record', '3 months after')}</th><th title="Median excess return from each buy until today">Until now</th><th>Beat SPY</th><th>Last trade</th></tr></thead><tbody>${l.map(p => `<tr><td>${esc(p.who)}<div class="mutc" style="font-size:11.5px">${esc(p.role)}</div></td><td>${p.tickers.map(tkA).join(' ')}</td><td class="num">${p.buys}</td><td class="num">${p.sells}</td><td class="num">${p.bought ? usd(p.bought) : '—'}</td><td class="num">${p.sold ? usd(p.sold) : '—'}</td><td>${rec(p.fwd, min)}</td><td>${rec(p.since, min)}</td><td class="num">${p.fwd.n ? `${p.fwd.hit}%` : '—'}</td><td class="mutc">${dayY(p.last)}</td></tr>`).join('')}</tbody></table>`; return; }
      $$('#inTb .segs,#inTb label').forEach(x => x.style.display = '');
      const l = d.events.filter(e => (f.side === 'all' || e.side === f.side) && (!f.plan || !e.plan) && (e.usd || 0) >= f.min && hit(e.who, e.role, e.ticker)); $('#inN').textContent = `${l.length} shown`;
      const b = d.buy_record; $('#inS').textContent = b.n ? `all ${b.n} buys with three months of history: median ${pct1(b.median)} vs SPY, ${b.hit}% ahead` : 'returns fill in as trades age';
      $('#inL').innerHTML = `<table class="tight"><thead>${insHead(true)}</thead><tbody>${l.slice(0, 250).map(e => insRow(e, true)).join('') || '<tr><td colspan="10" class="empty">Nothing matches these filters.</td></tr>'}</tbody></table>`; };
    list();
    el.onclick = e => { const b = e.target.closest('[data-act]'); if(!b) return; if(b.dataset.act === 'tab') f.people = b.dataset.v === '1'; else if(b.dataset.act === 'side') f.side = b.dataset.v; else return; $$(`[data-act="${b.dataset.act}"]`, el).forEach(x => x.classList.toggle('on', x === b)); list(); };
    $('#inPl').onchange = e => { f.plan = e.target.checked; list(); }; $('#inMin').onchange = e => { f.min = +e.target.value; list(); }; $('#inQ').oninput = e => { f.q = e.target.value; list(); };
  }

  // =============================================================== congress ===
  async function congress(el){
    if(!D.con) el.innerHTML = `<div class="panel">${spin('reading disclosures and pricing each trade…')}</div>`;
    let d; try{ d = D.con = await api('/api/flow/congress'); }catch(e){ if(onSmart('congress')) el.innerHTML = `<div class="panel">${fail("Couldn't load Congress trades", e)}</div>`; return; }
    if(!onSmart('congress')) return;
    if(!d.members.length){ el.innerHTML = `<div class="panel"><div class="note">No Congress trades yet. They come from the Apify job “congress trades”, which needs an Apify token in <a href="#" onclick="go('settings');return false">Settings</a>.</div></div>`; return; }
    const min = d.min_record, f = S.con; if(!d.members.some(m => m.key === f.who)) f.who = d.members[0].key;
    el.innerHTML = `<div class="fl-2w"><div class="panel">${ph('smart', `Members ${Q('congress')}`, 'medians vs SPY, buys only', demoChip(d.demo))}<div class="scroll" style="max-height:540px"><table class="tight fl-c"><thead><tr><th>Member</th><th>Trades</th><th>${T('disclosure_lag', 'Lag')}</th><th title="From the trade date. You couldn't have bought then">Since trade</th><th title="From the first close after it was disclosed">Since public</th><th title="The three months after disclosure, once complete">3 mo after</th></tr></thead><tbody id="coM">${d.members.map(m => `<tr class="click" data-m="${esc(m.key)}"><td>${esc(m.who)}<div class="mutc" style="font-size:11.5px">${esc(m.role || '—')}</div></td><td class="num">${m.n} <small class="mutc">${m.buys}b ${m.sells}s</small><div class="mutc" style="font-size:11.5px" title="Middle of the disclosed ranges, added up">~${usd(m.usd)}</div></td><td class="num">${m.lag != null ? m.lag + 'd' : '—'}${m.late ? ` <span class="chip amb" title="Filed after the 45-day deadline">${m.late} late</span>` : ''}</td><td>${rec(m.since, min)}</td><td>${rec(m.pub, min)}</td><td>${rec(m.fwd, min)}</td></tr>`).join('')}</tbody></table></div></div>
      <div class="fl-gap"><div class="panel" id="coD"></div><div class="panel fl-ch"><div class="t">Most traded, disclosed in the last 120 days <small>buys up, sells down</small></div><div id="coN"></div></div></div></div>
      <div class="panel">${ph('layers', 'Disclosed trades', d.since.n ? `all ${d.since.n} buys: median ${pct1(d.since.median)} vs SPY since the trade, ${pct1(d.pub.median)} since disclosure` : 'returns fill in once prices load')}
        <div class="toolbar">${segs('side', f.side, [['all', 'All'], ['buy', 'Buys'], ['sell', 'Sells']])}<select id="coC"><option value="">Both chambers</option>${[...new Set(d.events.map(e => e.role).filter(Boolean))].sort().slice(0, 8).map(r => `<option ${f.chamber === r ? 'selected' : ''}>${esc(r)}</option>`).join('')}</select><select id="coS"><option value="">Every sector</option>${[...new Set(d.events.map(e => e.sector).filter(Boolean))].sort().map(r => `<option ${f.sector === r ? 'selected' : ''}>${esc(r)}</option>`).join('')}</select><select id="coDays">${[[0, 'Any date'], [30, 'Disclosed in 30 days'], [90, 'Disclosed in 90 days'], [365, 'Disclosed in a year']].map(([v, l]) => `<option value="${v}" ${f.days == v ? 'selected' : ''}>${l}</option>`).join('')}</select><select id="coMin">${[[0, 'Any size'], [15001, 'Over $15K'], [50001, 'Over $50K'], [100001, 'Over $100K']].map(([v, l]) => `<option value="${v}" ${f.min == v ? 'selected' : ''}>${l}</option>`).join('')}</select><input type="search" id="coQ" placeholder="Member or ticker…" value="${esc(f.q)}" style="width:180px"><span class="mutc" id="coCt"></span>${d.waiting ? `<span class="mutc">${d.waiting} tickers still to be priced</span>` : ''}</div>
        <div class="scroll" id="coL" style="max-height:560px"></div></div>`;
    const member = () => { const m = d.members.find(m => m.key === f.who); $$('#coM tr').forEach(r => r.classList.toggle('fl-on', r.dataset.m === f.who)); if(!m) return; const tot = m.sectors.reduce((a, s) => a + s[1], 0);
      const gap = m.since.median != null && m.pub.median != null ? m.since.median - m.pub.median : null;
      $('#coD').innerHTML = `${ph('user', esc(m.who), `${esc(m.role || '')} · last trade ${dayY(m.last)}`)}<div class="pad"><div class="fl-k">${kv('Since trade', pct1(m.since.median), cls(m.since.median), `${m.since.n} buys, ${m.since.hit ?? '—'}% ahead`)}${kv('Since disclosure', pct1(m.pub.median), cls(m.pub.median), `${m.pub.n} buys, ${m.pub.hit ?? '—'}% ahead`)}${kv('3 months after', pct1(m.fwd.median), cls(m.fwd.median), `${m.fwd.n} complete`)}${kv(T('disclosure_lag', 'Median lag'), m.lag != null ? m.lag + ' days' : '—', '', m.lag_n ? `${m.late} of ${m.lag_n} late` : 'dates missing')}</div>
        <p class="fl-p">${m.since.n < min ? `Only ${m.since.n} buy${m.since.n === 1 ? '' : 's'} to measure, so this says nothing about skill. ` : ''}${gap != null ? `Measured from disclosure, the median is ${Math.abs(gap).toFixed(1)} points ${gap >= 0 ? 'lower' : 'higher'} than from the trade date. Only the disclosure figure was ever available to you.` : ''}</p>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:18px;margin-top:12px"><div><div class="mutc" style="font-size:12px;margin-bottom:6px">Most traded</div><div id="coT"></div></div><div><div class="mutc" style="font-size:12px;margin-bottom:6px">Sector tilt, share of trades</div><div id="coX"></div></div></div></div>`;
      SFViz.bars($('#coT'), {items: m.top.map(([t, n]) => ({label: t, value: n, onclick: () => openTicker(t)}))}); SFViz.bars($('#coX'), {fmt: v => Math.round(v) + '%', items: m.sectors.map(([s, n]) => ({label: s, value: n / tot * 100}))}); };
    const list = () => { const q = f.q.toUpperCase(), cut = f.days ? new Date(Date.now() - f.days * 864e5).toISOString().slice(0, 10) : '';
      const l = d.events.filter(e => (f.side === 'all' || e.side === f.side) && (!f.chamber || e.role === f.chamber) && (!f.sector || e.sector === f.sector) && (e.usd || 0) >= f.min && (!cut || (e.disclosed || e.date) >= cut) && (!q || e.ticker.includes(q) || e.who.toUpperCase().includes(q))); $('#coCt').textContent = `${l.length} shown`;
      $('#coL').innerHTML = `<table class="tight"><thead><tr><th>Traded</th><th>Disclosed</th><th>Lag</th><th>Ticker</th><th>Side</th><th>Member</th><th>Amount</th><th>Since trade</th><th>vs SPY</th><th>Since public</th><th>vs SPY</th><th>Sector</th></tr></thead><tbody>${l.slice(0, 250).map(e => `<tr><td class="mutc">${e.date_known ? dayY(e.date) : 'not given'}</td><td class="mutc">${dayY(e.disclosed)}</td><td class="num ${e.lag > 45 ? 'amb' : ''}">${e.lag != null ? e.lag + 'd' : '—'}</td><td>${tkA(e.ticker)}</td><td class="${e.side === 'buy' ? 'pos' : 'neg'}"><b>${e.side === 'buy' ? 'Buy' : 'Sell'}</b></td><td>${e.url ? `<a href="${safeUrl(e.url)}" target="_blank" rel="noopener">${esc(e.who)}</a>` : esc(e.who)} <small class="mutc">${esc(e.role)}</small></td><td class="num">${esc(e.amount || (e.usd ? usd(e.usd) : '—'))}</td><td class="num ${cls(e.since)}">${pct1(e.since)}</td><td class="num ${cls(e.since_x)}">${pct1(e.since_x)}</td><td class="num ${cls(e.pub)}">${pct1(e.pub)}</td><td class="num ${cls(e.pub_x)}">${pct1(e.pub_x)}</td><td class="mutc">${esc(e.sector || '—')}</td></tr>`).join('') || '<tr><td colspan="12" class="empty">Nothing matches these filters.</td></tr>'}</tbody></table>`; };
    member(); list();
    const nm = d.names, mx = Math.max(1, ...nm.map(x => Math.max(x.buy, x.sell)));
    if(!nm.length) $('#coN').innerHTML = '<div class="vz-empty">Nothing disclosed in that window.</div>';
    else draw($('#coN'), W => { const H = 150, mid = 68, bw = Math.min(70, W / nm.length); return `<svg class="fl-svg" width="${W}" height="${H}" role="img" aria-label="Most traded names">${nm.map((x, i) => `<g ${oc(x.ticker)} style="cursor:pointer"><title>${esc(x.ticker)}: ${x.buy} buys, ${x.sell} sells by ${x.who} members</title><rect x="${i * bw}" y="0" width="${bw}" height="${H}" fill="transparent"/><rect x="${i * bw + bw * .2}" y="${mid - x.buy / mx * 56}" width="${bw * .6}" height="${x.buy / mx * 56}" rx="3" fill="var(--gain)"/><rect x="${i * bw + bw * .2}" y="${mid + 1}" width="${bw * .6}" height="${x.sell / mx * 56}" rx="3" fill="var(--loss)"/><text x="${(i + .5) * bw}" y="${H - 6}" text-anchor="middle" style="fill:var(--txt)">${esc(x.ticker)}</text></g>`).join('')}<line class="gl" x1="0" x2="${bw * nm.length}" y1="${mid}" y2="${mid}"/></svg>`; });
    $('#coM').onclick = e => { const r = e.target.closest('[data-m]'); if(r){ f.who = r.dataset.m; member(); } };
    $$('[data-act="side"]', el).forEach(b => b.onclick = () => { f.side = b.dataset.v; $$('[data-act="side"]', el).forEach(x => x.classList.toggle('on', x === b)); list(); });
    for(const [id, k, num] of [['coC', 'chamber'], ['coS', 'sector'], ['coDays', 'days', 1], ['coMin', 'min', 1]]) $('#' + id).onchange = e => { f[k] = num ? +e.target.value : e.target.value; list(); };
    $('#coQ').oninput = e => { f.q = e.target.value; list(); };
  }

  // =============================================================== earnings ===
  const mv = r => STATE.moves[r.ticker + '|' + r.date];
  const monday = d => { const x = new Date(d + 'T12:00:00'); x.setDate(x.getDate() - (x.getDay() + 6) % 7); return iso(x); };
  const iso = x => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;
  const plus = (d, n) => { const x = new Date(d + 'T12:00:00'); x.setDate(x.getDate() + n); return iso(x); };

  F.earnings = async function(){
    if(!D.cal) loading('loading the earnings calendar…');
    let d; try{ d = D.cal = await api('/api/earnings?days=14'); }catch(e){ if(STATE.view === 'earnings') V().innerHTML = `<div class="panel">${fail("Couldn't load earnings", e)}</div>`; return; }
    if(STATE.view !== 'earnings') return;
    const E = S.earn, rows = [...d.earnings].filter(r => r.date).sort((a, b) => a.date.localeCompare(b.date) || (b.held + b.watched) - (a.held + a.watched) || (b.market_cap || 0) - (a.market_cap || 0));
    STATE.moves = STATE.moves || {};
    const mine = rows.filter(r => r.held || r.watched || r.signal_score != null);
    let only = store.get('earnMine', true); if(only && !mine.length) only = false;
    const mode = store.get('earnView', 'week'), weeks = [...new Set(rows.map(r => monday(r.date)))].sort(), now = monday(iso(new Date()));
    if(!weeks.includes(E.week)) E.week = weeks.includes(now) ? now : weeks[0] || now;
    V().innerHTML = `<div class="stats six" id="erS"></div><div class="fl-2w"><div class="fl-gap">
        <div class="panel">${ph('earnings', 'Upcoming reports', 'next 14 days', segs('mode', mode, [['week', 'Week'], ['list', 'List']]))}
          <div class="toolbar"><span id="erW"></span><input id="eQ" type="search" placeholder="Ticker, name or sector…" style="width:190px"><label class="chk"><input type="checkbox" id="eMine" ${only ? 'checked' : ''}> Only mine or scored</label><span class="mutc" id="eCt"></span><span class="spacer"></span><span class="mutc" style="font-size:11.5px" id="eMovesNote"></span></div><div id="eBody"></div></div>
        <div id="erH"></div></div><div id="erD"></div></div><div id="erSe" style="margin-top:var(--gap)"></div>`;
    const list = () => { const q = ($('#eQ').value || '').toUpperCase(), m = $('#eMine').checked, sec = D.season?.sectors || {};
      return rows.filter(r => (!q || r.ticker.includes(q) || (r.name || '').toUpperCase().includes(q) || (sec[r.ticker] || '').toUpperCase().includes(q)) && (!m || r.held || r.watched || r.signal_score != null)); };
    const shown = () => store.get('earnView', 'week') === 'week' ? list().filter(r => monday(r.date) === E.week) : list();
    const paint = () => { if(!$('#eBody')) return []; const wk = store.get('earnView', 'week') === 'week', l = shown(), all = list(); STATE.ctx = l.map(r => r.ticker);
      $('#eCt').textContent = `${l.length} report${l.length === 1 ? '' : 's'}${wk ? ' this week' : ''}`;
      $('#erW').innerHTML = wk ? segs('week', E.week, weeks.map(w => [w, `${w === now ? 'This week' : w === plus(now, 7) ? 'Next week' : day(w)} <small class="mutc">${all.filter(r => monday(r.date) === w).length}</small>`])) : '';
      $('#eBody').innerHTML = wk ? weekGrid(l) : table(l); mark(); return l; };
    const mark = () => $$('#eBody [data-e]').forEach(x => x.classList.toggle(x.tagName === 'TR' ? 'fl-on' : 'on', x.dataset.e === E.open));
    STATE.earnDraw = paint;
    const first = paint(); moves(first);
    if(!rows.length) $('#eBody').innerHTML = '<div class="note">No upcoming reports came back. Nasdaq (or Finnhub, if you added a key) may not be answering. Try again in a few minutes.</div>';
    V().onclick = null;
    $('#eBody').onclick = e => { const x = e.target.closest('[data-e]'); if(x){ E.open = x.dataset.e; mark(); dossier(); return; } const all = e.target.closest('[data-more]'); if(all){ store.set('earnView', 'list'); F.earnings(); } };
    $('.panel-h', V()).onclick = e => { const b = e.target.closest('[data-act="mode"]'); if(b){ store.set('earnView', b.dataset.v); $$('[data-act="mode"]').forEach(x => x.classList.toggle('on', x === b)); moves(paint()); } };
    $('#erW').onclick = e => { const b = e.target.closest('[data-v]'); if(b){ E.week = b.dataset.v; moves(paint()); } };
    $('#eQ').oninput = paint; $('#eMine').onchange = () => { store.set('earnMine', $('#eMine').checked); moves(paint()); };
    if(!E.open || !rows.some(r => r.ticker + '|' + r.date === E.open)){ const f = first.find(r => r.held) || first[0] || mine[0] || rows[0]; E.open = f ? f.ticker + '|' + f.date : null; }
    mark(); if(E.open) dossier(); else $('#erD').innerHTML = '';
    season(rows, mine);
  };
  function weekGrid(l){
    const w = S.earn.week, today = iso(new Date()), CAP = 14;
    return `<div class="fl-wk">${[0, 1, 2, 3, 4].map(i => { const d = plus(w, i), r = l.filter(x => x.date === d);
      const col = (k, lbl) => { const c = r.filter(x => k === 'x' ? x.when !== 'BMO' && x.when !== 'AMC' : x.when === k); if(k === 'x' && !c.length) return '';
        return `<div><div class="l">${lbl}</div>${c.slice(0, CAP).map(x => { const m = mv(x); return `<button class="fl-e ${x.held ? 'held' : x.watched ? 'watch' : ''}" data-e="${esc(x.ticker + '|' + x.date)}" title="${esc(x.name || x.ticker)}${x.held ? ' (you hold it)' : ''}"><b>${esc(x.ticker)}</b><small>${m?.implied_move_pct != null ? '±' + n1(m.implied_move_pct, '%') : m === undefined ? (budget > 0 || moving ? '…' : 'not priced') : 'no options'}</small></button>`; }).join('')}${c.length > CAP ? `<button class="sm ghost" data-more>+${c.length - CAP} more</button>` : ''}</div>`; };
      return `<div class="fl-d ${d === today ? 'today' : ''} ${d < today ? 'shut' : ''}"><h4>${new Date(d + 'T12:00:00').toLocaleDateString(undefined, {weekday: 'short', day: 'numeric'})}<small>${r.length || ''}</small></h4><div class="fl-hf">${col('BMO', T('bmo_amc', 'Before open'))}${col('AMC', T('bmo_amc', 'After close'))}</div>${r.some(x => x.when !== 'BMO' && x.when !== 'AMC') ? `<div class="fl-hf" style="grid-template-columns:1fr;border-top:1px solid var(--line)">${col('x', 'Time not given')}</div>` : ''}</div>`; }).join('')}</div>`; }
  function table(l){ const st = D.season?.streaks || {};
    return `<div class="scroll" style="max-height:620px"><table class="tight fl-c"><thead><tr><th>Date</th><th>${T('bmo_amc', 'When')}</th><th>Ticker</th><th>Company</th><th>${T('eps', 'EPS est.')}</th><th>${T('implied_move', 'Implied')}</th><th title="Average size of the last four or so moves, measured from the close before to the close after the report day">${T('typical_move', 'Typical')}</th><th>Impl vs typ</th><th>Beats</th></tr></thead><tbody>${l.slice(0, 400).map(r => { const s = st[r.ticker]; return `<tr class="click" data-e="${esc(r.ticker + '|' + r.date)}"><td>${esc(fmtDay(r.date))}</td><td class="mutc">${esc(r.when || '')}</td><td>${tkA(r.ticker)}${r.held ? '<span class="bdg held">held</span>' : ''}${r.watched ? '<span class="bdg watch">watch</span>' : ''}</td><td class="mutc" style="max-width:170px;overflow:hidden;text-overflow:ellipsis">${esc(r.name || '')}</td><td class="num">${esc(r.eps_est ?? '—')}</td>${moveCells(mv(r))}<td class="num">${s?.n ? `${s.beats} of ${s.beats + s.misses}` : '—'}</td></tr>`; }).join('') || '<tr><td colspan="9" class="empty">No reports found. Untick “Only mine or scored” to see everything.</td></tr>'}</tbody></table></div>`; }
  function moveCells(m){
    if(m === undefined) return `<td class="mutc">${budget > 0 || moving ? '<span class="loader sm"></span>' : '<span title="Not looked up yet">·</span>'}</td><td></td><td></td>`;
    if(!m || m.implied_move_pct == null && m.avg_abs_move == null) return '<td class="mutc">—</td><td class="mutc">—</td><td></td>';
    const r = m.ratio, tag = r == null ? '' : r >= 1.2 ? `<span class="chip amb">${r}× rich</span>` : r <= 0.8 ? `<span class="chip pos">${r}× cheap</span>` : `<span class="chip">${r}×</span>`;
    return `<td class="num">${m.implied_move_pct != null ? '±' + m.implied_move_pct.toFixed(1) + '%' : '—'}</td><td class="num" title="${esc((m.history || []).map(h => `${fmtDay(h.date)}: ${pct1(h.move_pct)}`).join('\n'))}">${m.avg_abs_move != null ? '±' + m.avg_abs_move.toFixed(1) + '%' : '—'}</td><td>${tag}</td>`;
  }
  let moving = false, budget = 60;
  // 30 at a time, biggest names first. Each one costs a couple of option-chain
  // requests, so after 60 the rest wait for a click.
  async function moves(list){
    if(moving) return; const todo = list.filter(r => mv(r) === undefined), out = $('#eMovesNote');
    if(todo.length && budget <= 0){ if(out){ out.innerHTML = `<button class="sm ghost">Price ${Math.min(60, todo.length)} more</button>`; out.firstChild.onclick = () => { budget = 60; moves(STATE.earnDraw()); }; } return; }
    const want = todo.sort((a, b) => (b.held + b.watched) - (a.held + a.watched) || (b.market_cap || 0) - (a.market_cap || 0)).slice(0, 30); if(!want.length) return;
    budget -= want.length;
    moving = true; const note = $('#eMovesNote'); if(note) note.innerHTML = `<span class="loader sm"></span> pricing options for ${want.length} reports…`;
    try{ const d = await post('/api/earnings/moves', {rows: want.map(r => ({ticker: r.ticker, date: r.date, when: r.when}))}); for(const m of d.moves || []) STATE.moves[m.ticker + '|' + m.date] = m; }catch{ /* shown as “—” below */ }
    for(const r of want) if(mv(r) === undefined) STATE.moves[r.ticker + '|' + r.date] = null;
    moving = false; if($('#eMovesNote')) $('#eMovesNote').textContent = '';
    if(STATE.view === 'earnings' && $('#eBody') && STATE.earnDraw){ const left = STATE.earnDraw(); moves(left); }
  }
  async function season(rows, mine){
    const box = $('#erS'), top = d => { const wk = monday(iso(new Date())), dr = d?.drift_all;
      box.innerHTML = stat('Reports ahead', rows.length, '', `${rows.filter(r => monday(r.date) === wk).length} still to come this week`) + stat('Yours or scored', mine.length, '', `${rows.filter(r => r.held).length} held, ${rows.filter(r => r.watched).length} watched`)
        + stat('Season so far', d ? d.n : '…', '', d ? 'reports with a saved implied move' : '') + stat(T('implied_move', 'Moved more than implied'), d?.moved_more_pct != null ? Math.round(d.moved_more_pct) + '%' : '—', '', d?.n ? `about 4 in 10 is fair pricing, n=${d.n}` : 'fills in as reports pass')
        + stat('Actual ÷ implied', d?.avg_ratio != null ? d.avg_ratio + '×' : '—', '', 'average size of the real move') + stat(T('earn_drift', 'Drift after reports'), dr?.drift_n >= (d?.min_drift || 10) ? pct1(dr.drift_avg) : '—', '', dr?.drift_n ? `5 days, in the reaction's direction, n=${dr.drift_n}` : 'not enough history'); };
    top(D.season); let d; try{ d = D.season = await rawApi('/api/flow/earnings'); }catch{ if($('#erSe')) $('#erSe').innerHTML = '<div class="panel"><div class="note">The season summary couldn\'t load.</div></div>'; return; }
    if(!box.isConnected) return; top(d); STATE.earnDraw?.();
    $('#erSe').innerHTML = `<div class="fl-2w"><div class="panel">${ph('target', `Implied vs actual ${Q('implied_move')}`, d.n ? `${d.up} rose, ${d.n - d.up} fell` : '', demoChip(d.demo))}${d.n ? `<div style="display:grid;grid-template-columns:minmax(0,1.1fr) minmax(0,1fr)"><div class="fl-ch"><div id="erX"></div></div><div class="scroll" style="max-height:310px"><table class="tight"><thead><tr><th>Ticker</th><th>Date</th><th>Implied</th><th>Actual</th><th></th></tr></thead><tbody>${d.settled.map(r => `<tr class="click" ${oc(r.ticker)}><td class="tk">${esc(r.ticker)}</td><td class="mutc">${day(r.report_date)}</td><td class="num">±${n1(r.implied_pct, '%')}</td><td class="num ${cls(r.actual_pct)}">${pct1(r.actual_pct)}</td><td>${r.beat_implied ? '<span class="chip amb">bigger</span>' : '<span class="chip">within</span>'}</td></tr>`).join('')}</tbody></table></div></div>` : `<div class="pad mutc">Every implied move the app looks up is saved, then checked against the real move after the report. This fills in as reports pass. ${T('iv_crush', 'Why it matters')}</div>`}</div>
      <div class="panel">${ph('trend', `What happens after the reaction ${Q('earn_drift')}`)}<div class="scroll"><table class="tight"><thead><tr><th>Result</th><th>Reports</th><th>Reaction</th><th title="Average return minus SPY over the next 5 sessions, ± one standard error">Next 5 days vs SPY</th></tr></thead><tbody>${d.drift.map(r => `<tr><td>${esc(r.label)}</td><td class="num">${r.n}</td><td class="num ${cls(r.move)}">${pct1(r.move)}</td><td class="num">${r.enough ? `<b class="${Math.abs(r.drift) > 2 * r.se ? cls(r.drift) : ''}">${pct1(r.drift)}</b> <small class="mutc">± ${n1(r.se)}, n=${r.drift_n}</small>` : `<span class="mutc">not enough data (n=${r.drift_n})</span>`}</td></tr>`).join('')}</tbody></table></div>
        <div class="pad fl-p" style="padding-top:4px">Pools ${d.reports} past reports from ${d.covered} of ${d.pool} names you follow or that report soon.${d.covered < d.pool ? ' More load each time you visit.' : ''} An average within two standard errors of zero (uncoloured) could easily be chance. ${d.demo ? 'Demo history is invented.' : ''}</div></div></div>`;
    if(d.n) SFViz.scatter($('#erX'), {height: 260, xLabel: 'Implied move', yLabel: 'Actual size', fmtX: v => n1(v, '%'), fmtY: v => Math.round(v) + '%', x0: undefined, points: d.settled.map(r => ({x: r.implied_pct, y: Math.abs(r.actual_pct), label: r.ticker, color: r.beat_implied ? SFViz.PAL[2] : SFViz.PAL[0], tip: `<b>${esc(r.ticker)}</b><div>Implied ±${n1(r.implied_pct, '%')}</div><div>Actual ${pct1(r.actual_pct)}</div>`}))});
  }
  let dsSeq = 0;
  async function dossier(){
    const el = $('#erD'), my = ++dsSeq; if(!el) return; const [tk, date] = S.earn.open.split('|'), r = (D.cal?.earnings || []).find(x => x.ticker === tk && x.date === date) || {};
    el.innerHTML = `<div class="panel">${spin(`measuring ${tk}'s past reports…`)}</div>`;
    let d; try{ d = await rawApi(`/api/flow/earnings/${encodeURIComponent(tk)}?date=${encodeURIComponent(date)}&when=${encodeURIComponent(r.when || '')}`); }catch(e){ if(my === dsSeq && el.isConnected) el.innerHTML = `<div class="panel">${fail(`Couldn't load ${tk}`, e)}</div>`; return; }
    if(my !== dsSeq || !el.isConnected) return;
    el.innerHTML = `<div class="panel">${ph('target', `${esc(tk)} earnings record`, `${esc(r.name || '')}${r.name ? ' · ' : ''}${esc(fmtDay(date))} ${esc(d.when)}`, demoChip(d.demo) + `<button class="sm" data-lab>${ic('flask', 12)} Options</button><button class="sm" ${oc(tk)}>${ic('right', 12)} Ticker</button>`)}<div class="pad">${dossierHtml(d)}</div>${d.sector ? `<div class="pad"><div class="mutc" style="font-size:12px;margin-bottom:6px">Also reporting that week in ${esc(d.sector)}</div>${d.peers.length ? `<div class="chips">${d.peers.map(p => `<button class="sm ghost" data-p="${esc(p.ticker + '|' + p.date)}" title="${esc(p.name || '')}">${esc(p.ticker)} <small class="mutc">${day(p.date)} ${esc(p.when || '')}</small></button>`).join('')}</div>` : '<span class="mutc" style="font-size:12.5px">Nobody else in the calendar.</span>'}</div>` : ''}</div>`;
    $('#erH').innerHTML = d.history.length ? `<div class="panel">${ph('clock', `${esc(tk)} report by report`, 'every past report that could be measured', demoChip(d.demo))}<div class="scroll" style="max-height:520px">${histTable(d)}</div></div>` : '';
    reactChart($('.erC', el), d.history);
    el.onclick = e => { if(e.target.closest('[data-lab]')) return F.openLab(tk); const p = e.target.closest('[data-p]'); if(p){ S.earn.open = p.dataset.p; $$('#eBody [data-e]').forEach(x => x.classList.toggle(x.tagName === 'TR' ? 'fl-on' : 'on', x.dataset.e === S.earn.open)); dossier(); } };
  }
  function dossierHtml(d){
    const s = d.summary, i = d.implied, v = d.vs_implied, x = d.exposure;
    if(!s.n && !i) return `<div class="note" style="padding:10px">${esc(d.note)}</div>`;
    const ratio = i && s.n ? i.implied_move_pct / s.avg_abs : null;
    return `${x ? `<div class="warnbox" style="margin-bottom:10px">You hold ${num(x.shares)} shares worth ${money(x.value)}.${x.implied_usd ? ` A move of the implied size is about <b>±${money(x.implied_usd)}</b>.` : ''}${x.worst_usd != null ? ` ${x.worst_usd < 0 ? `A repeat of its worst reaction (${pct1(s.worst)}) would be <b>${money(x.worst_usd)}</b>.` : ''}` : ''}</div>` : ''}
      <div class="fl-k" style="grid-template-columns:repeat(3,minmax(0,1fr))">${kv(T('implied_move', 'Implied move'), i ? '±' + n1(i.implied_move_pct, '%') : '—', '', i ? `by ${day(i.expiry)} expiry` : 'no option quotes')}
      ${kv(T('typical_move', 'Average reaction'), s.n ? '±' + n1(s.avg_abs, '%') : '—', '', s.n ? `${s.n} reports${ratio ? `, implied is ${ratio.toFixed(1)}× that` : ''}` : 'no history')}
      ${s.n ? kv('Rose after', `${s.up} of ${s.n}`, '', `best ${pct1(s.best)}, worst ${pct1(s.worst)}`) + kv('EPS beats', s.beats + s.misses ? `${s.beats} of ${s.beats + s.misses}` : '—', '', s.streak ? Math.abs(s.streak) === 1 ? `last one was a ${s.streak > 0 ? 'beat' : 'miss'}` : `${Math.abs(s.streak)} ${s.streak > 0 ? 'beats' : 'misses'} in a row` : 'no streak')
        + kv('Beat but fell', s.beats ? `${s.beat_fell} of ${s.beats}` : '—', s.beats && s.beat_fell / s.beats >= .5 ? 'amb' : '', s.misses ? `missed but rose ${s.miss_rose} of ${s.misses}` : 'no misses on record')
        + kv('Stayed in range', v.n ? `${v.inside} of ${v.n}` : '—', '', v.n ? `avg implied ±${n1(v.avg_implied)}, actual ±${n1(v.avg_actual)}` : 'needs saved implied moves')
        + kv(T('earnings_gap', 'Gap held'), s.gap_n ? `${s.gap_held} of ${s.gap_n}` : '—', '', 'closed beyond the opening gap')
        + kv(T('earn_drift', '5-day drift'), s.drift_n ? `${s.drift_same} of ${s.drift_n}` : '—', '', s.drift_n ? `kept going vs SPY, avg ${pct1(s.drift_avg)}` : '')
        + kv('Run-up, 10 days', pct1(d.runup_now), cls(d.runup_now), s.runup != null ? `usually ${pct1(s.runup)} before a report` : '') : ''}</div>
      ${s.n ? `<div class="t" style="font-size:13px;font-weight:600;margin:14px 0 4px">Past reactions <span class="mutc" style="font-weight:400;font-size:12px">bar: close to close, tick: opening gap, shaded: implied range, dot: EPS beat or miss</span></div><div class="erC"></div>` : `<div class="note" style="padding:12px">${esc(d.note)}</div>`}
      ${s.n && s.n < 8 ? `<p class="fl-p">Only ${s.n} past reports could be measured, so these counts can swing a lot with one more.</p>` : ''}`;
  }
  const histTable = d => `<table class="tight fl-c"><thead><tr><th>Report</th><th>EPS</th><th>Surprise</th><th title="The 10 sessions before the report">Run-up</th><th>Gap</th><th>Day</th><th>Implied</th><th title="5 sessions after the reaction day, minus SPY">+5d vs SPY</th><th title="20 sessions after the reaction day, minus SPY">+20d vs SPY</th></tr></thead><tbody>${d.history.map(h => `<tr><td>${dayY(h.date)} <small class="mutc" title="${h.timing_assumed ? "Timing assumed from this quarter's" : ''}">${esc(h.when || '2-day')}${h.timing_assumed ? '*' : ''}</small></td><td class="num">${h.eps ?? '—'} <small class="mutc">vs ${h.eps_est ?? '—'}</small></td><td class="num ${cls(h.surprise_pct)}">${pct1(h.surprise_pct)}</td><td class="num ${cls(h.runup10)}">${pct1(h.runup10)}</td><td class="num ${cls(h.gap)}">${pct1(h.gap)}</td><td class="num ${cls(h.move)}"><b>${pct1(h.move)}</b></td><td class="num mutc">${h.implied ? '±' + n1(h.implied, '%') : '—'}</td><td class="num ${cls(h.drift5_x)}">${pct1(h.drift5_x)}</td><td class="num ${cls(h.drift20_x)}">${pct1(h.drift20_x)}</td></tr>`).join('')}</tbody></table>`;
  function reactChart(el, hist){
    if(!el || !hist.length) return; const h = [...hist].reverse(), mx = Math.max(...h.flatMap(x => [Math.abs(x.move), Math.abs(x.gap || 0), x.implied || 0])) * 1.08 || 1;
    draw(el, W => { const H = 190, B = 30, mid = (H - B) / 2, bw = W / h.length, Y = v => mid - v / mx * (mid - 4);
      return `<svg class="fl-svg" width="${W}" height="${H}" role="img" aria-label="Past earnings reactions"><line class="gl" x1="0" x2="${W}" y1="${mid}" y2="${mid}"/>${h.map((x, i) => { const c = (i + .5) * bw, w = Math.min(34, bw * .52); return `<g><title>${esc(`${dayY(x.date)}: gap ${pct1(x.gap)}, day ${pct1(x.move)}${x.implied ? `, implied ±${n1(x.implied, '%')}` : ''}, EPS ${pct1(x.surprise_pct)} vs estimate`)}</title><rect x="${i * bw}" y="0" width="${bw}" height="${H}" fill="transparent"/>${x.implied ? `<rect x="${c - bw * .42}" y="${Y(x.implied)}" width="${bw * .84}" height="${Y(-x.implied) - Y(x.implied)}" rx="4" fill="var(--s3)"/>` : ''}<rect x="${c - w / 2}" y="${Math.min(mid, Y(x.move))}" width="${w}" height="${Math.max(1.5, Math.abs(Y(x.move) - mid))}" rx="3" fill="var(--${x.move >= 0 ? 'gain' : 'loss'})"/>${x.gap != null ? `<line x1="${c - w / 2 - 4}" x2="${c + w / 2 + 4}" y1="${Y(x.gap)}" y2="${Y(x.gap)}" stroke="var(--txt)" stroke-width="2"/>` : ''}
        ${x.surprise_pct != null ? `<circle cx="${c}" cy="${H - B + 6}" r="3.5" fill="var(--${x.surprise_pct >= 0 ? 'gain' : 'loss'})"/>` : ''}<text x="${c}" y="${H - 4}" text-anchor="middle">${new Date(x.date + 'T12:00:00').toLocaleDateString(undefined, bw > 48 ? {month: 'short', year: '2-digit'} : {month: 'short'})}</text></g>`; }).join('')}</svg>`; });
  }

  // ================================================================ drawer ===
  // three extra sections, fetched only when scrolled into view
  SF.drawer.push((tk, data, body) => {
    const box = (name, icon, title, right) => { const el = document.createElement('section'); el.className = 'dsec fl-dr'; el.dataset.title = name; el.innerHTML = `<h4>${ic(icon, 14)} ${title}<span class="spacer"></span>${right}</h4><div class="bd"><span class="mutc">loads as you scroll here…</span></div>`; body.appendChild(el); return el; };
    const lazy = (el, fn) => { const io = new IntersectionObserver(es => { if(!es.some(e => e.isIntersecting)) return; io.disconnect(); const b = $('.bd', el); b.innerHTML = '<span class="loader sm"></span> loading…';
      fn(b).catch(e => { if(b.isConnected) b.innerHTML = `<span class="mutc">Couldn't load this: ${esc(e.message)}</span>`; }); }, {root: null, rootMargin: '120px'}); io.observe(el); };
    lazy(box('Options lab', 'flask', `${T('expected_move', 'Options lab')}`, `<button class="sm" onclick='SFFlow.openLab(${esc(JSON.stringify(tk))})'>Open the lab</button>`), async b => { const d = await chain(tk); if(!b.isConnected) return; if(!d.available){ b.innerHTML = `<span class="mutc">${esc(d.note)}</span>`; return; } const x = d.selected;
      b.innerHTML = `<div class="fl-k">${kv(T('expected_move', `By ${day(x.expiry)}`), x.move_pct != null ? '±' + n1(x.move_pct, '%') : '—', '', x.straddle ? `${money(d.spot - x.straddle)} to ${money(d.spot + x.straddle)}` : '')}${kv(T('iv', 'IV, 30 day'), n1(d.iv30, '%'), '', `realised ${n1(d.hv30, '%')}`)}${kv(T('iv_hv', 'IV ÷ realised'), d.iv_hv != null ? n2(d.iv_hv) + '×' : '—')}${kv(T('put_call', 'Put/call, held'), n2(x.pc_oi), '', 'open interest')}${kv(T('put_call', 'Put/call, today'), n2(x.pc_vol), '', `${big(x.put_vol)} puts, ${big(x.call_vol)} calls`)}${kv(T('max_pain', 'Max pain'), x.max_pain != null ? money(x.max_pain) : '—')}${kv(T('oi_wall', 'Walls'), `${x.put_wall ?? '—'} / ${x.call_wall ?? '—'}`, '', 'puts below, calls above')}</div>${d.unusual.length ? `<div class="mutc" style="margin:10px 0 2px">${T('unusual_options', 'Unusual activity')}: volume at least 3× open interest</div><table class="tight"><tbody>${d.unusual.slice(0, 4).map(u => `<tr><td><b class="${u.side === 'call' ? 'pos' : 'neg'}">${money(u.strike)} ${u.side}</b> <small class="mutc">${day(u.expiry)}</small></td><td class="num">${big(u.volume)} traded</td><td class="num">${u.vol_oi}×</td><td class="num">${usd(u.premium)}</td></tr>`).join('')}</tbody></table>` : ''}<div class="drT" style="margin-top:10px"></div>`;
      SFViz.line($('.drT', b), {height: 120, xType: 'num', legend: false, fmtX: v => Math.round(v) + 'd', fmtY: v => Math.round(v) + '%', series: [{name: 'IV', pts: d.expiries.map(v => [v.days, v.atm_iv])}], hlines: d.hv30 ? [{y: d.hv30, label: 'realised'}] : []}); });
    lazy(box('Insider record', 'user', T('conviction', 'Insider record'), `<button class="sm" onclick='SFFlow.openInsider(${esc(JSON.stringify(tk))})'>Full record</button>`), async b => { const d = await rawApi('/api/flow/insiders/' + encodeURIComponent(tk)); if(!b.isConnected) return; if(!d.n){ b.innerHTML = `<span class="mutc">${esc(d.note || 'No open-market insider trades on file.')}</span>`; return; }
      b.innerHTML = `<div class="fl-k">${kv(T('conviction', 'Conviction'), d.conviction != null ? sgn(d.conviction, 0) : '—', cls(d.conviction), 'last 90 days')}${kv('Buying / selling', `${d.buyers} / ${d.sellers}`, '', 'people, 90 days')}${kv('Net, 1 year', d.net365 ? usdS(d.net365) : '—', cls(d.net365))}${kv(T('insider_cluster', 'Cluster'), d.cluster ? d.cluster.n + ' buyers' : 'none', d.cluster ? 'pos' : '')}</div><div class="drP" style="margin-top:10px"></div>`; marks($('.drP', b), d.closes, d.events); });
    lazy(box('Earnings record', 'target', T('typical_move', 'Earnings record'), ''), async b => { const d = await rawApi('/api/flow/earnings/' + encodeURIComponent(tk)); if(!b.isConnected) return; b.innerHTML = dossierHtml(d); reactChart($('.erC', b), d.history); });
  });
  SF.cmds.push({label: 'Options lab', icon: 'flask', hint: 'action', run: () => jump('options')}, {label: 'Insider records', icon: 'user', hint: 'action', run: () => jump('insiders')},
    {label: 'Congress records', icon: 'smart', hint: 'action', run: () => jump('congress')}, {label: 'Confluence board', icon: 'layers', hint: 'action', run: () => jump('overview')});

  // ================================================================= learn ===
  const LAB = ['smart', 'Smart money → Options lab'], INS = ['smart', 'Smart money → Insiders'], CON = ['smart', 'Smart money → Congress'], ERN = ['earnings', 'Earnings'];
  SF.terms.push(
{id: 'confluence', term: 'Confluence', cat: 'smart', short: 'Several unrelated groups leaning the same way on one stock.', body: 'The board looks at insiders, Congress, options traders and analysts separately. A channel votes only when it leans at least 0.15 on a −1 to +1 scale. Two or more votes the same way with none against counts as agreement; votes in both directions count as a conflict.', why: 'One signal is easy to explain away. Four groups with different information rarely line up by accident.', watch: 'The channels aren\'t fully independent: everyone reads the same news. Agreement also says nothing about timing.', where: ['smart', 'Smart money → Confluence'], related: ['smart_money', 'insider', 'congress']},
{id: 'expected_move', term: 'Expected move', cat: 'options', short: 'How far option prices suggest the stock might travel by a given date, up or down.', body: 'Add the price of the call and the put nearest the current price (a straddle) and divide by the stock price. A $10 straddle on a $200 stock is ±5%. That\'s close to the average size of move being priced in; one standard deviation is about 1.25 times as large.', why: 'It turns a wall of option quotes into one number you can compare with what the stock usually does.', watch: 'It has no direction, and the stock finishes outside it a good share of the time. Before earnings it includes a one-day jump.', where: LAB, related: ['implied_move', 'iv', 'atm']},
{id: 'realised_vol', term: 'Realised volatility', cat: 'options', short: 'How much the stock has actually been moving, as a yearly percentage.', body: 'Take the last 30 daily returns, measure how spread out they are, and scale to a year. 32% a year works out to about 2% on a typical day.', why: 'It\'s the yardstick for implied volatility, which is a forecast rather than a measurement.', watch: 'One big gap stays in the 30-day window for 30 trading days, then drops out all at once.', where: LAB, related: ['iv', 'iv_hv', 'atr']},
{id: 'iv_hv', term: 'IV ÷ realised volatility', cat: 'options', short: 'Are options pricing more movement than the stock has been making? Above 1 means yes.', body: 'IV of 45% on a stock that\'s been moving at 30% gives 1.5×. Options usually sit a little above 1, because sellers want paying for the risk.', why: 'A quick check on whether option prices are high or low for this particular stock.', watch: 'High doesn\'t mean overpriced. There\'s often a reason, such as earnings next week.', where: LAB, related: ['iv', 'realised_vol', 'iv_rank']},
{id: 'iv_rank', term: 'IV rank', cat: 'options', short: 'Where today\'s IV sits between its lowest and highest recorded values, 0 to 100.', body: 'If IV has ranged from 30% to 80% and is 40% now, the rank is 20. The percentile is a slightly different question: the share of days that were lower than today.', why: '50% IV is calm for one stock and panic for another. Rank compares a stock with itself.', watch: 'Free data has no IV history, so the app records one reading a day. Until there\'s about a year of them the range is incomplete and the rank can jump.', where: LAB, related: ['iv', 'iv_hv']},
{id: 'term_structure', term: 'Volatility term structure', cat: 'options', short: 'IV for each expiry date, near to far.', body: 'Usually it slopes gently upward. When near dates are higher, traders expect trouble soon. <b>Window IV</b> isolates the days between two expiries, so a single high window shows where a known event sits.', why: 'You can see how much of an option\'s price is about one date on the calendar.', watch: 'Very short expiries are noisy: a few cents of bid-ask spread changes their IV a lot.', where: LAB, related: ['iv', 'iv_crush', 'expected_move']},
{id: 'vol_smile', term: 'Volatility skew and smile', cat: 'options', short: 'Options at different strikes carry different IV. Puts below the price usually cost more.', body: 'The <b>25Δ skew</b> is the IV of a put with a delta of about −0.25 minus that of a call with +0.25. Positive means downside protection costs extra, which is normal for most stocks. Negative means traders are paying up for upside, common in meme stocks.', why: 'It shows which direction people are willing to overpay for.', watch: 'Skew is mostly habit and hedging demand. A normal positive skew isn\'t a bearish forecast.', where: LAB, related: ['iv', 'delta', 'strike']},
{id: 'put_call', term: 'Put/call ratio', cat: 'options', short: 'Puts divided by calls. Above 1 means more puts.', body: 'By <b>open interest</b> it describes positions people hold; by <b>volume</b>, what traded today. This page divides puts by calls. The older C/P number elsewhere in the app is the other way up.', why: 'A shift from a stock\'s own normal level can show changing mood.', watch: 'A put can be bought as a bet, bought as insurance, or sold by someone bullish. The ratio can\'t tell which.', where: LAB, related: ['cp_ratio', 'open_interest', 'flow_skew']},
{id: 'max_pain', term: 'Max pain', cat: 'options', short: 'The closing price at which all open options would pay out the least in total.', body: 'For every possible closing price, add up what every open call and put would be worth. The strike with the smallest total is max pain.', why: 'It\'s widely watched near monthly expiries, so it helps to know what people mean by it.', watch: 'The evidence that prices get pulled there is thin. Treat it as trivia unless the stock is already close on expiry day.', where: LAB, related: ['open_interest', 'oi_wall', 'expiry']},
{id: 'oi_wall', term: 'Open interest walls', cat: 'options', short: 'The strikes with the most open calls above the price and the most open puts below it.', body: 'Big piles of contracts gather at round numbers. Hedging around them can slow a move or, once passed, speed it up.', why: 'They mark prices a lot of people are watching.', watch: 'Open interest is from last night and doesn\'t say who is long or short. Walls get walked through all the time.', where: LAB, related: ['open_interest', 'max_pain', 'gamma_exposure']},
{id: 'delta', term: 'Delta (Δ)', cat: 'options', short: 'How much an option\'s price changes when the stock moves $1.', body: 'A 0.40 delta call gains about $0.40 a share, $40 a contract, for a $1 rise. Puts have negative delta. For a whole position, delta reads as "behaves like this many shares".', why: 'It tells you your real exposure to the stock, whatever the position looks like.', watch: 'Delta changes as the stock moves; that change is gamma. It\'s also only roughly the chance of finishing in the money.', where: LAB, related: ['gamma', 'theta', 'strike']},
{id: 'gamma', term: 'Gamma', cat: 'options', short: 'How fast delta itself changes when the stock moves.', body: 'Gamma is highest for options near the current price with little time left. That\'s why a cheap option can double, or vanish, on expiry day.', why: 'It explains why option gains and losses speed up.', watch: 'If you\'re short options, gamma works against you in both directions.', where: LAB, related: ['delta', 'gamma_exposure']},
{id: 'theta', term: 'Theta (Θ)', cat: 'options', short: 'What an option loses each day just from time passing.', body: 'A theta of −0.08 costs a buyer about $8 per contract per day if nothing else changes. The seller collects it. The loss speeds up in the last few weeks.', why: 'Being right about direction but late can still lose money. Theta is why.', watch: 'It\'s an instant rate, not a constant: today\'s theta isn\'t next week\'s.', where: LAB, related: ['vega', 'premium', 'expiry']},
{id: 'vega', term: 'Vega', cat: 'options', short: 'How much an option\'s price changes when IV moves one point.', body: 'Vega of $12 means the position gains about $12 if IV goes from 40% to 41%. Longer-dated options have more of it.', why: 'It shows how exposed you are to IV falling after an event, even if the stock does what you hoped.', watch: 'Try the volatility slider in the payoff tool to see the effect before earnings.', where: LAB, related: ['iv', 'iv_crush']},
{id: 'gamma_exposure', term: 'Dealer gamma (GEX)', cat: 'options', short: 'A guess at how much stock option dealers must trade to stay hedged as the price moves.', body: 'Dealers who are net long gamma sell rallies and buy dips, which calms prices. Net short, they chase the move. The estimate adds up gamma × open interest, <b>assuming</b> dealers bought every call and sold every put.', why: 'It\'s quoted constantly, so it\'s useful to see how it\'s built and what it takes for granted.', watch: 'That assumption is often wrong for single stocks, where people buy plenty of calls. The real positions aren\'t public. Don\'t rely on the sign.', where: LAB, related: ['gamma', 'oi_wall']},
{id: 'payoff', term: 'Payoff diagram', cat: 'options', short: 'Profit or loss of a position at every possible stock price.', body: 'The solid line is the result at expiry, which is fixed by the strikes and what you paid. The dashed line is a model of its value on an earlier day, which depends on volatility. Losses on uncovered short calls have no limit.', why: 'You can see the worst case before thinking about the best one.', watch: 'It assumes you hold to expiry and ignores commissions, early assignment and wide bid-ask spreads.', where: LAB, related: ['breakeven', 'prob_profit', 'assignment']},
{id: 'breakeven', term: 'Breakeven', cat: 'options', short: 'The stock price at expiry where the position neither makes nor loses money.', body: 'For a long call it\'s the strike plus what you paid: a $100 call bought for $4 breaks even at $104.', why: 'It turns "I think it\'ll go up" into "it needs to be above this by that date".', watch: 'Before expiry you can be in profit below it, or at a loss above it, because time value remains.', where: LAB, related: ['payoff', 'strike', 'premium']},
{id: 'prob_profit', term: 'Chance of profit', cat: 'options', short: 'A model\'s estimate of how often the position would end above zero at expiry.', body: 'It assumes returns follow a bell curve with the width implied by option prices and no trend beyond interest. The second figure uses realised volatility instead.', why: 'It exposes the trade-off: positions with a high chance of profit usually risk a lot to make a little.', watch: 'Real markets jump. A high percentage isn\'t a good trade by itself, since rare losses can outweigh many small wins.', where: LAB, related: ['payoff', 'iv', 'expected_move']},
{id: 'assignment', term: 'Exercise and assignment', cat: 'options', short: 'The buyer uses the option; a seller is picked to deliver.', body: 'US stock options can be exercised on any day. If you\'re short, you can be assigned and end up buying or delivering 100 shares per contract. Options at least $0.01 in the money at expiry are normally exercised automatically.', why: 'Spreads look tidy on a chart, but assignment on one leg can leave you with a large share position.', watch: 'The day before the ex-dividend date is when short in-the-money calls are most often assigned.', where: LAB, related: ['payoff', 'option', 'expiry']},
{id: 'conviction', term: 'Insider conviction', cat: 'smart', short: 'How meaningful an insider\'s trade looks, from −100 to +100.', body: 'A buy averages four things, using those that are known: the person\'s role, the dollar size, how much it changed their stake, and how it compares with their own other trades. Sells score negative at 35% weight, and less if pre-planned or tied to an option exercise. A company\'s score adds up 90 days of trades, with recent ones counting more, plus a bonus for a cluster.', why: 'A CEO doubling a stake with cash tells you more than a director\'s routine sale.', watch: 'The weights are judgement, not something fitted to data. Insiders are often early, and sometimes wrong.', where: INS, related: ['insider', 'form4', 'insider_cluster', 'plan_10b5_1']},
{id: 'insider_cluster', term: 'Insider cluster', cat: 'smart', short: 'Two or more insiders of one company buying within 30 days.', body: 'Each person counts once, however many orders they place. Only open-market purchases count, not grants or exercises.', why: 'Several people reaching for their own money at once is harder to dismiss than one.', watch: 'Boards sometimes buy together after a bad drop to signal confidence, or to meet ownership rules.', where: INS, related: ['insider', 'conviction', 'form4']},
{id: 'plan_10b5_1', term: '10b5-1 plan', cat: 'smart', short: 'A schedule for selling shares, set up in advance.', body: 'Executives set dates or prices ahead of time so that they can\'t be accused of trading on inside news. Since 2023 the Form 4 has a checkbox for it.', why: 'A planned sale says little about what the person thinks today, so it\'s discounted here.', watch: 'It\'s marked only when the filing says so. Older filings without the checkbox show nothing either way.', where: INS, related: ['form4', 'conviction']},
{id: 'track_record', term: 'Track record (3 months after)', cat: 'smart', short: 'How someone\'s past buys did against SPY in the three months after they became public.', body: 'Entry is the first close after the disclosure date, and only trades with the full three months behind them count. The figure shown is the median, with the number of trades (n).', why: 'It answers the practical question: what if you had copied it once you could?', watch: 'Under five trades it\'s an anecdote, and it\'s greyed out. With enough people on a list, a few will look brilliant by luck.', where: INS, related: ['excess_return', 'win_rate', 'disclosure_lag']},
{id: 'disclosure_lag', term: 'Disclosure lag', cat: 'smart', short: 'Days between a trade and the public finding out.', body: 'Company insiders get two business days. Members of Congress get up to 45 days, and some file later than that. Returns are shown from both dates.', why: 'The gain between the trade and the disclosure was never available to you.', watch: 'Some feeds give only one of the two dates. Then no lag is shown.', where: CON, related: ['congress', 'form4', 'track_record']},
{id: 'earn_drift', term: 'Post-earnings drift', cat: 'earn', short: 'The tendency for a stock to keep moving the same way in the days after its report.', body: 'Drift is measured over the five sessions after the reaction day, minus SPY. "Kept going" means the follow-up had the same sign as the reaction.', why: 'Decades of research found it, though it has shrunk, especially in large companies.', watch: 'Check the sample size and the ± figure. An average smaller than twice its standard error could be chance.', where: ERN, related: ['eps', 'excess_return', 'earnings_gap']},
{id: 'earnings_gap', term: 'Earnings gap', cat: 'earn', short: 'The jump between the last close before a report and the first open after it.', body: 'Results come out while the market is closed, so the first trade can be far from the last. "Gap held" counts reports where the day closed at least as far as it opened, in the same direction.', why: 'A stop-loss can\'t protect you from a gap: it fills at the open, wherever that is.', watch: 'It needs to know if the report came before the open or after the close. When that\'s unknown, a wider two-day move is shown.', where: ERN, related: ['gap', 'implied_move', 'stop_loss']}
  );
})();
