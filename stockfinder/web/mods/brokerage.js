// brokerage module (v3.0) — Accounts: read-only links to real brokerage accounts.
// Three ways in (SnapTrade Personal → Fidelity over OAuth, a Fidelity positions CSV,
// Alpaca), one combined view, mirrored into Portfolio. StockFinder never places orders.
// See /static/sf-registry.js for the hooks used here.
'use strict';
(function(){
  if(SF.icons){
    SF.icons.bank='<path d="M3 21h18M3 10h18M5 6l7-3 7 3"/><path d="M5 10v11M19 10v11M9.5 14v4M14.5 14v4"/>';
    SF.icons.link='<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>';
    SF.icons.lock='<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>';
  }
  const ICO = n => (SF.icons && SF.icons[n]) ? n : ({bank:'portfolio', link:'sync', lock:'shield'}[n]||n);
  const PAL = ['var(--cyan,#35D0FF)','var(--violet,#9B6BFF)','var(--gold,#FFB338)','var(--pink,#FF6BD5)','var(--jade,#22E5A0)','var(--orange,#FF8A1F)'];
  const OTHER = 'var(--dim,#6E6696)', CASH = 'var(--line2,#3A3168)';
  const KIND_COL = {taxable:'var(--cyan,#35D0FF)', roth_ira:'var(--violet,#9B6BFF)', trad_ira:'var(--pink,#FF6BD5)', '401k':'var(--gold,#FFB338)', hsa:'var(--orange,#FF8A1F)', other:'var(--mut,#A39BC9)'};
  const S = {d:null, sort:(()=>{ try{ const v=JSON.parse(localStorage.getItem('sf_bkSort')||'null'); return v&&v.k?v:{k:'value', dir:-1}; }catch{ return {k:'value', dir:-1}; } })(), acct:null, alloc:'account', poll:null, busy:false};
  const URL = '/api/brokerage';

  const fmtSh = n => n==null||isNaN(n) ? '—' : Number(n).toLocaleString(undefined,{maximumFractionDigits:4});
  const asOf = iso => { if(!iso) return '—'; const d=new Date(iso); if(isNaN(d)) return esc(iso);
    return d.toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}); };
  const signMoney = n => n==null||isNaN(n) ? '—' : (n>0?'+':'')+money(n);
  const acctColor = (d, id) => { const i=(d.accounts||[]).findIndex(a=>a.id===id); return i<0?OTHER:PAL[i%PAL.length]; };
  const kindChip = a => `<span class="bk-kind" style="--k:${KIND_COL[a.kind]||KIND_COL.other}">${esc(a.kind_label||a.kind)}</span>`;
  const swr = () => (typeof SWR!=='undefined' ? SWR : null);     // app.js global (top-level const, not on window)
  const heldMap = () => { if(S.d && S.d.held) return S.d.held; const c=swr(), h=c&&c.m.get(URL); return (h&&h.d&&h.d.held)||{}; };

  SF.css(`
.bk{display:grid;gap:18px}
.bk .panel{margin:0}
.bk-hero{display:grid;grid-template-columns:minmax(300px,1.1fr) minmax(0,2.2fr) auto;gap:30px;align-items:center;padding:22px 26px 18px}
.bk-eyebrow{font-size:12px;color:var(--mut);letter-spacing:.02em;display:flex;align-items:center;gap:6px}
.bk-big{font-family:var(--f-display,inherit);font-weight:800;font-size:54px;line-height:1.02;letter-spacing:-.02em;font-variant-numeric:tabular-nums;margin:4px 0 6px;font-stretch:88%}
.bk-delta{display:inline-flex;align-items:center;gap:8px;font-size:14px;font-variant-numeric:tabular-nums}
.bk-delta .pill{padding:3px 10px;border-radius:999px;font-weight:700}
.bk-delta .pill.pos{background:color-mix(in srgb,var(--gain,#22E5A0) 16%,transparent)}
.bk-delta .pill.neg{background:color-mix(in srgb,var(--loss,#FF4D78) 16%,transparent)}
.bk-asof{font-size:12px;color:var(--mut);margin-top:8px}
.bk-kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.bk-kpi{background:var(--s2,#1C1735);border:1px solid var(--line,#2B2450);border-radius:10px;padding:12px 14px;min-width:0}
.bk-kpi .k{font-size:11.5px;color:var(--mut)}
.bk-kpi .v{font-family:var(--f-display,inherit);font-weight:700;font-size:24px;font-variant-numeric:tabular-nums;margin-top:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bk-kpi .s{font-size:11.5px;color:var(--mut);margin-top:2px;font-variant-numeric:tabular-nums}
.bk-acts{display:flex;flex-direction:column;gap:8px;align-items:stretch;min-width:170px}
.bk-ro{display:flex;align-items:center;gap:6px;font-size:11.5px;color:var(--mut);justify-content:center}
.bk-comp{padding:0 26px 20px}
.bk-bar{display:flex;height:14px;border-radius:7px;overflow:hidden;background:var(--s2,#1C1735);gap:2px}
.bk-bar i{display:block;height:100%;min-width:3px;transition:filter .15s}
.bk-bar i:hover{filter:brightness(1.25)}
.bk-barleg{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:9px;font-size:12px;color:var(--mut)}
.bk-barleg b{color:var(--txt);font-weight:600;font-variant-numeric:tabular-nums}
.bk-dot{display:inline-block;width:9px;height:9px;border-radius:3px;margin-right:6px;vertical-align:middle}
.bk-tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:14px}
.bk-tile{display:block;position:relative;text-align:left;background:var(--s1,#151129);border:1px solid var(--line,#2B2450);border-radius:14px;padding:16px 18px 14px 20px;cursor:pointer;color:inherit;font:inherit;overflow:hidden;transition:border-color .15s,background .15s}
.bk-tile:before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--c)}
.bk-tile:hover{background:var(--s3,#251F45)}
.bk-tile.on{border-color:var(--c);box-shadow:inset 0 0 0 1px var(--c)}
.bk-tile .t-top{display:flex;align-items:center;gap:8px;min-width:0}
.bk-tile .t-nm{font-weight:700;font-size:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bk-tile .t-mask{color:var(--dim,#6E6696);font-size:12px;font-variant-numeric:tabular-nums}
.bk-tile .t-prov{margin-left:auto;font-size:11px;color:var(--mut);white-space:nowrap}
.bk-tile .t-val{font-family:var(--f-display,inherit);font-weight:800;font-size:30px;font-variant-numeric:tabular-nums;margin:10px 0 2px;letter-spacing:-.01em}
.bk-tile .t-row{display:flex;gap:14px;font-size:12.5px;color:var(--mut);font-variant-numeric:tabular-nums;flex-wrap:wrap}
.bk-tile .t-row b{color:var(--txt);font-weight:600}
.bk-tile .t-mini{display:flex;height:6px;border-radius:3px;overflow:hidden;margin-top:12px;background:var(--s2,#1C1735);gap:1px}
.bk-tile .t-mini i{display:block;height:100%}
.bk-tile .t-foot{display:flex;justify-content:space-between;gap:12px;font-size:11px;color:var(--dim,#6E6696);margin-top:8px;white-space:nowrap}
.bk-tile .t-foot span:first-child{overflow:hidden;text-overflow:ellipsis;min-width:0}
.bk-tile .t-err{color:var(--warn,#FFB338);font-size:11.5px;margin-top:6px}
.bk-kind{display:inline-block;font-size:11px;font-weight:600;padding:2px 8px;border-radius:999px;color:var(--k);background:color-mix(in srgb,var(--k) 14%,transparent);border:1px solid color-mix(in srgb,var(--k) 35%,transparent);white-space:nowrap}
.bk-main{display:grid;grid-template-columns:minmax(0,1fr) 440px;gap:18px;align-items:start}
.bk-rail{display:grid;gap:18px}
.bk-filter{display:flex;gap:6px;flex-wrap:wrap;padding:10px 16px;border-bottom:1px solid var(--line,#2B2450)}
.bk-filter button{font-size:12px;padding:4px 11px;border-radius:999px;border:1px solid var(--line2,#3A3168);background:transparent;color:var(--mut);cursor:pointer}
.bk-filter button.on{color:var(--txt);border-color:var(--c,var(--cyan,#35D0FF));background:color-mix(in srgb,var(--c,var(--cyan,#35D0FF)) 14%,transparent)}
.bk-tbl{width:100%}
.bk-tbl th{cursor:pointer;user-select:none;white-space:nowrap}
.bk-tbl th.r,.bk-tbl td.r{text-align:right}
.bk-tbl td{font-variant-numeric:tabular-nums}
.bk-tbl tr.cash td{color:var(--mut)}
.bk-tbl .sub2{display:block;font-size:11px;opacity:.85}
.bk-tbl th,.bk-tbl td{padding-left:12px;padding-right:12px}
.bk-tbl .desc{display:block;font-size:11px;color:var(--dim,#6E6696);max-width:210px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bk-tbl .acc{display:inline-flex;align-items:center;gap:6px;font-size:12px;white-space:nowrap;max-width:150px}
.bk-tbl .acc em{font-style:normal;overflow:hidden;text-overflow:ellipsis}
.bk-w{display:flex;align-items:center;gap:8px;justify-content:flex-end}
.bk-w span{display:block;width:48px;height:5px;border-radius:3px;background:var(--s2,#1C1735);overflow:hidden}
.bk-w span i{display:block;height:100%;background:var(--cyan,#35D0FF)}
.bk-donut{display:grid;grid-template-columns:190px minmax(0,1fr);gap:18px;align-items:center;padding:14px 18px 16px}
.bk-donut svg{display:block;width:190px;height:190px}
.bk-donut circle{transition:stroke-width .15s}
.bk-donut circle:hover{stroke-width:26}
.bk-dc{font-family:var(--f-display,inherit);font-weight:800;font-size:19px;fill:var(--txt)}
.bk-dl{font-size:10.5px;fill:var(--mut)}
.bk-leg{display:grid;gap:4px;font-size:12.5px;max-height:220px;overflow:auto}
.bk-leg div{display:grid;grid-template-columns:minmax(0,1fr) auto auto;gap:10px;align-items:center;padding:3px 0}
.bk-leg .n{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bk-leg .p{font-weight:700;font-variant-numeric:tabular-nums}
.bk-leg .m{color:var(--mut);font-variant-numeric:tabular-nums;min-width:74px;text-align:right}
.bk-rail>.panel{container-type:inline-size}
@container (max-width:470px){.bk-leg .m{display:none}.bk-leg div{grid-template-columns:minmax(0,1fr) auto}}
.bk-tabs{display:inline-flex;gap:2px;background:var(--s2,#1C1735);border-radius:8px;padding:2px}
.bk-tabs button{font-size:11.5px;padding:3px 10px;border:0;border-radius:6px;background:transparent;color:var(--mut);cursor:pointer}
.bk-tabs button.on{background:var(--s3,#251F45);color:var(--txt)}
.bk-mv{padding:8px 16px 14px;display:grid;gap:7px}
.bk-mvr{display:grid;grid-template-columns:64px minmax(0,1fr) 86px 64px;gap:10px;align-items:center;font-size:12.5px}
.bk-mvr .t{font-weight:700}
.bk-mvr .b{height:8px;border-radius:4px;background:var(--s2,#1C1735);overflow:hidden}
.bk-mvr .b i{display:block;height:100%;border-radius:4px}
.bk-mvr .b i.up{background:var(--gain,#22E5A0)}.bk-mvr .b i.dn{background:var(--loss,#FF4D78)}
.bk-mvr .num{text-align:right}.bk-mvr .p{font-size:11.5px}
.bk-sech{display:flex;align-items:baseline;gap:10px;margin:6px 2px -4px}
.bk-sech h3{font-family:var(--f-display,inherit);font-size:18px;margin:0;font-weight:700}
.bk-sech span{color:var(--mut);font-size:12.5px}
.bk-conns{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px;align-items:start}
.bk-conn{padding:0 0 4px}
.bk-conn .body{padding:12px 18px 14px;display:grid;gap:12px}
.bk-st{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;padding:3px 10px;border-radius:999px;white-space:nowrap}
.bk-st:before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}
.bk-st.ok{color:var(--gain,#22E5A0);background:color-mix(in srgb,var(--gain,#22E5A0) 12%,transparent)}
.bk-st.off{color:var(--mut);background:var(--s2,#1C1735)}
.bk-st.bad{color:var(--warn,#FFB338);background:color-mix(in srgb,var(--warn,#FFB338) 12%,transparent)}
.bk-st.demo{color:var(--violet,#9B6BFF);background:color-mix(in srgb,var(--violet,#9B6BFF) 12%,transparent)}
.bk-steps{margin:0;padding-left:20px;font-size:12.5px;line-height:1.6;color:var(--mut)}
.bk-steps b{color:var(--txt)}
.bk-steps a{color:var(--cyan,#35D0FF)}
.bk-form{display:grid;gap:8px}
.bk-form label{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px;font-size:12px;color:var(--mut)}
.bk-form label>input:not([type=checkbox]){flex:1 0 100%}
.bk-form input[type=password],.bk-form input[type=text]{width:100%;min-width:0}
.bk-form .inl{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.bk-keyst{font-size:11.5px;color:var(--mut)}
.bk-keyst.ok{color:var(--gain,#22E5A0)}
.bk-drop{border:1.5px dashed var(--line2,#3A3168);border-radius:12px;padding:20px 14px;text-align:center;color:var(--mut);font-size:13px;cursor:pointer;transition:border-color .15s,background .15s}
.bk-drop b{color:var(--txt)}
.bk-drop.over,.bk-drop:hover{border-color:var(--jade,#22E5A0);background:color-mix(in srgb,var(--jade,#22E5A0) 7%,transparent)}
.bk-err{padding:9px 12px;border-radius:8px;font-size:12.5px;line-height:1.5;background:color-mix(in srgb,var(--warn,#FFB338) 10%,transparent);border:1px solid color-mix(in srgb,var(--warn,#FFB338) 35%,transparent)}
.bk-err small{display:block;color:var(--mut);margin-top:3px}
.bk-dbg summary{cursor:pointer;font-size:12px;color:var(--mut)}
.bk-dbg pre{font-family:var(--f-mono,monospace);font-size:11px;max-height:220px;overflow:auto;background:var(--bg,#0D0A1C);border:1px solid var(--line,#2B2450);border-radius:8px;padding:8px 10px;margin:8px 0 0;white-space:pre}
.bk-dup{padding:10px 16px;font-size:12.5px;border-bottom:1px solid var(--line,#2B2450);color:var(--mut)}
.bk-dup b{color:var(--warn,#FFB338)}
.bk-empty{display:grid;grid-template-columns:minmax(0,1.2fr) minmax(0,1fr);gap:30px;align-items:center;padding:30px 34px}
.bk-empty h3{font-family:var(--f-display,inherit);font-size:34px;line-height:1.1;margin:0 0 10px;font-weight:800}
.bk-empty p{color:var(--mut);font-size:14px;line-height:1.6;margin:0 0 8px;max-width:640px}
.bk-ways{display:grid;gap:10px}
.bk-way{display:flex;gap:12px;align-items:flex-start;padding:12px 14px;border-radius:10px;background:var(--s2,#1C1735);border:1px solid var(--line,#2B2450);font-size:13px}
.bk-way b{display:block;margin-bottom:2px}
.bk-way span{color:var(--mut);font-size:12px}
.bk-way .n{flex:none;width:26px;height:26px;border-radius:8px;display:grid;place-items:center;font-weight:800;color:var(--bg,#0D0A1C);background:var(--c)}
.bdg.bk-held,.bdg.bk-src{text-transform:none;letter-spacing:0}
.bdg.bk-held{background:color-mix(in srgb,var(--jade,#22E5A0) 14%,transparent);color:var(--jade,#22E5A0);border:1px solid color-mix(in srgb,var(--jade,#22E5A0) 30%,transparent)}
.bdg.bk-src{background:color-mix(in srgb,var(--cyan,#35D0FF) 12%,transparent);color:var(--cyan,#35D0FF);margin-left:6px;font-size:10.5px}
#brokerPanel .bp{padding:12px 16px 14px;display:grid;gap:10px}
#brokerPanel .bp-top{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}
#brokerPanel .bp-v{font-family:var(--f-display,inherit);font-weight:800;font-size:28px;font-variant-numeric:tabular-nums;letter-spacing:-.01em}
#brokerPanel .bp-m{display:flex;gap:14px;font-size:12px;color:var(--mut);flex-wrap:wrap}
#brokerPanel .bp-m b{color:var(--txt);font-weight:600}
#brokerPanel .bp-cta{display:flex;gap:12px;align-items:center;padding:14px 16px;font-size:13px;color:var(--mut)}
@media (min-width:2200px){.bk-main{grid-template-columns:minmax(0,1fr) 520px}.bk-big{font-size:64px}}
@media (max-width:1600px){.bk-hero{grid-template-columns:minmax(0,1fr) auto}.bk-kpis{grid-column:1/-1;grid-row:2}.bk-main{grid-template-columns:minmax(0,1fr) 360px}.bk-donut{grid-template-columns:150px minmax(0,1fr)}.bk-donut svg{width:150px;height:150px}.bk-tbl .desc{max-width:150px}.bk-tbl .acc{max-width:110px}}
@media (max-width:1300px){.bk-main{grid-template-columns:1fr}.bk-rail{grid-template-columns:repeat(auto-fit,minmax(340px,1fr))}.bk-conns{grid-template-columns:1fr}.bk-empty{grid-template-columns:1fr}}
@media (max-width:900px){.bk-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.bk-big{font-size:40px}}
`);

  // ------------------------------------------------------------ data --
  async function load(fresh){
    if(fresh && swr()) swr().m.delete(URL);
    const d = await api(URL);
    S.d = d; return d;
  }
  function schedulePoll(){
    clearTimeout(S.poll);
    if(S.d && S.d.syncing) S.poll = setTimeout(async ()=>{
      try{ await load(true); }catch{ return; }
      if(STATE.view==='accounts') draw();
      else schedulePoll();
      if(!S.d.syncing) syncDone();
    }, 1800);
  }
  function syncDone(){
    const r=Object.entries(S.d.providers||{}).filter(([k,p])=>['snaptrade','alpaca'].includes(k)&&p.configured);
    const bad=r.filter(([,p])=>p.ok===false);
    toast(bad.length ? `${bad[0][1].label}: ${bad[0][1].error||'sync failed'}` : 'Accounts synced');
    if(swr()) swr().m.delete('/api/portfolio');
  }

  // ---------------------------------------------------------- render --
  async function render(){
    if(!(swr() && swr().m.has(URL))) loading('opening your linked accounts…');
    try{ await load(false); }
    catch(e){ if(STATE.view==='accounts') V().innerHTML=`<div class="panel"><div class="note">Couldn't load linked accounts: ${esc(e.message)}. Restart StockFinder and try again.</div></div>`; return; }
    if(STATE.view!=='accounts') return;
    draw();
  }

  function draw(){
    const d=S.d; if(!d) return;
    const has=(d.accounts||[]).length>0;
    V().innerHTML = `<div class="bk">
      ${has ? hero(d) + `<div class="bk-tiles">${d.accounts.map((a,i)=>tile(a,i)).join('')}</div>
        <div class="bk-main"><div>${positionsPanel(d)}</div><div class="bk-rail">${allocPanel(d)}${moversPanel(d)}</div></div>` : emptyHero(d)}
      <div class="bk-sech" id="bkConns"><h3>Connections</h3><span>Read-only. StockFinder can see balances and positions. It can't trade, move money or change anything.</span></div>
      <div class="bk-conns">${snapCard(d)}${csvCard(d)}${alpacaCard(d)}</div>
      <div class="panel yours"><div class="pad" style="display:flex;gap:18px;align-items:center;flex-wrap:wrap;font-size:12.5px">
        <span class="mutc">${ic('sync',13)} Auto-sync</span>
        <label class="chk"><input type="checkbox" ${d.settings.auto_sync?'checked':''} onchange="SFB.saveOpt({auto_sync:this.checked})"> Every <input type="number" min="5" max="240" step="1" value="${esc(d.settings.sync_minutes)}" style="width:64px" onchange="SFB.saveOpt({sync_minutes:this.value})"> min while the market is open, plus once after the close</label>
        <label class="chk"><input type="checkbox" ${d.settings.mirror_to_portfolio?'checked':''} onchange="SFB.saveOpt({mirror_to_portfolio:this.checked})"> Show synced positions on Portfolio (sell rules, risk and movers then use them)</label>
        <span class="spacer"></span><span class="mutc">Retirement accounts stay here and on Portfolio; Long-term tracks lots you enter there.</span></div></div>
    </div>`;
    bindDrop();
    schedulePoll();
  }

  function hero(d){
    const t=d.totals||{}, dc=t.day_change;
    const kp=(k,v,s,c='')=>`<div class="bk-kpi"><div class="k">${k}</div><div class="v ${c}">${v}</div>${s?`<div class="s">${s}</div>`:''}</div>`;
    const est=(d.accounts||[]).some(a=>a.day_change_est);
    return `<div class="panel yours">
      <div class="bk-hero">
        <div><div class="bk-eyebrow">${ic(ICO('bank'),13)} Linked accounts · ${t.accounts} account${t.accounts===1?'':'s'} ${d.demo?'<span class="bk-st demo" style="margin-left:6px">demo sample</span>':''}</div>
          <div class="bk-big">${money(t.value)}</div>
          <div class="bk-delta">${dc==null?'<span class="mutc">Day change not reported</span>':`<span class="pill ${cls(dc)}">${signMoney(dc)}</span><span class="${cls(dc)}">${pct(t.day_change_pct)}</span><span class="mutc">today${est?' (estimated from quotes)':''}</span>`}</div>
          <div class="bk-asof">Data as of ${asOf(t.as_of_oldest)}${t.last_sync?` · synced ${ago(t.last_sync)}`:''}${d.syncing?' · <span class="loader"></span> syncing…':''}</div></div>
        <div class="bk-kpis">
          ${kp('Invested', money(t.invested), `${t.positions} position${t.positions===1?'':'s'}`)}
          ${kp('Cash', money(t.cash), t.value?`${(t.cash/t.value*100).toFixed(1)}% of total`:'')}
          ${kp('Total P/L', signMoney(t.pnl), t.pnl_pct!=null?pct(t.pnl_pct)+' on cost':'', cls(t.pnl))}
          ${kp('Retirement', money(t.retirement_value), t.value?`${(t.retirement_value/t.value*100).toFixed(0)}% in IRA / 401(k) / HSA`:'')}
        </div>
        <div class="bk-acts">
          <button class="primary" onclick="SFB.sync()" ${d.demo||d.syncing?'disabled':''} title="${d.demo?'Demo mode: syncing is off':'Read balances and positions now'}">${ic('sync',14)} ${d.syncing?'Syncing…':'Sync now'}</button>
          <button onclick="SFB.pick()">${ic('upload',14)} Import Fidelity CSV</button>
          <div class="bk-ro">${ic(ICO('lock'),12)} Read-only · never places orders</div>
        </div>
      </div>
      <div class="bk-comp">${compBar(d)}</div>
    </div>`;
  }

  function compBar(d){
    const tv=(d.totals||{}).value||0; if(!tv) return '';
    const segs=d.accounts.map((a,i)=>({c:PAL[i%PAL.length], v:a.value, n:a.name, k:a.kind_label}));
    return `<div class="bk-bar" role="img" aria-label="Value by account">${segs.map(s=>`<i style="flex:${Math.max(s.v,0)};background:${s.c}" title="${esc(s.n)} · ${money(s.v)}"></i>`).join('')}</div>
      <div class="bk-barleg">${segs.map(s=>`<span><i class="bk-dot" style="background:${s.c}"></i>${esc(s.n)} <b>${(s.v/tv*100).toFixed(1)}%</b></span>`).join('')}</div>`;
  }

  function tile(a,i){
    const c=PAL[i%PAL.length], top=a.top||[], tot=top.reduce((x,y)=>x+(y.value||0),0)||1;
    return `<div class="bk-tile${S.acct===a.id?' on':''}" role="button" tabindex="0" style="--c:${c}" onclick="SFB.filter(${a.id})" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();SFB.filter(${a.id})}" title="Show only this account's positions">
      <div class="t-top"><span class="t-nm">${esc(a.name)}</span><span class="t-mask">${esc(a.mask||'')}</span><span class="t-prov">${esc(a.provider_label)}</span></div>
      <div style="margin-top:8px">${kindChip(a)}</div>
      <div class="t-val">${money(a.value)}</div>
      <div class="t-row"><span>Day <b class="${cls(a.day_change)}">${a.day_change==null?'—':signMoney(a.day_change)}</b>${a.day_change_pct!=null?` <span class="${cls(a.day_change)}">${pct(a.day_change_pct)}</span>`:''}</span>
        <span>Cash <b>${money(a.cash)}</b></span>
        <span>P/L <b class="${cls(a.total_gain)}">${a.total_gain==null?'—':signMoney(a.total_gain)}</b></span></div>
      <div class="t-mini">${top.map((p,j)=>`<i style="flex:${p.value};background:${PAL[(i+j)%PAL.length]};opacity:${1-j*0.12}" title="${esc(p.ticker)}"></i>`).join('')}</div>
      <div class="t-foot"><span>${a.positions_n} position${a.positions_n===1?'':'s'}${top.length?' · top '+top.slice(0,3).map(p=>esc(p.ticker)).join(', '):''}</span><span>as of ${asOf(a.as_of)}</span></div>
      ${a.error?`<div class="t-err">${esc(a.error)}</div>`:''}
    </div>`;
  }

  function positionsPanel(d){
    let rows=(d.positions||[]).filter(p=>S.acct==null||p.account_id===S.acct);
    const k=S.sort.k, dir=S.sort.dir;
    rows=rows.slice().sort((a,b)=>{ if(a.is_cash!==b.is_cash) return a.is_cash?1:-1;
      const x=a[k], y=b[k]; if(typeof x==='string'||typeof y==='string') return dir*String(x||'').localeCompare(String(y||''));
      return dir*((x??-Infinity)-(y??-Infinity)); });
    const th=(key,label,r=true)=>`<th class="${r?'r':''}" onclick="SFB.sort('${key}')">${label}${S.sort.k===key?(S.sort.dir<0?' ▾':' ▴'):''}</th>`;
    const maxW=Math.max(1,...rows.map(p=>p.weight_pct||0));
    const sel=S.acct==null?null:d.accounts.find(a=>a.id===S.acct);
    const filt=`<div class="bk-filter"><button class="${S.acct==null?'on':''}" onclick="SFB.filter(null)">All accounts</button>${d.accounts.map((a,i)=>`<button class="${S.acct===a.id?'on':''}" style="--c:${PAL[i%PAL.length]}" onclick="SFB.filter(${a.id})">${esc(a.name)}</button>`).join('')}</div>`;
    const dup=(d.duplicates||[]).length?`<div class="bk-dup">${ic('alerts',13)} <b>${d.duplicates.map(esc).join(', ')}</b> ${d.duplicates.length===1?'is':'are'} also entered by hand on Portfolio, so ${d.duplicates.length===1?'it counts':'they count'} twice there. Remove the manual row${d.duplicates.length===1?'':'s'} on Portfolio to fix it.</div>`:'';
    const body=rows.map(p=>{
      const c=acctColor(d,p.account_id);
      return `<tr class="${p.is_cash?'cash':''}">
        <td>${p.linkable?tkLink(p.ticker):`<b>${esc(p.is_cash?(p.ticker==='PENDING'?'Pending':p.ticker):p.ticker)}</b>`}${['option','bond'].includes(p.kind)?` <span class="bdg">${p.kind==='option'?'option':'bond / CD'}</span>`:''}${p.is_cash&&p.ticker!=='PENDING'?` <span class="bdg">${T('money_market_core','core cash')}</span>`:''}<span class="desc" title="${esc(p.description||'')}">${esc(p.description||'')}</span></td>
        <td><span class="acc" title="${esc(p.account_label)}"><i class="bk-dot" style="background:${c}"></i><em>${esc(p.account)}</em></span></td>
        <td class="r">${p.is_cash?'—':fmtSh(p.shares)}</td>
        <td class="r">${p.is_cash?'—':money(p.price)}</td>
        <td class="r"><b>${money(p.value)}</b></td>
        <td class="r">${money(p.cost_basis_per_share)}</td>
        <td class="r ${cls(p.pnl)}">${p.pnl==null?'—':signMoney(p.pnl)}${p.pnl_pct!=null?`<small class="sub2">${pct(p.pnl_pct)}</small>`:''}</td>
        <td class="r"><div class="bk-w">${(p.weight_pct||0).toFixed(1)}%<span><i style="width:${(p.weight_pct||0)/maxW*100}%;background:${c}"></i></span></div></td></tr>`; }).join('');
    const sub=sel?`${esc(sel.name)} · ${money(sel.value)}`:`${(d.positions||[]).filter(p=>!p.is_cash).length} positions across ${d.accounts.length} accounts`;
    return `<div class="panel yours">${ph('portfolio','Positions',sub,`<button class="sm ghost" onclick="go('portfolio')">Open Portfolio</button>`)}
      ${filt}${dup}
      <div style="overflow-x:auto"><table class="bk-tbl"><thead><tr>${th('ticker','Ticker',false)}${th('account','Account',false)}${th('shares','Shares')}${th('price','Price')}${th('value','Value')}${th('cost_basis_per_share',T('cost_basis_per_share','Cost / share'))}${th('pnl','Total P/L')}${th('weight_pct','% of total')}</tr></thead>
      <tbody>${body||'<tr><td colspan="8" class="empty">No positions in this account.</td></tr>'}</tbody></table></div></div>`;
  }

  function donut(items, total, centerTop, centerSub){
    const R=72, C=2*Math.PI*R; let off=0;
    const segs=items.filter(x=>x.v>0).map(x=>{ const len=x.v/total*C; const s=`<circle r="${R}" cx="95" cy="95" fill="none" stroke="${x.c}" stroke-width="22" stroke-dasharray="${Math.max(0,len-1.5).toFixed(2)} ${(C-len+1.5).toFixed(2)}" stroke-dashoffset="${(-off).toFixed(2)}" transform="rotate(-90 95 95)"><title>${esc(x.n)} · ${money(x.v)} · ${(x.v/total*100).toFixed(1)}%</title></circle>`; off+=len; return s; }).join('');
    return `<svg viewBox="0 0 190 190" role="img" aria-label="Allocation"><circle r="${R}" cx="95" cy="95" fill="none" stroke="var(--s2,#1C1735)" stroke-width="22"/>${segs}
      <text x="95" y="93" text-anchor="middle" class="bk-dc">${esc(centerTop)}</text><text x="95" y="111" text-anchor="middle" class="bk-dl">${esc(centerSub)}</text></svg>`;
  }

  function allocPanel(d){
    const tv=(d.totals||{}).value||0;
    let items=[];
    if(S.alloc==='account') items=d.accounts.map((a,i)=>({n:a.name, v:a.value, c:PAL[i%PAL.length]}));
    else if(S.alloc==='kind') items=(d.by_kind||[]).map(k=>({n:k.label, v:k.value, c:KIND_COL[k.kind]||OTHER}));
    else { const bt=d.by_ticker||[], top=bt.filter(b=>!b.is_cash).slice(0,8), rest=bt.filter(b=>!b.is_cash).slice(8), cash=bt.find(b=>b.is_cash);
      items=top.map((b,i)=>({n:b.ticker, v:b.value, c:PAL[i%PAL.length]}));
      if(rest.length) items.push({n:`${rest.length} more`, v:rest.reduce((x,y)=>x+y.value,0), c:OTHER});
      if(cash&&cash.value>0) items.push({n:'Cash', v:cash.value, c:CASH}); }
    const big = tv>=1e6 ? '$'+(tv/1e6).toFixed(2)+'M' : tv>=1e4 ? '$'+(tv/1e3).toFixed(1)+'K' : money(tv);
    const tabs=[['account','Account'],['ticker','Holding'],['kind','Type']].map(([k,l])=>`<button class="${S.alloc===k?'on':''}" onclick="SFB.alloc('${k}')">${l}</button>`).join('');
    const top=(d.by_ticker||[]).filter(b=>!b.is_cash&&!b.broad)[0];   // broad index funds are diversified by design
    return `<div class="panel yours">${ph(SF.icons&&SF.icons.pie?'pie':'target','Allocation','',`<span class="bk-tabs">${tabs}</span>`)}
      <div class="bk-donut">${donut(items, tv||1, big, S.alloc==='ticker'?'by holding':S.alloc==='kind'?'by account type':'by account')}
        <div class="bk-leg">${items.map(x=>`<div><span class="n"><i class="bk-dot" style="background:${x.c}"></i>${esc(x.n)}</span><span class="p">${tv?(x.v/tv*100).toFixed(1):0}%</span><span class="m">${money(x.v)}</span></div>`).join('')}</div></div>
      ${top&&tv&&top.value/tv>0.2?`<div class="pad" style="padding-top:0;font-size:12px"><span class="amb">${ic('alerts',12)} ${esc(top.ticker)} is ${(top.value/tv*100).toFixed(0)}% of everything you hold.</span> <span class="mutc">One stock above ~20% is a concentrated bet. See ${T('position_size','position sizing')}.</span></div>`:''}
    </div>`;
  }

  function moversPanel(d){
    const ps=(d.positions||[]).filter(p=>!p.is_cash && p.day_change!=null && (S.acct==null||p.account_id===S.acct));
    if(!ps.length) return '';
    const by={}; for(const p of ps){ const b=by[p.ticker]||(by[p.ticker]={t:p.ticker, v:0, val:0, link:p.linkable}); b.v+=p.day_change; b.val+=p.value||0; }
    const rows=Object.values(by).sort((a,b)=>Math.abs(b.v)-Math.abs(a.v)).slice(0,7);
    const mx=Math.max(1,...rows.map(r=>Math.abs(r.v)));
    return `<div class="panel yours">${ph('trend','Today in your accounts','biggest dollar moves')}
      <div class="bk-mv">${rows.map(r=>{ const prev=r.val-r.v, pc=prev?r.v/prev*100:null; return `<div class="bk-mvr">
        <span class="t">${r.link?tkLink(r.t):esc(r.t)}</span>
        <span class="b"><i class="${r.v>=0?'up':'dn'}" style="width:${Math.abs(r.v)/mx*100}%"></i></span>
        <span class="num ${cls(r.v)}">${signMoney(r.v)}</span><span class="num ${cls(pc)} p">${pct(pc)}</span></div>`; }).join('')}</div></div>`;
  }

  function status(p){
    if(S.d.demo && p.accounts) return '<span class="bk-st demo">Demo sample</span>';
    if(!p.configured) return '<span class="bk-st off">Not set up</span>';
    if(p.ok===false) return '<span class="bk-st bad">Needs attention</span>';
    if(p.last_sync) return '<span class="bk-st ok">Connected</span>';
    return '<span class="bk-st off">Ready · not synced yet</span>';
  }
  function errBox(p){ return p.ok===false&&p.error?`<div class="bk-err">${esc(p.error)}${p.hint?`<small>${esc(p.hint)}</small>`:''}</div>`:''; }
  function keyState(set){ return `<span class="bk-keyst ${set?'ok':''}">${set?'saved':'not set'}</span>`; }

  function snapCard(d){
    const p=d.providers.snaptrade||{};
    const shapes=(d.shapes||{}).snaptrade;
    return `<div class="panel yours bk-conn">${ph(ICO('link'),'SnapTrade','recommended for Fidelity',status(p))}
      <div class="body">
        ${errBox(p)}
        ${p.configured?`<div class="inl" style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;font-size:12.5px">
            <span class="mutc">${p.accounts||0} account${p.accounts===1?'':'s'}${p.last_sync?` · last sync ${ago(p.last_sync)}`:''}</span><span class="spacer"></span>
            <button class="sm primary" onclick="SFB.sync('snaptrade')" ${d.demo||d.syncing?'disabled':''}>${ic('sync',12)} Sync now</button>
            <button class="sm ghost" onclick="SFB.disconnect('snaptrade')">Disconnect</button></div>`:''}
        <ol class="bk-steps">
          <li>Create a free account at <a href="https://snaptrade.com/personal" target="_blank" rel="noopener">snaptrade.com/personal</a> and turn on <b>two-factor sign-in</b> (Personal keys require it).</li>
          <li>In the <a href="https://dashboard.snaptrade.com" target="_blank" rel="noopener">SnapTrade dashboard</a>, <b>connect Fidelity</b>. You sign in on Fidelity's own page, so SnapTrade never sees your password.</li>
          <li>Create a <b>Personal API key</b>. Copy the <b>clientId</b> and the <b>consumerKey</b> (the key is shown once).</li>
          <li>Paste both below and save. StockFinder reads balances and positions only.</li>
          <li class="mutc">Treat these keys like a password: SnapTrade keys (and Alpaca keys) aren't limited to read-only, even though StockFinder only reads. If SnapTrade offers a read-only connection for Fidelity, pick it.</li>
        </ol>
        <form class="bk-form" onsubmit="return SFB.saveSnap(event)">
          <label>Client ID ${keyState(p.client_id_set)}<input type="password" id="bkCid" autocomplete="off" placeholder="${p.client_id_set?'saved (paste a new one to replace)':'clientId'}"></label>
          <label>Consumer key ${keyState(p.consumer_key_set)}<input type="password" id="bkCk" autocomplete="off" placeholder="${p.consumer_key_set?'saved (paste a new one to replace)':'consumerKey'}"></label>
          <div class="inl"><button class="primary sm" type="submit">${ic('check',12)} Save keys</button><span class="mutc" style="font-size:11.5px">Stored in your local config.yaml; never shown again.</span></div>
        </form>
        ${shapes?`<details class="bk-dbg"><summary>Last response shape (keys only, for troubleshooting)</summary><pre>${esc(JSON.stringify(shapes,null,1))}</pre></details>`:''}
      </div></div>`;
  }

  function csvCard(d){
    const p=d.providers.fidelity_csv||{}, g=d.providers.csv||{};
    return `<div class="panel yours bk-conn">${ph('upload','Fidelity CSV','no keys needed',status(p))}
      <div class="body">
        ${p.accounts?`<div style="display:flex;gap:10px;align-items:center;font-size:12.5px;flex-wrap:wrap"><span class="mutc">${p.accounts} account${p.accounts===1?'':'s'} · file dated ${asOf(p.as_of)} · imported ${ago(p.last_sync)}</span><span class="spacer"></span><button class="sm ghost" onclick="SFB.disconnect('fidelity_csv')">Remove imported data</button></div>`:''}
        <div class="bk-drop" id="bkDrop" onclick="SFB.pick()" tabindex="0" onkeydown="if(event.key==='Enter')SFB.pick()">
          ${ic('upload',20)}<div style="margin-top:6px"><b>Drop your positions CSV here</b> or click to choose a file</div>
          <div style="font-size:11.5px;margin-top:4px">Fidelity's Positions download, or any CSV with ticker, shares and cost columns</div></div>
        <input type="file" id="bkFile" accept=".csv,text/csv" hidden onchange="SFB.upload(this.files[0])">
        <details><summary class="mutc" style="cursor:pointer;font-size:12.5px">How to download it from Fidelity</summary>
          <ol class="bk-steps" style="margin-top:8px">
            <li>Log in at fidelity.com and open <b>Accounts &amp; Trade → Portfolio</b>.</li>
            <li>Choose <b>All accounts</b> (or one account), then the <b>Positions</b> tab.</li>
            <li>Click the <b>Download</b> icon (top right of the table) and pick CSV. It saves as <b>Portfolio_Positions_…csv</b>.</li>
            <li>Drop that file here. Re-import any time to refresh. Positions you've sold drop off and your sell rules stay.</li>
          </ol></details>
        ${g.accounts?`<div style="font-size:12px" class="mutc">Plus ${g.accounts} generic CSV import · <a href="#" onclick="SFB.disconnect('csv');return false">remove</a></div>`:''}
      </div></div>`;
  }

  function alpacaCard(d){
    const p=d.providers.alpaca||{};
    return `<div class="panel yours bk-conn">${ph('trend','Alpaca','live account, read-only',status(p))}
      <div class="body">
        ${errBox(p)}
        ${p.configured?`<div style="display:flex;gap:10px;align-items:center;font-size:12.5px;flex-wrap:wrap"><span class="mutc">Live account${p.last_sync?` · last sync ${ago(p.last_sync)}`:''}</span><span class="spacer"></span>
          <button class="sm primary" onclick="SFB.sync('alpaca')" ${d.demo||d.syncing?'disabled':''}>${ic('sync',12)} Sync now</button>
          <button class="sm ghost" onclick="SFB.disconnect('alpaca')">Disconnect</button></div>`:''}
        <div class="mutc" style="font-size:12.5px;line-height:1.55">If you hold stocks at Alpaca, create API keys at alpaca.markets (read-only use is fine) and paste them here.</div>
        <form class="bk-form" onsubmit="return SFB.saveAlpaca(event)">
          <label>Key ID ${keyState(p.key_set)}<input type="password" id="bkAk" autocomplete="off" placeholder="${p.key_set?'saved (paste a new one to replace)':'key id'}"></label>
          <label>Secret ${keyState(p.secret_set)}<input type="password" id="bkAs" autocomplete="off" placeholder="${p.secret_set?'saved (paste a new one to replace)':'secret'}"></label>
          <div class="inl"><button class="primary sm" type="submit">${ic('check',12)} Save keys</button></div>
        </form>
      </div></div>`;
  }

  function emptyHero(d){
    return `<div class="panel yours"><div class="bk-empty">
      <div><div class="bk-eyebrow">${ic(ICO('bank'),13)} Accounts</div>
        <h3>Link your Fidelity account</h3>
        <p>See the value, cash, positions and real P/L of every account you own, and let StockFinder's sell rules, risk checks and overnight movers run on what you actually hold.</p>
        <p>It's read-only: StockFinder can look, never trade or move money.</p>
        <div style="display:flex;gap:10px;margin-top:14px;flex-wrap:wrap"><button class="primary" onclick="SFB.pick()">${ic('upload',14)} Import Fidelity CSV</button>
          <button onclick="document.getElementById('bkConns').scrollIntoView({behavior:'smooth'})">${ic(ICO('link'),14)} Set up SnapTrade</button>
          <button class="ghost" onclick="SFB.guide()">${ic('book',14)} Walkthrough</button></div></div>
      <div class="bk-ways">
        <div class="bk-way" style="--c:var(--jade,#22E5A0)"><span class="n">1</span><div><b>Fidelity CSV · 2 minutes, no keys</b><span>Download Positions from Fidelity, drop the file here. Re-import whenever you want fresh numbers.</span></div></div>
        <div class="bk-way" style="--c:var(--cyan,#35D0FF)"><span class="n">2</span><div><b>SnapTrade Personal · automatic</b><span>Free for personal use. Links Fidelity over OAuth and refreshes every 15 minutes during market hours.</span></div></div>
        <div class="bk-way" style="--c:var(--violet,#9B6BFF)"><span class="n">3</span><div><b>Alpaca · if you trade there</b><span>Paste read-only API keys.</span></div></div>
      </div></div></div>`;
  }

  // ---------------------------------------------------------- actions --
  function bindDrop(){
    const z=document.getElementById('bkDrop'); if(!z) return;
    z.addEventListener('dragover', e=>{ e.preventDefault(); z.classList.add('over'); });
    z.addEventListener('dragleave', ()=>z.classList.remove('over'));
    z.addEventListener('drop', e=>{ e.preventDefault(); z.classList.remove('over'); const f=e.dataTransfer.files&&e.dataTransfer.files[0]; if(f) SFB.upload(f); });
  }

  const SFB = window.SFB = {
    guide(){ STATE.learnTab='guides'; store.set('learnTab','guides'); go('learn'); },
    filter(id){ S.acct = (S.acct===id ? null : id); draw(); },
    sort(k){ S.sort = {k, dir: S.sort.k===k ? -S.sort.dir : (['ticker','account'].includes(k)?1:-1)}; try{ localStorage.setItem('sf_bkSort', JSON.stringify(S.sort)); }catch{} draw(); },
    alloc(k){ S.alloc=k; draw(); },
    pick(){ const f=document.getElementById('bkFile');
      if(f) f.click(); else { go('accounts'); setTimeout(()=>document.getElementById('bkFile')?.click(), 400); } },
    async upload(file){
      if(!file) return;
      if(!/\.csv$/i.test(file.name) && file.type && !/csv|text/.test(file.type)){ toast('That isn\'t a CSV file. Use Fidelity\'s Positions download.'); return; }
      const fd=new FormData(); fd.append('file', file);
      toast('Importing '+file.name+'…');
      try{ const r=await api('/api/brokerage/import-csv',{method:'POST', body:fd});
        toast(`Imported ${r.accounts} account${r.accounts===1?'':'s'}, ${r.positions} positions${r.removed?` · ${r.removed} sold position${r.removed===1?'':'s'} removed`:''}`);
        S.acct=null; await load(true); if(STATE.view==='accounts') draw();
      }catch(e){ toast(e.message, 6000); }
      const inp=document.getElementById('bkFile'); if(inp) inp.value='';
    },
    async sync(provider){
      try{ const r=await post('/api/brokerage/sync'+(provider?'?provider='+encodeURIComponent(provider):''));
        if(r.error && !r.started){ toast(r.error, 5000); return; }
        toast('Syncing your accounts…');
        await load(true); if(STATE.view==='accounts') draw(); else schedulePoll();
      }catch(e){ toast(e.message, 5000); }
    },
    async saveSnap(e){ e.preventDefault();
      const cid=$('#bkCid').value.trim(), ck=$('#bkCk').value.trim();
      if(!cid && !ck){ toast('Paste your clientId and consumerKey first.'); return false; }
      try{ await post('/api/brokerage/settings',{snaptrade_client_id:cid, snaptrade_consumer_key:ck});
        await load(true); draw(); toast('SnapTrade keys saved');
        if(S.d.providers.snaptrade.configured && !S.d.demo) SFB.sync('snaptrade');
      }catch(err){ toast(err.message, 5000); }
      return false; },
    async saveAlpaca(e){ e.preventDefault();
      try{ await post('/api/brokerage/settings',{alpaca_key:$('#bkAk').value.trim(), alpaca_secret:$('#bkAs').value.trim()});
        await load(true); draw(); toast('Alpaca settings saved');
      }catch(err){ toast(err.message, 5000); }
      return false; },
    async saveOpt(o){ try{ await post('/api/brokerage/settings', o); await load(true); toast('Saved'); }catch(e){ toast(e.message); } },
    async disconnect(p){
      const what={snaptrade:'SnapTrade (forgets the keys and the synced accounts)', fidelity_csv:'the imported Fidelity accounts', csv:'the generic CSV import', alpaca:'Alpaca (forgets the keys and the synced account)'}[p]||p;
      if(!confirm(`Remove ${what}? Positions it added to Portfolio are removed too; holdings you entered by hand stay.`)) return;
      try{ const r=await post('/api/brokerage/disconnect/'+p); toast(`Removed${r.removed_holdings?` · ${r.removed_holdings} Portfolio row${r.removed_holdings===1?'':'s'}`:''}`);
        S.acct=null; await load(true); draw(); }catch(e){ toast(e.message); }
    },
  };

  // ---------------------------------------------------------- the page --
  SF.views.accounts = {icon:ICO('bank'), label:'Accounts', section:'Yours', after:'portfolio', live:true,
    title:'Accounts', sub:'Your real brokerage accounts, read-only', render};
  SF.prefetch.push(URL);

  // ----------------------------------------------- dashboard panel --
  (SF.after.dashboard = SF.after.dashboard || []).push(async viewEl => {
    if(!viewEl) return;
    let d; try{ d=await load(false); }catch{ return; }
    if(STATE.view!=='dashboard' || !d) return;
    document.getElementById('brokerPanel')?.remove();
    const t=d.totals||{}, has=(d.accounts||[]).length>0;
    const html = has ? `<div class="panel yours" id="brokerPanel">${ph(ICO('bank'),'Linked accounts', d.demo?'demo sample':(t.last_sync?'synced '+ago(t.last_sync):''), `<button class="sm" onclick="go('accounts')">Open</button>`)}
        <div class="bp"><div class="bp-top"><span class="bp-v">${money(t.value)}</span>${t.day_change==null?'':`<span class="${cls(t.day_change)} num">${signMoney(t.day_change)} · ${pct(t.day_change_pct)}</span><span class="mutc" style="font-size:12px">today</span>`}</div>
          <div class="bk-bar" style="height:10px">${d.accounts.map((a,i)=>`<i style="flex:${Math.max(a.value,0)};background:${PAL[i%PAL.length]}" title="${esc(a.name)} · ${money(a.value)}"></i>`).join('')}</div>
          <div class="bp-m"><span><b>${t.accounts}</b> account${t.accounts===1?'':'s'}</span><span>Cash <b>${money(t.cash)}</b></span><span>P/L <b class="${cls(t.pnl)}">${signMoney(t.pnl)}</b></span><span>as of ${asOf(t.as_of_oldest)}</span></div></div></div>`
      : `<div class="panel yours" id="brokerPanel">${ph(ICO('bank'),'Linked accounts')}
        <div class="bp-cta"><span>Link Fidelity (CSV or SnapTrade) to see your real holdings here.</span><span class="spacer"></span><button class="sm primary" onclick="go('accounts')">${ic(ICO('link'),12)} Link an account</button></div></div>`;
    // the dashboard layout is being reworked: try a few sensible anchors, else append
    const anchor = viewEl.querySelector('#dashMovers') || viewEl.querySelector('#ivDash') || viewEl.querySelector('#dashChanges');
    if(anchor) anchor.insertAdjacentHTML('beforebegin', html);
    else { const col=viewEl.querySelector('.g-dash > :last-child, .bento') || viewEl; col.insertAdjacentHTML(col===viewEl?'beforeend':'afterbegin', html); }
  });

  // -------------------------------------------- Portfolio: source tags --
  (SF.after.portfolio = SF.after.portfolio || []).push(async viewEl => {
    if(!viewEl) return;
    const btn=viewEl.querySelector('button[onclick="syncAlpaca()"]');
    if(btn){ btn.innerHTML=`${ic(ICO('bank'),13)} Linked accounts`; btn.setAttribute('onclick',"go('accounts')"); btn.title='Fidelity, SnapTrade and Alpaca links live on the Accounts page'; }
    const p=STATE.portfolio; if(!p || !p.holdings) return;
    const byId=Object.fromEntries(p.holdings.map(h=>[h.id,h]));
    viewEl.querySelectorAll('button[onclick^="delHolding("]').forEach(b=>{
      const id=+((/delHolding\((\d+)\)/.exec(b.getAttribute('onclick'))||[])[1]); const h=byId[id];
      if(!h || !String(h.source||'').startsWith('broker:')) return;
      const td=b.closest('tr')?.querySelector('td'); if(!td || td.querySelector('.bk-src')) return;
      td.insertAdjacentHTML('beforeend', `<span class="bdg bk-src" title="Synced from a linked account. Shares and cost update on every sync; your sell rules are kept. Remove it on the Accounts page.">${esc(h.notes||'linked')}</span>`);
    });
  });

  // ------------------------------------------- Settings: Brokerage --
  (SF.after.settings = SF.after.settings || []).push(async viewEl => {
    const keys=viewEl && viewEl.querySelector('#set-keys'); if(!keys || viewEl.querySelector('#set-broker')) return;
    const s=STATE.settings||{}, k=s.keys||{}, b=s.brokerage||{};
    const row=(h,sub,ctl)=>`<div class="setrow"><div class="h">${h}${sub?`<small>${sub}</small>`:''}</div><div>${ctl}</div></div>`;
    const secret=(path,key,ph_)=>`<input type="password" data-p="${path}" value="${esc(k[key]||'')}" placeholder="${esc(ph_)}" style="width:320px;max-width:100%" autocomplete="off"><span class="keystate ${k[key+'_set']?'ok':''}">${k[key+'_set']?ic('check',12)+' saved':'not set'}</span>`;
    keys.insertAdjacentHTML('afterend', `<div class="panel yours" id="set-broker"><div class="panel-h"><h2>${ic(ICO('bank'),15)}Brokerage</h2><span class="sub">read-only account links · <a href="#" onclick="go('accounts');return false">open Accounts</a></span></div>
      ${row('SnapTrade client ID','SnapTrade dashboard → Personal API key. Links Fidelity read-only.',secret('keys.snaptrade_client_id','snaptrade_client_id','clientId'))}
      ${row('SnapTrade consumer key','Shown once when you create the key. Needs 2FA on your SnapTrade account.',secret('keys.snaptrade_consumer_key','snaptrade_consumer_key','consumerKey'))}
      ${row('Alpaca key / secret','alpaca.markets → API keys. Read-only position sync.',secret('keys.alpaca_key','alpaca_key','key id')+'<br><br>'+secret('keys.alpaca_secret','alpaca_secret','secret'))}
      ${row('Auto-sync linked accounts','During market hours, plus once after the close.',`<input type="checkbox" data-p="brokerage.auto_sync" ${b.auto_sync!==false?'checked':''}>`)}
      ${row('Sync every (minutes)','',`<input type="number" step="1" min="5" data-p="brokerage.sync_minutes" data-num="1" value="${esc(b.sync_minutes??15)}" style="width:90px">`)}
      ${row('Show synced positions on Portfolio','',`<input type="checkbox" data-p="brokerage.mirror_to_portfolio" ${b.mirror_to_portfolio!==false?'checked':''}>`)}</div>`);
    const dirty=()=>document.getElementById('saveBar')?.classList.add('show');
    viewEl.querySelectorAll('#set-broker [data-p]').forEach(el=>{ el.addEventListener('input',dirty); el.addEventListener('change',dirty); });
    const nav=viewEl.querySelector('.setnav');
    if(nav && !nav.querySelector('[data-bk]')) nav.insertAdjacentHTML('beforeend', `<button class="qchip" data-bk="1" onclick="document.getElementById('set-broker').scrollIntoView({behavior:'smooth',block:'start'})">${ic(ICO('bank'),12)} Brokerage</button>`);
  });

  // ------------------------------------------------ badges + commands --
  SF.badges.push(r => {
    const h=heldMap()[r && r.ticker]; if(!h || !h.length) return '';
    // Portfolio already badges mirrored rows as "held" — then just name where
    const dup = STATE.held && STATE.held.has && STATE.held.has(r.ticker);
    return `<span class="bdg bk-held" title="You hold this in a linked account (${esc(h.join(', '))})">${dup?'':'held · '}${esc(h.join(', '))}</span>`;
  });
  SF.cmds.push({label:'Sync brokerage', icon:'sync', hint:'action', run:()=>SFB.sync()});
  SF.cmds.push({label:'Open Accounts (linked brokerage)', icon:ICO('bank'), hint:'page', run:()=>go('accounts')});
  SF.cmds.push({label:'Import Fidelity positions CSV', icon:'upload', hint:'action', run:()=>{ go('accounts'); setTimeout(()=>SFB.pick(), 500); }});
  // warm the held-map so signal badges show on first paint
  setTimeout(()=>{ try{ load(false).catch(()=>{}); }catch{} }, 600);

  // ------------------------------------------------------- glossary --
  SF.learnCats.push(['accounts','Linked accounts', ICO('bank')]);
  const W=['accounts','Accounts'];
  SF.terms.push(
  {id:'snaptrade', term:'SnapTrade', cat:'accounts', short:'A service that connects to brokerages like Fidelity over OAuth, so apps can read your accounts without your password.',
   body:'You sign in to Fidelity on Fidelity\'s own page and approve the link; SnapTrade then hands apps a read-only view of balances and positions. The <b>Personal</b> plan is free for one person: you create a Personal API key (a <code>clientId</code> and a <code>consumerKey</code>) and paste it into StockFinder.',
   why:'Fidelity has no public API for individuals. SnapTrade is how the Accounts page refreshes on its own every 15 minutes while the market is open.',
   watch:'Treat the consumer key like a password. If it ever leaks, delete it in the SnapTrade dashboard and make a new one. StockFinder only reads. It has no code that can trade.', where:W, related:['cost_basis_per_share','money_market_core']},
  {id:'cost_basis_per_share', term:'Cost basis per share', cat:'accounts', short:'What you paid for each share on average, including fees. Your profit or loss is measured from here.',
   body:'If you bought 10 shares at $100 and 10 more at $120, your average cost basis is $110 per share. Total P/L = (price − cost basis per share) × shares. Brokers also track each purchase separately as <a data-term="tax_lot">tax lots</a>, which matters when you sell in a taxable account.',
   why:'Synced positions carry the broker\'s cost basis into Portfolio, so take-profit and stop-loss alerts measure from what you really paid.',
   watch:'Some downloads show "--" for cost basis (transferred-in shares, very old lots). StockFinder then uses the last price, so P/L reads $0 until you set the real cost on Portfolio.', where:W, related:['take_profit','stop_loss','snaptrade']},
  {id:'money_market_core', term:'Money market core position', cat:'accounts', short:'The cash "sweep" fund in a Fidelity account (SPAXX, FDRXX, FZFXX…) where uninvested money sits and earns interest.',
   body:'Fidelity automatically parks cash in a money market fund called the <b>core position</b>. It\'s shown with two asterisks (for example <code>SPAXX**</code>) and its price stays at $1.00. Buying a stock pulls from it; selling and dividends land back in it.',
   why:'The Accounts page counts core positions as <b>cash</b>, not as a holding, so your invested vs cash split is right and sell rules ignore it.',
   watch:'Money market funds are very low risk but are not bank deposits and aren\'t FDIC-insured.', where:W, related:['snaptrade']}
  );
  SF.guides.push({id:'link_fidelity', title:'Link your Fidelity account', mins:4, steps:[
    ['Pick a way in','<b>Fidelity CSV</b> takes two minutes and needs no keys, but you re-import to refresh. <b>SnapTrade Personal</b> takes ten minutes once, then refreshes itself. Both are read-only, so StockFinder can never trade.'],
    ['Quick start: the CSV','On fidelity.com open <b>Accounts &amp; Trade → Portfolio → Positions</b>, choose All accounts, click <b>Download</b>, then drop the file on the Accounts page. Money market lines like SPAXX** count as cash.'],
    ['Automatic: SnapTrade','Create a free account at snaptrade.com/personal, turn on two-factor sign-in, connect Fidelity in the SnapTrade dashboard (you log in on Fidelity\'s page), then create a <b>Personal API key</b>.'],
    ['Paste the keys','Copy the clientId and consumerKey into the SnapTrade card on Accounts (or Settings → Brokerage) and save. StockFinder signs each request with the key and only calls read endpoints.'],
    ['Check Portfolio','Synced positions show up on Portfolio tagged with their account. Add sell rules to them like any holding, and the rules survive every sync. If a stock appears twice, delete the hand-entered copy.'],
    ['Let it run','With auto-sync on, accounts refresh every 15 minutes while the market is open and once after the close. The dashboard\'s Linked accounts panel shows the total and the day\'s change.'],
  ]});
})();
