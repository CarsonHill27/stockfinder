// edge module: the Edge lab pane on Performance (do the signals work, where and
// when?) and the trade lab panes on Journal (how do you trade?). Panes load when
// opened; what's selected lives in EL / TL because pages redraw on fresh data.
'use strict';
const SFEdge = (() => {
const EL = {h: '10', group: 'buy', target: '0', f: {q: '', rating: '', res: '', sector: '', trend: ''}, sort: 'called_at', dir: -1, more: 1, rule: {hold: 10, kind: 'pct', stop: 8, target: 0}, d: {}};
const p2 = v => v == null ? '—' : sgn(v, 2) + '%', p1 = v => v == null ? '—' : sgn(v, 1) + '%';
const rng = c => c && c.lo != null ? `${sgn(c.lo, 1)} to ${sgn(c.hi, 1)}%` : '<span class="dimc" title="Too few separate weeks for a range">no range yet</span>';
const wait = t => `<div class="note"><span class="loader"></span> ${t}</div>`;
const segs = (k, opts, on) => `<div class="segs sm" data-set="${k}">${opts.map(([v, l]) => `<button class="seg ${String(on) === String(v) ? 'on' : ''}" data-v="${esc(v)}">${esc(l)}</button>`).join('')}</div>`;
const tick = d => new Date(d.length === 10 ? d + 'T12:00:00' : d).toLocaleDateString(undefined, {month: 'short', day: 'numeric'});
const few = (have, need, what = 'calls') => `<div class="note">Not enough data: ${have} of the ${need} ${what} this needs.</div>`;

// Heavy analyses answer {building:true} while they run, so ask again until they're done.
// What was drawn last time goes up first, so a page refresh doesn't blank the pane.
async function part(name, el, draw){
  const had = EL.d[name]; if(had) draw(el, had);
  for(let i = 0; i < 40; i++){
    let d; try{ d = await rawApi('/api/edge/' + name); }catch(e){ if(el.isConnected && !had) el.innerHTML = `<div class="note">Couldn't load this: ${esc(e.message)}</div>`; return; }
    if(!el.isConnected) return;
    if(!d.building){ EL.d[name] = d; if(!had || JSON.stringify(had) !== JSON.stringify(d)) draw(el, d); return; }
    await new Promise(r => setTimeout(r, 1500));
  }
  el.innerHTML = '<div class="note">Still working through the price history. Open this page again in a minute.</div>';
}

function mount(root){
  root.innerHTML = `<div class="el">
    <div class="panel" id="elTop">${ph('perf', 'Do the signals have an edge?', 'every past call, bought at its price and compared with SPY after costs')}<div>${wait('pricing every past call…')}</div></div>
    <div id="elStudy"></div>
    <div class="panel" id="elExits">${ph('scale', `Exit lab ${Q('exit_rule_test')}`, 'would a different exit have done better?')}<div>${wait('replaying every call under 200 exit rules…')}</div></div>
    <div class="panel" id="elCalls">${ph('signals', 'Call explorer', 'what happened to each call')}<div>${wait('loading calls…')}</div></div></div>`;
  part('study', root.querySelector('#elTop > div:last-child'), (_, d) => study(root, d));
  part('exits', root.querySelector('#elExits > div:last-child'), exits);
  part('calls', root.querySelector('#elCalls > div:last-child'), calls);
}

// -------------------------------------------------------------------- study --
function study(root, d){
  const top = root.querySelector('#elTop'), box = root.querySelector('#elStudy');
  if(d.error || !d.signals){ top.lastElementChild.innerHTML = `<div class="note">${esc(d.error || 'No scored calls yet. Each scan adds some; the first results need a full trading day after the call.')}</div>`; return; }
  const hs = d.horizons.map(String); if(!hs.includes(EL.h)) EL.h = String(d.horizon);
  const draw = () => {
    const h = EL.h, c = d.coverage[h] || {}, o = d.overall[h] || {};
    top.innerHTML = `${ph('perf', 'Do the signals have an edge?', `${c.buys || 0} Buy calls held ${h} trading day${h === '1' ? '' : 's'} · after ${d.cost}% costs`, `${d.demo ? '<span class="chip amb">demo data</span> ' : ''}${segs('h', hs.map(x => [x, x + 'd']), h)}`)}
      <div class="el-ans">${d.answers.map(a => `<div><small>${esc(a.q)}</small><p class="${esc(a.tone)}">${esc(a.a)}</p></div>`).join('')}</div>
      <div class="footnote">${T('excess_return', 'Return vs SPY')} for Buy calls at ${h}d: <b class="${cls(o.mean)}">${p2(o.mean)}</b> (${rng(o)}), beat SPY ${o.beat == null ? '—' : o.beat + '%'} of the time. ${c.pending ? `${c.pending} calls are still inside the window. ` : ''}${c.unpriced ? `${c.unpriced} couldn't be priced and are left out, which can flatter the result. ` : ''}${c.no_spy ? `${c.no_spy} had no SPY price to compare with. ` : ''}The four answers above use ${d.horizon} days.</div>`;
    box.innerHTML = `<div class="grid g2"><div class="panel" id="elCal"></div><div class="panel" id="elIc"></div></div>
      <div class="grid el-attr"><div class="panel" id="elAttr"></div><div class="panel" id="elCorr"></div></div><div class="panel" id="elCond"></div>
      <div class="grid g2"><div class="panel" id="elDecay"></div><div class="panel" id="elDelay"></div></div>`;
    calib(box, d); attr(box, d); cond(box, d); decay(box, d); delay(box, d);
    top.querySelectorAll('[data-set=h] .seg').forEach(b => b.onclick = () => { EL.h = b.dataset.v; draw(); });
  };
  draw();
}
function calib(box, d){
  const c = d.calibration[EL.h] || {}, a = box.querySelector('#elCal'), b = box.querySelector('#elIc');
  a.innerHTML = ph('target', `Score against result ${Q('score_calibration')}`, c.buckets?.length ? `${c.n} calls of every rating, split into score ${esc(c.bucket_name)}s` : '') + (c.buckets?.length ? `<div class="pad"><div data-viz></div></div>
    <div class="footnote">Lines are 90% ranges. ${T('information_coefficient', 'Rank correlation')} of score and result: <b>${sgn(c.ic, 2)}</b>. Buckets in the right order: ${c.monotonic == null ? 'too few to say' : `<b>${sgn(c.monotonic, 1)}</b> (+1 is perfect)`}. Top minus bottom: <b class="${c.spread?.lo > 0 ? 'pos' : c.spread?.hi < 0 ? 'neg' : ''}">${p2(c.spread?.mean)}</b> (${rng(c.spread)}).</div>` : few(c.n || 0, c.need || 30));
  if(c.buckets?.length) SFViz.cols(a.querySelector('[data-viz]'), {height: 210, fmt: p1, xLabel: 'signal score', items: c.buckets.map(x => ({label: `${Math.round(x.from)}-${Math.round(x.to)}`, value: x.mean, lo: x.lo, hi: x.hi,
    tip: `Score <b>${x.from} to ${x.to}</b><div>${p2(x.mean)} vs SPY · ${rng(x)}</div><div>${x.n} calls, ${x.beat}% beat SPY</div>`}))});
  const ok = (c.weeks || []).length > 1;
  b.innerHTML = ph('trend', `Did it hold week after week? ${Q('information_coefficient')}`, ok ? `rank correlation inside each week, ${c.weeks.length} weeks` : '') + (ok ? `<div class="pad"><div data-viz></div></div>
    <div class="footnote">${c.ic_mean == null ? `An average needs more weeks with enough calls (${c.ic_weeks} so far).` : `Average <b>${sgn(c.ic_mean, 2)}</b>, ${T('t_stat', 't')} <b>${sgn(c.ic_t, 1)}</b>. Luck alone gives a t this big ${(c.ic_p * 100).toFixed(0)}% of the time.`} Overlapping holding windows are allowed for.</div>` : few((c.weeks || []).length, 2, 'weeks'));
  if(ok) SFViz.cols(b.querySelector('[data-viz]'), {height: 210, fmt: v => sgn(v, 1), xLabel: 'week of the call', items: c.weeks.map(w => ({label: tick(w.week), value: w.ic, tip: `Week of <b>${tick(w.week)}</b><div>correlation ${sgn(w.ic, 2)} across ${w.n} calls</div>`}))});
}
function attr(box, d){
  const a = d.attribution[EL.h] || {}, el = box.querySelector('#elAttr'), ce = box.querySelector('#elCorr'), rows = a.rows || [];
  if(!rows.length){ el.innerHTML = ph('layers', 'Which parts of the score work?') + few(a.n || 0, a.need || 30); ce.innerHTML = ph('scale', 'Do the parts overlap?') + few(a.n || 0, a.need || 30); return; }
  const verdict = r => r.survives ? ['Stands out', r.ic_mean > 0 ? 'pos' : 'neg'] : r.ic_t == null ? ['Too few weeks', ''] : Math.abs(r.ic_t) >= 1.8 ? ['Could be luck', 'amb'] : ['No sign', ''];
  el.innerHTML = ph('layers', `Which parts of the score work? ${Q('component_attribution')}`, `${a.n} calls at ${EL.h}d`) + `<div class="el-x"><table class="tight"><thead><tr><th>Input</th><th>Calls</th><th>${T('information_coefficient', 'Rank corr.')}</th><th>${T('component_attribution', 'On its own')}</th><th>High − low third</th><th>90% range</th><th>Weekly ${T('t_stat', 't')}</th><th></th></tr></thead><tbody>
    ${rows.map((r, i) => { const [v, t] = verdict(r); return `${i && rows[i - 1].kind !== r.kind ? '<tr><td colspan="8" class="el-sep">Chart state when called (not part of the score)</td></tr>' : ''}<tr><td><b>${esc(r.label)}</b></td><td class="num mutc">${r.n}</td><td class="num ${cls(r.ic)}">${sgn(r.ic, 2)}</td><td class="num">${r.partial == null ? '<span class="dimc">·</span>' : sgn(r.partial, 2)}</td>
      <td class="num ${cls(r.spread)}" title="Lowest third ${p2(r.low)}, highest third ${p2(r.high)}${r.spread == null ? '. Too many equal values to split into thirds' : ''}"><b>${p2(r.spread)}</b></td><td class="num mutc">${r.spread_lo == null ? '—' : `${sgn(r.spread_lo, 1)} to ${sgn(r.spread_hi, 1)}`}</td><td class="num">${r.ic_t == null ? '—' : sgn(r.ic_t, 1)}</td><td><span class="chip ${t}">${v}</span></td></tr>`; }).join('')}</tbody></table></div>
    <div class="footnote">${T('multiple_testing', `${a.tests} inputs tested`)}: about ${a.by_luck} would look good at the 10% level by luck, and ${a.nominal} did. "Stands out" means it survives a correction for that. "On its own" removes what the other five inputs already say.</div>`;
  const red = a.redundant || [];
  ce.innerHTML = ph('scale', `Do the parts overlap? ${Q('component_overlap')}`, `${a.corr_n} calls`) + `<div class="pad"><div data-viz></div></div><div class="footnote">${red.length ? red.map(r => `${esc(r.a)} and ${esc(r.b)} mostly say the same thing (${sgn(r.r, 2)}).`).join(' ') : 'No pair is close to a duplicate.'} Overlapping inputs count one idea twice.</div>`;
  const nick = {'Mention volume': 'Volume', 'Mention velocity': 'Velocity', 'Social sentiment': 'Social', 'News sentiment': 'News', 'Price momentum': 'Price', 'Smart money': 'Smart $'}, short = a.corr_labels.map(l => nick[l] || l);
  SFViz.heat(ce.querySelector('[data-viz]'), {rows: short, cols: short, values: a.corr.map((r, i) => r.map((v, j) => i === j ? null : v)), fmt: v => sgn(v, 2), max: 1});
}
function cond(box, d){
  const c = d.conditions, el = box.querySelector('#elCond'), hs = d.horizons.map(String), dims = (c.dims || []).filter(x => x.rows.length);
  if(!dims.length){ el.innerHTML = ph('target', 'Where does it work?') + few(d.coverage[EL.h]?.buys || 0, c.min_n); return; }
  const mx = 5, cell = (r, h) => { const x = r.cells[h] || {n: 0}; if(x.mean == null) return `<td class="el-mask" title="${x.n} calls: too few to show">${x.n || ''}</td>`;
    const bg = `color-mix(in srgb, var(${x.mean < 0 ? '--loss' : '--gain'}) ${Math.round(Math.min(1, Math.abs(x.mean) / mx) * 55)}%, var(--s2))`;
    return `<td class="el-c ${h === EL.h ? 'cur' : ''}" style="background:${bg}" title="${x.n} calls, ${x.beat}% beat SPY. ${x.lo == null ? 'Too few weeks for a range.' : `90% range ${sgn(x.lo, 1)} to ${sgn(x.hi, 1)}%.`} ${x.diff == null ? '' : `Against the other calls: ${sgn(x.diff, 1)} points.`}">${x.differs ? '<i></i>' : ''}<b>${sgn(Math.abs(x.mean) < .05 ? 0 : x.mean, 1)}</b><small>${x.n}</small></td>`; };
  el.innerHTML = ph('target', `Where does it work? ${Q('conditional_edge')}`, 'average return vs SPY of Buy calls, by what was true when they were made') + `<div class="el-dims">${dims.map(m => `<table class="el-dim"><thead><tr><th>${m.term ? T(m.term, m.label) : esc(m.label)}</th>${hs.map(h => `<th class="${h === EL.h ? 'cur' : ''}">${h}d</th>`).join('')}</tr></thead><tbody>${m.rows.map(r => `<tr><th title="${esc(r.label)}">${esc(r.label)}</th>${hs.map(h => cell(r, h)).join('')}</tr>`).join('')}</tbody></table>`).join('')}</div>
    <div class="footnote">Big number: average % vs SPY after costs. Small number: calls. Under ${c.min_n} calls the average is hidden. <i class="el-dot"></i> marks a group whose 90% range differs from the rest: <b>${c.n_stands_out ?? (c.stands_out || []).length}</b> of ${c.tested} comparisons, where ${T('multiple_testing', 'luck alone')} would give about ${c.by_luck}. Everything here was known at the time of the call.</div>`;
}
function decay(box, d){
  const el = box.querySelector('#elDecay'), gs = (d.decay?.groups || []).filter(g => g.days?.length), g = gs.find(x => x.id === EL.group) || gs[0];
  if(!g){ el.innerHTML = ph('clock', `How fast does it fade? ${Q('edge_decay')}`) + few(d.coverage['20']?.buys || 0, d.decay?.min_n || 10, 'calls with 20 days of history'); return; }
  el.innerHTML = ph('clock', `How fast does it fade? ${Q('edge_decay')}`, `${g.n} calls with all ${d.decay.k_max} days behind them`, segs('group', gs.map(x => [x.id, x.label]), g.id)) + `<div class="pad"><div data-viz></div></div>
    <div class="el-steps">${g.steps.map(s => `<div><small>Day ${s.from} to ${s.to}</small><b class="num ${s.lo > 0 ? 'pos' : s.hi < 0 ? 'neg' : ''}">${p2(s.mean)}</b><small>${rng(s)}</small></div>`).join('')}</div>
    <div class="footnote">Average total return vs SPY after each trading day, after costs. Shaded: 90% range. The boxes show what each stretch added, before costs.</div>`;
  SFViz.line(el.querySelector('[data-viz]'), {xType: 'num', height: 210, xLabel: 'Day', fmtY: p1, fmtX: v => String(Math.round(v)), hlines: [{y: 0}], legend: false, series: [{name: g.label, pts: g.days.map(x => [x.k, x.mean]), range: g.days.map(x => [x.k, x.lo, x.hi])}]});
  el.querySelectorAll('[data-set=group] .seg').forEach(b => b.onclick = () => { EL.group = b.dataset.v; decay(box, d); });
}
function delay(box, d){
  const el = box.querySelector('#elDelay'), x = d.delay || {}, rows = x.rows || [];
  if(!rows.length){ el.innerHTML = ph('clock', `What if you act late? ${Q('entry_delay')}`) + few(x.n || 0, d.min_n); return; }
  el.innerHTML = ph('clock', `What if you act late? ${Q('entry_delay')}`, `${x.n} Buy calls, all sold on the same day`) + `<div class="pad"><div data-viz></div></div><div class="el-x"><table class="tight"><thead><tr><th>Bought</th><th>vs SPY</th><th>90% range</th><th>Beat SPY</th><th>Change from acting at once</th></tr></thead><tbody>
    ${rows.map(r => `<tr><td>${r.late ? `${r.late} day${r.late > 1 ? 's' : ''} late` : 'At the call'}</td><td class="num ${cls(r.mean)}"><b>${p2(r.mean)}</b></td><td class="num mutc">${rng(r)}</td><td class="num">${r.beat == null ? '—' : r.beat + '%'}</td><td class="num ${r.change_hi < 0 ? 'neg' : r.change_lo > 0 ? 'pos' : 'mutc'}">${r.late ? `${p2(r.change)}${r.change_lo == null ? '' : ` (${sgn(r.change_lo, 1)} to ${sgn(r.change_hi, 1)})`}` : '—'}</td></tr>`).join('')}</tbody></table></div>
    <div class="footnote">If the range of a change includes zero, waiting made no measurable difference.</div>`;
  SFViz.cols(el.querySelector('[data-viz]'), {height: 150, fmt: p1, items: rows.map(r => ({label: r.late ? `${r.late}d late` : 'At once', value: r.mean, lo: r.lo, hi: r.hi}))});
}

// -------------------------------------------------------------------- exits --
function exits(el, d){
  if(d.error || !d.grid){ el.innerHTML = d.error ? `<div class="note">${esc(d.error)}</div>` : few(d.n || 0, d.min_n || 10); return; }
  const tg = d.targets.map(String); if(!tg.includes(EL.target)) EL.target = tg[0];
  const h = d.holdout, L = d.luck, b = d.baseline, up = h && h.vs_base != null;
  el.innerHTML = `<div class="el-exit"><div><div class="toolbar"><span class="mutc">Profit target</span>${segs('target', tg.map(t => [t, t === '0' ? 'None' : t + '%']), EL.target)}<span class="spacer"></span><span class="mutc">${d.n} Buy calls, average % vs SPY after costs</span></div>
      <div class="pad"><div data-viz></div></div>
      <div class="footnote">Same-day rule: if a day's range touched both the stop and the target, the stop counts. A price that opens beyond the stop fills at the open. ${d.no_atr ? `${d.no_atr} calls had no ATR and are left out. ` : ''}The app's own rule is ${esc(b.label.toLowerCase())}: ${p2(b.mean)}.</div></div>
    <div class="el-side"><div class="subhead" style="border-top:0">Does the best rule survive on newer calls? ${Q('out_of_sample')}</div>
      ${h ? `<div class="pad"><p class="el-rule">Best on the older ${h.train_n} calls: <b>${esc(h.rule)}</b></p><table class="tight"><thead><tr><th></th><th>Older ${h.train_n}</th><th>Newer ${h.test_n}</th></tr></thead><tbody>
        <tr><td>That rule</td><td class="num ${cls(h.in_sample)}">${p2(h.in_sample)}</td><td class="num ${cls(h.out_sample)}"><b>${p2(h.out_sample)}</b></td></tr><tr><td>Just hold ${b.hold} days</td><td class="num ${cls(h.base_in)}">${p2(h.base_in)}</td><td class="num ${cls(h.base_out)}"><b>${p2(h.base_out)}</b></td></tr></tbody></table>
        <p class="el-say">${up ? (h.vs_base_lo > 0 ? `<span class="pos">It kept a lead of ${p2(h.vs_base)} on calls it never saw.</span>` : h.vs_base < 0 ? `<span class="amb">On calls it never saw it did ${Math.abs(h.vs_base).toFixed(2)} points worse than just holding.</span>` : 'Its lead on unseen calls is too small to tell from luck.') : ''} ${h.beaten_by} of the other ${d.n_rules - 1} rules beat it there.</p></div>` : few(d.train_n + d.test_n, d.need_train + d.need_test)}
      ${L ? `<div class="subhead">Is the best cell just the luckiest of many? ${Q('multiple_testing')}</div><div class="pad"><p class="el-say">Best gain over just holding, out of ${L.tried} rules: <b>${sgn(L.best_gain, 2)} points</b>. Trying that many rules with no real difference between them typically gives ${sgn(L.typical_luck, 2)}, and gives this much or more ${(L.p * 100).toFixed(0)}% of the time.</p></div>` : ''}
      <div class="subhead">Test your own rule</div><form class="pad el-own" autocomplete="off"><label class="f">Sell after (days)<input name="hold" type="number" min="1" max="${d.k_max}" value="${Math.min(EL.rule.hold, d.k_max)}"></label>
        <label class="f">Stop<select name="kind">${[['none', 'None'], ['pct', '% below'], ['atr', '× ATR'], ['trail', '% trailing']].map(([v, l]) => `<option value="${v}" ${EL.rule.kind === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <label class="f">Amount<input name="stop" type="number" min="0.1" step="any" value="${EL.rule.stop}"></label><label class="f">Target %<input name="target" type="number" min="0" step="any" value="${EL.rule.target}"></label><button class="primary sm">Test</button></form><div class="pad" data-own style="padding-top:0"></div></div></div>`;
  const heat = () => SFViz.heat(el.querySelector('[data-viz]'), {rows: d.stops, cols: d.holds.map(x => x + ' days'), values: d.grid[EL.target], fmt: v => sgn(Math.abs(v) < .005 ? 0 : v, 2),
    tip: (i, j, v) => `<b>${esc(d.stops[i])}</b>, ${EL.target === '0' ? 'no target' : EL.target + '% target'}, sell after ${d.holds[j]} days<div>${p2(v)} vs SPY · ${sgn(v - b.mean, 2)} against just holding</div>`});
  heat();
  el.querySelectorAll('[data-set=target] .seg').forEach(x => x.onclick = () => { EL.target = x.dataset.v; el.querySelectorAll('[data-set=target] .seg').forEach(y => y.classList.toggle('on', y === x)); heat(); });
  const f = el.querySelector('form'), out = el.querySelector('[data-own]'), sync = () => { f.stop.disabled = f.kind.value === 'none'; };
  f.kind.onchange = sync; sync();
  f.onsubmit = async ev => {
    ev.preventDefault(); EL.rule = {hold: f.hold.value, kind: f.kind.value, stop: f.stop.value, target: f.target.value || 0};
    out.innerHTML = '<span class="loader sm"></span>';
    try{ const r = await rawApi(`/api/edge/exit?${new URLSearchParams({hold: EL.rule.hold, stop_kind: EL.rule.kind, stop: EL.rule.stop || 0, target: EL.rule.target})}`);
      out.innerHTML = r.mean == null ? `${r.n} calls is too few to test on.` : `<div class="mgrid">${mb('vs SPY', p2(r.mean), cls(r.mean))}${mb('vs just holding', p2(r.vs_base), r.vs_base_lo > 0 ? 'pos' : r.vs_base_hi < 0 ? 'neg' : 'mutc')}${mb('Made money', r.win_rate + '%')}${mb('Worst call', p1(r.worst), cls(r.worst))}</div>
        <p class="el-say">90% range ${rng(r)} over ${r.n} calls. ${[['stop', 'stopped out'], ['trail', 'trailed out'], ['target', 'hit the target'], ['time', 'ran out of time']].filter(([k]) => r.why[k]).map(([k, l]) => `${r.why[k]} ${l}`).join(', ')}, after ${r.avg_days} days on average.${r.gaps ? ` ${r.gaps} opened past the level.` : ''} ${r.older != null && r.newer != null ? `Older calls ${p2(r.older)}, newer calls ${p2(r.newer)}.` : ''} Keep trying rules and one will look good by chance.</p>`;
    }catch(e){ out.innerHTML = `<span class="neg">${esc(e.message)}</span>`; }
  };
}

// -------------------------------------------------------------------- calls --
function calls(el, d){
  if(d.error || !d.calls?.length){ el.innerHTML = `<div class="note">${esc(d.error || `No Buy call is ${d.h || 10} trading days old yet. ${d.pending || 0} are waiting.`)}</div>`; return; }
  const uniq = k => [...new Set(d.calls.map(c => c[k]).filter(Boolean))].sort(), sel = (k, l, o) => `<select data-f="${k}" aria-label="${l}"><option value="">${l}</option>${o.map(([v, t]) => `<option value="${esc(v)}" ${EL.f[k] === v ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select>`;
  const x = d.extremes;
  el.innerHTML = `<div class="toolbar"><input data-f="q" placeholder="Ticker" value="${esc(EL.f.q)}" style="width:100px" aria-label="Ticker" spellcheck="false">${sel('rating', 'Any rating', uniq('rating').map(v => [v, v]))}${sel('res', 'Any result', [['beat', 'Beat SPY'], ['lag', 'Lagged SPY'], ['up', 'Made money'], ['down', 'Lost money'], ['gave', 'Was up 5%, ended down']])}${sel('sector', 'Any sector', uniq('sector').map(v => [v, v]))}${sel('trend', 'Any market', uniq('trend').map(v => [v, v]))}<button class="sm ghost" data-clear>Clear</button><span class="spacer"></span><span class="mutc" data-sum></span></div>
    <div class="el-calls"><div class="el-x"><table class="tight"><thead><tr>${[['ticker', 'Ticker'], ['called_at', 'Called'], ['score', 'Score'], ['ret', 'Return'], ['exc', 'vs SPY'], ['mfe', T('mfe', 'Best')], ['mae', T('mae', 'Worst')], ['peak_day', 'Peak day']].map(([k, l]) => `<th class="el-sort" data-s="${k}">${l}</th>`).join('')}<th>Price path</th><th>Market then</th></tr></thead><tbody data-rows></tbody></table><div class="pad" data-more></div></div>
    <div class="el-side"><div class="subhead" style="border-top:0">What the best and worst calls had in common</div>${x ? `<div class="pad mutc jsm">Best ${x.k} averaged ${p1(x.best_avg)}, worst ${x.k} ${p1(x.worst_avg)}.</div><table class="tight"><thead><tr><th>When called</th><th>Best ${x.k}</th><th>Worst ${x.k}</th><th>Gap</th></tr></thead><tbody>${x.rows.slice(0, 12).map(r => `<tr><td>${esc(r.label)}</td><td class="num">${r.best ?? '—'}</td><td class="num">${r.worst ?? '—'}</td><td><div class="el-gap" title="${sgn(r.gap, 2)}"><i class="${r.gap < 0 ? 'n' : ''}" style="width:${Math.min(50, Math.abs(r.gap) * 50)}%"></i></div></td></tr>`).join('')}</tbody></table><div class="footnote">Averages of each group. Gap runs from -1 (every worst call was higher) to +1 (every best call was higher). Looking back at winners and losers always finds something, so treat this as ideas to test above.</div>` : few(d.total, 20)}</div></div>
    <div class="footnote">Held ${d.h} trading days, after ${d.cost}% costs. Best and worst are the furthest the price went from the entry while held. ${d.pending} calls are still open${d.unpriced ? ` and ${d.unpriced} couldn't be priced` : ''}. Includes degen calls, which the averages above leave out.</div>`;
  const body = el.querySelector('[data-rows]'), draw = () => {
    const f = EL.f, q = f.q.trim().toUpperCase();
    const rows = d.calls.filter(c => (!q || c.ticker.startsWith(q)) && (!f.rating || c.rating === f.rating) && (!f.sector || c.sector === f.sector) && (!f.trend || c.trend === f.trend) &&
      (!f.res || (f.res === 'beat' ? c.exc > 0 : f.res === 'lag' ? c.exc != null && c.exc <= 0 : f.res === 'up' ? c.ret > 0 : f.res === 'down' ? c.ret < 0 : c.mfe >= 5 && c.ret < 0)))
      .sort((a, b) => { const u = a[EL.sort], v = b[EL.sort]; return (u == null) - (v == null) || (u < v ? -1 : u > v ? 1 : 0) * EL.dir; });
    const show = rows.slice(0, 14 * EL.more), got = rows.filter(c => c.exc != null), avg = got.reduce((s, c) => s + c.exc, 0) / (got.length || 1);
    el.querySelector('[data-sum]').innerHTML = got.length >= 10 ? `${rows.length} calls, average <b class="${cls(avg)}">${p2(avg)}</b> vs SPY` : `${rows.length} calls${rows.length ? ', too few for an average' : ''}`;
    body.innerHTML = show.map(c => `<tr><td>${tkLink(c.ticker)}${c.degen ? ' <span class="chip amb">degen</span>' : ''}</td><td class="mutc">${tick(c.called_at)}</td><td class="num"><span class="rating ${ratingClass(c.rating)}">${esc(c.rating)}</span> ${Math.round(c.score)}</td><td class="num ${cls(c.ret)}">${p1(c.ret)}</td><td class="num ${cls(c.exc)}"><b>${p1(c.exc)}</b></td>
      <td class="num mutc">${p1(c.mfe)}</td><td class="num mutc">${p1(c.mae)}</td><td class="num mutc">${c.peak_day ?? '—'}</td><td>${spark(c.line)}</td><td class="mutc jsm">${[c.trend, c.vol].filter(Boolean).map(esc).join(' · ')}</td></tr>`).join('') || '<tr><td colspan="10" class="empty">No calls match these filters.</td></tr>';
    const m = el.querySelector('[data-more]'); m.innerHTML = rows.length > show.length ? `<button class="sm">Show more (${rows.length - show.length} left)</button>` : ''; if(m.firstChild) m.firstChild.onclick = () => { EL.more++; draw(); };
    el.querySelectorAll('.el-sort').forEach(t => t.classList.toggle('on', t.dataset.s === EL.sort));
  };
  el.querySelectorAll('[data-f]').forEach(i => i.oninput = () => { EL.f[i.dataset.f] = i.value; EL.more = 1; draw(); });
  el.querySelector('[data-clear]').onclick = () => { for(const k in EL.f) EL.f[k] = ''; el.querySelectorAll('[data-f]').forEach(i => { i.value = ''; }); draw(); };
  el.querySelectorAll('.el-sort').forEach(t => t.onclick = ev => { if(ev.target.closest('[data-term]')) return; const k = t.dataset.s; EL.dir = EL.sort === k ? -EL.dir : k === 'ticker' ? 1 : -1; EL.sort = k; draw(); });
  draw();
}
function spark(v){
  const p = (v || []).filter(x => x != null); if(p.length < 2) return '';
  const lo = Math.min(0, ...p), hi = Math.max(0, ...p), W = 92, H = 24, X = i => (i / (p.length - 1) * (W - 2) + 1).toFixed(1), Y = y => (H - 2 - (y - lo) / ((hi - lo) || 1) * (H - 4)).toFixed(1);
  return `<svg width="${W}" height="${H}" style="display:block" aria-hidden="true"><path d="M0 ${Y(0)}H${W}" stroke="var(--dim)" stroke-dasharray="2 3"/><path d="M${p.map((y, i) => X(i) + ' ' + Y(y)).join('L')}" fill="none" stroke="var(${p.at(-1) < 0 ? '--loss' : '--gain'})" stroke-width="1.6"/></svg>`;
}

SF.cmds.push({label: 'Open edge lab', icon: 'perf', hint: 'action', run: () => { store.set('perfTab', 'edge'); go('perf'); }});
SF.css(`
.el{display:grid;gap:14px}.el #elStudy{display:grid;gap:14px}.el #elStudy:empty{display:none}.el .grid,.el .panel{margin:0;min-width:0}.el .grid{align-items:stretch}.el-side table.tight td,.el-side table.tight th{padding-left:10px;padding-right:8px}.el-side table.tight td:first-child{white-space:normal;padding-left:18px}.el-side table.tight th:first-child{padding-left:18px}
.el-ans{display:grid;grid-template-columns:repeat(4,minmax(0,1fr))}.el-ans>div{padding:12px 18px;border-right:1px solid var(--line)}.el-ans>div:last-child{border:0}
.el-ans small{color:var(--mut);font-size:12px}.el-ans p{margin:4px 0 0;font-size:13px;line-height:1.5}.el-ans p.mutc{color:var(--txt)}
.el-attr{grid-template-columns:minmax(0,1.65fr) minmax(0,1fr)}.el-x{overflow-x:auto}.el-sep{font-size:11.5px;color:var(--mut);background:var(--s2)}
.el-dims{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:14px 22px;padding:14px 18px;align-items:start}
.el-dim{border-collapse:separate;border-spacing:2px;table-layout:fixed;width:100%;font-size:12px}.el-dim th{padding:3px 4px;border:0;background:none;text-align:center;font-weight:500;color:var(--mut);position:static}
.el-dim th:first-child{width:34%;text-align:left;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.el-dim thead th:first-child{font-weight:600;color:var(--txt)}.el-dim th.cur{color:var(--txt);font-weight:700}
.el-dim tbody th{color:var(--txt)}.el-dim td{border:0;border-radius:4px;padding:4px 2px;text-align:center;position:relative;white-space:nowrap}.el-dim td b{font-weight:600}.el-dim td small{color:var(--mut);margin-left:4px;font-size:10px}
.el-dim td.el-mask{color:var(--dim);font-size:10px;background:var(--bg2)}.el-dim td i,.el-dot{position:absolute;top:3px;right:3px;width:5px;height:5px;border-radius:50%;background:var(--txt)}.el-dot{position:static;display:inline-block;margin:0 3px 1px}
.el-steps{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:8px;padding:0 18px 12px}.el-steps>div{background:var(--s2);border:1px solid var(--line);border-radius:8px;padding:6px 10px;display:grid}.el-steps small{color:var(--mut);font-size:11px}
.el-exit{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1fr)}.el-calls{display:grid;grid-template-columns:minmax(0,2.2fr) minmax(0,1fr)}.el-side{border-left:1px solid var(--line);min-width:0}
.el-rule{margin:0 0 6px;font-size:13px}.el-say{margin:8px 0 0;font-size:12.5px;line-height:1.55;color:var(--mut)}.el-say b{color:var(--txt)}
.el-own{display:flex;gap:8px;align-items:end;flex-wrap:wrap}.el-own .f input[type=number]{width:78px;min-width:0}.el-own .f select{width:auto}
.el-sort{cursor:pointer}.el-sort.on{color:var(--txt)}.el-sort:hover{color:var(--txt)}.dimc{color:var(--dim)}
.el-gap{position:relative;height:8px;min-width:44px;background:var(--s2);border-radius:4px}.el-gap i{position:absolute;left:50%;top:0;bottom:0;border-radius:4px;background:#1FA3CC}.el-gap i.n{left:auto;right:50%;background:#D98A1F}
@media (max-width:1300px){.el-attr,.el-exit,.el-calls{grid-template-columns:minmax(0,1fr)}.el-side{border-left:0;border-top:1px solid var(--line)}.el-ans{grid-template-columns:repeat(2,minmax(0,1fr))}.el-ans>div:nth-child(2){border-right:0}.el-ans>div:nth-child(-n+2){border-bottom:1px solid var(--line)}}
`);
return {mount, spark};
})();
window.SFEdge = SFEdge;

// =============================================================== trade lab ==
const SFTrades = (() => {
const TL = {draft: {}, week: null, tags: null, pick: 'mistakes', more: 1};
const R = (v, d = 2) => v == null ? '—' : sgn(Math.abs(v) < .005 ? 0 : v, d) + 'R', p1 = v => v == null ? '—' : sgn(v, 1) + '%';
const day = d => new Date(d.length === 10 ? d + 'T12:00:00' : d).toLocaleDateString(undefined, {month: 'short', day: 'numeric'});
const wait = t => `<div class="panel"><div class="note"><span class="loader"></span> ${t}</div></div>`;
const need = (have, n, what) => `<div class="note">Needs ${n} ${what}. You have ${have}.</div>`;

// ---------------------------------------------------------------- analytics --
async function analytics(el){
  el.innerHTML = wait('measuring your closed trades…');
  let d; try{ d = await api('/api/edge/trades'); }catch(e){ if(el.isConnected) el.innerHTML = `<div class="panel"><div class="note">Couldn't measure your trades: ${esc(e.message)}</div></div>`; return; }
  if(!el.isConnected) return;
  if(!d.closed){ el.innerHTML = `<div class="panel"><div class="note">No closed trades yet${d.open ? ` (${d.open} open)` : ''}. Write a plan with a stop, close it when you sell, and this page works out how far it ran, what your exits cost and which habits are expensive.</div></div>`; return; }
  const h = d.head, k = d.leak, x = d.excursion, s = d.stops, ok = h.expectancy != null;
  const leak = k.found ? `<b>${esc(k.label)}</b> has cost you about <b class="neg">${R(Math.abs(k.cost_r), 1).slice(1)}</b> over ${k.n} trades ${k.versus === 'plan' ? 'compared with letting your own stop and target decide' : `(${R(k.avg_r)} each, against ${R(k.clean_avg)} for the ${k.clean_n} trades with no entry mistake)`}.${k.small ? ` That's only ${k.n} trades, so treat it as a hunch to watch.` : ''}`
    : k.compared ? 'None of the habits compared so far has cost you anything.' : `Needs ${k.min_n} trades sharing a mistake and ${k.min_clean} without one. You have ${k.clean_n} without.`;
  el.innerHTML = `<div class="el">
    <div class="panel tl-leak ${k.found ? 'bad' : ''}">${ph('flag', `Your most expensive habit ${Q('mistake_cost')}`, k.compared ? `worst of ${k.compared} compared` : '')}<div class="pad"><p>${leak}</p>${k.found ? '<p class="mutc jsm">The worst of several always looks bad, and one trade can carry more than one mistake. This shows what went together, not what caused what.</p>' : ''}</div></div>
    <div class="stats six" style="margin:0">
      ${stat(T('expectancy', 'Average trade'), ok ? R(h.expectancy) : '—', ok ? cls(h.expectancy) : '', ok ? (h.lo == null ? `${h.n} trades` : `90% range ${sgn(h.lo, 1)} to ${sgn(h.hi, 1)}R`) : `${h.n} of ${d.min_trades} trades needed`)}
      ${stat(T('win_rate', 'Win rate'), ok ? h.win_rate + '%' : '—', ok && h.breakeven != null ? (h.win_rate >= h.breakeven ? 'pos' : 'neg') : '', h.breakeven == null ? `${h.wins} won, ${h.losses} lost` : `${T('breakeven_win_rate', 'break-even')} is ${h.breakeven}%`)}
      ${stat(T('payoff_ratio', 'Win / loss size'), h.payoff == null ? '—' : h.payoff.toFixed(2), '', h.payoff == null ? '' : `${R(h.avg_win, 1)} against ${R(h.avg_loss, 1)}`)}
      ${stat(T('r_multiple', 'Total'), R(h.total_r, 1), cls(h.total_r), `${h.n} trade${h.n === 1 ? '' : 's'} with a stop${d.no_r ? `, ${d.no_r} without` : ''}`)}
      ${stat(T('max_drawdown', 'Worst slide'), h.max_dd_r == null ? '—' : R(-h.max_dd_r, 1), '', 'from peak to low')}
      ${stat(T('losing_streak', 'Longest losing run'), h.loss_streak, '', h.normal_loss_streak ? `about ${h.normal_loss_streak} is normal at this win rate` : `best winning run ${h.win_streak}`)}</div>
    <div class="grid g3 tl-3"><div class="panel">${ph('trend', 'Running total', 'in R, trade by trade')}<div class="pad"><div id="tlEq"></div></div></div>
      <div class="panel">${ph('perf', `Size of results ${Q('r_multiple')}`, 'trades per R bracket')}<div class="pad"><div id="tlHist"></div></div></div>
      <div class="panel">${ph('target', `How far trades ran ${Q('mfe')}`, `${x.n} trades, dashed line is your stop`)}<div class="pad"><div id="tlEx"></div></div></div></div>
    <div class="grid g2"><div class="panel">${ph('scale', 'Exits', 'money left behind')}${x.exit_eff == null && x.left_r == null ? need(x.n, d.min_trades, 'trades with candles') : `<div class="pad"><div class="mgrid">
        ${mb(T('left_on_table', 'Left on the table'), x.left_r == null ? '—' : x.left_r.toFixed(2) + 'R')}${mb('Of the peak kept', x.captured == null ? '—' : x.captured + '%')}${mb(T('trade_efficiency', 'Entry efficiency'), x.entry_eff == null ? '—' : x.entry_eff + '%')}${mb(T('trade_efficiency', 'Exit efficiency'), x.exit_eff == null ? '—' : x.exit_eff + '%')}</div>
        <p class="el-say">Winners first went ${x.win_heat == null ? '—' : `<b>${R(x.win_heat)}</b>`} against you (middle trade). ${x.lose_peak == null ? '' : `Losers got to <b>${R(x.lose_peak)}</b> before turning, and `}${x.gave_back} of ${x.n_lose} losers had been up a full R.</p></div>`}
        ${s.plan ? `<div class="subhead">You against your own plan ${Q('plan_gap')}</div><div class="pad"><p class="el-say" style="margin:0">You averaged <b>${R(s.plan.actual)}</b>. Leaving the written stop and target alone would have averaged <b>${R(s.plan.plan)}</b> on the same ${s.n} trades. Stepping in did better ${s.plan.better} times and worse ${s.plan.worse} times.</p></div>` : ''}</div>
      <div class="panel">${ph('shield', `Stops ${Q('stop_placement')}`, `${s.stopped} stopped trades with ${s.after} days of prices after`)}<div class="pad"><p class="el-say" style="margin:0">${s.stopped < d.min_group ? `Needs ${d.min_group} stopped trades to say anything about recoveries.` : `After stopping you out, the price got back to your entry within ${s.after} trading days in <b>${s.recovered} of ${s.stopped}</b> trades, and reached your target in <b>${s.to_target}</b>.`}</p></div>
        ${s.scales.length ? `<table class="tight"><thead><tr><th>Stop distance</th><th>Average, in your original R</th><th>Won</th></tr></thead><tbody>${s.scales.map(z => `<tr class="${z.scale === 1 ? 'tl-cur' : ''}"><td>${z.scale === 1 ? 'As you set it' : z.scale < 1 ? `${z.scale}× (tighter)` : `${z.scale}× (wider)`}</td><td class="num ${cls(z.avg_r)}"><b>${R(z.avg_r)}</b></td><td class="num">${z.win_rate}%</td></tr>`).join('')}</tbody></table><div class="footnote">The same ${s.n} trades replayed with the stop moved, same number of shares, your target and horizon kept. Differences this size on this few trades are mostly noise.</div>` : need(s.n, d.min_trades, 'finished trades to test other stop distances')}</div></div>
    <div class="panel">${ph('flag', `What mistakes cost ${Q('mistake_cost')}`, `${d.mistakes.with_any} of ${d.closed} trades had one`)}${d.mistakes.rows.length ? `<div class="el-x"><table class="tight"><thead><tr><th>Mistake</th><th>Trades</th><th>Win rate</th><th>Average</th><th>Total</th><th>Cost</th><th>Compared with</th><th>Found by</th><th>Recent</th></tr></thead><tbody>${d.mistakes.rows.map(m => `<tr><td><b>${esc(m.label)}</b></td><td class="num">${m.n}</td><td class="num">${m.win_rate == null ? '<span class="dimc">few</span>' : m.win_rate + '%'}</td><td class="num ${cls(m.avg_r)}">${m.avg_r == null ? '<span class="dimc">few</span>' : R(m.avg_r)}</td><td class="num mutc">${R(m.total_r, 1)}</td>
        <td class="num ${m.n_cost < 3 ? '' : cls(m.cost_r)}"><b>${m.n_cost < 3 ? '<span class="dimc">few</span>' : R(m.cost_r, 1)}</b></td><td class="mutc">${m.versus === 'plan' ? 'your own plan' : 'trades with no entry mistake'}</td><td class="mutc">${m.tagged ? `${m.tagged} tagged by you${m.n > m.tagged ? `, ${m.n - m.tagged} from the numbers` : ''}` : 'the numbers'}</td><td class="mutc">${m.tickers.map(esc).join(', ')}</td></tr>`).join('')}</tbody></table></div><div class="footnote">Costs overlap when a trade has several mistakes, so they don't add up. Averages stay hidden under ${d.min_group} trades.</div>` : '<div class="note">No mistakes tagged or spotted. Tag them when you review a trade.</div>'}</div>
    <div class="panel">${ph('layers', `When you trade well ${Q('setup_tag')}`, 'average R by group')}<div class="el-dims">${d.groups.map(g => `<table class="el-dim tl-dim"><thead><tr><th>${esc(g.label)}</th><th>Average</th><th>Won</th><th>Trades</th></tr></thead><tbody>${g.rows.map(r => `<tr><th title="${esc(r.label)}">${esc(r.label)}</th>${r.avg_r == null ? '<td class="el-mask" colspan="2">too few</td>' : `<td style="background:color-mix(in srgb, var(${r.avg_r < 0 ? '--loss' : '--gain'}) ${Math.round(Math.min(1, Math.abs(r.avg_r) / 2) * 55)}%, var(--s2))"><b>${R(r.avg_r)}</b></td><td>${r.win_rate}%</td>`}<td class="mutc">${r.n}</td></tr>`).join('')}</tbody></table>`).join('')}</div>
      <div class="footnote">${d.calibration.rho == null ? `Whether your confidence means anything needs ${d.calibration.need} rated trades (${d.calibration.n} so far).` : `Confidence against result: rank correlation <b>${sgn(d.calibration.rho, 2)}</b> over ${d.calibration.n} trades. ${Math.abs(d.calibration.rho) < 2 / Math.sqrt(d.calibration.n) ? 'Too weak to tell from chance.' : d.calibration.rho > 0 ? 'Your surer trades did do better.' : 'Your surer trades did worse.'}`} With this many groups, one or two will stand out by luck.</div></div>
    <div class="panel" id="tlTrades"></div></div>`;
  let n = 0;
  SFViz.line(el.querySelector('#tlEq'), {xType: 'num', height: 200, xLabel: 'Trade', fmtX: v => String(Math.round(v)), fmtY: v => sgn(v, 1) + 'R', hlines: [{y: 0}], empty: 'Shows from the second trade with a stop.', series: d.equity.length > 1 ? [{name: 'Total', pts: [[0, 0], ...d.equity.map(e => [++n, e.r])], area: true, base: 0}] : []});
  SFViz.cols(el.querySelector('#tlHist'), {height: 200, xLabel: 'R, lower edge of each bracket', fmt: v => String(Math.round(v * 10) / 10), items: h.n ? d.hist.map(b => ({label: b.label, value: b.n, color: b.neg ? SFViz.DOWN : SFViz.UP, tip: `<b>${esc(b.label)}</b>: ${b.n} trade${b.n === 1 ? '' : 's'}`})) : [], empty: 'No trades with a stop yet.'});
  SFViz.scatter(el.querySelector('#tlEx'), {height: 200, xLabel: 'worst point (R)', yLabel: 'best point (R)', fmtX: v => sgn(v, 1), fmtY: v => sgn(v, 1), x0: -1, y0: 0, empty: 'No trades with candles yet.', points: x.points.map(p => ({x: p.mae_r, y: p.mfe_r, label: p.ticker, color: p.r > 0 ? SFViz.UP : SFViz.DOWN, tip: `<b>${esc(p.ticker)}</b><div>best ${R(p.mfe_r)}, worst ${R(p.mae_r)}</div><div>ended ${R(p.r)}</div>`, onclick: () => replay(p.id)}))});
  const tr = el.querySelector('#tlTrades'), draw = () => {
    const show = d.trades.slice(0, 12 * TL.more);
    tr.innerHTML = ph('journal', 'Every closed trade', `${d.closed}${d.no_path.length ? `, ${d.no_path.length} without usable candles` : ''}`) + `<div class="el-x"><table class="tight"><thead><tr><th>Ticker</th><th>Closed</th><th>Days</th><th>Return</th><th>${T('r_multiple', 'Result')}</th><th>${T('mfe', 'Best')}</th><th>${T('mae', 'Worst')}</th><th>${T('left_on_table', 'Left')}</th><th>${T('plan_gap', 'Plan alone')}</th><th>Afterwards</th><th>Tags</th><th></th></tr></thead><tbody>${show.map(t => { const a = t.after; return `<tr><td>${tkLink(t.ticker)}${t.side === 'short' ? ' <span class="chip">short</span>' : ''}</td><td class="mutc">${day(t.closed)}</td><td class="num mutc">${Math.round(t.days)}</td><td class="num ${cls(t.ret)}">${p1(t.ret)}</td><td class="num ${cls(t.r)}"><b>${t.r == null ? 'no stop' : R(t.r)}</b></td>
      ${t.no_path ? `<td colspan="5" class="mutc jsm">${esc(t.no_path)}</td>` : `<td class="num mutc">${t.mfe_r == null ? p1(t.mfe) : R(t.mfe_r)}</td><td class="num mutc">${t.mae_r == null ? p1(t.mae) : R(t.mae_r)}</td><td class="num mutc">${t.left_r == null ? '—' : t.left_r.toFixed(2) + 'R'}</td><td class="num mutc">${R(t.plan_r)}</td><td class="mutc jsm">${!a ? '' : a.hit_target ? 'reached target' : a.stopped && a.back_to_entry ? 'came back to entry' : a.stopped ? 'stayed below' : ''}</td>`}
      <td class="tl-tags">${t.setups.map(z => `<span class="chip">${esc(name('setup', z))}</span>`).join('')}${t.mistakes.map(z => `<span class="chip amb">${esc(name('mistake', z))}</span>`).join('')}</td><td style="text-align:right;white-space:nowrap">${t.no_path ? '' : `<button class="sm" data-replay="${t.id}">${ic('play', 11)} Replay</button> `}<button class="sm" data-open="${t.id}">Open</button></td></tr>`; }).join('')}</tbody></table></div>${d.trades.length > show.length ? `<div class="pad"><button class="sm" data-more>Show more (${d.trades.length - show.length} left)</button></div>` : ''}
      <div class="footnote">Best and worst are the furthest the price went from your entry while you held. Entry and exit days count only what surely happened while you were in. "Plan alone" is what your written stop, target and horizon would have made.</div>`;
    tr.querySelectorAll('[data-replay]').forEach(b => b.onclick = () => replay(+b.dataset.replay));
    tr.querySelectorAll('[data-open]').forEach(b => b.onclick = () => SFJ.open(+b.dataset.open));
    const m = tr.querySelector('[data-more]'); if(m) m.onclick = () => { TL.more++; draw(); };
  };
  await tags().catch(() => {}); if(tr.isConnected) draw();
}

// --------------------------------------------------------------------- tags --
async function tags(){ TL.tags = await api('/api/edge/tags'); return TL.tags; }
const name = (kind, id) => (TL.tags?.[kind] || []).find(t => t.id === id)?.label || id;
// Chips to pick from, plus a box to add your own. `picked` is changed in place.
async function picker(el, kind, picked){
  if(!el) return;
  if(!TL.tags){ try{ await tags(); }catch(e){ el.innerHTML = `<span class="mutc jsm">Couldn't load tags: ${esc(e.message)}</span>`; return; } }
  const draw = () => {
    el.innerHTML = `<div class="jemo">${(TL.tags[kind] || []).filter(t => !t.hidden || picked.includes(t.id)).map(t => `<button type="button" data-t="mutc" data-id="${esc(t.id)}" class="${picked.includes(t.id) ? 'on' : ''}">${esc(t.label)}${t.own && !t.hidden ? `<span class="tl-x" data-rm="${esc(t.id)}" title="Remove this tag from the list">×</span>` : ''}</button>`).join('')}<input class="tl-add" maxlength="32" placeholder="+ your own" aria-label="Add your own tag"></div>`;
    el.querySelectorAll('[data-id]').forEach(b => b.onclick = async ev => {
      if(ev.target.dataset.rm){ try{ TL.tags = (await api(`/api/edge/tags/${kind}/${encodeURIComponent(ev.target.dataset.rm)}`, {method: 'DELETE'})).tags; draw(); }catch(e){ toast(e.message); } return; }
      const i = picked.indexOf(b.dataset.id); if(i < 0) picked.push(b.dataset.id); else picked.splice(i, 1); draw(); });
    const inp = el.querySelector('.tl-add'); inp.onkeydown = async ev => {
      if(ev.key !== 'Enter') return; ev.preventDefault(); if(!inp.value.trim()) return;
      try{ const r = await post('/api/edge/tags', {kind, label: inp.value}); TL.tags = r.tags; picked.push(r.tag.id); draw(); el.querySelector('.tl-add').focus(); }catch(e){ toast(e.message); } };
  };
  draw();
}

// ------------------------------------------------------------ weekly review --
async function weekly(el){
  el.innerHTML = wait('gathering your week…');
  let list; try{ list = (await api('/api/edge/weeks')).weeks; }catch(e){ if(el.isConnected) el.innerHTML = `<div class="panel"><div class="note">Couldn't load your weeks: ${esc(e.message)}</div></div>`; return; }
  if(!el.isConnected) return;
  // Early in the week there's nothing to look back on yet, so start at the last week with trades.
  if(!TL.week || !list.some(w => w.week === TL.week)) TL.week = (list.find(w => w.opened || w.closed || w.saved) || list[0]).week;
  el.innerHTML = `<div class="tl-week"><div class="panel">${ph('clock', 'Weeks', `${list.filter(w => w.saved).length} reviewed`)}<div class="tl-weeks">${list.map(w => `<button data-w="${w.week}" class="${w.week === TL.week ? 'on' : ''}"><b>${day(w.week)}</b><span class="mutc">${w.opened} opened, ${w.closed} closed</span>${w.saved ? `<span class="pos">${ic('check', 12)}</span>` : ''}${w.focus ? `<small>${esc(w.focus)}</small>` : ''}</button>`).join('')}</div></div><div id="tlWeek"></div></div>`;
  const box = el.querySelector('#tlWeek');
  el.querySelectorAll('[data-w]').forEach(b => b.onclick = () => { TL.week = b.dataset.w; el.querySelectorAll('[data-w]').forEach(x => x.classList.toggle('on', x === b)); week(box, el); });
  week(box, el);
}
async function week(box, root){
  const id = TL.week; box.innerHTML = wait('reading the trades…');
  let w; try{ w = await api('/api/edge/week/' + id); }catch(e){ if(box.isConnected) box.innerHTML = `<div class="panel"><div class="note">${esc(e.message)}</div></div>`; return; }
  if(TL.week !== id || !box.isConnected) return;
  const a = {...w.answers, ...TL.draft[id]}, link = (b, extra) => `<div class="tl-row"><button class="sm ghost" data-open="${b.id}"><b>${esc(b.ticker)}</b></button><span>${extra}</span></div>`;
  const res = b => b.r != null ? `<b class="num ${cls(b.r)}">${R(b.r)}</b>` : b.ret != null ? `<b class="num ${cls(b.ret)}">${p1(b.ret)}</b>` : '';
  const sec = (t, body, none) => `<div><div class="subhead">${t}</div><div class="pad">${body || `<span class="mutc">${none}</span>`}</div></div>`;
  const judge = (b, good) => b ? link(b, `process ${b.process}/100 ${res(b)}<div class="mutc jsm">${good && !b.notes.length ? 'Plan, checklist, calm entry and size all in order.' : b.notes.map(esc).join(', ') || 'No process problems noted.'}</div>`) : '';
  const area = (k, l, hint) => `<label class="f">${l}<textarea name="${k}" maxlength="1500" placeholder="${hint}">${esc(a[k] || '')}</textarea></label>`;
  box.innerHTML = `<div class="panel">${ph('journal', `Week of ${day(w.week)} to ${day(w.end)} ${Q('weekly_review')}`, w.saved_at ? `saved ${day(w.saved_at)}` : w.current ? 'this week so far' : 'not reviewed yet')}
    <div class="pad"><div class="mgrid">${mb('Opened', w.opened.length)}${mb('Closed', w.closed.length)}${mb('Result', w.total_r == null ? '—' : R(w.total_r), cls(w.total_r))}${mb('Average process', w.avg_process ?? '—', w.avg_process == null ? '' : w.avg_process >= 60 ? 'pos' : 'amb')}</div>
      ${w.last_focus ? `<div class="infobox" style="margin-top:10px">You said you'd work on this (week of ${day(w.last_focus.week)}): <b>${esc(w.last_focus.text)}</b></div>` : ''}</div>
    <div class="tl-secs">${sec('Opened', w.opened.map(b => link(b, `${esc(b.action)} · process ${b.process}/100`)).join(''), 'Nothing opened.')}
      ${sec('Closed', w.closed.map(b => link(b, `${res(b)}${b.plan_r != null ? ` <span class="mutc jsm">plan alone ${R(b.plan_r)}</span>` : ''}`)).join(''), 'Nothing closed.')}
      ${sec('Rule breaks', w.breaks.map(b => link(b, b.what.map(x => `<span class="chip amb">${esc(x)}</span>`).join(' '))).join(''), w.opened.length + w.closed.length ? 'None found.' : 'No trades to check.')}
      ${sec('Best decision, by how it was made', judge(w.best, true), 'No decisions this week.')}
      ${sec('Weakest decision, by how it was made', judge(w.worst), 'Needs two decisions to compare.')}
      ${w.current ? sec('Open plans going stale', w.stale.map(b => link(b, `<span class="amb">${b.why.map(esc).join(', ')}</span>`)).join('') , 'None.') + sec('Reviews coming up', w.upcoming.map(b => link(b, `due ${day(b.due)}`)).join(''), 'None in the next 7 days.') : ''}</div>
    <div class="subhead">Your notes</div><form class="pad tl-form">
      ${w.last_focus ? `<label class="f">Did you keep to last time's focus?<div class="segs sm" data-k="kept_focus">${[['yes', 'Yes'], ['partly', 'Partly'], ['no', 'No']].map(([v, l]) => `<button type="button" class="seg ${a.kept_focus === v ? 'on' : ''}" data-v="${v}">${l}</button>`).join('')}</div></label>` : ''}
      <label class="f">Grade the way you traded, not the result<div class="segs sm" data-k="grade">${[1, 2, 3, 4, 5].map(v => `<button type="button" class="seg ${a.grade === v ? 'on' : ''}" data-v="${v}">${v}</button>`).join('')}</div></label>
      ${area('went_well', 'What did you do well?', 'A decision you would repeat, even if it lost money.')}${area('went_wrong', 'What would you undo?', 'The decision, not the outcome.')}${area('lesson', 'What did you learn?', 'One thing, specific enough to check later.')}
      <label class="f">One thing to work on next week<input name="focus" maxlength="500" value="${esc(a.focus || '')}" placeholder="e.g. no entries on a stock already up 8% today"></label>
      <div class="jp-foot"><span class="mutc jsm">${w.at_save ? `When you saved: ${w.at_save.opened} opened, ${w.at_save.closed} closed, ${w.at_save.breaks} with rule breaks.` : 'Saved with this week\'s numbers so you can look back.'}</span><span class="spacer"></span><button class="primary sm">${w.saved_at ? 'Save changes' : 'Save review'}</button></div></form></div>`;
  box.querySelectorAll('[data-open]').forEach(b => b.onclick = () => SFJ.open(+b.dataset.open));
  const pick = {kept_focus: a.kept_focus || '', grade: a.grade || null}, was = JSON.stringify(pick), f = box.querySelector('form');
  f.querySelectorAll('[data-k] .seg').forEach(b => b.onclick = () => { const g = b.parentElement; pick[g.dataset.k] = g.dataset.k === 'grade' ? +b.dataset.v : b.dataset.v; g.querySelectorAll('.seg').forEach(x => x.classList.toggle('on', x === b)); });
  const vals = () => ({...pick, went_well: f.went_well.value, went_wrong: f.went_wrong.value, lesson: f.lesson.value, focus: f.focus.value});
  f.addEventListener('input', () => { TL.draft[id] = vals(); }); f.addEventListener('click', () => { if(JSON.stringify(pick) !== was) TL.draft[id] = vals(); });     // the page redraws on fresh data; keep unsaved notes
  f.onsubmit = async ev => { ev.preventDefault(); const btn = f.querySelector('.primary'); btn.disabled = true;
    try{ await post('/api/edge/week/' + id, vals()); delete TL.draft[id]; toast('Week saved'); if(root.isConnected) weekly(root); }
    catch(e){ toast('Couldn\'t save: ' + e.message, 5000); btn.disabled = false; } };
}

// ------------------------------------------------------------------- replay --
let keys = null;
async function replay(id){
  let d; try{ d = await rawApi('/api/edge/replay/' + id); }catch(e){ toast(e.message, 5000); return; }
  const side = d.side === 'short' ? -1 : 1, risk = d.stop ? Math.abs(d.entry - d.stop) : null;
  const S = {i: d.at, stop: d.stop, out: null, why: '', shown: false};
  const res = px => risk ? R((px - d.entry) * side / risk) : p1((px / d.entry - 1) * 100 * side);
  openModal(`<div class="jplan tl-replay">${ph('play', `Replay ${esc(d.ticker)}`, `${d.side === 'short' ? 'short' : 'bought'} at ${money(d.entry)} on ${day(d.bars[d.at].t)}`, `${d.demo ? '<span class="chip amb">demo data</span> ' : ''}<button class="sm" type="button" onclick="closeModal()">✕</button>`)}
    <div class="pad"><div id="rpC"></div><div id="rpS" class="tl-rs"></div><div id="rpB" class="jp-foot"></div>${d.thesis ? `<div class="jtxt"><div class="l">Your thesis at the time</div><div>${esc(d.thesis)}</div></div>` : ''}</div></div>`);
  const at = t => { // what the new day does to the position: opening gaps first, then the stop, then the target
    const b = d.bars[t], hit = (px, lvl, dn) => (dn ? px <= lvl : px >= lvl), long = side > 0;
    if(S.stop && hit(b.o, S.stop, long)) return [b.o, 'opened past your stop'];
    if(d.target && hit(b.o, d.target, !long)) return [b.o, 'opened past your target'];
    if(S.stop && hit(long ? b.l : b.h, S.stop, long)) return [S.stop, 'hit your stop'];
    if(d.target && hit(long ? b.h : b.l, d.target, !long)) return [d.target, 'hit your target'];
  };
  const step = () => { if(S.out != null || S.i >= d.bars.length - 1) return; S.i++; const x = at(S.i); if(x) [S.out, S.why] = x; else if(S.i === d.bars.length - 1){ S.out = d.bars[S.i].c; S.why = 'ran out of candles'; } draw(); };
  const draw = () => {
    const c = document.getElementById('rpC'); if(!c) return;
    const b = d.bars[S.i], n = S.i - d.at, done = S.out != null;
    candles(c, d, S);
    document.getElementById('rpS').innerHTML = done ? `<div class="mgrid">${mb('Your replay', res(S.out), cls((S.out - d.entry) * side))}${mb('What you did', d.exit == null ? 'still open' : risk ? R(d.r) : p1(d.ret), d.exit == null ? '' : cls(d.ret))}${mb('Plan left alone', d.plan_r == null ? '—' : R(d.plan_r), cls(d.plan_r))}${mb('Days in', n)}</div><p class="el-say">Out at ${money(S.out)}: ${esc(S.why)}. ${d.exit != null ? `You really got out at ${money(d.exit)} on ${day(d.exit_day)}. ` : ''}You may remember how this one went, so use it to practise the decision, not to score yourself.</p>`
      : `<div class="tl-q"><b>Day ${n}</b> <span class="mutc">${day(b.t)}, closed at ${money(b.c)}</span> <b class="num ${cls((b.c - d.entry) * side)}">${res(b.c)}</b><span class="spacer"></span><span class="mutc">The rest is hidden. What would you do now?</span></div>`;
    const bar = document.getElementById('rpB'), be = S.stop !== d.entry && (b.c - d.entry) * side > 0;
    bar.innerHTML = done ? `<button class="sm" data-a="again">Start over</button><span class="spacer"></span><button class="sm" data-a="open">Open the entry</button>` : `<button class="sm primary" data-a="hold">Hold one more day</button><button class="sm" data-a="week">Hold 5 days</button><button class="sm" data-a="be" ${be ? '' : 'disabled title="Only once the price is on your side of the entry"'}>Move stop to entry</button><button class="sm" data-a="out">Get out at the close</button><span class="spacer"></span><span class="mutc jsm">Right arrow: one more day</span>`;
    bar.querySelectorAll('[data-a]').forEach(x => x.onclick = () => ({hold: step, week: () => { for(let j = 0; j < 5; j++) step(); }, be: () => { S.stop = d.entry; draw(); }, out: () => { S.out = b.c; S.why = 'you chose to get out'; draw(); },
      again: () => { Object.assign(S, {i: d.at, stop: d.stop, out: null, why: ''}); draw(); }, open: () => SFJ.open(id)})[x.dataset.a]());
  };
  if(keys) removeEventListener('keydown', keys);
  keys = ev => { if(!document.getElementById('rpC') || !document.querySelector('#sfModal.open')){ removeEventListener('keydown', keys); keys = null; return; } if(ev.key === 'ArrowRight' && !ev.target.matches('input,textarea')){ ev.preventDefault(); step(); } };
  addEventListener('keydown', keys);
  requestAnimationFrame(draw);
}
function candles(el, d, S){
  const W = el.clientWidth || 700, H = 300, done = S.out != null, end = done ? d.bars.length - 1 : S.i, seen = d.bars.slice(0, end + 1);
  // Room is kept for days to come, but the scale only knows what's been shown: it can't give the future away.
  const slots = done ? seen.length : Math.max(seen.length + 8, d.at + 22), lv = [d.entry, S.stop, d.target].filter(Boolean);
  let lo = Math.min(...seen.map(b => b.l), ...lv), hi = Math.max(...seen.map(b => b.h), ...lv); const pad = (hi - lo) * .05; lo -= pad; hi += pad;
  const iw = W - 66, bw = iw / slots, X = i => (i + .5) * bw, Y = v => 6 + (hi - v) / (hi - lo) * (H - 28);
  // Level labels sit apart when two prices are close together.
  const lines = [[d.target, 'target', 'var(--gain)'], [d.entry, 'entry', 'var(--txt)'], [S.stop && S.stop !== d.entry ? S.stop : null, 'stop', 'var(--loss)']].filter(l => l[0]).sort((a, b) => b[0] - a[0]);
  let last = -99; const lab = lines.map(l => { const y = Math.max(Y(l[0]) + 4, last + 13); last = y; return y; });
  el.innerHTML = `<div class="vz"><svg height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Daily candles for ${esc(d.ticker)}">${lines.map((l, i) => `<line x1="0" x2="${iw}" y1="${Y(l[0])}" y2="${Y(l[0])}" stroke="${l[2]}" stroke-dasharray="4 4" opacity=".7"/><text x="${iw + 5}" y="${lab[i]}" style="fill:${l[2]}">${l[1]} ${Number(l[0]).toFixed(l[0] < 10 ? 2 : l[0] < 1000 ? 1 : 0)}</text>`).join('')}
    ${done ? `<rect x="${X(S.i) + bw / 2}" y="0" width="${Math.max(0, iw - X(S.i) - bw / 2)}" height="${H - 22}" fill="var(--s3)" opacity=".35"/>` : ''}
    ${seen.map((b, i) => { const up = b.c >= b.o, c = up ? 'var(--gain)' : 'var(--loss)', y = Y(Math.max(b.o, b.c)); return `<g opacity="${i < d.at ? .5 : 1}"><title>${day(b.t)}: open ${b.o}, high ${b.h}, low ${b.l}, close ${b.c}</title><line x1="${X(i)}" x2="${X(i)}" y1="${Y(b.h)}" y2="${Y(b.l)}" stroke="${c}"/><rect x="${X(i) - bw * .32}" y="${y}" width="${Math.max(1, bw * .64)}" height="${Math.max(1, Y(Math.min(b.o, b.c)) - y)}" fill="${c}"/></g>`; }).join('')}
    <line x1="${X(d.at)}" x2="${X(d.at)}" y1="4" y2="${H - 22}" class="ref"/><text x="${X(d.at)}" y="${H - 6}" text-anchor="middle">${day(d.bars[d.at].t)}</text>${end - d.at > 6 ? `<text x="${X(end)}" y="${H - 6}" text-anchor="middle">${day(d.bars[end].t)}</text>` : ''}
    ${done && d.exit != null ? (() => { const i = d.bars.findIndex(b => b.t === d.exit_day); return i < 0 ? '' : `<circle cx="${X(i)}" cy="${Y(d.exit)}" r="5" fill="none" stroke="#D98A1F" stroke-width="2"><title>Your real exit</title></circle>`; })() : ''}
    ${done ? `<circle cx="${X(S.i)}" cy="${Y(S.out)}" r="4" fill="#1FA3CC" stroke="var(--s1)"><title>Your replay exit</title></circle>` : ''}</svg></div>${done ? '<div class="vz-leg" style="margin-top:4px"><span><i style="background:#1FA3CC"></i>replay exit</span>' + (d.exit != null ? '<span><i style="background:#D98A1F"></i>your real exit</span>' : '') + '</div>' : ''}`;
}

// ---------------------------------------------------------- plan form extras --
let ot = null, oseq = 0;
function plan(f){   // {ticker, action, entry, target, stop, horizon}
  const el = document.getElementById('jpOdds'); if(!el) return;
  const key = JSON.stringify(f); if(el.dataset.key === key) return; el.dataset.key = key;
  clearTimeout(ot); const seq = ++oseq, {ticker: tk, entry: e, target: t, stop: s} = f, side = f.action === 'sell' ? -1 : 1;
  const both = tk && e && t && s && (t - e) * side > 0 && (e - s) * side > 0, sizable = tk && e && s && side > 0 && s < e;
  if(!both && !sizable){ el.innerHTML = ''; return; }
  ot = setTimeout(async () => {
    const q = o => new URLSearchParams(o), [o, z] = await Promise.all([
      both ? rawApi('/api/edge/odds?' + q({ticker: tk, entry: e, target: t, stop: s, horizon: f.horizon || 30})).catch(x => ({note: x.message})) : null,
      sizable ? rawApi('/api/risk/size?' + q({ticker: tk, entry: e, stop: s, check: 0})).catch(x => ({error: x.message})) : null]);
    if(seq !== oseq || !el.isConnected) return;
    let h = '';
    if(o) h += `<div class="tl-odds"><div class="tl-oh"><b>${T('first_touch_odds', 'How often has it got there?')}</b><span class="mutc jsm">${o.demo ? 'demo prices' : ''}</span></div>` + (o.target == null ? `<div class="mutc jsm">${esc(o.note || 'Not enough price history.')}</div></div>`
      : `<div class="tl-bar" role="img" aria-label="target ${o.target}%, stop ${o.stop}%, neither ${o.neither}%"><i class="g" style="width:${o.target}%"></i><i class="n" style="width:${o.neither}%"></i><i class="l" style="width:${o.stop}%"></i></div>
        <div class="tl-ok"><span><b class="pos num">${o.target}%</b> target first</span><span><b class="num">${o.neither}%</b> neither</span><span><b class="neg num">${o.stop}%</b> stop first</span></div>
        <div class="jsm mutc">You need the target first about <b>${o.breakeven}%</b> of the time to ${T('breakeven_win_rate', 'break even')}. ${o.enough ? `${esc(tk)} did ${o.target > o.breakeven ? 'better' : 'worse'} than that in its own past (${o.lo} to ${o.hi}% is the plausible range${o.lo < o.breakeven && o.hi > o.breakeven ? ', which includes break-even' : ''}).` : 'Too few separate periods to compare with that.'}
        From ${o.n} start days over ${o.years} years, which overlap so much they count as roughly ${o.independent}. ${o.hold}-day window. What happened from every past day, not a forecast for this trade.</div></div>`);
    if(z) h += z.error ? `<div class="mutc jsm">Position size: ${esc(z.error)}</div>` : `<div class="tl-size"><span>${T('position_size', 'Size within your rules')}: <b class="num">${z.shares}</b> share${z.shares === 1 ? '' : 's'}, <b class="num">${money(z.dollars)}</b>, <b class="num">${money(z.dollars_at_risk)}</b> at risk${z.cap_binding ? ' <span class="mutc">(held down by your max position)</span>' : ''}</span>${z.shares > 0 ? '<button type="button" class="sm" data-use>Use this size</button>' : ''}</div>`;
    el.innerHTML = h;
    const u = el.querySelector('[data-use]'); if(u) u.onclick = () => { const i = document.getElementById('jpZ'); i.value = z.dollars; i.dispatchEvent(new Event('input', {bubbles: true})); };
  }, 350);
}

SF.css(`
.tl-leak p{margin:0;font-size:14px;line-height:1.55}.tl-leak p+p{margin-top:6px}.tl-leak.bad{border-color:var(--loss-b)}
.tl-cur td{background:var(--s2)}.tl-dim th:first-child{width:46%}.tl-dim td{font-size:12px}.tl-tags{white-space:normal;min-width:150px}.tl-tags .chip{margin:1px 3px 1px 0}
@media (max-width:1300px){.tl-3{grid-template-columns:repeat(2,minmax(0,1fr))}.tl-3>:first-child{grid-column:1/-1}}
.tl-week{display:grid;grid-template-columns:270px minmax(0,1fr);gap:14px;align-items:start}@media (max-width:900px){.tl-week{grid-template-columns:minmax(0,1fr)}}
.tl-weeks{display:grid;gap:4px;padding:10px;max-height:720px;overflow:auto}.tl-weeks button{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;text-align:left;background:transparent;border-color:transparent;padding:7px 10px;font-size:12.5px}
.tl-weeks button.on{background:var(--s2);border-color:var(--line2)}.tl-weeks small{flex-basis:100%;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tl-secs{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));border-top:1px solid var(--line)}.tl-secs .subhead{border-top:0}.tl-secs .pad{padding-top:4px;font-size:12.5px}
.tl-row{display:flex;gap:8px;align-items:baseline;padding:2px 0}.tl-row button{flex:none;min-width:58px}.tl-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.tl-form .jp-foot{grid-column:1/-1;margin:0}
.tl-form textarea{min-height:74px;font-family:inherit;font-size:13px}@media (max-width:700px){.tl-form{grid-template-columns:minmax(0,1fr)}}
.tl-add{width:104px;padding:3px 10px;font-size:12px;border-radius:20px}.tl-x{margin-left:6px;opacity:.6}.tl-x:hover{opacity:1}
#sfModalBody:has(.tl-replay){width:min(900px,95vw)}.tl-rs{margin-top:10px}.tl-q{display:flex;gap:8px;align-items:center;flex-wrap:wrap;font-size:13px}
#jpOdds{display:grid;gap:8px}#jpOdds:empty{display:none}.tl-odds{border:1px solid var(--line);border-radius:10px;background:var(--bg2);padding:9px 12px;display:grid;gap:6px}.tl-oh{display:flex;justify-content:space-between;font-size:12.5px}
.tl-bar{display:flex;gap:2px;height:9px}.tl-bar i{border-radius:3px;min-width:1px}.tl-bar .g{background:var(--gain)}.tl-bar .n{background:var(--s3)}.tl-bar .l{background:var(--loss)}.tl-ok{display:flex;gap:6px 16px;flex-wrap:wrap;font-size:12.5px}
.tl-size{display:flex;gap:10px;align-items:center;justify-content:space-between;font-size:12.5px}
`);
return {analytics, weekly, replay, picker, plan, name, tags};
})();
window.SFTrades = SFTrades;

// ----------------------------------------------------------------- glossary --
(() => {
const lab = ['perf', 'Performance → Edge lab'], tr = ['journal', 'Journal → Trade analytics'];
SF.terms.push(
{id: 'score_calibration', term: 'Score calibration', cat: 'stats', short: 'Whether a higher score really was followed by a better return.', body: 'Past calls are sorted by score and cut into equal groups. If the score means something, each group should do better than the one below it.', why: 'An average can look fine while the score itself carries no information. This checks the ranking.', watch: 'Neighbouring groups often swap places by chance. Look at the overall slope and the ranges.', where: lab, related: ['information_coefficient', 'confidence_interval']},
{id: 'information_coefficient', term: 'Information coefficient (rank correlation)', cat: 'stats', short: 'How well a ranking matched what happened next, from -1 to +1. Zero means no link.', body: 'Calls are ranked by score and by later return against SPY, and the two rankings are compared. The weekly version does this inside each week, so a good or bad market can\'t create a link that isn\'t there.', why: 'It uses every call, not only the Buys. For stock signals even +0.05, if steady, is considered useful.', watch: 'One strong week can carry the average. The t-stat shows how steady it was.', where: lab, related: ['spearman', 't_stat', 'score_calibration']},
{id: 'component_attribution', term: 'Component attribution', cat: 'stats', short: 'Which inputs to the score were linked to later returns, together and on their own.', body: '"Rank corr." looks at one input at a time. "On its own" holds the other five steady first, so an input that only copies another drops towards zero. "High − low third" compares the calls with the most and least of it.', why: 'It shows which parts of the score earn their weight.', watch: 'With this many inputs, one or two look good by luck. The verdict column corrects for that.', where: lab, related: ['multiple_testing', 'component_overlap', 'information_coefficient']},
{id: 'component_overlap', term: 'Overlapping inputs', cat: 'stats', short: 'Two inputs that rise and fall together say the same thing twice.', body: 'Each square shows how closely two inputs moved together across past calls. Near +1 they are almost duplicates.', why: 'Two near-copies with 15% weight each act like one idea with 30%.', watch: 'Overlap isn\'t bad by itself. It means the score is less varied than it looks.', where: lab, related: ['component_attribution', 'correlation']},
{id: 'conditional_edge', term: 'Edge by condition', cat: 'stats', short: 'The same signals split by what was true at the time: market mood, sector, size, quality.', body: 'Each row holds the Buy calls made under one condition, using only what was known when the call was made. Groups under the minimum count show only how many calls they have.', why: 'A signal can work in calm markets and fail in choppy ones, which one average hides.', watch: 'Splitting many ways always turns up a few striking groups. The note under the table says how many to expect by luck.', where: lab, related: ['multiple_testing', 'regime']},
{id: 'multiple_testing', term: 'Testing many things at once', cat: 'stats', short: 'Look at enough comparisons and some will look real by pure luck.', body: 'At a 10% level, one in ten comparisons of nothing at all still "passes". The Edge lab counts what it tested, says how many would pass by luck, and uses stricter bars (Benjamini-Hochberg for inputs, a reality check for exit rules).', why: 'It\'s the most common way backtests fool people.', watch: 'Rules you try and drop count too, including in the test box.', where: lab, related: ['overfitting', 'statistical_significance', 'exit_rule_test']},
{id: 'edge_decay', term: 'Edge decay', cat: 'stats', short: 'How the average lead over SPY grows or fades in the days after a call.', body: 'The curve follows the same calls for 20 trading days, so every point is the average of the same group. The boxes show what each stretch added.', why: 'If the gain comes in the first week, holding a month only adds risk.', watch: 'The band widens with time because longer moves are noisier.', where: lab, related: ['excess_return', 'entry_delay']},
{id: 'entry_delay', term: 'Entry delay', cat: 'stats', short: 'What happens to the result if you act one, two or three days late.', body: 'The same calls are bought later and sold on the original day, then compared one by one with acting at once.', why: 'If a day\'s delay ruins the result, the signal is only useful to people watching all day.', watch: 'Being late sometimes helps by luck. Check whether the range of the change includes zero.', where: lab, related: ['edge_decay']},
{id: 'exit_rule_test', term: 'Exit rule test', cat: 'stats', short: 'Replays every past Buy call under many stop, target and holding-time rules.', body: 'Uses daily candles. If one day touched both the stop and the target the stop counts, and a price that opens past the stop fills at the open. The best rule on older calls is then tried on newer ones it never saw.', why: 'Exits are easy to change, so it\'s worth knowing whether they matter.', watch: 'The best of 200 rules is partly the luckiest of 200.', where: lab, related: ['out_of_sample', 'multiple_testing', 'trailing_stop', 'atr']},
{id: 'mfe', term: 'Best point while held (MFE)', cat: 'risk', short: 'The furthest a trade went in your favour before you got out. Short for maximum favourable excursion.', body: 'Shown in percent or in R. On the entry day only the close counts, and on the exit day only the open and your exit, because daily candles can\'t show the order of events.', why: 'Compared with your exit it shows how much of each move you keep.', watch: 'Nobody sells the top. Judge the average, not single trades.', where: tr, related: ['mae', 'left_on_table', 'r_multiple']},
{id: 'mae', term: 'Worst point while held (MAE)', cat: 'risk', short: 'The furthest a trade went against you before you got out. Short for maximum adverse excursion.', body: 'If winners rarely fall more than half an R before working, a stop at a full R leaves room to spare. If they often come close to the stop, a tighter one would cut them off.', why: 'It\'s the evidence for where a stop belongs.', watch: 'It needs a few dozen trades before it says much.', where: tr, related: ['mfe', 'stop_placement', 'stop_loss']},
{id: 'left_on_table', term: 'Left on the table', cat: 'risk', short: 'The gap between the best point of a trade and where you got out, in R.', body: 'A trade that reached +3R and was sold at +2R left 1R. The headline figure is the middle winner.', why: 'Large numbers point to selling too late after a turn. Small ones with small wins can mean selling too early, which "Plan alone" shows.', watch: 'Some is unavoidable. A trailing stop always gives some back.', where: tr, related: ['mfe', 'plan_gap', 'trailing_stop']},
{id: 'trade_efficiency', term: 'Entry and exit efficiency', cat: 'risk', short: 'Where in the trade\'s price range you got in and out. 100% is perfect.', body: 'Entry efficiency is high when the price barely fell below your entry. Exit efficiency is high when you sold near the top of the range reached while you held.', why: 'It splits "bad timing" into the two halves you can work on.', watch: 'Stopped trades have low exit efficiency by definition.', where: tr, related: ['mfe', 'mae']},
{id: 'plan_gap', term: 'Plan left alone', cat: 'psych', short: 'What a trade would have made if you had only followed the stop, target and horizon you wrote down.', body: 'Your plan is replayed on daily candles with no decisions along the way, then compared with your real result.', why: 'If your plans beat you, the problem is stepping in, not picking.', watch: 'News can justify stepping in. Look at the average.', where: tr, related: ['left_on_table', 'process_vs_outcome', 'trade_replay']},
{id: 'stop_placement', term: 'Stop placement', cat: 'risk', short: 'Whether your stops sit in the right place, judged by what happened after they were hit.', body: 'The table replays your trades with the stop closer or further. Share count stays the same, so a stop twice as far loses twice as much when hit.', why: 'Being stopped out just before a recovery, again and again, means stops are inside the normal noise.', watch: 'Some recoveries always happen. A wider stop needs a smaller position to risk the same money.', where: tr, related: ['stop_loss', 'mae', 'atr']},
{id: 'payoff_ratio', term: 'Payoff ratio', cat: 'risk', short: 'Average win divided by average loss.', body: 'At 2, one win pays for two losses. Together with your win rate it decides whether you make money.', why: 'A 40% win rate is fine with a payoff of 2 and losing with a payoff of 1.', watch: 'One huge win can lift it a lot.', where: tr, related: ['breakeven_win_rate', 'expectancy']},
{id: 'breakeven_win_rate', term: 'Break-even win rate', cat: 'risk', short: 'How often you must win for wins to cover losses.', body: 'One divided by (1 + reward:risk). Risking $1 to make $2 needs 33%. Risking $1 to make $1 needs 50%.', why: 'It turns a stop and target into a question you can check against history.', watch: 'Costs and price gaps push the real figure a little higher.', where: ['journal', 'Trade plan'], related: ['reward_risk_ratio', 'payoff_ratio', 'first_touch_odds']},
{id: 'losing_streak', term: 'Normal losing run', cat: 'risk', short: 'The longest run of losses you should expect from luck alone, given your win rate.', body: 'With 100 trades and a 50% win rate, six or seven losses in a row is ordinary.', why: 'Knowing it in advance helps you not to change a sound approach, or double your size, in the middle of a normal run.', watch: 'It assumes each trade is independent. Trades in the same market often lose together.', where: tr, related: ['revenge_trading', 'win_rate']},
{id: 'setup_tag', term: 'Setup tag', cat: 'psych', short: 'A label for the kind of trade: breakout, pullback, earnings, or your own.', body: 'Pick one or more when you write the plan. The journal then shows how each kind has gone.', why: 'Most people are good at one or two kinds of trade and pay for the rest.', watch: 'Tag before you know the result.', where: ['journal', 'Trade plan'], related: ['mistake_cost', 'trading_journal']},
{id: 'mistake_cost', term: 'Cost of a mistake', cat: 'psych', short: 'How much worse trades with a given mistake did, in R.', body: 'Entry mistakes (chasing, no plan, too big) are compared with your trades that had none. Exit mistakes (holding past the stop, cutting a winner) are compared with what your own plan would have made, because those can only be seen in the result. Some are spotted from your numbers, others you tag yourself.', why: 'It ranks habits by what they cost, so you can work on one.', watch: 'Mistakes come in groups, so one trade can count under several.', where: tr, related: ['r_multiple', 'setup_tag', 'plan_gap']},
{id: 'weekly_review', term: 'Weekly review', cat: 'psych', short: 'A short look back at the week\'s decisions, judged by how they were made.', body: 'The app gathers what you opened and closed, rule breaks and plans going stale. You add what went well, what you\'d undo and one thing to work on. Next week it asks whether you did.', why: 'A single trade teaches little. Patterns show over weeks.', watch: 'A winning week can hide poor decisions, and the other way round.', where: ['journal', 'Journal → Weekly review'], related: ['process_vs_outcome', 'trading_journal']},
{id: 'trade_replay', term: 'Trade replay', cat: 'psych', short: 'Step through one of your trades a day at a time with the future hidden.', body: 'You see the chart as it was, with your stop and target drawn, and choose to hold, get out or move the stop. At the end it compares your choices with what you did and with the plan left alone.', why: 'It\'s practice at the hardest part, deciding while a trade is open.', watch: 'If you remember the trade, it\'s practice, not proof.', where: tr, related: ['plan_gap']},
{id: 'first_touch_odds', term: 'Target or stop first', cat: 'risk', short: 'How often this stock\'s own past reached your target distance before your stop distance.', body: 'From every day in up to five years, it checks which level came first within your horizon. A day that touched both counts as the stop. Start days overlap heavily, so the range uses the number of separate periods, not the number of days.', why: 'It shows when a target is unlikely in the time allowed, or a stop is inside the normal noise.', watch: 'It ignores today\'s news and trend, and the next five years needn\'t look like the last. It isn\'t a forecast.', where: ['journal', 'Trade plan'], related: ['breakeven_win_rate', 'reward_risk_ratio']}
);
})();
