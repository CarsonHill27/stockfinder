// report module — Strategy report card + "Ready for real money?" gate.
// v3.0: the gate grades the signal track record (every past Buy / Strong Buy call
// as a hypothetical equal-weight buy, held a fixed number of trading days, vs SPY).
// Registers only at load time; every app.js helper is used inside functions.
'use strict';

const RC = { h: '5', data: null };
const RC_TONE = { ready: 'pos', not_yet: 'amb', failing: 'neg' };
const RC_ICON = { ready: 'check', not_yet: 'clock', failing: 'x' };
const RC_WF = { holds: ['Holds up', 'pos'], degrades: ['Degrades', 'amb'], fails: ['Fails', 'neg'],
  no_signal: ['No signal', 'neg'], insufficient: ['Collecting', 'mutc'] };

SF.css(`
.rc-top{display:grid;grid-template-columns:auto minmax(0,1fr);gap:16px;align-items:start}
.rc-verdict{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:4px;min-width:132px;padding:12px 16px;border-radius:12px;border:1px solid var(--line);background:var(--panel2)}
.rc-verdict .ico{width:22px;height:22px}
.rc-verdict b{font-size:20px;font-weight:700;line-height:1.1;white-space:nowrap}
.rc-verdict small{font-size:10.5px;color:var(--mut);}
.rc-verdict.pos{background:var(--gain-t);border-color:var(--gain-b);color:var(--green)}
.rc-verdict.amb{background:var(--warn-t);border-color:var(--warn-b);color:var(--amber)}
.rc-verdict.neg{background:var(--loss-t);border-color:var(--loss-b);color:var(--red)}
.rc-sum{font-size:13px;line-height:1.6;margin:0 0 10px}
.rc-prog{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 18px}
.rc-prog .lbl{display:flex;justify-content:space-between;font-size:11.5px;color:var(--mut)}
.rc-prog .lbl b{color:var(--txt);font-weight:600}
.rc-prog .pbar i{display:block;height:100%;border-radius:6px;background:linear-gradient(90deg,var(--accent),var(--accent2))}
.rc-prog .pbar i.done{background:var(--green)}
.rc-checks{list-style:none;margin:0;padding:4px 0}
.rc-checks li{display:grid;grid-template-columns:22px minmax(0,1fr);gap:8px;padding:8px 16px;border-bottom:1px solid var(--line)}
.rc-checks li:last-child{border-bottom:none}
.rc-checks .ci{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;border-radius:50%;margin-top:1px}
.rc-checks .ci.pos{background:var(--gain-t)}.rc-checks .ci.neg{background:var(--loss-t)}.rc-checks .ci.mutc{background:var(--panel2)}
.rc-checks .t{font-weight:600;font-size:12.5px}
.rc-checks .d{font-size:11.5px;color:var(--mut);line-height:1.45}
.rc-kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(136px,1fr));gap:8px;padding:12px 16px}
.rc-kv>div{background:var(--panel2);border:1px solid var(--line);border-radius:9px;padding:8px 10px;min-width:0}
.rc-kv .k{color:var(--mut);font-size:10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rc-kv .v{font-size:16px;font-weight:700;white-space:nowrap}
.rc-kv .v.tight{font-size:14px;letter-spacing:-.2px}
.rc-kv .s{font-size:11px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rc-ci{padding:4px 16px 14px}
.rc-ci .bar{position:relative;height:22px;margin:6px 0 2px}
.rc-ci .axis{position:absolute;left:0;right:0;top:10px;height:2px;background:var(--panel2);border-radius:2px}
.rc-ci .zero{position:absolute;top:2px;bottom:2px;width:1px;background:var(--mut)}
.rc-ci .rng{position:absolute;top:7px;height:8px;border-radius:5px;opacity:.85}
.rc-ci .rng.pos{background:var(--green)}.rc-ci .rng.neg{background:var(--red)}.rc-ci .rng.amb{background:var(--amber)}
.rc-ci .dot{position:absolute;top:5px;width:12px;height:12px;margin-left:-6px;border-radius:50%;background:var(--txt);border:2px solid var(--panel)}
.rc-ci .ax{position:relative;height:14px;font-size:10.5px;color:var(--mut)}
.rc-ci .ax span{position:absolute;transform:translateX(-50%);white-space:nowrap}
.rc-plain{font-size:12px;color:var(--mut);line-height:1.5;margin-top:6px}
.rc-hints{margin:0;padding:10px 16px 12px 34px;font-size:12.5px;line-height:1.55}
.rc-hints li{margin:2px 0}
.rc-strip{display:flex;align-items:center;gap:12px;padding:10px 16px}
.rc-strip>*{flex:none}
.rc-strip .rc-verdict{flex-direction:row;min-width:0;padding:5px 12px;gap:7px;border-radius:20px}
.rc-strip .rc-verdict b{font-size:13px}
.rc-strip .rc-verdict .ico{width:15px;height:15px}
.rc-strip .meta{font-size:12px;color:var(--mut);display:flex;gap:6px 14px;white-space:nowrap}
.rc-strip .meta b{color:var(--txt);font-weight:600}
.rc-strip .txt{flex:1 1 0;min-width:0;font-size:12.5px;color:var(--mut);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rc-dash{display:flex;justify-content:flex-end;margin:-4px 0 10px}
.rc-dash .chip{cursor:pointer;font-size:11px;padding:2px 9px}
.rc-dash .chip:hover{border-color:var(--line2);color:var(--txt)}
@media (max-width:820px){.rc-top{grid-template-columns:1fr}.rc-prog{grid-template-columns:1fr}.rc-strip{flex-wrap:wrap}.rc-strip .txt{flex-basis:100%}}
`);

// ------------------------------------------------------------- helpers ----
function rcPct(n, d=2){ return (n==null||isNaN(n)) ? '—' : (n>=0?'+':'')+Number(n).toFixed(d)+'%'; }
function rcVerdict(v, small){
  const tone=RC_TONE[v.status]||'amb';
  return `<div class="rc-verdict ${tone}" title="Readiness verdict">${ic(RC_ICON[v.status]||'clock', small?15:22)}<b>${esc(v.label)}</b>${small?'':`<small>${v.passed}/${v.total} checks passed</small>`}</div>`;
}
function rcBar(label, have, need, unit){
  const p=Math.max(0,Math.min(100, need? have/need*100 : 100));
  return `<div><div class="lbl"><span>${label}</span><span><b>${unit==='d'?Math.floor(have):have}</b> / ${need}${unit==='d'?' days':''}</span></div>
    <div class="pbar"><i class="${p>=100?'done':''}" style="width:${p.toFixed(1)}%"></i></div></div>`;
}
function rcCheckIcon(p){ return p===true ? `<span class="ci pos">${ic('check',12)}</span>` : p===false ? `<span class="ci neg">${ic('x',12)}</span>` : `<span class="ci mutc" title="Not enough data yet">${ic('clock',12)}</span>`; }

function rcCI(s){
  if(s.ci_low==null || s.mean==null) return `<div class="rc-ci"><div class="rc-plain">${esc(s.plain||'No judged calls with a SPY comparison yet.')}</div></div>`;
  const lo=Math.min(s.ci_low,0,s.mean), hi=Math.max(s.ci_high,0,s.mean), pad=(hi-lo)*0.12||1;
  const a=lo-pad, b=hi+pad, x=v=>((v-a)/(b-a)*100).toFixed(2)+'%';
  const tone=s.ci_low>0?'pos':s.ci_high<0?'neg':'amb';
  return `<div class="rc-ci">
    <div class="lbl mutc" style="font-size:11.5px">${T('confidence_interval','90% confidence range')} of the average call vs SPY, after costs${s.method==='week_blocks'?` · resampled by week (${s.blocks} weeks)`:''} ${s.n<10?'<span class="chip amb" style="margin-left:4px">tiny sample</span>':''}</div>
    <div class="bar"><span class="axis"></span><span class="rng ${tone}" style="left:${x(s.ci_low)};width:calc(${x(s.ci_high)} - ${x(s.ci_low)})"></span>
      <span class="zero" style="left:${x(0)}" title="0 = same as SPY"></span><span class="dot" style="left:${x(s.mean)}" title="average ${rcPct(s.mean)}"></span></div>
    <div class="ax"><span style="left:${x(s.ci_low)}">${rcPct(s.ci_low,1)}</span>${Math.abs(s.ci_low)>(b-a)*0.08&&Math.abs(s.ci_high)>(b-a)*0.08?`<span style="left:${x(0)}">0</span>`:''}<span style="left:${x(s.ci_high)}">${rcPct(s.ci_high,1)}</span></div>
    <div class="rc-plain">${esc(s.plain||'')}</div></div>`;
}

function rcKV(k, v, c, s){ return `<div><div class="k">${k}</div><div class="v num ${c||''}">${v}</div>${s?`<div class="s">${s}</div>`:''}</div>`; }
function rcStats(d){
  const st=d.stats||{}, tr=d.track||{}, t=tr.stats||{}, cv=tr.curve||{};
  const pf=t.profit_factor_inf?'∞':(t.profit_factor==null?'—':t.profit_factor.toFixed(2));
  return `<div class="rc-kv">
    ${rcKV(`${T('win_rate','Win rate')}`, t.win_rate==null?'—':t.win_rate+'%', t.win_rate==null?'':t.win_rate>=50?'pos':'neg', `${t.wins||0} up · ${t.losses||0} down`)}
    ${rcKV(T('profit_factor','Profit factor'), pf, t.profit_factor_inf||t.profit_factor>1?'pos':t.profit_factor==null?'':'neg', 'gains ÷ losses')}
    ${rcKV(T('expectancy','Expectancy'), rcPct(t.expectancy_pct), cls(t.expectancy_pct), 'per call, after costs')}
    ${rcKV('Avg win / loss', t.avg_win_pct==null&&t.avg_loss_pct==null?'—':`<span class="pos">${rcPct(t.avg_win_pct,1)}</span> <span class="mutc">/</span> <span class="neg">${rcPct(t.avg_loss_pct,1)}</span>`, 'tight', 'per call, after costs')}
    ${rcKV(T('benchmark','vs SPY'), rcPct(st.mean_gross), cls(st.mean_gross), st.mean==null?'same holding days':`${rcPct(st.mean)} after costs`)}
    ${rcKV(T('t_stat','t-stat'), st.t==null?'—':sgn(st.t,2), st.t==null?'':Math.abs(st.t)>=2?(st.t>0?'pos':'neg'):'mutc', st.n?`${st.n} calls`:'')}
    ${rcKV(T('max_drawdown','Drawdown'), cv.max_drawdown_pct==null?'—':Number(cv.max_drawdown_pct).toFixed(1)+'%', cv.max_drawdown_pct>d.config.max_drawdown_pct?'neg':'', `limit ${d.config.max_drawdown_pct}%`)}
    ${rcKV('Beat SPY', t.beat_spy_rate==null?'—':t.beat_spy_rate+'%', t.beat_spy_rate==null?'':t.beat_spy_rate>=50?'pos':'neg', 'of calls, after costs')}
  </div>`;
}

function rcFmtD(ts){ try{ return new Date(ts).toLocaleDateString(undefined,{month:'short',day:'numeric'}); }catch{ return '—'; } }
function rcTrack(d){
  const tr=d.track||{}, cv=tr.curve||{}, h=tr.horizon_days||10;
  const chart=equityChart(cv.points||[], cv.start, {label:'Following every call', startLabel:`${money(cv.start||10000)} start`,
    empty:`The curve starts once the first call is ${h} trading days old.`});
  const rows=(tr.recent||[]).map(c=>`<tr><td>${tkLink(c.ticker)}</td><td><span class="rating ${ratingClass(c.rating)}">${esc(c.rating)}</span></td>
      <td class="mutc">${rcFmtD(c.called_at)} → ${rcFmtD(c.exit_at)}</td><td class="num ${cls(c.net_pct)}">${rcPct(c.net_pct,1)}</td>
      <td class="num mutc">${rcPct(c.spy_pct,1)}</td><td class="num ${cls(c.excess_net_pct)}"><b>${rcPct(c.excess_net_pct,1)}</b></td></tr>`).join('');
  const br=tr.by_rating||{}, rr=r=>{ const x=br[r]||{}; return x.n?`<span class="chip"><span class="rating ${ratingClass(r)}" style="margin-right:4px">${esc(r)}</span>${x.n} calls · ${rcPct(x.expectancy_pct,2)} avg · beat SPY ${x.beat_spy_rate==null?'—':x.beat_spy_rate+'%'}</span>`:''; };
  const lim=(d.config||{}).max_unpriced_pct??5;
  const counts=[`<b>${tr.judged||0}</b> judged`, tr.pending?`${tr.pending} still inside their ${h}-day window`:'',
    tr.off_hours_entries?`${tr.off_hours_entries} called outside market hours, so bought at the next open`:'',
    tr.unpriced?`<span class="${tr.unpriced_pct>lim?'neg':''}">${tr.unpriced} couldn't be priced (left out; over ${lim}% blocks Ready)</span>`:''].filter(Boolean).join(' · ');
  return `<div class="grid g2" style="gap:0;border-top:1px solid var(--line)">
      <div style="border-right:1px solid var(--line);min-width:0"><div class="subhead mutc" style="border-top:none">Equal-weight curve · every call vs the same money in SPY</div>
        <div class="pad">${chart}</div>
        <div class="pad mutc" style="font-size:11.5px;padding-top:0">${counts}${cv.slots?` · Marked to market daily. Each call gets 1/${cv.slots} of the account (the typical number open at once), trimmed on busier days so the total never tops 100%.`:''}</div>
        <div class="pad" style="display:flex;gap:6px;flex-wrap:wrap;padding-top:0">${rr('Strong Buy')}${rr('Buy')}</div></div>
      <div style="min-width:0"><div class="subhead mutc" style="border-top:none">Latest judged calls · after costs</div>
        <div style="overflow-x:auto"><table class="tight"><thead><tr><th>Ticker</th><th>Call</th><th>Held</th><th>Return</th><th>SPY</th><th>vs SPY</th></tr></thead>
          <tbody>${rows||`<tr><td colspan="6" class="empty">No call is ${h} trading days old yet. Keep scanning.</td></tr>`}</tbody></table></div></div>
    </div>`;
}

function rcSignalTable(sig){
  const h=RC.h, rows=(sig.buckets||[]).map(b=>{ const x=b.horizons[h];
    if(!x) return `<tr><td><span class="rating ${ratingClass(b.rating)}">${esc(b.rating)}</span></td><td colspan="6" class="mutc">no ${h}-day results yet</td></tr>`;
    return `<tr><td><span class="rating ${ratingClass(b.rating)}">${esc(b.rating)}</span></td><td class="num">${x.n}</td>
      <td class="num ${cls(x.avg)}">${rcPct(x.avg)}</td><td class="num">${x.win_rate}%</td><td class="num mutc">${rcPct(x.avg_spy)}</td>
      <td class="num ${cls(x.avg_excess)}"><b>${rcPct(x.avg_excess)}</b></td><td class="num">${x.beat_spy_rate==null?'—':x.beat_spy_rate+'%'}</td></tr>`; }).join('');
  return `<div style="overflow-x:auto"><table class="tight"><thead><tr><th>Rating</th><th>Calls</th><th>Avg ${Q('forward_return')}</th><th>Win %</th><th>SPY same days</th><th>vs SPY</th><th>Beat SPY</th></tr></thead>
    <tbody>${rows||`<tr><td colspan="7" class="empty">${esc(sig.note||'No forward returns yet.')}</td></tr>`}</tbody></table></div>`;
}
function rcSetH(h){ RC.h=String(h); const el=document.getElementById('rcSig'); if(el&&RC.data) el.innerHTML=rcSignalTable(RC.data.signals);
  document.querySelectorAll('#rcHz .seg').forEach(b=>b.classList.toggle('on', b.dataset.h===RC.h)); }

function rcWF(wf){
  const [lbl,tone]=RC_WF[wf.status]||[wf.status,'mutc'], ho=wf.holdout;
  const folds=(wf.folds||[]).map(f=>`<tr><td>Fold ${f.fold}</td><td class="num">${f.train_n}</td><td class="num">${f.test_n}</td>
    <td class="num ${cls(f.oos_corr)}"><b>${sgn(f.oos_corr,2)}</b></td><td class="num mutc">${sgn(f.current_corr,2)}</td></tr>`).join('');
  return `<div class="pad" style="padding-bottom:10px"><span class="chip ${tone==='mutc'?'':tone}">${lbl}</span>
      <span style="font-size:12.5px;margin-left:6px">${esc(wf.reason||'')}</span>
      ${ho?`<div class="mutc" style="font-size:11.5px;margin-top:6px">Holdout: tuned on the oldest ${ho.train_n} calls, tested on the newest ${ho.test_n} (${T('out_of_sample','out-of-sample')}). In-sample corr ${sgn(ho.in_sample_corr,2)} → unseen ${sgn(ho.out_of_sample_corr,2)}; current weights on the same unseen calls ${sgn(ho.current_oos_corr,2)}. Each call is scored on its fixed ${wf.label_horizon_days||10}-day return${ho.embargoed?`; ${ho.embargoed} older calls whose window ran into the test period were left out of training`:''}.</div>`:''}</div>
    ${folds?`<table class="tight" style="border-top:1px solid var(--line)"><thead><tr><th>${T('walk_forward','Walk-forward')} fold</th><th>Trained on</th><th>Tested on</th><th>Unseen corr ${Q('spearman')}</th><th>Current weights</th></tr></thead><tbody>${folds}</tbody></table>`:''}`;
}

// ------------------------------------------------------------- panels ----
function rcPanel(d){
  RC.data=d;
  const v=d.verdict, p=d.progress, sig=d.signals||{}, wf=d.walk_forward||{}, tr=d.track||{}, h=tr.horizon_days||10;
  const pc=p.calls||p.trades;
  const demo=d.demo?'<span class="chip amb" title="Illustrative demo data">demo data</span>':'';
  return `${ph('shield', `Strategy report card ${Q('readiness_gate')}`, 'Ready for real money? The data decides, not a feeling.',
      `${demo}<button class="sm" onclick="rcRefresh()" title="Rebuild now">↻</button>`)}
    <div class="pad rc-top">${rcVerdict(v)}
      <div style="min-width:0"><p class="rc-sum">${esc(d.summary)}</p>
        <div class="rc-prog">${rcBar('Judged calls', pc.have, pc.need)}${rcBar('Days of history', p.days.have, p.days.need, 'd')}</div>
        ${p.pace_per_week?`<div class="mutc" style="font-size:11px;margin-top:6px">Pace: ${p.pace_per_week} judged calls / week</div>`:''}</div></div>
    <div class="grid g2" style="gap:0;border-top:1px solid var(--line)">
      <div style="border-right:1px solid var(--line);min-width:0"><div class="subhead mutc" style="border-top:none">Checklist · ${v.passed} passed · ${v.pending} waiting on data</div>
        <ul class="rc-checks">${d.checks.map(c=>`<li>${rcCheckIcon(c.pass)}<div><div class="t">${esc(c.label)} ${c.term?Q(c.term):''}</div><div class="d">${esc(c.detail)}</div></div></li>`).join('')}</ul></div>
      <div style="min-width:0"><div class="subhead mutc" style="border-top:none">Key stats · ${T('signal_track_record','signal track record')}</div>${rcStats(d)}${rcCI(d.stats||{})}</div>
    </div>
    ${d.hints&&d.hints.length?`<div class="subhead mutc">What would change the verdict</div><ul class="rc-hints">${d.hints.map(h=>`<li>${esc(h)}</li>`).join('')}</ul>`:''}
    <div class="subhead mutc">${T('signal_track_record','Signal track record')} · every Buy / Strong Buy call, bought at the call's price (or the next open if called outside market hours) and sold ${h} trading days later</div>${rcTrack(d)}
    <div class="subhead mutc" style="display:flex;align-items:center;gap:10px">Signals by rating · forward return vs SPY
      <span class="spacer" style="flex:1"></span><span class="segs sm" id="rcHz">${(sig.horizons||[1,5,20]).map(h=>`<button class="seg${String(h)===RC.h?' on':''}" data-h="${h}" onclick="rcSetH(${h})">${h}d</button>`).join('')}</span></div>
    <div id="rcSig">${rcSignalTable(sig)}</div>
    ${(sig.notes||[]).length?`<div class="pad mutc" style="font-size:11.5px;padding-top:8px;padding-bottom:4px">${sig.notes.map(esc).join(' ')}</div>`:''}
    <div class="subhead mutc">Walk-forward check · do tuned weights hold up on unseen data?</div>${rcWF(wf)}
    <div class="footnote">${d.demo?'<span class="amb">Demo data.</span> ':''}This is a backtest of the signals, not a promise. Each non-degen Buy / Strong Buy call is a hypothetical equal-weight buy at the call's price, sold ${h} trading days later and compared with SPY over the same days; a repeat call on a ticker that's still "held" isn't counted twice. Calls made outside market hours are bought at the next regular open, and SPY is always priced at the same moment as the stock. "After costs" subtracts ${(tr.cost_pct??d.stats.cost_pct??0.2).toFixed(2)}% per call for spread and slippage. Bootstrap ${T('confidence_interval','confidence range')}: 2,000 resamples of whole weeks of calls, fixed seed. ${esc(d.disclaimer||'')}</div>`;
}

async function rcLoad(el, force){
  if(!el) return;
  try{
    const d = force ? await post('/api/report/refresh') : await api('/api/report/card');
    if(!el.isConnected) return;
    el.innerHTML = rcPanel(d); bindEqChart();
  }catch(e){ if(el.isConnected) el.innerHTML = ph('shield','Strategy report card')+`<div class="note">Couldn't build the report card: ${esc(e.message)}</div>`; }
}
async function rcRefresh(){
  const el=document.getElementById('rcPanel'); if(!el) return;
  const b=el.querySelector('.panel-h button[onclick="rcRefresh()"]'); if(b){ b.disabled=true; b.innerHTML='<span class="loader sm"></span>'; }
  await rcLoad(el, true); toast('Report card rebuilt');
}

// Performance page: the full card goes first.
(SF.after.perf = SF.after.perf || []).push(async viewEl => {
  if(!viewEl || document.getElementById('rcPanel')) return;
  viewEl.insertAdjacentHTML('afterbegin', `<div class="panel" id="rcPanel" style="margin-bottom:14px">${ph('shield','Strategy report card','Ready for real money?')}<div class="note"><span class="loader"></span> weighing the evidence…</div></div>`);
  await rcLoad(document.getElementById('rcPanel'));
  if(RC.scroll){ RC.scroll=false; document.getElementById('rcPanel')?.scrollIntoView({block:'start'}); }
});

// Dashboard: one subtle chip, no extra panel.
(SF.after.dashboard = SF.after.dashboard || []).push(async viewEl => {
  if(!viewEl) return;
  let d; try{ d=await api('/api/report/card'); }catch(e){ return; }
  if(STATE.view!=='dashboard' || document.getElementById('rcDash')) return;
  const v=d.verdict, tone=RC_TONE[v.status]||'amb';
  const stats=viewEl.querySelector('.stats'); if(!stats) return;
  stats.insertAdjacentHTML('beforebegin', `<div class="rc-dash" id="rcDash"><span class="chip ${tone}" onclick="rcOpen()" title="${esc(d.summary)}">${ic(RC_ICON[v.status]||'clock',11)} Strategy report card: ${esc(v.label)} · ${v.passed}/${v.total} checks</span></div>`);
});

function rcOpen(){ RC.scroll=true; go('perf'); }

SF.cmds.push({label:'Open strategy report card', icon:'shield', hint:'action', run: rcOpen});
SF.prefetch.push('/api/report/card');

// ------------------------------------------------------------ glossary ----
SF.terms.push(
{id:'signal_track_record', term:'Signal track record', cat:'stats', short:'How the signals would have done if you had bought every Buy and Strong Buy call and sold it a fixed number of trading days later.',
 body:'Every past non-degen Buy / Strong Buy call from your saved scans counts as a hypothetical buy at the price when it was called, held for a fixed number of trading days (10 by default) and compared with SPY priced at the same moments, minus a small round-trip cost. A call made outside market hours (pre-market, after-hours, a weekend scan) is bought at the next regular open instead, so an overnight gap is never counted as a gain. Each call gets an equal slice of a pretend $10,000, so no single name dominates. While a ticker is still "held", repeat calls on it aren\'t counted again. Every called ticker is priced from daily bars, so names that stopped showing up in scans still count.',
 why:'It is what the report card grades: did following the signals beat simply holding the S&P 500?', watch:'It\'s a backtest of the signals, not a promise. It assumes you bought at the exact price of the call and ignores taxes; real fills and timing are a bit worse.', where:['perf','Performance → Report card'], related:['readiness_gate','benchmark','max_drawdown','slippage']},
{id:'expectancy', term:'Expectancy', cat:'stats', short:'What the average call makes or loses, after costs.',
 body:'Expectancy = win rate × average win − loss rate × average loss. It folds win rate and the size of wins and losses into one number, so a 40% win rate with big winners can still have positive expectancy. Because every call in the track record gets the same slice of money, it\'s shown as a % per call.',
 why:'The report card shows it for the signal track record.', watch:'A positive expectancy that still trails SPY over the same days isn\'t an edge. Compare with the benchmark.', where:['perf','Performance → Report card'], related:['profit_factor','win_rate','benchmark']},
{id:'profit_factor', term:'Profit factor', cat:'stats', short:'Total gains from winning calls ÷ total losses from losing calls. Above 1 = makes money overall.',
 body:'1.5 means every $1 lost came with $1.50 won. Below 1 the strategy loses money. With no losing calls yet it is undefined (shown as ∞). That is a small-sample artefact, not perfection.',
 why:'A quick read on whether winners pay for losers.', watch:'Very high values on a handful of calls are almost always luck. Read it with the call count.', where:['perf','Performance → Report card'], related:['expectancy','win_rate']},
{id:'confidence_interval', term:'Confidence interval (90% range)', cat:'stats', short:'The range the true average is plausibly in, given how few and how noisy the results are.',
 body:'StockFinder uses a <b>week-block bootstrap</b>: it re-draws whole calendar weeks of judged calls with replacement 2,000 times, averages each draw, and keeps the middle 90% of those averages. Whole weeks, because calls made in the same week ride the same market and aren\'t independent. Few calls or wild swings → a wide range. If the whole range is above 0, beating SPY after costs is unlikely to be luck; if it crosses 0, it could easily be luck.',
 why:'The report card\'s "edge unlikely to be luck" check needs the lower end above zero.', watch:'90% means 1 in 10 lucky strategies still clears the bar, and the past range says nothing about a changed market.', where:['perf','Performance → Report card'], related:['statistical_significance','t_stat','readiness_gate']},
{id:'statistical_significance', term:'Statistical significance', cat:'stats', short:'A result too big and too consistent to be explained by random luck alone.',
 body:'Here: the per-call edge vs SPY after costs counts as significant when its 90% confidence range sits entirely above zero (roughly t ≥ 1.65). Not significant does not mean "no edge". It means "can\'t tell yet". The card estimates how many calls the current edge would need to get there.',
 why:'Ten good calls feel convincing; significance is how you check that feeling.', watch:'Checking every day and stopping the first time it looks significant inflates false positives. Decide the sample size first (report_card.min_trades in config).', where:['perf','Performance → Report card'], related:['confidence_interval','t_stat','overfitting']},
{id:'walk_forward', term:'Walk-forward test', cat:'stats', short:'Repeatedly tune on the past, then test on the next slice of time the tuning never saw.',
 body:'The card holds back the newest ~30% of scored calls, tunes weights on the older 70%, and checks them on the newest. Each call is scored on its return over the same fixed holding window as the track record, and older calls whose window runs into the test period are left out of training so no future prices leak in. It also runs anchored folds (train on everything up to a date, test on the next stretch). Weights are only trusted if they still rank unseen calls well and the out-of-sample score didn\'t collapse vs in-sample.',
 why:'It mimics how you\'d actually use the tuner: tune now, live with it next month.', watch:'A big gap between in-sample and out-of-sample means the fit learned noise.', where:['perf','Performance → Report card'], related:['out_of_sample','overfitting','weights']},
{id:'survivorship_bias', term:'Survivorship bias', cat:'stats', short:'Judging only the names that are still around, which makes any record look better than it was.',
 body:'If calls on names that faded away (stopped showing up in scans, got delisted, crashed) silently drop out, the track record only grades the survivors. The report card prices every called ticker from daily bars, counts calls it can\'t price, and refuses "Ready" when more than 5% of calls couldn\'t be priced.',
 why:'A record of survivors overstates the edge, sometimes by a lot.', watch:'If the coverage check fails, the fix is data (daily prices for those names), not patience.', where:['perf','Performance → Report card'], related:['signal_track_record','readiness_gate']},
{id:'readiness_gate', term:'Readiness gate ("Ready for real money?")', cat:'stats', short:'A checklist the signal track record must fully pass before the app calls it ready: enough calls and days, (almost) every call priced, beats SPY after costs, edge unlikely to be luck, drawdown within limit, holds up on unseen data.',
 body:'<b>Ready</b> = every check passes. <b>Not yet</b> = something is still unknown or unproven (most often: too little data). <b>Failing</b> = hard evidence against: drawdown over your limit, a significantly negative edge, or a full sample that still lags SPY. Missing data is never counted as a pass. Thresholds come from config (report_card: min_trades, min_days, max_drawdown_pct, horizon_days, cost_pct).',
 why:'Turns "should I use real money?" into a question the data answers.', watch:'Even "Ready" is a backtest of past signals. Real fills, taxes and your own discipline differ, so start small. Not financial advice.', where:['perf','Performance → Report card'], related:['signal_track_record','confidence_interval','walk_forward','benchmark','max_drawdown']}
);

SF.guides.push({id:'reportcard', title:'Is the strategy actually working?', mins:4, steps:[
 ['The signals are the test','The report card grades the <a data-term="signal_track_record">signal track record</a>: every Buy and Strong Buy call counts as a buy at the call\'s price, sold 10 trading days later. Fixed rules, no hindsight, no picking favourites, so it measures the signals rather than your mood that day.'],
 ['Wait for a real sample','The <a data-term="readiness_gate">readiness gate</a> wants 50+ judged calls over 28+ days. Before that, any result, good or bad, could easily be luck. Scheduled scans build the record for you.'],
 ['Beat the index, not zero','Each call is compared with SPY over the same days, minus a trading cost. Look at <a data-term="expectancy">expectancy</a> and <a data-term="profit_factor">profit factor</a>, then ask: did it beat just holding SPY?'],
 ['Read the range, not the average','The <a data-term="confidence_interval">90% range</a> shows how sure we can be. Crossing zero = <a data-term="statistical_significance">not significant</a> yet. Entirely above zero = unlikely to be luck.'],
 ['Check the ride','The equal-weight curve shows what following every call would have felt like. A <a data-term="max_drawdown">drawdown</a> over your limit fails the gate even if the average looks fine.'],
 ['Distrust a perfect fit','The <a data-term="walk_forward">walk-forward check</a> tests tuned weights on newer data they never saw. If they only work in-sample, don\'t apply them.'],
 ['If it never gets there','Most active strategies lose to an index fund. A "Failing" or a long-running "Not yet" is useful information: a low-cost index fund is a perfectly good answer.'],
]});
