// Compare the rankings saved with the scan. Never refit older snapshots here.
(() => {
  'use strict';
  let selected = 'opportunity', horizon = 10, query = '', generation = 0;
  const score = (r,k) => k === 'baseline' ? r.score : r.models?.[k];
  const number = v => Number.isFinite(v) ? v.toFixed(1) : '—';
  const pct = v => Number.isFinite(v) ? number(v)+'%' : '—';
  function rankings(root, data) {
    const rows = data.replay ?? [...STATE.recs, ...STATE.degen].filter(r => r.models);
    const model = data.models.find(m => m.key === selected);
    const columns = [model, ...data.models.filter(m => m !== model)];
    const ordered = rows.filter(r => r.ticker.includes(query))
      .sort((a,b) => (score(b,selected)??-1)-(score(a,selected)??-1) || a.ticker.localeCompare(b.ticker));
    root.querySelector('.ml-description').textContent = model.description;
    root.querySelector('.ml-count').textContent = ordered.length+' of '+rows.length;
    root.querySelector('.ml-ranks').innerHTML = !rows.length
      ? '<div class="note">Run a new scan to capture all model scores. Older scans keep their original ratings.</div>'
      : !ordered.length ? '<div class="note">No matching symbol.</div>'
      : `<table><thead><tr><th>Ticker</th><th>${esc(model.label)}</th><th>Opportunity coverage</th><th>Risk</th>
          ${columns.slice(1).map(m=>`<th>${esc(m.label)}</th>`).join('')}</tr></thead><tbody>
        ${ordered.map(r=>`<tr><td><button class="sm ghost" data-symbol="${esc(r.ticker)}">${esc(r.ticker)}</button></td>
          <td><span class="ml-bar"><i style="width:${Math.min(100,Math.max(0,score(r,selected)||0))}%"></i></span> <b>${number(score(r,selected))}</b></td>
          <td title="${esc((r.models.missing||[]).join(', '))}">${pct(r.models.confidence)}</td><td>${number(r.models.risk)}</td>
          ${columns.slice(1).map(m=>`<td>${number(score(r,m.key))}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
  }
  function history(root,data) {
    const results = data.results.filter(r=>r.horizon===horizon);
    root.querySelector('.ml-history').innerHTML = !results.some(r=>r.n)
      ? `<div class="note">No matched returns yet for ${horizon} sessions. Results appear after live picks reach their exit and both prices are available.</div>`
      : `<table><thead><tr><th>Model</th><th>Priced / eligible</th><th>Avg return</th><th>Avg vs SPY</th><th>Positive</th></tr></thead><tbody>
        ${data.models.map(m=>{
          const r=results.find(v=>v.key===m.key)||{};
          return `<tr><td>${esc(m.label)}</td><td>${r.n||0} / ${r.eligible||0}</td><td>${pct(r.avg_return)}</td>
            <td class="${r.avg_excess>0?'pos':r.avg_excess<0?'neg':''}">${pct(r.avg_excess)}</td><td>${pct(r.win_rate)}</td></tr>`;
        }).join('')}</tbody></table>`;
    root.querySelectorAll('[data-days]').forEach(b=>b.setAttribute('aria-pressed',Number(b.dataset.days)===horizon));
  }
  async function render() {
    const id=++generation;
    loading('Comparing models…');
    let data;
    try { data=await api('/api/models'); }
    catch(e) {
      if(id===generation && STATE.view==='models') V().innerHTML=`<div class="warnbox">${esc(e.message)}</div>`;
      return;
    }
    if(id!==generation || STATE.view!=='models') return;
    V().innerHTML=`<div class="ml">
      <section class="panel">
        <div class="panel-h"><h2>Rankings</h2>
          <select class="ml-session" aria-label="Replay by next market open"><option value="">Latest scan${STATE.summary?.used_demo?' · demo':''}</option>
            ${data.sessions.map(s=>`<option value="${s.id}">Open · ${esc(s.day)}</option>`).join('')}</select>
          <span class="spacer"></span><select aria-label="Rank by model">${data.models.map(m=>`<option value="${esc(m.key)}" ${m.key===selected?'selected':''}>${esc(m.label)}</option>`).join('')}</select>
          <input aria-label="Filter by symbol" placeholder="Filter ticker" value="${esc(query)}"><span class="sub ml-count"></span></div>
        <div class="pad"><b class="ml-description"></b><div class="sub">Experimental scores from 0 to 100 across Signals and Degen plays. Coverage measures available opportunity evidence. Higher risk means more warning signs.</div>
          <div class="ml-status sub" role="status"></div></div>
        <div class="ml-ranks"></div>
      </section>
      <section class="panel"><div class="panel-h"><h2>Forward results</h2><span class="sub">Trading sessions</span>
        ${data.horizons.map(h=>`<button class="sm" data-days="${h}">${h}</button>`).join('')}</div>
        <div class="ml-history"></div><div class="pad sub">${esc(data.note||'')}</div>
      </section></div>`;
    const root=V().querySelector('.ml');
    root.querySelector('select[aria-label="Rank by model"]').onchange=e=>{selected=e.target.value; rankings(root,data);};
    const status=root.querySelector('.ml-status');
    let requests=0;
    root.querySelector('.ml-session').onchange=async e=>{
      const seq=++requests, sid=e.target.value;
      status.textContent=sid?'Loading saved rankings…':'';
      try {
        const replay=sid ? await api('/api/models/replay/'+sid) : null;
        if(seq!==requests) return;
        data.replay=replay?.rows;
        status.textContent=sid?'Saved rankings for the selected open. Select a symbol for its archived evidence.':'';
        rankings(root,data);
      } catch(err) {
        if(seq!==requests) return;
        e.target.value='';
        data.replay=null;
        rankings(root,data);
        status.textContent='Replay unavailable. Showing latest scan. '+err.message;
      }
    };
    root.querySelector('input').oninput=e=>{query=e.target.value.trim().toUpperCase(); rankings(root,data);};
    root.onclick=e=>{
      const b=e.target.closest('button');
      if(b?.dataset.symbol){
        const tk=b.dataset.symbol;
        if(!data.replay) openTicker(tk);
        else {
          const m=data.replay.find(r=>r.ticker===tk).models;
          status.textContent=[tk,m.bull,m.bear,m.catalyst,m.invalidation].join(' · ');
        }
      }
      if(b?.dataset.days){horizon=Number(b.dataset.days); history(root,data);}
    };
    rankings(root,data); history(root,data);
  }
  SF.views.models={icon:'flask',label:'Scoring lab',section:'System',after:'perf',live:true,render};
  SF.css(`
    .ml .panel+.panel{margin-top:16px}.ml .panel-h{flex-wrap:wrap}.ml input{width:124px}
    .ml-ranks,.ml-history{overflow:auto;max-height:46vh}.ml table{white-space:nowrap;font-variant-numeric:tabular-nums}
    .ml td,.ml th{text-align:right}.ml th{position:sticky;top:0;background:var(--panel);z-index:1}
    .ml tr>:first-child{text-align:left;position:sticky;left:0;background:var(--panel)}.ml th:first-child{z-index:2}
    .ml-bar{display:inline-block;width:64px;background:var(--line);height:6px;border-radius:5px;vertical-align:middle;margin-right:4px}
    .ml-bar i{display:block;height:100%;background:linear-gradient(90deg,#9874ff,#38caff);border-radius:5px}
    .ml [aria-pressed=true]{color:var(--amber);border-color:currentColor}.ml .pad .sub{margin-top:6px}
  `);
})();
