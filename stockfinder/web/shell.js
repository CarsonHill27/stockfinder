// StockFinder v3 app shell: section colours, collapsible icon rail, live market tape,
// and the one page-enter moment. Loaded after sf-registry.js and before app.js, so
// anything from app.js (store, openTicker, go, pollGet, money, STATE…) is only used
// at call time, never while this file loads.
'use strict';
(function(){
  const $ = s => document.querySelector(s);
  const app = $('.app'), nav = $('#nav'), view = $('#view');
  const KEY = 'sf_rail';
  const getPref = () => { try{ return JSON.parse(localStorage.getItem(KEY)); }catch{ return null; } };
  const setPref = v => { try{ (typeof store!=='undefined') ? store.set('rail', v) : localStorage.setItem(KEY, JSON.stringify(v)); }catch{} };
  const reduced = () => window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;

  // ---------------------------------------------------------- icon rail --
  function setRail(on, save){
    app.classList.toggle('rail', !!on);
    const b=$('#railBtn');
    if(b){ b.setAttribute('aria-pressed', on?'true':'false');
      b.title = on ? 'Expand sidebar (Ctrl+B)' : 'Collapse sidebar (Ctrl+B)';
      b.setAttribute('aria-label', on ? 'Expand sidebar' : 'Collapse sidebar'); }
    if(save) setPref(!!on);
    // nav labels vanish in the rail, so give every item a hover name
    for(const n of document.querySelectorAll('#nav .nav')){
      const l=n.querySelector('.lbl'); if(l) n.title = on ? l.textContent : '';
    }
  }
  setRail(getPref()===true, false);
  const rb=$('#railBtn'); if(rb) rb.addEventListener('click', ()=>setRail(!app.classList.contains('rail'), true));
  document.addEventListener('keydown', e=>{
    if((e.ctrlKey||e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase()==='b'){
      e.preventDefault(); setRail(!app.classList.contains('rail'), true);
    }
  });

  // -------------------------------------------------- section colouring --
  // Each nav item inherits the section of the heading above it; the active
  // item's section colours the whole page (title dot, panel edges, icons).
  const SECS = {overview:1, intel:1, yours:1, system:1};
  function tagNav(){
    let sec='';
    for(const el of nav.children){
      if(el.classList.contains('navsec')){ sec=el.textContent.trim().toLowerCase(); if(!SECS[sec]) sec='';
        if(el.dataset.sec!==sec) el.dataset.sec=sec; }
      else if(el.classList.contains('nav') && el.dataset.sec!==sec) el.dataset.sec=sec;
    }
    if(app.classList.contains('rail')) setRail(true, false);
    syncSection();
  }
  function syncSection(){
    const a=nav.querySelector('.nav.active');
    const sec=(a && a.dataset.sec) || 'overview', v=(a && a.dataset.v) || '';
    if(app.dataset.sec!==sec) app.dataset.sec=sec;
    if(app.dataset.view!==v) app.dataset.view=v;
  }
  new MutationObserver(tagNav).observe(nav, {childList:true});
  new MutationObserver(syncSection).observe(nav, {attributes:true, attributeFilter:['class'], subtree:true});

  // ------------------------------------------------- page-enter moment --
  // When the page (not just its data) changes, the first blocks rise in
  // quickly, staggered. Quiet background re-renders of the same page don't.
  let lastView=null, enterT=null;
  new MutationObserver(()=>{
    syncSection();
    const v=(typeof STATE!=='undefined' && STATE.view) || app.dataset.view;
    if(v===lastView) return;
    lastView=v;
    if(reduced()) return;
    view.classList.remove('enter'); void view.offsetWidth; view.classList.add('enter');
    clearTimeout(enterT); enterT=setTimeout(()=>view.classList.remove('enter'), 520);
  }).observe(view, {childList:true});

  // ----------------------------------------------------- market tape --
  const tape = $('#tape');
  const e_ = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const IDX_SHORT = {'^GSPC':'S&P 500','^IXIC':'Nasdaq','^DJI':'Dow','^RUT':'Russell','^VIX':'VIX','^TNX':'10Y','DX-Y.NYB':'Dollar','CL=F':'Oil','GC=F':'Gold','BTC-USD':'Bitcoin'};
  const fmtIdx = (sym, p) => p==null ? '—' : sym==='^TNX' ? Number(p).toFixed(2)+'%' :
    Number(p).toLocaleString(undefined,{maximumFractionDigits: Math.abs(p)>=1000?0:2});
  const fmtPx = p => p==null ? '—' : (typeof money==='function' ? money(p) : '$'+Number(p).toFixed(2));
  const fmtCh = c => c==null || isNaN(c) ? '' : (c>=0?'+':'')+Number(c).toFixed(2)+'%';
  const chCls = c => c==null ? 'mutc' : c>0 ? 'pos' : c<0 ? 'neg' : 'mutc';
  const get = u => (typeof pollGet==='function' ? pollGet(u) : fetch(u).then(r=>{ if(!r.ok) throw new Error(r.statusText); return r.json(); }));

  async function tapeData(){
    const [pulse, port, watch] = await Promise.all([
      get('/api/pulse').catch(()=>null), get('/api/portfolio').catch(()=>null), get('/api/watchlist').catch(()=>null)]);
    const groups=[], seen=new Set();
    const stock = r => ({k:r.ticker, tk:r.ticker, label:r.ticker, px:fmtPx(r.price), ch:r.day_change_pct});
    const idx=((pulse&&pulse.indexes)||[]).map(t=>({k:t.symbol, label:IDX_SHORT[t.symbol]||t.label, px:fmtIdx(t.symbol,t.price), ch:t.day}));
    if(idx.length) groups.push(['idx','Markets',idx]);
    const take = list => list.filter(r=>r && r.ticker && !seen.has(r.ticker) && seen.add(r.ticker)).map(stock);
    const held=take((port&&port.holdings)||[]);
    if(held.length) groups.push(['held','Your holdings',held]);
    const w=take((watch&&watch.watchlist)||[]);
    if(w.length) groups.push(['watch','Watching',w]);
    const recs=(typeof STATE!=='undefined' && STATE.recs) || [];
    const sig=take(recs.slice(0,10));
    if(sig.length) groups.push(['sig','Top signals',sig]);
    return groups;
  }
  const itemHtml = (it, hide) => `<button class="tp" data-k="${e_(it.k)}"${it.tk?` data-tk="${e_(it.tk)}"`:' data-go="dashboard"'}${hide?' tabindex="-1"':''}
    title="${it.tk?'Open '+e_(it.tk):'Open the dashboard'}"><b>${e_(it.label)}</b><span class="px">${e_(it.px)}</span><span class="ch ${chCls(it.ch)}">${fmtCh(it.ch)}</span></button>`;
  const setHtml = (groups, hide) => `<div class="tape-set"${hide?' aria-hidden="true"':''}>${groups.map(([g,l,items])=>
    `<span class="tp-grp" data-g="${g}">${e_(l)}</span>${items.map(i=>itemHtml(i,hide)).join('')}`).join('')}</div>`;
  let tapeKeys='';
  async function refreshTape(){
    if(!tape || document.hidden) return;
    let groups; try{ groups=await tapeData(); }catch{ return; }
    if(!groups.length){ tape.hidden=true; return; }
    const keys=groups.map(g=>g[0]+':'+g[2].map(i=>i.k).join(',')).join('|');
    if(keys===tapeKeys && tape.firstChild){
      // same names: update numbers in place so the scroll doesn't jump
      const by=new Map(); groups.forEach(g=>g[2].forEach(i=>by.set(i.k,i)));
      for(const el of tape.querySelectorAll('.tp')){ const it=by.get(el.dataset.k); if(!it) continue;
        el.querySelector('.px').textContent=it.px;
        const c=el.querySelector('.ch'); c.textContent=fmtCh(it.ch); c.className='ch '+chCls(it.ch); }
      return;
    }
    tapeKeys=keys;
    tape.innerHTML=`<div class="tape-track">${setHtml(groups,false)}${setHtml(groups,true)}</div>`;
    tape.hidden=false;
    requestAnimationFrame(()=>{ const s=tape.querySelector('.tape-set'); if(!s) return;
      tape.style.setProperty('--tape-dur', Math.max(25, Math.round(s.offsetWidth/42))+'s'); });
  }
  if(tape){
    tape.addEventListener('click', e=>{
      const b=e.target.closest('.tp'); if(!b) return;
      if(b.dataset.tk && typeof openTicker==='function') openTicker(b.dataset.tk);
      else if(b.dataset.go && typeof go==='function') go(b.dataset.go);
    });
    // static tape (reduced motion): the mouse wheel scrolls it sideways
    tape.addEventListener('wheel', e=>{
      if(!reduced() || !e.deltaY || tape.scrollWidth<=tape.clientWidth) return;
      e.preventDefault(); tape.scrollLeft += e.deltaY;
    }, {passive:false});
    window.addEventListener('DOMContentLoaded', ()=>{
      setTimeout(refreshTape, 900);
      setInterval(refreshTape, 60000);
      document.addEventListener('visibilitychange', ()=>{ if(!document.hidden) refreshTape(); });
    });
  }
  // ---- balanced wrap: tile grids never leave a lonely orphan row (e.g. 13 + 2) ----
  // For each grid, find how many columns fit, then spread the items evenly over the rows needed.
  const BAL = [['.tiles.idx', 165], ['#pulseBox .heat', 124]];
  function balance(){
    for(const [sel, min] of BAL){
      document.querySelectorAll(sel).forEach(el=>{
        const n = el.children.length, w = el.clientWidth; if(!n || !w) return;
        const gap = parseFloat(getComputedStyle(el).columnGap) || 8;
        const fit = Math.max(1, Math.floor((w + gap) / (min + gap)));
        const rows = Math.ceil(n / fit), cols = Math.ceil(n / rows);
        const v = `repeat(${cols},minmax(0,1fr))`;
        if(el.style.gridTemplateColumns !== v) el.style.gridTemplateColumns = v;
      });
    }
  }
  let balQ = 0;
  const balSoon = () => { if(!balQ) balQ = requestAnimationFrame(()=>{ balQ = 0; balance(); }); };
  window.addEventListener('DOMContentLoaded', ()=>{
    const view = document.getElementById('view');
    if(view) new MutationObserver(balSoon).observe(view, {childList:true, subtree:true});
    if(window.ResizeObserver){ const c = document.getElementById('content'); if(c) new ResizeObserver(balSoon).observe(c); }
    else window.addEventListener('resize', balSoon);
  });
  window.SFShell = {refreshTape, setRail, balance};
})();
