'use strict';
// The ticker drawer as a workstation. Three parts:
//   1. layout: jump bar with scroll-spy, collapsible sections, wide mode ("E")
//   2. the interactive price chart (#dmChart) with the user's own events on it
//   3. the panels fed by the same bars: technical read, levels, history (#dmHistory)
//
// Adding a drawer section from another module: append `<section class="dsec" data-title="Short name">`
// (or anything that starts with an <h4>) to the drawer body. It shows up in the jump bar,
// folds, and flows into the wide layout without further wiring.
(() => {
  Object.assign(SF.icons, {
    widen:'<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>', shrink:'<path d="M4 14h6v6M20 10h-6V4M14 10l7-7M3 21l7-7"/>',
    fold:'<path d="m7 20 5-5 5 5M7 4l5 5 5-5"/>', anchor:'<circle cx="12" cy="5" r="3"/><path d="M12 22V8M5 12H2a10 10 0 0 0 20 0h-3"/>', candles:'<path d="M7 3v4M7 15v5M17 5v3M17 17v3"/><rect x="4.5" y="7" width="5" height="8" rx="1"/><rect x="14.5" y="8" width="5" height="9" rx="1"/>',
  });
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

  // ================================================================ maths ===
  // Volume-weighted average price from bar `from` on. Daily bars only, so each
  // day stands in for its intraday trades at (high + low + close) / 3.
  function vwap(b, from){
    const out = new Array(b.c.length).fill(null); let pv = 0, v = 0;
    for(let i = Math.max(0, from); i < b.c.length; i++){ pv += (b.h[i] + b.l[i] + b.c[i]) / 3 * b.v[i]; v += b.v[i]; out[i] = v ? pv / v : null; }
    return out;
  }
  // last bar on or before a day (weekend events sit on Friday); -1 when it predates the data
  function barAt(t, day){ let a = 0, b = t.length; while(a < b){ const m = (a + b) >> 1; t[m] <= day ? a = m + 1 : b = m; } return a - 1; }
  // zoom keeping the bar under the cursor (fraction f of the width) in place
  function zoomView([v0, v1], f, k, n, pad, min = 12){
    const span = clamp((v1 - v0) * k, min, n + pad), at = v0 + (v1 - v0) * f;
    return panView([at - span * f, at + span * (1 - f)], 0, n, pad);
  }
  function panView([v0, v1], d, n, pad){ const span = v1 - v0, a = clamp(v0 + d, 0, Math.max(0, n + pad - span)); return [a, a + span]; }
  SF.chart = {vwap, barAt, zoomView, panView};

  // =============================================================== layout ===
  const L = SF.drawerUI = {};
  const drawer = () => document.getElementById('drawer'), bodyEl = () => document.getElementById('drawerBody');
  const isSlot = el => /^dm[A-Z]/.test(el.id || '');
  const slug = s => s.toLowerCase().replace(/[^a-z]+/g, '-').replace(/^-|-$/g, '');
  const headOf = s => s.tagName === 'DETAILS' ? s.querySelector(':scope>summary') : s.querySelector(':scope>h4');

  function titleOf(s){
    if(s.dataset.nav || s.dataset.title) return s.dataset.nav || s.dataset.title;
    const h = s.querySelector('summary b') || headOf(s) || s.querySelector('h4'); if(!h) return '';
    const c = h.cloneNode(true); c.querySelectorAll('.mutc,.st-n,.bdg,.chip,button,svg').forEach(x => x.remove());
    return c.textContent.replace(/\s+/g, ' ').trim();
  }
  // Top-level pieces of the drawer that count as sections. Loose <h4> runs get wrapped.
  function collect(parent, out){
    for(let el = parent.firstElementChild; el; el = el.nextElementSibling){
      if(isSlot(el)){ collect(el, out); continue; }
      if(el.id === 'aiBox') continue;
      if(el.tagName === 'H4'){
        const s = document.createElement('section'); s.className = 'dsec'; el.before(s);
        const stops = n => n.tagName === 'H4' || n.tagName === 'DETAILS' || isSlot(n) || n.matches('.dsec,.st-recents') || n.querySelector('h4');
        let n = el; do { const nx = n.nextElementSibling; s.append(n); n = nx; } while(n && !stops(n));
        el = s;
      } else if(el.tagName !== 'DETAILS' && !el.classList.contains('dsec')){ if(!el.querySelector('h4')) continue; el.classList.add('dsec'); }
      out.push(el);
    }
    return out;
  }
  const closedSet = () => new Set(store.get('dClosed', []));
  function setClosed(s, on, save = true){
    if(s.tagName === 'DETAILS'){ s.open = !on; return; }
    if(!headOf(s)) return;
    s.classList.toggle('closed', on);
    const b = s.querySelector(':scope>h4>.dchev'); if(b){ b.setAttribute('aria-expanded', String(!on)); }
    if(save){ const c = closedSet(), k = slug(titleOf(s)); on ? c.add(k) : c.delete(k); store.set('dClosed', [...c]); }
  }

  let secs = [], raf = 0, lockSpy = 0;
  L.refresh = () => { if(!raf) raf = requestAnimationFrame(() => { raf = 0; try{ normalise(); }catch(e){ console.error('drawer layout', e); } }); };
  function normalise(){
    const d = drawer(), body = bodyEl(); if(!d || !body) return;
    if(cur && !cur.root.isConnected) cur.destroy();
    const ticker = !!STATE.drawerTk; applyWide();
    if(!ticker){ secs = []; bar().hidden = true; return; }
    const closed = closedSet();
    secs = collect(body, []);
    for(const s of secs){
      if(s.tagName === 'DETAILS') continue;
      const t = titleOf(s);
      if(!s.querySelector('h4') && t){ const h = document.createElement('h4'); h.textContent = t; s.prepend(h); }
      const h = headOf(s);
      if(h && !h.querySelector('.dchev')){
        const off = closed.has(slug(t));
        h.insertAdjacentHTML('afterbegin', `<button class="dchev" type="button" aria-expanded="${!off}" aria-label="${esc('Fold ' + t)}">${ic('right', 12)}</button>`);
        s.classList.toggle('closed', off);
      }
    }
    drawBar();
  }
  function bar(){
    let b = document.getElementById('djump');
    if(!b){
      b = document.createElement('nav'); b.id = 'djump'; b.setAttribute('aria-label', 'Sections'); b.innerHTML = `<div class="djs"></div><button class="djfold" type="button" title="Fold or unfold every section">${ic('fold', 14)}</button>`;
      drawer().querySelector('.dh').after(b);
      b.addEventListener('click', e => {
        if(e.target.closest('.djfold')){ const f = secs.filter(s => headOf(s) && s.tagName !== 'DETAILS'), any = f.some(s => !s.classList.contains('closed')); f.forEach(s => setClosed(s, any)); return; }
        const k = e.target.closest('[data-i]'); if(k) jump(secs[+k.dataset.i]);
      });
      b.addEventListener('wheel', e => { const s = b.firstElementChild; if(s.scrollWidth > s.clientWidth && !e.deltaX){ s.scrollLeft += e.deltaY; e.preventDefault(); } }, {passive:false});
    }
    return b;
  }
  function drawBar(){
    const b = bar(), list = b.firstElementChild, shown = secs.map((s, i) => [titleOf(s), i]).filter(([t, i]) => t && secs[i].getClientRects().length);
    b.hidden = shown.length < 2;
    const html = shown.map(([t, i]) => `<button type="button" data-i="${i}">${esc(t)}</button>`).join('');
    if(list._h !== html){ list._h = html; list.innerHTML = html; }
    drawer().style.setProperty('--dtop', (b.offsetHeight + drawer().querySelector('.dh').offsetHeight + 8) + 'px');
    spy();
  }
  function mark(on){ const list = bar().firstElementChild; let first = null;
    list.querySelectorAll('button').forEach(k => { const y = on.includes(+k.dataset.i); k.classList.toggle('on', y); if(y && !first) first = k; });
    if(first && (first.offsetLeft < list.scrollLeft || first.offsetLeft + first.offsetWidth > list.scrollLeft + list.clientWidth)) list.scrollLeft = first.offsetLeft - 60; }
  function jump(s){ if(!s || !s.isConnected) return; setClosed(s, false);
    lockSpy = Date.now() + 700; s.scrollIntoView({block:'start', behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
    mark([secs.indexOf(s)]); }
  function spy(){
    if(Date.now() < lockSpy || !secs.length) return;
    const d = drawer(), top = d.getBoundingClientRect().top + (parseFloat(d.style.getPropertyValue('--dtop')) || 90) + 12;
    const at = secs.map((s, i) => [s.getBoundingClientRect(), i]).filter(([r]) => r.height);
    // side by side in the wide layout, so several can be current at once
    if(d.classList.contains('wide')) return mark(at.filter(([r]) => r.top <= top + 160 && r.bottom > top).map(([, i]) => i));
    const past = at.filter(([r]) => r.top <= top + 20); mark(past.length ? [past.at(-1)[1]] : []);
  }
  function applyWide(){
    const d = drawer(), on = !!STATE.drawerTk && store.get('dWide', false); d.classList.toggle('wide', on);
    const b = d.querySelector('.dwide'); b.hidden = !STATE.drawerTk;
    if(b._on !== on){ b._on = on; b.innerHTML = ic(on ? 'shrink' : 'widen', 13); b.title = on ? 'Back to the side panel (E)' : 'Widen to a full workstation (E)'; b.setAttribute('aria-label', b.title); b.setAttribute('aria-pressed', String(on)); }
  }
  L.toggleWide = () => { const d = drawer(), at = d.scrollTop > 200 && secs[+(bar().querySelector('.on')?.dataset.i ?? -1)];
    store.set('dWide', !store.get('dWide', false)); applyWide(); L.refresh();
    if(at) setTimeout(() => at.isConnected && at.scrollIntoView({block:'start'}), 60); };   // the reflow moves everything, so go back to what was being read

  function initLayout(){
    const d = drawer(), body = bodyEl(); if(!d || !body) return;
    const x = d.querySelector('.dh').lastElementChild, w = document.createElement('button'); w.className = 'sm ghost dwide'; w.hidden = true; w.onclick = L.toggleWide; x.before(w);
    new MutationObserver(L.refresh).observe(body, {childList:true, subtree:true});
    body.addEventListener('click', e => { const h = e.target.closest('h4'); if(!h || !h.parentElement.classList.contains('dsec')) return;
      if(!e.target.closest('.dchev') && e.target.closest('button,a,input,select,label,[data-term]')) return;
      const s = h.parentElement; setClosed(s, !s.classList.contains('closed')); });
    let t = 0; d.addEventListener('scroll', () => { L.scrolled = Date.now(); if(!t) t = requestAnimationFrame(() => { t = 0; spy(); }); }, {passive:true});
    document.addEventListener('keydown', e => {
      if((e.key !== 'e' && e.key !== 'E') || e.ctrlKey || e.metaKey || e.altKey || !STATE.drawerTk || !d.classList.contains('open')) return;
      if(/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || '') || document.querySelector('.modal-bg.open')) return;
      e.preventDefault(); L.toggleWide(); });
  }
  if(document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initLayout); else initLayout();

  // ================================================================ chart ===
  const RANGES = {'1M':21, '3M':63, '6M':126, '1Y':252, '2Y':504, '5Y':1e9};
  const COL = {sma20:'#1FA3CC', sma50:'#D98A1F', sma200:'#9B6BFF', ema21:'#E255B4', bb:'#A39BC9', avwap:'#EEEAFF', rsi:'#9B6BFF', macd:'#1FA3CC', sig:'#D98A1F', rs:'#1FA3CC'};
  const OV = [['sma20','SMA 20','moving_average'], ['sma50','SMA 50','moving_average'], ['sma200','SMA 200','moving_average'], ['ema21','EMA 21','moving_average'], ['bb','Bollinger','bollinger'], ['vol','Volume','rel_volume'], ['lev','Levels','support_resistance']];
  const PANES = [['rsi','RSI','rsi'], ['macd','MACD','macd'], ['rs','vs SPY','rs_line']];
  const LAY = {holdings:['Your trades','B','#17A673'], plans:['Plans','P','#9B6BFF'], ratings:['Ratings','R','#1FA3CC'], insiders:['Insiders','I','#D98A1F'], earnings:['Earnings','E','#E255B4'], alerts:['Alerts','A','#FFB338']};
  const LINE = {cost:'#17A673', entry:'#C7B0FF', stop:'#FF8FAB', target:'#22E5A0', watch:'#FFB338'};
  const DEF = {range:'6M', type:'candle', log:false, ov:{sma20:1, sma50:1, sma200:1, vol:1, lev:1}, panes:{rsi:1}, layers:{holdings:1, plans:1, ratings:1, insiders:1, earnings:1, alerts:1}};
  function prefs(){ const s = store.get('chart', {}) || {}; const p = {...DEF, ...s, ov:{...DEF.ov, ...s.ov}, panes:{...DEF.panes, ...s.panes}, layers:{...DEF.layers, ...s.layers}};
    if(!RANGES[p.range]) p.range = DEF.range; return p; }
  const DAY = d => new Date(d + 'T12:00:00');
  const dfmt = (d, o) => DAY(d).toLocaleDateString(undefined, o || {month:'short', day:'numeric', year:'numeric'});
  const px = v => v == null ? '—' : Math.abs(v) >= 1 ? v.toLocaleString(undefined, {minimumFractionDigits:2, maximumFractionDigits:2}) : v.toFixed(4);
  function ticks(lo, hi, n){ const raw = (hi - lo) / Math.max(1, n) || 1, mag = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw * .999) || raw;
    const out = []; for(let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-6; v += step) out.push(+v.toPrecision(10)); return out; }

  // short-lived client cache so stepping back and forth between tickers is instant
  const memo = new Map();
  function load(url, ttl){ const h = memo.get(url); if(h && Date.now() - h.t < ttl) return h.p;
    const p = rawApi(url); if(memo.size > 40) memo.delete(memo.keys().next().value); memo.set(url, {t:Date.now(), p}); p.catch(() => memo.delete(url)); return p; }

  let cur = null;                       // the one live chart; stepping tickers destroys the old one first
  class Chart {
    constructor(tk, root, d){
      this.tk = tk; this.root = root; this.d = d; this.b = d.bars; this.n = d.bars.t.length; this.P = prefs(); this.ev = []; this.lines = []; this.hit = []; this.hover = null; this.alive = true;
      this.off = new AbortController(); this.anchor = null; this.pick = false; this.measure = null; this.focus = null;
      const a = (store.get('chartAnchors', {}) || {})[tk]; if(a){ const i = barAt(this.b.t, a); if(i >= 0) this.anchor = i; }
      this.build(); this.setRange(this.P.range, true);
      this.ro = new ResizeObserver(() => { const w = this.box.clientWidth; if(w && w !== this.W) this.resize(); }); this.ro.observe(this.box);
      this.resize();
    }
    destroy(){ this.alive = false; this.off.abort(); this.ro.disconnect(); this.io?.disconnect(); cancelAnimationFrame(this.fr); SFViz.hideTip(); if(cur === this) cur = null; }
    save(){ store.set('chart', this.P); }
    get pad(){ return Math.max(3, Math.round((this.v1 - this.v0 || 60) * .04)); }

    build(){
      this.root.innerHTML = `<div class="ckbar"><div class="segs sm" role="group" aria-label="Range">${Object.keys(RANGES).map(r => `<button class="seg" data-r="${r}">${r}</button>`).join('')}</div>
          <div class="segs sm" role="group" aria-label="Chart type"><button class="seg" data-type="candle" title="Candles: open, high, low, close">${ic('candles', 14)}</button><button class="seg" data-type="line" title="Line: closing prices">${ic('trend', 14)}</button></div>
          <button class="ckb" data-act="log" title="Log scale: equal percentage moves look equally tall">Log</button>
          <button class="ckb" data-act="anchor" title="Pick a bar to start a volume-weighted average price from">${ic('anchor', 12)} <span>Anchor VWAP</span></button>${Q('anchored_vwap')}
          <span class="spacer"></span><button class="ckb" data-act="reset" hidden>Reset view</button></div>
        <div class="ckbar ck2"><span class="ckg">${OV.map(([k, l]) => `<button class="ckb" data-ov="${k}">${COL[k] ? `<i style="background:${COL[k]}"></i>` : ''}${l}</button>`).join('')}</span>
          <span class="ckg">${PANES.map(([k, l]) => `<button class="ckb" data-pane="${k}">${l}</button>`).join('')}</span></div>
        <div class="ckread num"></div>
        <div class="ckbox"><canvas></canvas><canvas class="ckover" tabindex="0" role="img" aria-label="${esc(`Price chart for ${this.tk}. Drag to pan, scroll to zoom, plus and minus keys to zoom, zero to reset.`)}"></canvas></div>
        <div class="ckbar cklay"><span class="mutc">On the chart</span>${Object.entries(LAY).map(([k, [l, c, col]]) => `<button class="ckb" data-lay="${k}"><i class="b" style="background:${col}">${c}</i>${l} <b></b></button>`).join('')}</div>
        <div class="cknote mutc"></div>`;
      this.box = this.root.querySelector('.ckbox'); [this.cv, this.ov] = this.box.children; this.read = this.root.querySelector('.ckread');
      const cs = getComputedStyle(document.documentElement), v = n => cs.getPropertyValue(n).trim(); this.C = {up:v('--gain'), dn:v('--loss'), txt:v('--txt'), mut:v('--mut'), dim:v('--dim'), line:v('--line'), line2:v('--line2'), bg:v('--s1'), s2:v('--s2'), s3:v('--s3')};
      this.font = '11px ' + v('--f-ui');
      const sig = {signal:this.off.signal};
      this.root.addEventListener('click', e => this.click(e), sig);
      this.ov.addEventListener('pointerdown', e => this.down(e), sig); this.ov.addEventListener('pointermove', e => this.move(e), sig);
      for(const k of ['pointerup', 'pointercancel']) this.ov.addEventListener(k, () => { this.drag = null; this.ov.classList.remove('grab'); }, sig);
      this.ov.addEventListener('pointerleave', () => { if(!this.drag){ this.hover = null; SFViz.hideTip(); this.over(); } }, sig);
      this.ov.addEventListener('dblclick', () => { this.measure = null; this.setRange(this.P.range); }, sig);
      this.ov.addEventListener('wheel', e => this.wheel(e), {passive:false, ...sig});
      this.ov.addEventListener('keydown', e => { if(e.ctrlKey || e.metaKey || e.altKey) return; const k = e.key; if(k === '+' || k === '=') this.zoom(1, .7); else if(k === '-') this.zoom(1, 1.4); else if(k === '0') this.setRange(this.P.range); else return; e.preventDefault(); e.stopPropagation(); }, sig);
      document.fonts?.ready.then(() => { if(this.alive) this.draw(); });
      this.sync();
    }
    sync(){
      const on = (sel, f) => this.root.querySelectorAll(sel).forEach(b => { const y = !!f(b.dataset); b.classList.toggle('on', y); b.setAttribute('aria-pressed', String(y)); });
      on('[data-r]', d => d.r === this.P.range); on('[data-type]', d => d.type === this.P.type); on('[data-ov]', d => this.P.ov[d.ov]); on('[data-pane]', d => this.P.panes[d.pane]); on('[data-lay]', d => this.P.layers[d.lay]);
      on('[data-act=log]', () => this.P.log); on('[data-act=anchor]', () => this.pick || this.anchor != null);
      this.root.querySelector('[data-act=anchor] span').textContent = this.pick ? 'Click a bar…' : this.anchor != null ? `VWAP from ${dfmt(this.b.t[this.anchor], {month:'short', day:'numeric', year:'2-digit'})} ✕` : 'Anchor VWAP';
      this.root.querySelector('[data-act=reset]').hidden = !this.moved; this.ov.classList.toggle('pick', this.pick);
    }
    click(e){
      const b = e.target.closest('button'); if(!b || b.closest('.ckbox')) return; const d = b.dataset, P = this.P;
      if(d.r){ P.range = d.r; this.setRange(d.r); }
      else if(d.type) P.type = d.type; else if(d.ov) P.ov[d.ov] = P.ov[d.ov] ? 0 : 1; else if(d.pane) P.panes[d.pane] = P.panes[d.pane] ? 0 : 1; else if(d.lay) P.layers[d.lay] = P.layers[d.lay] ? 0 : 1;
      else if(d.act === 'log') P.log = !P.log;
      else if(d.act === 'reset'){ this.setRange(P.range); return; }
      else if(d.act === 'anchor'){ if(this.anchor != null) this.setAnchor(null); else this.pick = !this.pick; }
      else return;
      this.save(); this.sync(); d.pane ? this.resize() : this.draw();
    }
    setAnchor(i){ this.anchor = i; this.pick = false; const a = {...(store.get('chartAnchors', {}) || {})}; delete a[this.tk]; if(i != null) a[this.tk] = this.b.t[i];
      store.set('chartAnchors', Object.fromEntries(Object.entries(a).slice(-60))); this.sync(); this.draw(); }
    setRange(r, quiet){ const span = Math.min(this.n, RANGES[r]), pad = Math.max(3, Math.round(span * .04)); this.v0 = this.n - span; this.v1 = this.n + pad; this.moved = false; if(!quiet){ this.sync(); this.draw(); } }
    setView(v){ [this.v0, this.v1] = v; this.moved = true; this.root.querySelector('[data-act=reset]').hidden = false; this.schedule(); }
    zoom(f, k){ this.setView(zoomView([this.v0, this.v1], f, k, this.n, this.pad)); }
    schedule(){ if(!this.fr) this.fr = requestAnimationFrame(() => { this.fr = 0; if(this.alive) this.draw(); }); }

    // ---- input
    pos(e){ const r = this.ov.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }
    idx(x){ return clamp(Math.floor(this.v0 + x / this.iw * (this.v1 - this.v0)), 0, this.n - 1); }
    down(e){
      if(e.button) return; const [x, y] = this.pos(e);
      if(this.pick){ this.setAnchor(this.idx(x)); return; }
      if(x > this.iw) return;
      this.ov.setPointerCapture(e.pointerId);
      if(e.shiftKey && y < this.ph){ const i = this.idx(x); this.measure = {a:i, b:i}; this.drag = {m:true}; }
      else { this.measure = null; this.drag = {x, v:[this.v0, this.v1]}; this.ov.classList.add('grab'); }
      this.over();
    }
    move(e){
      const [x, y] = this.pos(e); this.hover = [x, y];
      if(this.drag?.m){ this.measure.b = this.idx(x); this.over(); return; }
      if(this.drag){ if(Math.abs(x - this.drag.x) > 2 || this.drag.go){ this.drag.go = true; const span = this.drag.v[1] - this.drag.v[0]; this.setView(panView(this.drag.v, (this.drag.x - x) / this.iw * span, this.n, this.pad)); } return; }
      const near = this.hit.filter(h => Math.abs(h.x - x) <= h.r && Math.abs(h.y - y) <= h.r).sort((a, b) => Math.hypot(a.x - x, a.y - y) - Math.hypot(b.x - x, b.y - y))[0];
      const ln = !near && this.lineHits.find(h => Math.abs(h.y - y) <= 4 && y < this.ph);
      this.ov.style.cursor = near || ln ? 'help' : '';
      if(near) SFViz.tip(near.ev.slice(0, 8).map(v => this.evHtml(v)).join('<hr class="ckhr">') + (near.ev.length > 8 ? `<div class="mutc">and ${near.ev.length - 8} more. Zoom in to separate them.</div>` : ''), e);
      else if(ln) SFViz.tip(ln.html, e); else SFViz.hideTip();
      this.over();
    }
    evHtml(v){ return `<div class="mutc">${esc(dfmt(v.d))}</div><b>${esc(v.title)}</b>${v.text ? `<div>${esc(v.text).replace(/\n/g, '<br>')}</div>` : ''}`; }
    wheel(e){
      if(e.ctrlKey) return;
      // a page scroll that happens to pass over the chart keeps scrolling the page
      const now = Date.now(); if(now - (L.scrolled || 0) < 250 && now - (this.zoomed || 0) > 250) return;
      const [x] = this.pos(e), full = this.n + this.pad;
      if(Math.abs(e.deltaX) > Math.abs(e.deltaY)){ e.preventDefault(); this.setView(panView([this.v0, this.v1], e.deltaX / this.iw * (this.v1 - this.v0), this.n, this.pad)); return; }
      if(e.deltaY > 0 && this.v1 - this.v0 >= full - 1 && now - (this.zoomed || 0) > 250) return;     // nothing left to zoom out to
      e.preventDefault(); this.zoomed = now; const unit = e.deltaMode ? 16 : 1; this.zoom(clamp(x / this.iw, 0, 1), Math.exp(clamp(e.deltaY * unit, -150, 150) * .0016));
    }

    // ---- drawing
    resize(){
      const W = this.box.clientWidth; if(!W) return; this.W = W; const wide = drawer().classList.contains('wide');
      this.sh = 20; this.pn = PANES.filter(([k]) => this.P.panes[k]).map(([k]) => k); this.lh = wide ? 96 : 82; this.ph = wide ? this.wideHeight() : 290;
      this.H = this.ph + this.sh + this.pn.length * this.lh + 20; const r = this.dpr = Math.min(3, window.devicePixelRatio || 1);
      for(const c of [this.cv, this.ov]){ c.width = Math.round(W * r); c.height = Math.round(this.H * r); c.style.width = W + 'px'; c.style.height = this.H + 'px'; }
      this.box.style.height = this.H + 'px'; this.draw();
    }
    // in the wide layout the chart grows to match the panels beside it
    wideHeight(){ const sec = this.root.parentElement, side = [...sec.parentElement.children].filter(x => x !== sec).reduce((h, x) => h + x.offsetHeight + 22, 0);
      const rest = sec.offsetHeight - this.box.offsetHeight + this.sh + this.pn.length * this.lh + 20; return clamp(side - rest, 400, Math.max(440, Math.min(680, innerHeight - 400))); }
    ctx(c){ const g = c.getContext('2d'); g.setTransform(this.dpr, 0, 0, this.dpr, 0, 0); g.clearRect(0, 0, this.W, this.H); g.font = this.font; g.textBaseline = 'middle'; return g; }
    X(i){ return (i + .5 - this.v0) / (this.v1 - this.v0) * this.iw; }
    draw(){
      if(!this.alive || !this.W) return;
      const g = this.g = this.ctx(this.cv), {b, C, P} = this, I = this.d.ind; this.hit = []; this.lineHits = [];
      const a = this.a = clamp(Math.floor(this.v0), 0, this.n - 1), z = this.z = clamp(Math.ceil(this.v1) - 1, a, this.n - 1);
      let lo = Infinity, hi = -Infinity; for(let i = a; i <= z; i++){ lo = Math.min(lo, P.type === 'line' ? b.c[i] : b.l[i]); hi = Math.max(hi, P.type === 'line' ? b.c[i] : b.h[i]); }
      const reach = (hi - lo) * .22 || hi * .02;
      const inc = v => { if(v != null && v > lo0 - reach && v < hi0 + reach){ lo = Math.min(lo, v); hi = Math.max(hi, v); } }, lo0 = lo, hi0 = hi;
      if(P.ov.bb) for(let i = a; i <= z; i++){ inc(I.bb_lo[i]); inc(I.bb_hi[i]); }
      const lines = this.lines.filter(l => P.layers[l.layer]); lines.forEach(l => inc(l.price));
      const f = P.log ? Math.log : x => x, un = P.log ? Math.exp : x => x, padY = (f(hi) - f(lo)) * .06 || (P.log ? .02 : hi * .02);
      hi = un(f(hi) + padY); lo = Math.max(lo * .5, un(f(lo) - padY * (P.ov.vol ? 2.6 : 1)));     // room under the candles for volume
      const fl = f(lo), fh = f(hi), T = 8, ph = this.ph; this.lo = lo; this.hi = hi;
      const Y = this.Y = v => T + (1 - (f(v) - fl) / (fh - fl)) * (ph - T - 4);
      this.inv = y => { const u = fl + (1 - (y - T) / (ph - T - 4)) * (fh - fl); return un(u); };
      const yt = ticks(lo, hi, ph / 52); g.font = this.font;
      this.iw = this.W - Math.max(46, Math.max(...yt.map(t => g.measureText(px(t)).width)) + 14);
      const iw = this.iw, bw = iw / (this.v1 - this.v0), X = i => this.X(i);
      const text = (s, x, y, col, al = 'left') => { g.fillStyle = col; g.textAlign = al; g.fillText(s, x, y); };
      const seg = (x1, y1, x2, y2, col, w = 1, dash) => { g.strokeStyle = col; g.lineWidth = w; g.setLineDash(dash || []); g.beginPath(); g.moveTo(x1, y1); g.lineTo(x2, y2); g.stroke(); g.setLineDash([]); };
      const curve = (xs, y, col, w = 1.5, dash) => { g.strokeStyle = col; g.lineWidth = w; g.lineJoin = 'round'; g.setLineDash(dash || []); g.beginPath(); let pen = false; for(let i = Math.max(0, a - 1); i <= Math.min(this.n - 1, z + 1); i++){ const v = xs[i]; if(v == null){ pen = false; continue; } pen ? g.lineTo(X(i), y(v)) : g.moveTo(X(i), y(v)); pen = true; } g.stroke(); g.setLineDash([]); };
      for(const t of yt){ const y = Y(t); if(y < 4 || y > ph - 2) continue; seg(0, y, iw, y, C.line); if(Math.abs(y - Y(b.c[this.n - 1])) > 14) text(px(t), iw + 8, y, C.mut); }
      const base = this.H - 20; for(const [i, s] of this.dates(a, z, bw)){ const x = X(i); seg(x, 0, x, base, C.line); const w = g.measureText(s).width; text(s, clamp(x, w / 2, iw - w / 2), this.H - 9, C.mut, 'center'); }

      g.save(); g.beginPath(); g.rect(0, 0, iw, ph); g.clip();
      const levels = P.ov.lev ? (this.d.levels.items || []) : [];
      for(const l of levels){ if(l.price < lo || l.price > hi) continue; const y = Y(l.price), col = l.kind === 'support' ? C.up : C.dn, y1 = Y(l.hi), y2 = Y(l.lo), hot = this.focus === l;
        g.globalAlpha = hot ? .3 : .1; g.fillStyle = col; g.fillRect(0, y1 - 1, iw, Math.max(2, y2 - y1 + 2)); g.globalAlpha = hot ? 1 : .55; seg(0, y, iw, y, col, 1, [2, 4]); g.globalAlpha = 1;
        this.lineHits.push({y, html:`<b>${l.kind === 'support' ? 'Support' : 'Resistance'} around ${money(l.price)}</b><div>${l.touches} turning points between ${money(l.lo)} and ${money(l.hi)}, last on ${esc(dfmt(l.last))}. ${Math.abs(l.dist_pct).toFixed(1)}% ${l.dist_pct > 0 ? 'above' : 'below'} the price.</div>`}); }
      if(P.ov.vol){ let mv = 0; for(let i = a; i <= z; i++) mv = Math.max(mv, b.v[i]); if(mv){ g.globalAlpha = .28; for(let i = a; i <= z; i++){ const h = b.v[i] / mv * ph * .17; g.fillStyle = b.c[i] >= b.o[i] ? C.up : C.dn; g.fillRect(X(i) - Math.max(.5, bw * .36), ph - h, Math.max(1, bw * .72), h); } g.globalAlpha = 1; } }
      if(P.ov.bb){ g.fillStyle = COL.bb; g.globalAlpha = .07; g.beginPath(); let st = false; for(let i = a; i <= z; i++) if(I.bb_hi[i] != null){ st ? g.lineTo(X(i), Y(I.bb_hi[i])) : g.moveTo(X(i), Y(I.bb_hi[i])); st = true; } for(let i = z; i >= a; i--) if(I.bb_lo[i] != null) g.lineTo(X(i), Y(Math.max(I.bb_lo[i], lo * .5))); g.fill(); g.globalAlpha = .7; const yb = v => Y(Math.max(v, lo * .5)); curve(I.bb_hi, yb, COL.bb, 1); curve(I.bb_lo, yb, COL.bb, 1); g.globalAlpha = 1; }
      if(P.type === 'line') curve(b.c, Y, C.txt, 2);
      else { const w = Math.max(1, Math.min(bw * .7, 14)); for(let i = a; i <= z; i++){ const x = X(i), col = b.c[i] >= b.o[i] ? C.up : C.dn, t = Y(Math.max(b.o[i], b.c[i])), u = Y(Math.min(b.o[i], b.c[i])); seg(x, Y(b.h[i]), x, Y(b.l[i]), col, bw < 2 ? .8 : 1); if(bw >= 2){ g.fillStyle = col; g.fillRect(x - w / 2, t, w, Math.max(1, u - t)); } } }
      for(const k of ['sma20', 'sma50', 'sma200', 'ema21']) if(P.ov[k]) curve(I[k], Y, COL[k], 1.5);
      if(this.anchor != null){ this.vw = this.vw?.k === this.anchor ? this.vw : {k:this.anchor, v:vwap(b, this.anchor)}; curve(this.vw.v, Y, COL.avwap, 1.6, [6, 3]); if(this.anchor >= a && this.anchor <= z){ const x = X(this.anchor), y = Y((b.h[this.anchor] + b.l[this.anchor] + b.c[this.anchor]) / 3); g.fillStyle = COL.avwap; g.beginPath(); g.arc(x, y, 3.5, 0, 7); g.fill(); } }

      // your price lines: labelled on the left; ones outside the visible prices become an arrow at the edge
      const tags = []; for(const l of lines){ const out = l.price > hi ? 1 : l.price < lo ? -1 : 0, y = out > 0 ? 12 : out < 0 ? ph - 10 : Y(l.price), col = LINE[l.kind] || C.txt; if(!out) seg(0, y, iw, y, col, 1.2, l.kind === 'cost' ? [] : [7, 4]);
        tags.push({y, col, s:`${out > 0 ? '▲ ' : out < 0 ? '▼ ' : ''}${l.label} ${px(l.price)}`, l}); }
      tags.sort((p, q) => p.y - q.y); for(let i = 1; i < tags.length; i++) tags[i].y = Math.max(tags[i].y, tags[i - 1].y + 16);
      for(let i = tags.length - 1, m = ph - 9; i >= 0; i--){ tags[i].y = Math.min(tags[i].y, m); m = tags[i].y - 16; }
      for(const t of tags){ const w = g.measureText(t.s).width + 12; g.fillStyle = C.bg; g.globalAlpha = .88; g.beginPath(); g.roundRect(4, t.y - 8, w, 16, 4); g.fill(); g.globalAlpha = 1; g.strokeStyle = t.col; g.lineWidth = 1; g.stroke(); text(t.s, 10, t.y + .5, t.col);
        const pc = (t.l.price / b.c[this.n - 1] - 1) * 100; this.lineHits.unshift({y:t.y, html:`<b>${esc(t.l.label)} ${money(t.l.price)}</b><div>${esc(t.l.text)}. ${Math.abs(pc).toFixed(1)}% ${pc >= 0 ? 'above' : 'below'} the last price.</div>`}); }
      this.markers(g, X, Y, a, z);
      g.restore();

      // last price
      const last = b.c[this.n - 1]; if(last >= lo && last <= hi){ const y = Y(last), col = last >= (b.c[this.n - 2] ?? last) ? C.up : C.dn; g.globalAlpha = .6; seg(0, y, iw, y, col, 1, [1, 3]); g.globalAlpha = 1; g.fillStyle = col; g.beginPath(); g.roundRect(iw + 2, y - 8, this.W - iw - 3, 16, 3); g.fill(); text(px(last), iw + 8, y + .5, C.bg); }

      this.pn.forEach((k, j) => { const y0 = ph + this.sh + j * this.lh, h = this.lh - 8; g.fillStyle = C.line2; g.fillRect(0, y0, this.W, 1); g.save(); g.beginPath(); g.rect(0, y0, this.W, this.lh); g.clip(); this.pane(g, k, y0 + 20, h - 18, a, z, X, seg, text, curve, bw); g.restore(); });
      this.over();
    }
    dates(a, z, bw){
      const t = this.b.t, out = [], few = z - a <= 45, many = z - a > 420; let lastX = -99;
      for(let i = Math.max(1, a); i <= z; i++){
        const x = t[i], p = t[i - 1], nm = x.slice(0, 7) !== p.slice(0, 7); let s = null;
        if(few){ if(DAY(x).getDay() < DAY(p).getDay()) s = dfmt(x, {month:'short', day:'numeric'}); }
        else if(nm){ const m = +x.slice(5, 7), yr = x.slice(0, 4) !== p.slice(0, 4); if(yr) s = x.slice(0, 4); else if(!many || m % (z - a > 800 ? 6 : 3) === 1) s = dfmt(x, {month:'short'}); }
        if(!s) continue; const xx = this.X(i); if(xx - lastX < 52){ if(!/^\d{4}$/.test(s) || !out.length) continue; out.pop(); } out.push([i, s]); lastX = xx; }
      return out;
    }
    pane(g, k, y0, h, a, z, X, seg, text, curve, bw){
      const I = this.d.ind, C = this.C, iw = this.iw; let lo, hi; const Y = v => y0 + (1 - (v - lo) / ((hi - lo) || 1)) * h;
      const axis = v => { seg(0, Y(v), iw, Y(v), C.line2, 1, [2, 4]); text(String(+v.toFixed(2)), iw + 8, Y(v), C.mut); };
      const range = (...ks) => { lo = Infinity; hi = -Infinity; for(const xs of ks) for(let i = a; i <= z; i++) if(xs[i] != null){ lo = Math.min(lo, xs[i]); hi = Math.max(hi, xs[i]); } if(lo === Infinity){ text('Not enough history in view', 4, y0 + h / 2, C.mut); return false; } const p = (hi - lo) * .08 || 1; lo -= p; hi += p; return true; };
      if(k === 'rsi'){ lo = 0; hi = 100; g.fillStyle = COL.rsi; g.globalAlpha = .08; g.fillRect(0, Y(70), iw, Y(30) - Y(70)); g.globalAlpha = 1; [30, 70].forEach(axis); curve(I.rsi, Y, COL.rsi); }
      else if(k === 'macd'){ if(!range(I.macd, I.macd_sig, I.macd_hist)) return; axis(0); for(let i = a; i <= z; i++){ const v = I.macd_hist[i]; if(v == null) continue; g.fillStyle = v >= 0 ? C.up : C.dn; g.globalAlpha = .45; const y = Y(v), o = Y(0); g.fillRect(X(i) - Math.max(.5, bw * .33), Math.min(y, o), Math.max(1, bw * .66), Math.max(1, Math.abs(y - o))); } g.globalAlpha = 1; curve(I.macd, Y, COL.macd); curve(I.macd_sig, Y, COL.sig); }
      else { let b0 = null; for(let i = a; i <= z; i++) if(I.rs[i] != null){ b0 = I.rs[i]; break; } this.rs0 = b0; const xs = this.rsx = I.rs.map(v => v == null || !b0 ? null : (v / b0 - 1) * 100);
        if(this.tk === 'SPY'){ text('This is the benchmark, so there is nothing to compare it with.', 4, y0 + h / 2, C.mut); return; } if(!b0){ text('No S&P 500 history to compare with right now.', 4, y0 + h / 2, C.mut); return; } if(!range(xs, [])) return; lo = Math.min(lo, 0); hi = Math.max(hi, 0); axis(0); curve(xs, Y, COL.rs); }
    }
    // fills triangles at their price; everything else is a badge in the strip under the candles
    markers(g, X, Y, a, z){
      const C = this.C, strip = [], xs = v => X(v.i);
      for(const v of this.ev){ if(!this.P.layers[v.layer] || v.i == null || xs(v) < 0 || xs(v) > this.iw) continue;
        if((v.kind === 'buy' || v.kind === 'sell') && v.price && v.price >= this.lo && v.price <= this.hi){ const x = xs(v), y = Y(v.price), s = v.kind === 'buy' ? 1 : -1; g.fillStyle = v.kind === 'buy' ? C.up : C.dn; g.strokeStyle = C.bg; g.lineWidth = 1.5; g.beginPath(); g.moveTo(x, y); g.lineTo(x - 6, y + 10 * s); g.lineTo(x + 6, y + 10 * s); g.closePath(); g.fill(); g.stroke(); this.hit.push({x, y:y + 5 * s, r:9, ev:[v]}); }
        else strip.push(v); }
      const y = this.ph + this.sh / 2, groups = []; for(const v of strip.sort((p, q) => p.i - q.i)){ const x = xs(v), G = groups.at(-1); if(G && x - G.x < 17) G.ev.push(v); else groups.push({x, y, r:9, ev:[v]}); }
      g.restore(); g.save();
      for(const G of groups){ const same = new Set(G.ev.map(v => v.layer)).size === 1, v = G.ev[0], many = G.ev.length > 1; g.fillStyle = same ? LAY[v.layer][2] : C.txt; g.beginPath(); g.roundRect(clamp(G.x - 7.5, 0, this.iw - 15), y - 7.5, 15, 15, many ? 7.5 : 4); g.fill(); g.fillStyle = C.bg; g.textAlign = 'center'; g.font = '700 ' + this.font; g.fillText(many ? Math.min(99, G.ev.length) : v.kind === 'sell' ? 'S' : v.kind === 'congress' ? 'C' : LAY[v.layer][1], clamp(G.x, 7.5, this.iw - 7.5), y + .5); g.font = this.font; }
      this.hit.push(...groups);
    }
    // crosshair, readouts and the measuring tape live on their own canvas so moving the mouse never redraws the chart
    over(){
      if(!this.alive || !this.W) return;
      const g = this.ctx(this.ov), {C, b, P} = this, I = this.d.ind, h = this.hover, inside = h && h[0] <= this.iw, i = inside ? this.idx(h[0]) : this.n - 1;
      if(inside){ const x = this.X(i); g.strokeStyle = C.dim; g.lineWidth = 1; g.setLineDash([3, 3]); g.beginPath(); g.moveTo(x, 0); g.lineTo(x, this.H - 20); if(h[1] < this.ph){ g.moveTo(0, h[1]); g.lineTo(this.iw, h[1]); } g.stroke(); g.setLineDash([]);
        const tag = (s, cx, cy, al) => { const w = g.measureText(s).width + 12, x0 = al ? this.iw + 2 : clamp(cx - w / 2, 0, this.iw - w); g.fillStyle = C.s3; g.beginPath(); g.roundRect(x0, cy - 8, al ? Math.max(w, this.W - this.iw - 3) : w, 16, 3); g.fill(); g.fillStyle = C.txt; g.textAlign = 'left'; g.fillText(s, x0 + 6, cy + .5); };
        if(h[1] < this.ph) tag(px(this.inv(h[1])), 0, h[1], true); tag(dfmt(b.t[i], {weekday:'short', month:'short', day:'numeric', year:'2-digit'}), x, this.H - 9);
      }
      const lab = (y, parts) => { let x = 4; g.textAlign = 'left'; for(const [s, c] of parts){ g.fillStyle = c; g.fillText(s, x, y); x += g.measureText(s).width + 8; } }, v2 = v => v == null ? '—' : v.toFixed(2);
      this.pn.forEach((k, j) => { const y = this.ph + this.sh + j * this.lh + 11;
        if(k === 'rsi') lab(y, [['RSI 14', C.mut], [I.rsi[i] == null ? '—' : I.rsi[i].toFixed(1), COL.rsi]]);
        else if(k === 'macd') lab(y, [['MACD 12, 26, 9', C.mut], [v2(I.macd[i]), COL.macd], [v2(I.macd_sig[i]), COL.sig], [v2(I.macd_hist[i]), I.macd_hist[i] >= 0 ? C.up : C.dn]]);
        else lab(y, [[`Ahead of SPY since ${dfmt(b.t[this.a], {month:'short', day:'numeric', year:'2-digit'})}`, C.mut], [this.rsx?.[i] == null || this.tk === 'SPY' ? '—' : pct1(this.rsx[i]), COL.rs]]); });
      const m = this.measure; if(m && m.a !== m.b){ const p = b.c[m.a], q = b.c[m.b], x1 = this.X(m.a), x2 = this.X(m.b), y1 = this.Y(p), y2 = this.Y(q), up = q >= p, col = up ? C.up : C.dn; g.fillStyle = col; g.globalAlpha = .13; g.fillRect(Math.min(x1, x2), Math.min(y1, y2), Math.abs(x2 - x1), Math.abs(y2 - y1)); g.globalAlpha = 1; g.strokeStyle = col; g.lineWidth = 1.5; g.beginPath(); g.moveTo(x1, y1); g.lineTo(x2, y2); g.stroke();
        const s = `${pct1((q / p - 1) * 100)}  ·  ${px(Math.abs(q - p))}  ·  ${Math.abs(m.b - m.a)} trading days`, w = g.measureText(s).width + 16, x0 = clamp((x1 + x2) / 2 - w / 2, 2, this.iw - w - 2), y0 = clamp(Math.min(y1, y2) - 16, 12, this.ph - 12); g.fillStyle = C.s3; g.beginPath(); g.roundRect(x0, y0 - 10, w, 20, 5); g.fill(); g.fillStyle = C.txt; g.textAlign = 'left'; g.fillText(s, x0 + 8, y0 + .5); }
      const prev = b.c[i - 1], ch = prev ? (b.c[i] / prev - 1) * 100 : null, kv = (k, v) => `<span><i>${k}</i>${v}</span>`, ov = (k, l) => P.ov[k] && I[k][i] != null ? `<span style="color:${COL[k]}">${l} ${px(I[k][i])}</span>` : '';
      this.read.innerHTML = `<span class="mutc">${esc(dfmt(b.t[i]))}</span>${kv('O', px(b.o[i]))}${kv('H', px(b.h[i]))}${kv('L', px(b.l[i]))}${kv('C', px(b.c[i]))}<span class="${cls(ch)}">${pct(ch)}</span>${kv('Vol', big(b.v[i]))}${ov('sma20', '20d')}${ov('sma50', '50d')}${ov('sma200', '200d')}${ov('ema21', 'EMA')}${P.ov.bb && I.bb_lo[i] != null ? `<span style="color:${COL.bb}">BB ${px(I.bb_lo[i])} to ${px(I.bb_hi[i])}</span>` : ''}${this.anchor != null && this.vw?.v[i] != null ? `<span>VWAP ${px(this.vw.v[i])}</span>` : ''}`;
    }

    // ---- your data
    setLayers(d){
      const t = this.b.t, last = t[this.n - 1]; this.lines = d.lines || [];
      // ones older than the chart have nowhere honest to sit
      this.ev = (d.events || []).filter(v => v.d >= t[0]).map(v => ({...v, i:barAt(t, v.d)}));
      const nx = d.next_earnings, notes = [];
      if(nx){ let k = 0; for(const x = DAY(last), end = DAY(nx.d); x < end; ){ x.setDate(x.getDate() + 1); if(x.getDay() % 6) k++; }
        const days = Math.round((DAY(nx.d) - new Date().setHours(12, 0, 0, 0)) / 864e5), w = {BMO:' before the open', AMC:' after the close'}[nx.when] || '', im = nx.implied ? ` Options priced a move of about ±${Number(nx.implied).toFixed(1)}%.` : '';
        this.ev.push({d:nx.d, i:this.n - 1 + k, layer:'earnings', kind:'earnings', title:'Next earnings report', text:`Expected${w}.${im}`});
        notes.push(`Next earnings ${esc(dfmt(nx.d, {month:'short', day:'numeric'}))}${w}, ${days <= 0 ? 'today' : days === 1 ? 'tomorrow' : `in ${days} days`}.`); }
      const cnt = {}; for(const x of [...this.ev, ...this.lines]) cnt[x.layer] = (cnt[x.layer] || 0) + 1;
      this.root.querySelectorAll('[data-lay]').forEach(b => { const n = cnt[b.dataset.lay] || 0; b.querySelector('b').textContent = n || ''; b.classList.toggle('none', !n); b.title = n ? `${n} on this chart` : (d.notes || {})[b.dataset.lay] || 'Nothing recorded for this ticker yet'; });
      if(this.d.demo) notes.push('Demo prices are made up.');
      notes.push('Drag to pan, scroll to zoom, Shift-drag to measure, double-click to reset.');
      this.root.querySelector('.cknote').innerHTML = notes.join(' '); this.draw();
    }
  }

  // =============================================================== panels ===
  const TERM = {trend:'moving_average', momentum:'rsi', volatility:'atr', rs:'rs_line', range:'range_52w'};
  const tone = t => ({pos:'pos', neg:'neg', amb:'amb'}[t] || '');
  function readHtml(r){
    if(!r.rows.length) return `<div class="mutc">${esc(r.reason || 'Not enough history yet.')}</div>`;
    return r.rows.map(x => `<div class="ckr"><div class="ckrh">${T(TERM[x.id], esc(x.label))}<span class="chip ${tone(x.tone)}">${esc(x.state)}</span><span class="spacer"></span><span class="mutc num">${esc(x.value)}</span></div>
      <div>${esc(x.text)}</div>${x.change ? `<div class="mutc">${esc(x.change)}</div>` : ''}</div>`).join('') + `<div class="mutc ckfine">Describes prices up to ${esc(dfmt(r.as_of))}. Not a buy or sell call.</div>`;
  }
  function levelsHtml(l, last){
    if(!l.items.length) return `<div class="mutc">${esc(l.reason || 'No clear levels.')}</div>`;
    const row = (x, i) => `<tr data-lev="${i}"><td class="${x.kind === 'support' ? 'pos' : 'neg'}">${x.kind === 'support' ? 'Support' : 'Resist.'}</td><td class="num"><b>${money(x.price)}</b></td><td class="num">${pct1(x.dist_pct)}</td><td class="num" title="${x.highs} highs, ${x.lows} lows">${x.touches}</td><td class="mutc">${esc(dfmt(x.last, {month:'short', year:'2-digit'}))}</td><td class="num mutc">${x.crossed}</td></tr>`;
    let done = false; const now = `<tr class="cknow"><td>Price</td><td class="num"><b>${money(last)}</b></td><td colspan="4"></td></tr>`;
    return `<table class="tight cklev"><thead><tr><th>Level</th><th>Around</th><th>Away</th><th title="Turning points inside the zone">Turns</th><th>Last</th><th title="How often the close has gone through it since the first turn">Crossed</th></tr></thead><tbody>
      ${l.items.map((x, i) => { const pre = !done && x.kind === 'support' ? (done = true, now) : ''; return pre + row(x, i); }).join('')}${done ? '' : now}</tbody></table>
      <div class="mutc ckfine">Prices where a ${l.span}-day swing high or low has formed at least twice in the last ${l.bars >= 500 ? 'two years' : l.bars + ' trading days'}, grouped into zones ${l.zone_pct}% wide. They describe where it turned before. A level that has been crossed often has not held often.</div>`;
  }

  function historyHtml(s){
    return `<div class="ckh"><div class="ckc"><div class="ckch">${T('seasonality', 'By calendar month')}<span class="mutc">average return, ${s.seasonality.years.length} years</span></div><div data-h="sea"></div><div data-h="grid"></div><div class="mutc ckfine" data-h="seanote"></div></div>
      <div class="ckc"><div class="ckch">${T('move_zscore', 'How unusual is this move?')}<span class="spacer"></span><span class="segs sm">${s.moves.map(m => `<button class="seg" data-mv="${m.n}">${m.n}d</button>`).join('')}</span></div><div data-h="mvtxt"></div><div data-h="mv"></div></div>
      <div class="ckc"><div class="ckch">${T('vol_cone', 'Volatility now vs its own past')}<span class="mutc">annualised</span></div><div data-h="cone"></div></div>
      <div class="ckc"><div class="ckch">${T('price_gap', 'Biggest overnight gaps')}<span class="mutc">of ${Number(s.gap_n).toLocaleString()} opens</span></div><div data-h="gaps"></div></div>
      <div class="ckc"><div class="ckch">${T('max_drawdown', 'Worst falls and recoveries')}<span class="mutc">closing prices</span></div><div data-h="dd"></div></div></div>
      <div class="mutc ckfine">From ${esc(dfmt(s.from))} to ${esc(dfmt(s.to))} (${Number(s.bars).toLocaleString()} trading days, ${s.years} years). Price only, without dividends. ${s.demo ? 'Demo history is made up. ' : ''}The past is not a forecast.</div>`;
  }
  const dur = n => n == null ? '' : n < 60 ? n + 'd' : n < 730 ? Math.round(n / 30.4) + 'mo' : (n / 365).toFixed(1) + 'y';
  function fillHistory(root, s){
    const h = k => root.querySelector(`[data-h="${k}"]`), S = s.seasonality, M = S.months, now = S.current;
    const tip = m => `<b>${m.name}</b>${m.n ? `<div>Average ${pct1(m.avg)}, median ${pct1(m.median)}</div><div>Up in ${m.up} of ${m.n}</div><div>Best ${pct1(m.best)}, worst ${pct1(m.worst)}</div>` : '<div>No full month yet</div>'}`;
    SFViz.cols(h('sea'), {height:170, fmt:v => (+v.toFixed(1)) + '%', label:'Average return by month', items:M.map(m => ({label:m.name, value:m.avg ?? 0, tip:tip(m)}))});
    h('grid').innerHTML = `<table class="cksea"><thead><tr><th></th>${M.map(m => `<th>${m.name[0]}</th>`).join('')}</tr></thead><tbody>
      <tr><th>Up</th>${M.map(m => `<td>${m.n ? `${m.up}/${m.n}` : ''}</td>`).join('')}</tr>${S.years.map(y => `<tr><th>${y}</th>${M.map(m => { const v = m.by_year[y]; return v == null ? '<td></td>' : `<td style="background:color-mix(in srgb,var(${v < 0 ? '--loss' : '--gain'}) ${Math.round(clamp(Math.abs(v) / 20, 0, 1) * 55)}%,var(--s2))" title="${m.name} ${y}: ${pct1(v)}">${Math.round(v)}</td>`; }).join('')}</tr>`).join('')}</tbody></table>`;
    h('seanote').textContent = `Each month has only ${Math.max(0, ...M.map(m => m.n))} or fewer examples, so most of this is chance.` + (now ? ` ${M[now.month - 1].name} so far: ${pct1(now.ret)} (not counted).` : '');

    const mv = n => { const m = s.moves.find(x => x.n === n); root.querySelectorAll('[data-mv]').forEach(b => b.classList.toggle('on', +b.dataset.mv === n));
      if(!m.ok){ h('mvtxt').innerHTML = `<div class="mutc">Not enough history: ${m.independent} separate ${n}-day stretches, and it takes 10.</div>`; h('mv').innerHTML = ''; return; }
      const rare = m.as_big < 5 ? 'Rare for this stock' : m.as_big < 20 ? 'Bigger than usual' : 'Ordinary for this stock';
      h('mvtxt').innerHTML = `<div class="ckbig"><b class="${cls(m.now)}">${pct1(m.now)}</b><span>${rare}. Moves this big in either direction happened in <b>${m.as_big}%</b> of past ${n}-day stretches.</span></div><div class="mutc ckfine">${m.z != null ? `${sgn(m.z, 1)} standard deviations from its average. ` : ''}Nine in ten landed between ${pct1(m.p5)} and ${pct1(m.p95)}. ${n > 1 ? `${m.samples.toLocaleString()} overlapping stretches, only about ${m.independent} independent.` : `${m.samples.toLocaleString()} days.`}</div>`;
      SFViz.cols(h('mv'), {height:140, label:`Distribution of ${n}-day moves`, fmt:v => String(Math.round(v)), items:m.hist.map((b, i) => ({label:+b.lo.toFixed(1) + '%', value:b.n, color:i === m.bin ? 'var(--gold)' : SFViz.PAL[0], tip:`${pct1(b.lo)} to ${pct1(b.hi)}<div><b>${b.n}</b> times</div>${i === m.bin ? '<div>The current move is here</div>' : ''}`}))}); };
    root.querySelectorAll('[data-mv]').forEach(b => b.onclick = () => { store.set('chartMove', +b.dataset.mv); mv(+b.dataset.mv); });
    const want = store.get('chartMove', 5); mv(s.moves.some(m => m.n === want) ? want : 5);

    const ok = s.cone.filter(c => c.pct != null), top = Math.max(1, ...ok.map(c => Math.max(c.max, c.now))), p = v => clamp(v / top * 100, 0, 100);
    h('cone').innerHTML = (ok.length ? s.cone.map(c => c.pct == null ? `<div class="ckv"><span>${c.n}d</span><span class="mutc" style="grid-column:2/-1">Not enough history</span></div>` : `<div class="ckv" title="Low ${c.min}%, middle half ${c.p25}% to ${c.p75}%, high ${c.max}%. About ${c.independent} independent stretches."><span>${c.n}d</span><span class="ckt"><i style="left:${p(c.min)}%;width:${p(c.max) - p(c.min)}%"></i><i class="q" style="left:${p(c.p25)}%;width:${p(c.p75) - p(c.p25)}%"></i><u style="left:${p(c.p50)}%"></u><em style="left:${p(c.now)}%"></em></span><b class="num">${Math.round(c.now)}%</b><span class="mutc num">higher than ${c.pct}%</span></div>`).join('') : '<div class="mutc">Not enough history yet.</div>')
      + '<div class="mutc ckfine">Dot: now. Thin bar: full range. Thick bar: middle half. Tick: median. Short windows swing more than long ones, so each row is compared only with itself.</div>';

    h('gaps').innerHTML = s.gaps.length ? `<table class="tight"><thead><tr><th>Date</th><th>Gap</th><th>By the close</th><th>Filled</th></tr></thead><tbody>${s.gaps.map(g => `<tr><td>${esc(dfmt(g.date, {month:'short', day:'numeric', year:'2-digit'}))}</td><td class="num ${cls(g.gap)}">${pct1(g.gap)}</td><td class="num ${cls(g.day)}">${pct1(g.day)}</td><td class="mutc">${g.fill_days == null ? `Not in ${g.open_days} days` : g.fill_days === 0 ? 'Same day' : `After ${g.fill_days} day${g.fill_days === 1 ? '' : 's'}`}</td></tr>`).join('')}</tbody></table><div class="mutc ckfine">Filled means it traded back to the previous close. Counted in trading days.</div>` : '<div class="mutc">No gaps to speak of.</div>';
    const D = s.drawdowns;
    h('dd').innerHTML = D.worst.length ? `<div class="ckbig"><b class="${D.now < 0 ? 'neg' : 'pos'}">${D.now < 0 ? pct1(D.now) : 'At its high'}</b><span>${D.now < 0 ? `below the closing high of ${esc(dfmt(D.peak))}` : 'highest close in this history'}. It spent ${D.time_under_10}% of the time at least 10% under a high.</span></div>
      <table class="tight"><thead><tr><th>Fall</th><th>From</th><th>Down for</th><th>Back up in</th></tr></thead><tbody>${D.worst.map(e => `<tr><td class="num neg">${pct1(e.depth)}</td><td>${esc(dfmt(e.peak, {month:'short', year:'2-digit'}))}</td><td class="num">${dur(e.down_days)}</td><td class="${e.recovered ? 'num' : 'amb'}">${e.recovered ? dur(e.up_days) : 'Not yet'}</td></tr>`).join('')}</tbody></table>${D.deep_n ? `<div class="mutc ckfine">Falls of 10% or more that recovered took ${dur(D.deep_median_days)} peak to peak at the median (${D.deep_n} of them). Any still open are left out, which flatters that number.</div>` : ''}` : '<div class="mutc">It has only gone up in this history.</div>';
  }

  // =============================================================== drawer ===
  SF.drawer.push(async (tk, d, body) => {
    cur?.destroy();
    const slot = body && body.querySelector('#dmChart'), hist = body && body.querySelector('#dmHistory'); if(!slot) return;
    const here = () => slot.isConnected && STATE.drawerTk === tk;
    slot.innerHTML = `<section class="dsec ck" data-title="Chart"><h4>Price chart</h4><div class="ckroot"><div class="ckwait"><span class="loader"></span></div></div></section>`;
    const root = slot.querySelector('.ckroot'), q = d.quote || {}, spark = q.spark || (d.signal || {}).spark;
    const fail = why => { root.innerHTML = `${spark && spark.length > 1 ? sparkline(spark) : ''}<div class="infobox" style="margin-top:8px">${esc(why)}</div>`; hist && hist.replaceChildren(); };
    let c; try{ c = await load('/api/chart/' + encodeURIComponent(tk), 60000); }catch(e){ if(here()) fail('The chart could not load: ' + e.message); return; }
    if(!here()) return;
    if(!c.bars){ fail(c.reason || 'No price history.'); return; }
    cur?.destroy(); const ch = cur = new Chart(tk, root, c);
    slot.insertAdjacentHTML('beforeend', `<section class="dsec ckread2" data-title="Technicals"><h4>Technical read</h4>${readHtml(c.read)}</section>
      <section class="dsec cklevs" data-title="Levels"><h4>${T('support_resistance', 'Support and resistance')}</h4>${levelsHtml(c.levels, c.bars.c.at(-1))}</section>`);
    slot.querySelectorAll('[data-lev]').forEach(r => { r.onmouseenter = () => { ch.focus = c.levels.items[+r.dataset.lev]; ch.draw(); }; r.onmouseleave = () => { ch.focus = null; ch.draw(); }; });

    ch.resize();
    if(hist){
      hist.innerHTML = `<section class="dsec" data-title="History"><h4>How it has behaved before</h4><div class="ckhist"><span class="loader sm"></span></div></section>`;
      const box = hist.querySelector('.ckhist'); let asked = false;
      const run = async () => { if(asked) return; asked = true; let s; try{ s = await load(`/api/chart/${encodeURIComponent(tk)}/stats`, 300000); }catch(e){ if(here()) box.innerHTML = `<div class="mutc">Could not load: ${esc(e.message)}</div>`; return; }
        if(!here() || !box.isConnected) return; if(!s.ok){ box.innerHTML = `<div class="mutc">${esc(s.reason)}</div>`; return; } box.innerHTML = historyHtml(s); fillHistory(box, s); };
      ch.io = new IntersectionObserver(es => { if(es.some(e => e.isIntersecting)){ ch.io.disconnect(); run(); } }, {root:drawer(), rootMargin:'500px'}); ch.io.observe(box);
    }
    let y; try{ y = await rawApi(`/api/chart/${encodeURIComponent(tk)}/layers`); }catch(e){ if(ch.alive) ch.root.querySelector('.cknote').textContent = 'Your trades and events could not load: ' + e.message; return; }
    if(ch.alive && here()) ch.setLayers(y);
    const tile = $('#dkEarn'); if(tile && here() && y.next_earnings) tile.textContent = DAY(y.next_earnings.d).toLocaleDateString();
  });
  SF.cmds.push({label:'Widen or shrink the open ticker', icon:'widen', hint:'action', run:() => { if(STATE.drawerTk && drawer().classList.contains('open')) L.toggleWide(); else toast('Open a ticker first'); }});

  SF.css(`
#djump{position:sticky;top:var(--dhh,60px);z-index:2;display:flex;align-items:center;gap:6px;padding:6px 14px 6px 22px;background:rgba(21,17,41,.96);backdrop-filter:blur(8px);border-bottom:1px solid var(--line)}
#djump[hidden]{display:none}.djs{display:flex;gap:2px;overflow-x:auto;scrollbar-width:none;flex:1;min-width:0;position:relative;mask-image:linear-gradient(90deg,#000 calc(100% - 28px),transparent)}.djs::-webkit-scrollbar{display:none}
.djs button{flex:none;border:0;background:transparent;color:var(--mut);font-size:12.5px;padding:4px 9px;border-radius:7px}.djs button:hover{background:var(--s2);color:var(--txt)}.djs button.on{background:var(--s3);color:var(--txt);box-shadow:inset 0 -2px 0 var(--sec,var(--cyan))}.djs button:last-child{margin-right:24px}
.djfold{flex:none;border:0;background:transparent;color:var(--mut);padding:4px 6px}.djfold:hover{color:var(--txt);background:var(--s2)}
.drawer .dsec{scroll-margin-top:var(--dtop,110px);min-width:0}.drawer details{scroll-margin-top:var(--dtop,110px)}.drawer #aiBox{scroll-margin-top:var(--dtop,110px)}
.drawer .dsec>h4{cursor:pointer}.dchev{border:0;background:transparent;padding:2px;margin:0 5px 0 -4px;color:var(--dim);vertical-align:-1px;line-height:0;border-radius:4px;transition:transform .15s}.dchev:hover{color:var(--txt);background:var(--s2)}.dchev[aria-expanded=true]{transform:rotate(90deg)}
.drawer .dsec.closed>:not(h4){display:none!important}.drawer .dsec.closed>h4{margin-bottom:0}
.dhead>:not(:first-child):empty{display:none}.drawer #aiBox:empty{display:none}.drawer.wide #aiBox{break-inside:avoid}.dkeys{margin-top:16px}
.drawer.wide .dhead{display:flex;flex-wrap:wrap;align-items:center;gap:9px 12px}.drawer.wide .dhead>*{margin:0!important}.drawer.wide .dhead>.dprice{flex:0 0 auto;margin-right:10px!important}.drawer.wide .dhead>.st-head,.drawer.wide .dhead>#extBox,.drawer.wide .dhead>.dk-dline{flex:1 1 400px;min-width:0}.drawer.wide .extbox{margin:0}.drawer.wide .dhead>.warnbox{flex:1 1 640px}
.drawer.wide{width:min(92vw,2300px)}.drawer.wide .dc{columns:3 430px;column-gap:26px}
.drawer.wide .dc>:not(.dsec):not([id^=dm]):not(details):not(#aiBox),.drawer.wide #dmChart,.drawer.wide #dmHistory{column-span:all}
.drawer.wide .dsec,.drawer.wide details{break-inside:avoid}
.drawer.wide #dmChart{display:grid;grid-template-columns:minmax(0,1fr) minmax(330px,26%);grid-template-rows:auto 1fr;gap:0 26px}.drawer.wide #dmChart>.ck{grid-row:1/3}.drawer.wide #dmChart>.infobox{grid-column:1/-1}
.drawer.wide .dkeys{grid-template-columns:repeat(6,minmax(0,1fr))}@media(min-width:1500px){.drawer.wide .dkeys{grid-template-columns:repeat(12,minmax(0,1fr))}}
.drawer .dc th{position:static}.drawer.wide #dmChart>.dsec{align-self:start}
.ckwait{height:380px;display:grid;place-items:center}.ckbar{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;margin-bottom:7px}.ckbar .spacer{flex:1}.ckg{display:flex;flex-wrap:wrap;gap:4px}.ck2{column-gap:18px}
.ckb{display:inline-flex;align-items:center;gap:5px;padding:2px 9px;font-size:12px;border-radius:7px;border:1px solid var(--line);background:transparent;color:var(--mut);min-height:24px}.ckb:hover{color:var(--txt);background:var(--s2)}.ckb.on{background:var(--s3);color:var(--txt);border-color:var(--line2)}
.ckb i{width:10px;height:3px;border-radius:2px;opacity:.45}.ckb.on i{opacity:1}.ckb i.b{width:15px;height:15px;border-radius:4px;color:var(--s1);font:700 10px/15px var(--f-ui);text-align:center}.ckb b{font-weight:600}.ckb.none{opacity:.5}.ckb[hidden]{display:none}
.ckbar .seg .ico{display:block}.cklay{margin:7px 0 0;font-size:12px}
.ckread{display:flex;flex-wrap:wrap;gap:1px 11px;font-size:12px;min-height:38px;align-content:flex-start;line-height:19px}.ckread i{font-style:normal;color:var(--mut);margin-right:4px}.drawer.wide .ckread{min-height:19px}
.ckbox{position:relative;overflow:hidden}.ckbox canvas{position:absolute;left:0;top:0}.ckover{cursor:crosshair;touch-action:pan-y;border-radius:6px}.ckover.grab{cursor:grabbing!important}.ckover.pick{cursor:cell!important}.ckover:focus-visible{outline:2px solid var(--cyan);outline-offset:-2px}
.cknote,.ckfine{font-size:11.5px;line-height:1.5;margin-top:6px}.ckhr{border:0;border-top:1px solid var(--line2);margin:6px 0}
.ckr{padding:8px 0;border-bottom:1px solid var(--line);font-size:13px;line-height:1.45}.ckr>.mutc{font-size:12.5px}.ckrh{display:flex;flex-wrap:wrap;align-items:center;gap:3px 8px;margin-bottom:3px;font-weight:600}.ckrh .spacer{flex:1}.ckrh .num{font-weight:400;font-size:12px}
.cklev tr[data-lev]:hover{background:var(--s2)}.cknow td{background:var(--s2);color:var(--txt)}.drawer .cklev td,.drawer .cklev th{padding-left:5px!important;padding-right:5px!important}
.ckh{columns:3 390px;column-gap:14px}.ckc{break-inside:avoid;margin-bottom:14px;background:var(--s2);border:1px solid var(--line);border-radius:var(--r-in);padding:11px 13px;min-width:0}.ckch{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 8px;font-weight:650;margin-bottom:8px}.ckch .mutc{font-weight:400;font-size:12px}.ckch .spacer{flex:1}
.ckbig{display:flex;align-items:center;gap:12px;font-size:13px;line-height:1.4}.ckbig>b{font-family:var(--f-display);font-size:24px;font-stretch:80%;white-space:nowrap}
.cksea{width:100%;table-layout:fixed;border-collapse:separate;border-spacing:2px;font-size:11px;margin-top:6px}.cksea th,.cksea td{padding:2px 0;text-align:center;border:0;border-radius:3px;font-weight:400;font-variant-numeric:tabular-nums;background:none}.cksea th{color:var(--mut);font-size:11px}.cksea th:first-child{width:32px;text-align:left}
.ckv{display:grid;grid-template-columns:34px 1fr 42px 112px;gap:8px;align-items:center;font-size:12.5px;padding:7px 0}.ckv b{text-align:right}.ckt{position:relative;height:14px}.ckt i{position:absolute;top:6px;height:2px;background:var(--line2)}.ckt i.q{top:3px;height:8px;border-radius:3px;background:var(--s3);border:1px solid var(--line2)}.ckt u{position:absolute;top:2px;width:2px;height:10px;background:var(--mut)}.ckt em{position:absolute;top:2px;width:10px;height:10px;margin-left:-5px;border-radius:50%;background:var(--gold);box-shadow:0 0 0 2px var(--s2)}
`);

  // ================================================================ learn ===
  const W = ['signals', 'Ticker drawer → Chart'];
  SF.terms.push(
{id:'moving_average', term:'Moving average (SMA / EMA)', cat:'stats', short:'The average closing price over the last N days, redrawn daily. It smooths out noise so the direction is easier to see.',
 body:'A <b>simple</b> average (SMA) counts every day equally. An <b>exponential</b> one (EMA) leans on recent days, so it turns sooner and gets fooled more. The 20-day follows weeks, the 50-day months and the 200-day about a year. When the 50-day crosses above the 200-day people call it a golden cross; the reverse is a death cross.',
 why:'The chart draws them, and the technical read calls a trend only when price is on the same side of the 50 and 200-day and the 50-day slopes the same way.', watch:'Averages lag by design. They confirm a move after part of it has happened, and in a sideways market price crosses them constantly.', where:W, related:['rsi','macd','support_resistance']},
{id:'rsi', term:'RSI (relative strength index)', cat:'stats', short:'A 0 to 100 gauge of how much recent movement was up. Above 70 is stretched up, below 30 stretched down.',
 body:'RSI(14) compares the average size of up days with down days over about 14 days, using Wilder\'s smoothing. At 50 they balance. It measures one stock against itself, which makes it different from relative strength versus the market.',
 why:'Used for momentum in the technical read, along with the price that would move it past the next threshold tomorrow.', watch:'"Overbought" is not a sell signal. Strong stocks can sit above 70 for weeks.', where:W, related:['macd','momentum','rs_line']},
{id:'macd', term:'MACD', cat:'stats', short:'The gap between a fast and a slow moving average, showing whether momentum is building or fading.',
 body:'The MACD line is the 12-day EMA minus the 26-day EMA. The signal line is a 9-day EMA of that. The bars are the difference between the two: above zero, short-term momentum is improving.',
 why:'An optional pane under the chart. The technical read says whether it agrees with RSI.', watch:'It is in dollars, so don\'t compare MACD values between stocks. It whipsaws when a stock goes sideways.', where:W, related:['moving_average','rsi']},
{id:'bollinger', term:'Bollinger bands', cat:'stats', short:'A channel two standard deviations either side of the 20-day average. It widens when the stock gets jumpy and narrows when it calms down.',
 body:'Because the width comes from the last 20 days, the bands show what counts as a big move right now. Unusually narrow bands are called a squeeze.',
 why:'Toggle them on the chart. A squeeze is mentioned in the volatility row of the technical read.', watch:'Touching a band is not a reversal signal. In a strong trend price can ride one for weeks, and a squeeze doesn\'t say which way it will break.', where:W, related:['volatility','moving_average','vol_cone']},
{id:'anchored_vwap', term:'Anchored VWAP', cat:'stats', short:'The average price paid since a day you choose, weighted by volume. Above it, the average buyer since then is ahead.',
 body:'VWAP means volume-weighted average price. Anchoring it to an event (earnings, a low, your buy) answers "how is everyone who bought since then doing?". Press Anchor VWAP and click a bar.',
 why:'It is a rough breakeven for a group of buyers, which can matter more than a round-number average.', watch:'This version is an approximation. It uses daily bars and treats each day\'s volume as traded at (high + low + close) ÷ 3. A true VWAP uses every trade.', where:W, related:['moving_average','support_resistance']},
{id:'support_resistance', term:'Support and resistance', cat:'stats', short:'Price zones where a stock has turned around before. Support is below the price, resistance above it.',
 body:'StockFinder finds swing highs and lows (days that beat the 5 days either side), groups the ones close together, and keeps zones with at least two. Recent turns count more: their weight halves every six months. "Crossed" counts how many times the close went straight through.',
 why:'Useful for seeing where other traders may be watching, and for checking whether a stop sits just inside an obvious zone.', watch:'These describe the past. Any wiggly line has zones it turned at twice by luck, so a level is a place to pay attention, not a wall. The last 5 days can\'t form a swing yet.', where:W, related:['stop_loss','moving_average','atr']},
{id:'rs_line', term:'Relative strength line (vs SPY)', cat:'stats', short:'How far a stock has run ahead of or behind the S&P 500. Rising means it is beating the market, even on days both fall.',
 body:'It is the stock\'s price divided by SPY\'s, rebased to zero at the left edge of the chart. A stock that is flat while the market drops 5% has a rising line.',
 why:'It separates "this stock is doing something" from "everything is up".', watch:'It depends on where the chart starts. Pan or change range and the starting point moves.', where:W, related:['relative_strength','benchmark','rsi']},
{id:'range_52w', term:'52-week position', cat:'stats', short:'Where the price sits between its one-year low (0%) and high (100%).',
 body:'Uses intraday highs and lows over the last 252 trading days. With less history than that, the label shows the number of days used.',
 why:'Quick context for "is this up a lot already?".', watch:'Near a high is not "expensive" and near a low is not "cheap". It says nothing about the business.', where:W, related:['momentum','max_drawdown']},
{id:'seasonality', term:'Seasonality', cat:'stats', short:'How a stock has done in each calendar month in past years.',
 body:'Each month\'s return runs from the previous month\'s last close to its own. The current, unfinished month is left out of the averages. "4/5" means it rose in four of five years.',
 why:'Sometimes there is a reason behind a pattern, such as holiday sales or a yearly product event.', watch:'Five examples is almost nothing. With 12 months to look at, one will look special by luck. A coin lands heads four or more times out of five about 19% of the time.', where:W, related:['backtest','overfitting','statistical_significance']},
{id:'vol_cone', term:'Volatility cone', cat:'stats', short:'Compares how jumpy a stock is now with its own past, over several window lengths.',
 body:'For each window (10, 20, 60 and 120 days) it takes the current realised volatility and ranks it against every earlier window of the same length. "Higher than 90%" means only one in ten past windows was jumpier.',
 why:'50% volatility is calm for one stock and a crisis for another. Ranking it against itself makes the number mean something. It also helps judge whether option prices look rich.', watch:'Windows overlap, so there are far fewer independent samples than days. Hover a row to see how many.', where:W, related:['volatility','iv','bollinger']},
{id:'move_zscore', term:'How unusual is this move?', cat:'stats', short:'Ranks the latest 1, 5 or 20-day move against every earlier move of the same length for this stock.',
 body:'The histogram shows all past moves, with the current one in gold. The standard deviation count (a z-score) says how far from average it is. The percentage counts how often moves at least this big, up or down, have happened.',
 why:'A 6% week is routine for a meme stock and rare for a soda maker.', watch:'Stock moves have fat tails: "3 standard deviation" days happen far more often than a bell curve says, so trust the percentage over the z-score. Unusual doesn\'t mean it will reverse.', where:W, related:['volatility','vol_cone','t_stat']},
{id:'price_gap', term:'Gap and gap fill', cat:'hours', short:'A gap is when a stock opens well away from the previous close. It is filled once price trades back to that close.',
 body:'Gaps come from news while the market is shut, most often earnings. The table lists the biggest in five years, how the day ended, and how long the fill took.',
 why:'It shows the size of overnight jump a stop-loss could not protect you from: a stop fills at the open, not at your price.', watch:'"All gaps get filled" is folklore. Given enough years most do, but that can be a long wait, and the table shows the ones that didn\'t.', where:W, related:['gap','stop_loss','slippage']},
  );
})();
