// health module (v2.5) — Data health: what every source delivered, and how much
// to trust the latest scan. See /static/sf-registry.js for the plugin API.
'use strict';
(function(){
  const HEART = '<path d="M3 12h4l2-5 4 10 2-5h6"/>';
  SF.icons.heartbeat = HEART;   // merged into ICONS before the nav is drawn

  const ST = {ok:['OK','pos'], degraded:['Degraded','amb'], down:['Down','neg'], off:['Off','mutc']};
  const LINKS = {'settings-apify':['set-apify','Settings → Apify'], 'settings-keys':['set-keys','Settings → Keys'],
    'settings-free':['set-free','Settings → Free sources'], 'settings-notify':['set-notify','Settings → Notifications']};
  const tone = s => s>=75?'pos':s>=60?'amb':'neg';
  const col = s => s>=75?'var(--green)':s>=60?'var(--amber)':'var(--red)';
  const dot = s => `<span class="hdot ${esc(s)}" title="${esc((ST[s]||[s])[0])}"></span>`;
  const stLbl = s => `${dot(s)}<span class="${(ST[s]||['',''])[1]}">${esc((ST[s]||[s])[0])}</span>`;

  window.hjSettings = function(anchor){
    go('settings');
    let n=0; const t=setInterval(()=>{ const el=document.getElementById(anchor);
      if(el){ clearInterval(t); el.scrollIntoView({behavior:'smooth', block:'start'}); } else if(++n>40) clearInterval(t); }, 100);
  };
  const linkBtn = l => { const m=LINKS[l]; return m?`<button class="sm" onclick="hjSettings('${m[0]}')">${ic('settings',12)} ${m[1]}</button>`:''; };

  function gaugeHtml(t){
    const s=Math.max(0,Math.min(100,t.score||0)), ang=Math.PI*(1-s/100);
    const x=75+58*Math.cos(ang), y=78-58*Math.sin(ang), c=col(s);
    const arc=`M17 78 A58 58 0 0 1 ${x.toFixed(1)} ${y.toFixed(1)}`;
    return `<div class="hgauge"><svg viewBox="0 0 150 86" width="170" height="97" aria-hidden="true">
      <path d="M17 78 A58 58 0 0 1 133 78" fill="none" stroke="var(--chip)" stroke-width="10" stroke-linecap="round"/>
      ${s>0?`<path d="${arc}" fill="none" stroke="${c}" stroke-width="10" stroke-linecap="round"/>`:''}</svg>
      <div class="hg-v"><b style="color:${c}">${Math.round(s)}</b><span>grade ${esc(t.grade||'—')}</span></div></div>`;
  }
  const SCOL={ok:'var(--green)', degraded:'var(--amber)', down:'var(--red)', off:'var(--dim)'};
  function trend(vals, st){
    const v=(vals||[]).filter(x=>x!=null);
    if(v.length<2) return '<span class="mutc">·</span>';
    const w=90, h=22, max=Math.max(...v), min=Math.min(0,...v), rng=(max-min)||1;
    const d=v.map((x,i)=>(i?'L':'M')+(i/(v.length-1)*w).toFixed(1)+' '+(h-2-((x-min)/rng)*(h-4)).toFixed(1)).join(' ');
    return `<div class="hspark"><svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><path d="${d}" fill="none" stroke="${SCOL[st]||'var(--mut)'}" stroke-width="1.6" stroke-linejoin="round"/></svg></div>`;
  }
  function fixLine(r){
    if(!r.fix) return '';
    return `<div class="hfix">${ic('right',11)}<span>${esc(r.fix)}</span></div>`;
  }

  function srcRow(r){
    const unit = r.kind==='apify' ? 'runs' : 'scans', q=STATE.health?.quiet_after||3;
    const streak = r.status==='off' ? '' : r.consecutive_empty
      ? `<div class="hmini ${r.consecutive_empty>=q?'neg':'amb'}">${r.consecutive_empty} empty ${unit} in a row</div>` : '';
    return `<tr><td>${stLbl(r.status)}</td>
      <td class="hsrc"><b>${esc(r.label)}</b><span class="nm" title="${esc(r.feeds||'')}">${esc(r.feeds||'')}</span></td>
      <td><span class="num">${esc(r.value_label||'—')}</span><div class="hmini mutc">${r.last_success?'last data '+ago(r.last_success):r.status==='off'?'':'no data in history'}</div></td>
      <td>${trend(r.series, r.status)}${streak}</td>
      <td class="wrap hwhy"><div>${esc(r.reason||'')}</div>${fixLine(r)}${r.fix&&LINKS[r.link]?`<div style="margin-top:5px">${linkBtn(r.link)}</div>`:''}</td></tr>`;
  }

  function sourcesTable(list){
    const groups=[]; for(const r of list){ let g=groups.find(x=>x[0]===r.group); if(!g){ g=[r.group,[]]; groups.push(g); } g[1].push(r); }
    return `<div class="hscroll"><table class="htable"><thead><tr><th>Status</th><th>Source</th><th>Delivered</th><th>Trend</th><th>What's going on</th></tr></thead>
      <tbody>${groups.map(([g,rows])=>`<tr class="hgrp"><td colspan="5">${esc(g)}</td></tr>${rows.map(srcRow).join('')}`).join('')}</tbody></table></div>`;
  }

  function historyBars(h){
    if(!h || !h.length) return '<div class="pad mutc">No scans yet.</div>';
    return `<div class="hbars">${h.map(x=>`<button class="hbar" title="${esc(new Date(x.ran_at).toLocaleString())} · trust ${x.score} (${esc(x.grade)}) — click for the breakdown" onclick="hjScan(${Number(x.scan_id)})">
      <span class="hb-n num">${x.score}</span><i style="height:${Math.max(4,x.score)}%;background:${col(x.score)}"></i>
      <span class="hb-t">${esc(new Date(x.ran_at).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit', hour12:false}))}</span></button>`).join('')}</div>`;
  }

  function keysPanel(keys){
    return `<table class="tight"><tbody>${(keys||[]).map(k=>`<tr><td class="wrap">${dot(k.status)}<b>${esc(k.label)}</b><span class="nm" style="max-width:none;padding-left:15px">${esc(k.adds)}</span></td>
      <td class="${k.status==='down'?'neg':k.configured?'pos':'mutc'}" style="font-size:12px">${k.status==='down'?'rejected':k.configured?ic('check',12)+' set':'not set'}</td>
      <td style="text-align:right">${!k.configured||k.status==='down'?linkBtn(k.link):''}</td></tr>`).join('')}</tbody></table>
      <div class="footnote">Only on/off is shown here — key values never leave Settings.</div>`;
  }

  async function render(){
    loading('checking every data source…');
    let d;
    try{ d=await api('/api/health/sources'); }
    catch(e){ V().innerHTML=`<div class="panel"><div class="note">Couldn't load data health (${esc(e.message)}).</div></div>`; return; }
    STATE.health=d;
    if(STATE.view!=='health') return;
    const t=d.trust||{}, c=d.counts||{}, src=d.sources||[];
    const att=(d.attention||[]).map(id=>src.find(s=>s.id===id)).filter(Boolean);
    const notes=(d.notes||[]).map(n=>`<div class="infobox" style="margin-bottom:14px">${esc(n)}</div>`).join('');
    if(!d.ready){
      V().innerHTML = notes + `<div class="panel">${ph('heartbeat','Data health')}<div class="note">${esc(d.note||'No scans yet.')}<br>
        <button class="sm" style="margin-top:10px" onclick="runScan()">${ic('scan',12)} Run a scan</button></div></div>
        <div class="panel" style="margin-top:14px">${ph('key','Optional keys','what is configured')}${keysPanel(d.keys)}</div>`;
      return;
    }
    V().innerHTML = notes + `
      <div class="grid hgrid">
        <div class="panel">${ph('heartbeat', T('scan_trust_score','Scan trust'), t.ran_at?`latest scan ${ago(t.ran_at)}`:'')}
          <div class="pad htrust">${gaugeHtml(t)}
            <div class="hlabel ${tone(t.score)}">${esc(t.label||'')} trust</div>
            <div class="chips" style="justify-content:center;margin-top:8px">
              <span class="chip pos">${c.ok||0} ok</span>${c.degraded?`<span class="chip amb">${c.degraded} degraded</span>`:''}${c.down?`<span class="chip neg">${c.down} down</span>`:''}<span class="chip">${c.off||0} off</span></div>
            <div class="mutc hsub">${esc(t.depth||'—')} depth · ${t.tickers_found??'—'} tickers scored</div></div></div>
        <div class="panel">${ph('alerts','Needs attention', att.length?`${att.length} source${att.length>1?'s':''} pulling the score down`:'')}
          ${att.length?`<div class="hatt">${att.map(r=>`<div class="hatt-i">
              <div class="hatt-h">${dot(r.status)}<b>${esc(r.label)}</b><span class="chip ${(ST[r.status]||[])[1]}">${esc((ST[r.status]||[r.status])[0])}</span>
                ${r.covered_by_fallback?'<span class="chip pos">fallback covering</span>':''}<span class="spacer"></span>${r.lost?`<span class="mutc num" title="trust points lost">−${Math.round(r.lost/((src.reduce((a,x)=>a+(x.status!=='off'?x.weight||0:0),0))||1)*100)} pts</span>`:''}</div>
              <div class="hatt-r">${esc(r.reason||'')}</div>${fixLine(r)}${LINKS[r.link]?`<div style="margin-top:6px">${linkBtn(r.link)}</div>`:''}</div>`).join('')}</div>`
            :`<div class="pad"><div class="okbox">Every source delivered normally in the latest scan. ${T('data_quality','Garbage in, garbage out')} — today the inputs look clean.</div></div>`}
        </div>
      </div>
      <div class="panel" style="margin-top:14px">${ph('layers','Every source', `latest scan vs the last few · sources quiet for ${d.quiet_after||3}+ scans raise an alert`)}
        ${sourcesTable(src)}
        <div class="footnote">Trend = items delivered per scan (Apify jobs: per run). ${T('data_fallback','Fallbacks')} like ApeWisdom earn partial credit when they cover a blocked source.
          Apify cost per run isn't recorded — see monthly usage in Settings → Apify.</div></div>
      <div class="grid g2" style="margin-top:14px">
        <div class="panel">${ph('perf','Trust by scan','click a bar for that scan\'s breakdown')}<div class="pad">${historyBars(d.history)}</div></div>
        <div class="panel">${ph('key','Optional keys','adds depth; nothing requires them')}${keysPanel(d.keys)}</div>
      </div>
      <div class="infobox" style="margin-top:14px">${ic('help',13)} <b>Why this matters:</b> a signal score is only as good as what fed it.
        If Reddit is blocked, X is capped or price lookups are being ${T('rate_limiting','rate limited')}, a "Strong Buy" may rest on half the usual evidence.
        A ${T('scan_trust_score','scan trust')} below ~60 means: treat this scan's ratings as low-confidence and re-check after the next scan.</div>`;
  }

  window.hjScan = async function(id){
    openModal(ph('heartbeat',`Scan #${Number(id)}`,'loading…','<button class="sm" onclick="closeModal()">✕</button>')+'<div class="pad mutc"><span class="loader"></span></div>');
    let d; try{ d=await api('/api/health/scan/'+Number(id)); }
    catch(e){ $('#sfModalBody').innerHTML=ph('heartbeat',`Scan #${Number(id)}`,'','<button class="sm" onclick="closeModal()">✕</button>')+`<div class="pad mutc">${esc(e.message)}</div>`; return; }
    const t=d.trust||{};
    $('#sfModalBody').innerHTML = ph('heartbeat',`Scan trust ${t.score} · ${esc(t.grade)}`, `${esc(new Date(t.ran_at).toLocaleString())} · ${esc(t.depth||'')}`,'<button class="sm" onclick="closeModal()">✕</button>')
      + `<div class="hmodal"><table class="tight"><tbody>${(d.sources||[]).map(r=>`<tr><td class="wrap">${dot(r.status)}<b>${esc(r.label)}</b>
          <div class="mutc" style="font-size:11.5px;margin:2px 0 0 15px;line-height:1.4">${esc(r.reason||'')}</div></td>
          <td class="num" style="vertical-align:top;text-align:right">${esc(r.value_label||'—')}</td></tr>`).join('')}</tbody></table></div>`;
  };

  SF.views.health = {icon:'heartbeat', label:'Data health', section:'System', after:'perf', live:true,
    title:'Data health', sub:'What every source delivered — and how much to trust the latest scan', render};

  // ---- dashboard trust chip, in the Top signals header ----
  (SF.after.dashboard = SF.after.dashboard || []).push(async viewEl => {
    let d; try{ d=await api('/api/health/sources'); }catch{ return; }
    if(!d || !d.ready || STATE.view!=='dashboard') return;
    const h2=[...viewEl.querySelectorAll('.panel-h h2')].find(h=>/Top signals/.test(h.textContent));
    if(!h2) return;
    const hdr=h2.parentElement; hdr.querySelector('.htchip')?.remove();
    const t=d.trust||{}, c=d.counts||{}, bad=(c.degraded||0)+(c.down||0);
    const el=document.createElement('button');
    el.className=`htchip ${tone(t.score)}`; el.type='button';
    el.title='How much of the usual data this scan actually got — open Data health';
    el.innerHTML=`${ic('heartbeat',12)} Scan trust <b class="num">${t.score}</b>${bad?` <span class="mutc">·</span> ${[c.down?c.down+' down':'', c.degraded?c.degraded+' degraded':''].filter(Boolean).join(' · ')}`:' <span class="mutc">·</span> all sources ok'}`;
    el.onclick=()=>go('health');
    const btn=hdr.querySelector('button.sm');
    if(btn){ let sp=hdr.querySelector('.spacer'); if(!sp){ sp=document.createElement('span'); sp.className='spacer'; hdr.insertBefore(sp, btn); } hdr.insertBefore(el, btn); }
    else hdr.appendChild(el);
  });

  SF.alertKinds.source_quiet = {icon:'heartbeat', tone:'amb', label:'Source quiet'};
  SF.cmds.push({label:'Data health — scan trust & source status', icon:'heartbeat', hint:'page', run:()=>go('health')});

  SF.terms.push(
    {id:'data_quality', term:'Data quality (garbage in, garbage out)', cat:'data',
     short:'A score can only be as good as the data that fed it. Missing or broken sources quietly weaken every signal.',
     body:'Each scan pulls from Reddit, ApeWisdom, StockTwits, news, prices, fundamentals, options, SEC filings and Apify jobs. When one of them returns nothing — blocked, rate-limited, mis-configured — the scan still finishes and still produces ratings, they just rest on less evidence. The <b>Data health</b> page shows exactly what each source delivered.',
     why:'A "Strong Buy" computed without Reddit or X is a different thing from one computed with them.',
     watch:'Sources that are "quiet" for several scans in a row, and Apify jobs that return the same small number every time (a hidden cap).',
     where:['health','Data health'], related:['scan_trust_score','data_fallback','rate_limiting']},
    {id:'scan_trust_score', term:'Scan trust score', cat:'data',
     short:'0–100: how much of the data a scan normally gets actually arrived. Weighted by how much each source feeds the score.',
     body:'Each source gets full credit when it delivers normally, half when degraded (thin, capped or generic results), none when down. A blocked source covered by a fallback gets partial credit. Prices and Reddit-style chatter weigh most because they drive most of the signal score. Grades: A ≥ 90, B ≥ 75, C ≥ 60, D ≥ 45, F below.',
     why:'Tells you how much weight to put on this scan before you act on anything in it.',
     watch:'Below ~60, treat the ratings as low-confidence and wait for a cleaner scan. It is a data-completeness measure — not a measure of whether the calls are right.',
     where:['health','Data health'], related:['data_quality','data_fallback']},
    {id:'rate_limiting', term:'Rate limiting', cat:'data',
     short:'A site deliberately slowing or refusing requests when you ask too often — the most common reason a free source "goes quiet".',
     body:'Free sources (Yahoo, StockTwits, Reddit, SEC EDGAR) cap how many requests one network can make per minute or hour. Over the cap you get errors, empty answers or a block page. It usually clears on its own after a while.',
     why:'Explains most temporary gaps in a scan.',
     watch:'Gaps right after very frequent auto-scans or Max-depth scans. Spacing scans out or lowering depth usually fixes it.',
     where:['health','Data health'], related:['data_quality','data_fallback']},
    {id:'data_fallback', term:'Data fallback', cat:'data',
     short:'A backup source that fills in when the main one is blocked — e.g. ApeWisdom and the Apify Reddit job covering for blocked Reddit.',
     body:'StockFinder has a few: ApeWisdom (Reddit/4chan mention counts, free), the <b>reddit_fallback</b> Apify job (only runs while direct Reddit is blocked), and cached Apify results reused between runs. Fallbacks keep a scan useful, but they are coarser than the original, so they only earn partial trust.',
     why:'Lets the app keep working when your network blocks a source.',
     watch:'If the main source AND its fallback are both down, that slice of the signal is simply missing.',
     where:['health','Data health'], related:['apewisdom','apify','scan_trust_score']}
  );

  SF.css(`
    .hdot{width:8px;height:8px;border-radius:50%;display:inline-block;margin-right:7px;vertical-align:0;background:var(--dim)}
    .hdot.ok{background:var(--green)} .hdot.degraded{background:var(--amber)} .hdot.down{background:var(--red);box-shadow:0 0 6px var(--red)} .hdot.off{background:var(--dim)}
    .hgrid{grid-template-columns:300px minmax(0,1fr);align-items:stretch}
    .hgrid>.panel:first-child{display:flex;flex-direction:column}
    @media (max-width:820px){.hgrid{grid-template-columns:1fr}}
    .htrust{text-align:center;flex:1;display:flex;flex-direction:column;justify-content:center}
    .hgauge{position:relative;width:170px;margin:0 auto}
    .hg-v{position:absolute;left:0;right:0;top:44px;text-align:center;line-height:1.1}
    .hg-v b{font-size:28px;font-weight:700;display:block}.hg-v span{font-size:11px;color:var(--mut)}
    .hlabel{font-weight:600;font-size:13px;margin-top:4px}
    .hsub{font-size:11.5px;margin-top:8px}
    .hatt-i{padding:10px 16px;border-bottom:1px solid var(--line)}
    .hatt-i:last-child{border-bottom:none}
    .hatt-h{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
    .hatt-h .chip{margin-left:2px}
    .hatt-r{font-size:12px;margin-top:4px;line-height:1.45}
    .hfix{display:flex;padding-right:4px;gap:5px;align-items:flex-start;font-size:11.5px;color:var(--mut);margin-top:4px;line-height:1.45}
    .hfix .ico{flex:none;margin-top:2px;color:var(--accent)}
    .hscroll{overflow-x:auto}
    .htable td{vertical-align:top}
    .hmini{font-size:11px;margin-top:3px;white-space:normal;max-width:130px;line-height:1.35}
    .htable td.hwhy{white-space:normal;width:42%;min-width:220px;font-size:12px;line-height:1.45}
    .htable td.hsrc{white-space:normal;min-width:170px;max-width:230px}.htable td.hsrc .nm{max-width:210px}
    .htable tr.hgrp td{font-size:10.5px;text-transform:uppercase;letter-spacing:.5px;color:var(--mut);background:#121823;padding:6px 12px}
    .hspark{width:90px;height:22px}
    .hbars{display:flex;align-items:flex-end;gap:6px;height:140px}
    .hbar{flex:1;min-width:0;height:100%;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;gap:3px;background:none;border:none;padding:0;cursor:pointer;color:var(--mut)}
    .hbar i{display:block;width:100%;max-width:28px;border-radius:4px 4px 0 0;opacity:.85}
    .hbar:hover i{opacity:1}
    .hb-n{font-size:10.5px;color:var(--txt)} .hb-t{font-size:9.5px;white-space:nowrap;overflow:hidden;max-width:100%}
    .htchip{display:inline-flex;align-items:center;gap:5px;font-size:11px;padding:2px 9px;border-radius:20px;border:1px solid var(--line);background:var(--chip);color:var(--mut);cursor:pointer;white-space:nowrap}
    .htchip b{color:inherit}
    .htchip.pos{color:var(--green);border-color:#1c4a2e;background:#0f2a1c}
    .htchip.amb{color:var(--amber);border-color:#4a3a18;background:#2a2010}
    .htchip.neg{color:var(--red);border-color:#4a1c24;background:#2a1015}
    .htchip:hover{filter:brightness(1.15)}
    .hmodal{max-height:65vh;overflow:auto}
  `);
})();
