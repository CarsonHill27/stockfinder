// desk module (v3.0) — see /static/sf-registry.js
// Market map (squarified treemap heatmap), Compare (normalised performance +
// metrics + correlation) and Signal streaks (badges, Signals strip, drawer line).
'use strict';

// ============================================================ treemap core ==
// Pure functions, no DOM. Exposed as globalThis.SFTreemap so node can test them
// (tests/js/treemap.test.mjs loads this file in a bare vm context).
(function(root){
  const sum = a => { let s=0; for(const v of a) s+=v; return s; };
  // Bruls, Huizing & van Wijk (2000): the worst aspect ratio in a row laid
  // along a side of length `side`. Lower is squarer.
  function worst(row, side){
    let s=0, mx=-Infinity, mn=Infinity;
    for(const a of row){ s+=a; if(a>mx) mx=a; if(a<mn) mn=a; }
    if(!(s>0) || !(mn>0) || !(side>0)) return Infinity;
    const s2=s*s, w2=side*side;
    return Math.max(w2*mx/s2, s2/(w2*mn));
  }
  // values: numbers (weights). Returns [{x,y,w,h}] in INPUT order; zero/negative/
  // non-numeric weights get an empty rect at the origin of the box.
  function squarify(values, x, y, w, h){
    const out = values.map(()=>({x, y, w:0, h:0}));
    const idx = values.map((v,i)=>[Number(v)>0 && isFinite(v) ? Number(v) : 0, i]).filter(p=>p[0]>0)
                      .sort((a,b)=>b[0]-a[0] || a[1]-b[1]);
    if(!idx.length || !(w>0) || !(h>0)) return out;
    const total = sum(idx.map(p=>p[0])), k = w*h/total;
    const areas = idx.map(p=>p[0]*k);
    let r = {x, y, w, h}, i = 0;
    while(i < areas.length){
      const side = Math.min(r.w, r.h);
      const row = [areas[i]]; let j = i+1, cur = worst(row, side);
      while(j < areas.length){
        row.push(areas[j]); const nw = worst(row, side);
        if(nw <= cur){ cur = nw; j++; } else { row.pop(); break; }
      }
      const s = sum(row), last = j >= areas.length;
      if(r.w >= r.h){                              // column on the left
        const cw = last ? r.w : s / r.h; let yy = r.y;
        row.forEach((a,q)=>{ const hh = q===row.length-1 ? r.y + r.h - yy : a / cw;
          out[idx[i+q][1]] = {x:r.x, y:yy, w:cw, h:hh}; yy += hh; });
        r = {x:r.x+cw, y:r.y, w:r.w-cw, h:r.h};
      } else {                                     // row along the top
        const rh = last ? r.h : s / r.w; let xx = r.x;
        row.forEach((a,q)=>{ const ww = q===row.length-1 ? r.x + r.w - xx : a / rh;
          out[idx[i+q][1]] = {x:xx, y:r.y, w:ww, h:rh}; xx += ww; });
        r = {x:r.x, y:r.y+rh, w:r.w, h:r.h-rh};
      }
      i = j;
    }
    return out;
  }
  // Two-level layout. items: [{value, group?}]. Returns {cells:[{i,x,y,w,h}], groups:[{name,x,y,w,h}]}.
  function layout(items, w, h, o){
    o = Object.assign({groups:true, pad:3, header:20, gap:2}, o||{});
    const useG = o.groups && items.some(it=>it.group);
    const cells = [], groups = [];
    if(!useG){
      squarify(items.map(it=>it.value), 0, 0, w, h).forEach((r,i)=>cells.push({i, ...r}));
      return {cells, groups};
    }
    const names = [], byG = {};
    items.forEach((it,i)=>{ const g = it.group || 'Other'; if(!byG[g]){ byG[g]=[]; names.push(g); } byG[g].push(i); });
    const gr = squarify(names.map(g=>sum(byG[g].map(i=>Math.max(0, Number(items[i].value)||0)))), 0, 0, w, h);
    names.forEach((g,gi)=>{
      const R = gr[gi]; if(!(R.w>0 && R.h>0)) return;
      const hd = (R.h > o.header*3 && R.w > 90) ? o.header : 0;
      groups.push({name:g, x:R.x, y:R.y, w:R.w, h:R.h, header:hd});
      const ix = R.x + o.pad, iy = R.y + o.pad + hd, iw = Math.max(0, R.w - 2*o.pad), ih = Math.max(0, R.h - 2*o.pad - hd);
      squarify(byG[g].map(i=>items[i].value), ix, iy, iw, ih).forEach((r,q)=>cells.push({i:byG[g][q], ...r}));
    });
    return {cells, groups};
  }
  // Diverging colour: 0 → mid, +clamp → pos, −clamp → neg (hex in, rgb() out).
  const hex = c => { c=String(c).trim().replace('#',''); if(c.length===3) c=c.split('').map(x=>x+x).join('');
    const n=parseInt(c,16); return [(n>>16)&255,(n>>8)&255,n&255]; };
  function mix(a, b, t){ const A=hex(a), B=hex(b); return A.map((v,i)=>Math.round(v+(B[i]-v)*t)); }
  function diverge(v, clamp, pos, neg, mid){
    if(v==null || isNaN(v)) return {rgb:hex(mid), t:0};
    const t = Math.pow(Math.min(1, Math.abs(v)/(clamp||1)), 0.75);
    return {rgb: mix(mid, v>=0?pos:neg, t), t};
  }
  const lum = rgb => { const f=c=>{ c/=255; return c<=0.03928?c/12.92:Math.pow((c+0.055)/1.055,2.4); };
    return 0.2126*f(rgb[0])+0.7152*f(rgb[1])+0.0722*f(rgb[2]); };
  root.SFTreemap = {squarify, worst, layout, diverge, mix, lum, hex};
})(typeof globalThis!=='undefined' ? globalThis : this);

// ================================================================ the mod ==
(function(){
  if(typeof SF==='undefined') return;          // loaded by node for tests
  const TM = globalThis.SFTreemap;
  const PAL = ['cyan','violet','gold','pink','jade','orange'];
  const PALHEX = {cyan:'#35D0FF', violet:'#9B6BFF', gold:'#FFB338', pink:'#FF6BD5', jade:'#22E5A0', orange:'#FF8A1F'};
  const cvar = n => `var(--${n},${PALHEX[n]})`;
  const tok = (n, f) => { try{ const v=getComputedStyle(document.documentElement).getPropertyValue('--'+n).trim(); return /^#[0-9a-f]{3,6}$/i.test(v)?v:f; }catch{ return f; } };
  const fmtDay = iso => { if(!iso) return '—'; const d=new Date(iso+'T12:00:00'); return isNaN(d)?esc(iso):d.toLocaleDateString(undefined,{month:'short',day:'numeric'}); };
  const TK_RE = /^[A-Z0-9.\-^=]{1,12}$/;
  const tkAttr = t => `onclick="openTicker(${esc(JSON.stringify(t))})"`;

  SF.icons.tmap = '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M11 3v18M3 14h8M11 9h10M16 9v12"/>';
  SF.icons.compare = '<path d="M3 3v18h18"/><path d="m6 15 4-5 3 3 6-7"/><path d="m6 19 4-2 4 1 5-5" opacity=".55"/>';
  SF.icons.streak = '<path fill="currentColor" stroke="none" d="M12.6 1.8c.4 2.9-1.2 4.6-2.7 6.4C8.4 9.9 7 11.6 7 14.3a5 5 0 0 0 10 0c0-2.3-1-3.8-2-5-.3 1.4-1.1 2.4-2.2 2.9.8-3.6.2-7.3-.2-10.4Z"/>';

  SF.css(`
.dk-map{display:flex;flex-direction:column;gap:14px;height:var(--dk-h,calc(100vh - 150px));min-height:420px}
.dk-bar{display:flex;align-items:center;gap:10px 16px;flex-wrap:wrap;padding:10px 14px;flex:none}
.dk-bar .lbl{font-size:12px;color:var(--mut)}
.dk-legend{display:flex;align-items:center;gap:8px;font-size:11.5px;color:var(--mut);font-variant-numeric:tabular-nums}
.dk-legend i{display:block;width:180px;height:10px;border-radius:6px;background:linear-gradient(90deg,var(--loss,#FF4D78),var(--s2,#1C1735) 50%,var(--gain,#22E5A0))}
.dk-body{flex:1;min-height:0;display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:14px}
@media (min-width:2200px){.dk-body{grid-template-columns:minmax(0,1fr) 360px}}
@media (max-width:1100px){.dk-body{grid-template-columns:1fr;grid-template-rows:minmax(380px,1fr) auto}.dk-map{height:auto}}
.dk-tmwrap{padding:8px;min-height:0;display:flex}
.tmap{position:relative;flex:1;min-height:0;width:100%;user-select:none}
.tm-cell{position:absolute;border-radius:6px;overflow:hidden;cursor:pointer;display:flex;flex-direction:column;justify-content:center;align-items:center;
  text-align:center;padding:4px;outline:none;transition:filter .12s, box-shadow .12s;color:#fff}
.tm-cell:hover,.tm-cell:focus-visible{filter:brightness(1.18) saturate(1.1);box-shadow:inset 0 0 0 2px rgba(255,255,255,.85);z-index:2}
.tm-cell.dark{color:var(--bg,#0D0A1C)}
.tm-l{font-family:var(--f-display,"Bricolage Grotesque Variable",system-ui);font-weight:800;font-stretch:88%;letter-spacing:-.01em;line-height:1.02;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
.tm-v{font-weight:700;font-variant-numeric:tabular-nums;line-height:1.15;opacity:.95;white-space:nowrap}
.tm-s{font-size:11px;opacity:.78;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
.tm-cell:not(.dark) .tm-l,.tm-cell:not(.dark) .tm-v{text-shadow:0 1px 2px rgba(0,0,0,.35)}
.tm-group{position:absolute;border:1px solid var(--line,#2B2450);border-radius:9px;pointer-events:none}
.tm-group b{position:absolute;left:8px;top:2px;font-size:11px;font-weight:600;color:var(--mut,#A39BC9);letter-spacing:.02em;white-space:nowrap}
.tm-empty{display:grid;place-items:center;height:100%;color:var(--mut);text-align:center;padding:20px}
.tm-tip{position:fixed;z-index:80;pointer-events:none;background:var(--s2,#1C1735);border:1px solid var(--line2,#3A3168);border-radius:10px;padding:10px 12px;
  font-size:12px;min-width:200px;max-width:300px;opacity:0;transition:opacity .1s;box-shadow:0 12px 32px rgba(0,0,0,.45)}
.tm-tip.show{opacity:1}
.tm-tip h5{margin:0 0 6px;font:800 16px/1.1 var(--f-display,"Bricolage Grotesque Variable",system-ui);font-stretch:88%;display:flex;gap:8px;align-items:baseline}
.tm-tip h5 small{font:400 11.5px var(--f-ui,"Geist Variable",system-ui,sans-serif);color:var(--mut)}
.tm-tip .r{display:flex;justify-content:space-between;gap:16px;padding:1px 0;font-variant-numeric:tabular-nums}
.tm-tip .r span:first-child{color:var(--mut)}
.dk-rail{display:flex;flex-direction:column;gap:14px;min-height:0;overflow:auto}
.dk-rail .panel{flex:none}
.dk-row{display:flex;align-items:center;gap:8px;padding:6px 14px;cursor:pointer;border-top:1px solid var(--line)}
.dk-row:hover{background:var(--s3,#251F45)}
.dk-row b{font-family:var(--f-display,"Bricolage Grotesque Variable",system-ui,sans-serif);font-stretch:90%;font-size:14px;min-width:54px}
.dk-row .nm{flex:1;min-width:0;color:var(--mut);font-size:11.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.dk-row .num{font-weight:700}
.dk-breadth{padding:12px 14px}
.dk-breadth .bar{display:flex;height:10px;border-radius:6px;overflow:hidden;background:var(--s2,#1C1735);margin:8px 0 6px}
.dk-breadth .bar i{display:block}
.dk-big{font:800 28px/1 var(--f-display,"Bricolage Grotesque Variable",system-ui,sans-serif);font-stretch:88%}
.dk-cmp{display:flex;flex-direction:column;gap:14px}
.dk-ctl{display:flex;align-items:center;gap:10px 14px;flex-wrap:wrap;padding:10px 14px;border-bottom:1px solid var(--line)}
.dk-chips{display:flex;align-items:center;gap:6px;flex-wrap:wrap;background:var(--s2,#1C1735);border:1px solid var(--line);border-radius:10px;padding:4px 6px;min-width:280px}
.dk-chips:focus-within{border-color:var(--cyan,#35D0FF)}
.dk-chip{display:inline-flex;align-items:center;gap:5px;padding:3px 4px 3px 9px;border-radius:7px;font:800 13.5px var(--f-display,"Bricolage Grotesque Variable",system-ui,sans-serif);font-stretch:90%;
  background:color-mix(in srgb,var(--c) 18%,transparent);color:var(--c);border:1px solid color-mix(in srgb,var(--c) 45%,transparent)}
.dk-chip button{border:none;background:transparent;color:inherit;padding:0 4px;font-size:14px;line-height:1;opacity:.75;min-width:0}
.dk-chip button:hover{opacity:1;background:transparent}
.dk-chips input{border:none;background:transparent;min-width:110px;flex:1;padding:4px;outline:none;text-transform:uppercase}
.dk-chips input::placeholder{text-transform:none}
.dk-quick{display:flex;gap:5px;flex-wrap:wrap;align-items:center}
.dk-quick button{padding:2px 8px;font-size:11.5px}
.dk-chart{position:relative;height:var(--dk-ch,52vh);min-height:300px;margin:6px 4px 4px}
.dk-chart svg{display:block;width:100%;height:100%;overflow:visible}
.dk-chart .ax{font-size:11px;fill:var(--dim,#6E6696);font-variant-numeric:tabular-nums}
.dk-chart .grid{stroke:var(--line,#2B2450);stroke-width:1}
.dk-chart .zero{stroke:var(--line2,#3A3168);stroke-dasharray:4 4}
.dk-chart .endl{font:800 13px var(--f-display,"Bricolage Grotesque Variable",system-ui,sans-serif);font-stretch:90%}
.dk-chart .endl tspan{font:700 12px var(--f-ui,"Geist Variable",system-ui,sans-serif)}
.dk-xh{stroke:var(--mut,#A39BC9);stroke-width:1;stroke-dasharray:3 3}
.dk-ctip{position:absolute;top:8px;pointer-events:none;background:var(--s2,#1C1735);border:1px solid var(--line2,#3A3168);border-radius:10px;padding:8px 10px;font-size:12px;
  min-width:190px;box-shadow:0 12px 28px rgba(0,0,0,.4);display:none;z-index:3}
.dk-ctip .d{color:var(--mut);margin-bottom:4px}
.dk-ctip .r{display:grid;grid-template-columns:10px 54px 1fr auto;gap:8px;align-items:center;font-variant-numeric:tabular-nums}
.dk-ctip .r i{width:10px;height:3px;border-radius:2px}
.dk-ctip .r b{font-family:var(--f-display,"Bricolage Grotesque Variable",system-ui,sans-serif);font-stretch:90%}
.dk-grid2{display:grid;grid-template-columns:minmax(0,2fr) minmax(320px,1fr);gap:14px}
@media (max-width:1300px){.dk-grid2{grid-template-columns:1fr}}
.dk-mt td,.dk-mt th{text-align:right}.dk-mt td:first-child,.dk-mt th:first-child{text-align:left}
.dk-mt .sw{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:8px;vertical-align:-1px}
.dk-mt .tk{font-family:var(--f-display,"Bricolage Grotesque Variable",system-ui,sans-serif);font-weight:800;font-stretch:90%;font-size:14px}
.dk-mt .best{box-shadow:inset 0 -2px 0 currentColor}
.dk-corr{display:grid;gap:4px;padding:14px;font-variant-numeric:tabular-nums}
.dk-corr div{display:grid;place-items:center;border-radius:6px;min-height:44px;font-weight:700;font-size:13px}
.dk-corr .h{font:800 13px var(--f-display,"Bricolage Grotesque Variable",system-ui,sans-serif);font-stretch:90%;min-height:24px;background:none!important}
.dk-note{padding:10px 14px;font-size:12px;color:var(--mut);border-top:1px solid var(--line)}
.bdg.dk-streak{display:inline-flex;align-items:center;gap:2px;background:color-mix(in srgb,var(--orange,#FF8A1F) 16%,transparent);color:var(--orange,#FF8A1F);
  border:1px solid color-mix(in srgb,var(--orange,#FF8A1F) 40%,transparent);text-transform:none;font-variant-numeric:tabular-nums}
.bdg.dk-streak.hot{background:color-mix(in srgb,var(--orange,#FF8A1F) 30%,transparent);color:#FFC48A}
.dk-streaks .cols{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(0,1fr) minmax(0,1fr);gap:0}
@media (max-width:900px){.dk-streaks .cols{grid-template-columns:1fr}}
.dk-streaks h2 .ico{color:var(--orange,#FF8A1F)}
.dk-streaks .col{padding:10px 16px;border-left:1px solid var(--line);min-width:0}
.dk-streaks .col:first-child{border-left:none}
.dk-streaks .col h4{margin:0 0 8px;font-size:11.5px;font-weight:600;color:var(--mut);letter-spacing:.02em;display:flex;gap:6px;align-items:center}
.dk-sl{display:flex;flex-wrap:wrap;gap:6px}
.dk-sc{display:inline-flex;align-items:center;gap:6px;padding:4px 9px;border-radius:8px;background:var(--s2,#1C1735);border:1px solid var(--line);cursor:pointer;font-size:12px;white-space:nowrap}
.dk-sc:hover{border-color:var(--line2);background:var(--s3,#251F45)}
.dk-sc b{font:800 13.5px var(--f-display,"Bricolage Grotesque Variable",system-ui,sans-serif);font-stretch:90%}
.dk-sc .fl{color:var(--orange,#FF8A1F);display:inline-flex;align-items:center;gap:2px;font-weight:700;font-variant-numeric:tabular-nums}
.dk-sc .was{color:var(--dim)}
.dk-dline{display:flex;align-items:center;gap:8px;margin-top:10px;padding:8px 12px;border-radius:9px;background:var(--s2,#1C1735);border:1px solid var(--line);font-size:12.5px}
.dk-dline .fl{color:var(--orange,#FF8A1F);display:inline-flex}
.dk-dline.cold .fl{color:var(--dim)}
`);

  // ====================================================== SF.treemap ======
  let TIP = null;
  function tipEl(){ if(!TIP){ TIP=document.createElement('div'); TIP.className='tm-tip'; TIP.setAttribute('role','tooltip'); document.body.appendChild(TIP); } return TIP; }
  function moveTip(e){ const t=tipEl(), w=t.offsetWidth, h=t.offsetHeight;
    let x=e.clientX+16, y=e.clientY+16;
    if(x+w>innerWidth-8) x=e.clientX-w-16; if(y+h>innerHeight-8) y=innerHeight-h-8;
    t.style.left=Math.max(8,x)+'px'; t.style.top=Math.max(8,y)+'px'; }
  const hideTip = () => TIP && TIP.classList.remove('show');

  // items: [{id, label, sub?, value, change, group?, ticker?, tip?}]  (tip = trusted HTML built by the caller)
  // opts:  {clamp=3, fmt(v), onClick(item), groups=true, height, empty}
  SF.treemap = function(el, items, opts){
    opts = Object.assign({clamp:3, groups:true, fmt: v => pct1(v), empty:'Nothing to show yet.'}, opts||{});
    el.classList.add('tmap');
    if(opts.height) el.style.height = typeof opts.height==='number' ? opts.height+'px' : opts.height;
    let data = items || [], raf = 0;
    const pos = tok('gain','#22E5A0'), neg = tok('loss','#FF4D78'), mid = tok('s3','#251F45');
    function draw(){
      const w = el.clientWidth, h = el.clientHeight;
      const vis = data.filter(it => Number(it.value) > 0);
      if(!vis.length || w < 20 || h < 20){ el.innerHTML = `<div class="tm-empty">${opts.empty}</div>`; return; }
      const L = TM.layout(vis, w, h, {groups: opts.groups});
      const g = 2;
      let html = L.groups.map(G=>`<div class="tm-group" style="left:${G.x}px;top:${G.y}px;width:${G.w-g}px;height:${G.h-g}px">${G.header?`<b>${esc(G.name)}</b>`:''}</div>`).join('');
      html += L.cells.map(c=>{
        const it = vis[c.i], cw = Math.max(0, c.w-g), ch = Math.max(0, c.h-g);
        if(cw < 2 || ch < 2) return '';
        const col = TM.diverge(it.change, opts.clamp, pos, neg, mid);
        const dark = TM.lum(col.rgb) > 0.36;
        const lbl = String(it.label||''), area = cw*ch;
        let fs = Math.max(11, Math.min(46, Math.sqrt(area)/6.2));
        fs = Math.min(fs, cw / Math.max(2.4, lbl.length*0.62));
        const showL = cw >= 38 && ch >= 22 && fs >= 9.5;
        const showV = showL && ch >= fs*2.1 + 10;
        const showS = showV && it.sub && ch >= fs*2.1 + 30 && cw >= 80;
        return `<div class="tm-cell${dark?' dark':''}" tabindex="0" role="button" data-i="${c.i}" aria-label="${esc(lbl)} ${esc(opts.fmt(it.change))}"
          style="left:${c.x}px;top:${c.y}px;width:${cw}px;height:${ch}px;background:rgb(${col.rgb.join(',')})">
          ${showL?`<div class="tm-l" style="font-size:${fs.toFixed(1)}px">${esc(lbl)}</div>`:''}
          ${showV?`<div class="tm-v" style="font-size:${Math.max(11, fs*0.48).toFixed(1)}px">${esc(opts.fmt(it.change))}</div>`:''}
          ${showS?`<div class="tm-s">${esc(it.sub)}</div>`:''}</div>`;
      }).join('');
      el.innerHTML = html;
      el._vis = vis;
    }
    const pick = e => { const c = e.target.closest('.tm-cell'); return c && el._vis ? el._vis[+c.dataset.i] : null; };
    const click = it => { if(!it) return; hideTip(); if(opts.onClick) opts.onClick(it); else if(it.ticker) openTicker(it.ticker); };
    el.onclick = e => click(pick(e));
    el.onkeydown = e => { if(e.key==='Enter'||e.key===' '){ const it=pick(e); if(it){ e.preventDefault(); click(it); } } };
    el.onmousemove = e => { const it = pick(e); if(!it){ hideTip(); return; }
      const t = tipEl(); if(t._it!==it){ t._it=it; t.innerHTML = it.tip || `<h5>${esc(it.label)}</h5><div class="r"><span>Change</span><b class="${cls(it.change)}">${esc(opts.fmt(it.change))}</b></div>`; }
      t.classList.add('show'); moveTip(e); };
    el.onmouseleave = hideTip;
    const ro = new ResizeObserver(()=>{ cancelAnimationFrame(raf); raf = requestAnimationFrame(draw); });
    ro.observe(el);
    draw();
    return {
      update(next, o){ data = next || []; if(o) Object.assign(opts, o); draw(); },
      relayout: draw,
      destroy(){ ro.disconnect(); hideTip(); el.innerHTML=''; },
    };
  };

  // ======================================================= Market map ======
  // Approximate S&P 500 sector weights (% of index), mid-2026. They only size the
  // rectangles, so being a point off is harmless; refresh once a year or so.
  const SECTOR_WEIGHTS = {XLK:33.0, XLF:13.0, XLY:10.5, XLC:10.0, XLV:9.0, XLI:8.5, XLP:5.2, XLE:3.0, XLU:2.5, XLRE:2.0, XLB:1.8};
  // Themes overlap the sectors (SMH ⊂ XLK, IWM is small caps…), so they get their own block, sized equally.
  const THEME_WEIGHT = 4.5;
  const PERIODS = [['day','1D',3,'today'],['w1','1W',8,'this week'],['m1','1M',15,'this month']];
  const MODES = [['sectors','Sectors','layers'],['holdings','Your holdings','portfolio'],['signals','Top signals','signals']];
  const ROT = {inflow:'Money flowing in', outflow:'Money flowing out', reversal_up:'Turning up', reversal_down:'Rolling over', neutral:'No clear rotation'};
  let mapTM = null;

  function tipRows(rows){ return rows.map(([k,v,c])=>`<div class="r"><span>${k}</span><b class="${c||''}">${v}</b></div>`).join(''); }

  async function mapItems(mode, per){
    if(mode==='sectors'){
      const d = await api('/api/rotation');
      return (d.sectors||[]).map(s=>{
        const w = SECTOR_WEIGHTS[s.symbol];
        return {id:s.symbol, ticker:s.symbol, label:s.label, sub:s.symbol, value:w||THEME_WEIGHT, change:s[per],
          group: w ? 'S&P 500 sectors' : 'Themes & factors',
          tip:`<h5>${esc(s.label)} <small>${esc(s.symbol)}</small></h5>${tipRows([['Today',pct(s.day),cls(s.day)],['1 week',pct(s.w1),cls(s.w1)],['1 month',pct(s.m1),cls(s.m1)],
            ['vs S&amp;P, 1 week', s.rs_1w==null?'—':sgn(s.rs_1w,1)+' pts', cls(s.rs_1w)],['Rotation', esc(ROT[s.state]||s.state||'—')],
            ['Size', w?`~${w}% of the S&amp;P 500`:'Theme (equal size)']])}`};
      });
    }
    if(mode==='holdings'){
      const d = await api('/api/portfolio');
      const recs = Object.fromEntries((STATE.recs||[]).map(r=>[r.ticker,r]));
      return (d.holdings||[]).map(h=>{
        const r = recs[h.ticker]||{}, mv = h.market_value ?? (h.shares*h.price);
        const ch = per==='day' ? (h.day_change_pct ?? r.day_change_pct) : per==='w1' ? r.chg_5d : r.chg_1mo;
        return {id:h.ticker, ticker:h.ticker, label:h.ticker, sub:money(mv), value:mv, change:ch,
          tip:`<h5>${esc(h.ticker)} <small>${h.weight_pct!=null?h.weight_pct.toFixed(1)+'% of your book':''}</small></h5>${tipRows([['Value',money(mv)],
            ['Today',pct(h.day_change_pct),cls(h.day_change_pct)],['1 week',pct(r.chg_5d),cls(r.chg_5d)],['1 month',pct(r.chg_1mo),cls(r.chg_1mo)],
            ['Unrealised',pct(h.unrealized_pct),cls(h.unrealized_pct)],['Signal', r.rating?esc(r.rating)+' · '+r.score:'not in the last scan']])}`};
      });
    }
    const rows = (STATE.recs||[]).filter(r=>!r.is_degen).slice().sort((a,b)=>b.score-a.score).slice(0,40);
    return rows.map(r=>{ const ch = per==='day'?r.day_change_pct:per==='w1'?r.chg_5d:r.chg_1mo;
      return {id:r.ticker, ticker:r.ticker, label:r.ticker, sub:`${r.rating} · ${r.score}`, value:Math.max(1,r.score), change:ch, group:r.rating,
        tip:`<h5>${esc(r.ticker)} <small>${esc(r.name||'')}</small></h5>${tipRows([['Signal',`<span class="rating ${ratingClass(r.rating)}">${esc(r.rating)}</span> ${r.score}`],
          ['Today',pct(r.day_change_pct),cls(r.day_change_pct)],['1 week',pct(r.chg_5d),cls(r.chg_5d)],['1 month',pct(r.chg_1mo),cls(r.chg_1mo)],
          ['Mentions',esc(r.mentions??'—')]])}`}; });
  }

  function fitHeight(el){
    const c = document.getElementById('content'); if(!el || !c) return;
    const pb = parseFloat(getComputedStyle(c).paddingBottom)||0;
    const h = c.getBoundingClientRect().bottom - el.getBoundingClientRect().top - Math.min(pb, 24) + c.scrollTop;
    el.style.setProperty('--dk-h', Math.max(420, Math.floor(h))+'px');
  }

  function railRow(it, fmt){ return `<div class="dk-row" ${it.ticker?tkAttr(it.ticker):''}><b>${esc(it.ticker||it.id)}</b><span class="nm">${esc(it.label!==it.ticker?it.label:(it.sub||''))}</span><span class="num ${cls(it.change)}">${esc(fmt(it.change))}</span></div>`; }

  async function renderMap(){
    const mode = store.get('dkMapMode','sectors'), per = store.get('dkMapPer','day');
    const P = PERIODS.find(p=>p[0]===per)||PERIODS[0];
    V().innerHTML = `<div class="dk-map" id="dkMap">
      <div class="panel intel dk-bar">
        <div class="segs">${MODES.map(([k,l,i])=>`<button class="seg ${mode===k?'on':''}" data-mode="${k}">${ic(i,13)} ${l}</button>`).join('')}</div>
        <div class="segs">${PERIODS.map(([k,l])=>`<button class="seg ${per===k?'on':''}" data-per="${k}">${l}</button>`).join('')}</div>
        <div class="dk-legend"><span>${'−'+P[2]}%</span><i></i><span>+${P[2]}%</span></div>
        <span class="spacer" style="flex:1"></span>
        <span class="lbl" id="dkMapSum">${ic('tmap',13)} Size is weight · colour is the move ${esc(P[3])}</span>
      </div>
      <div class="dk-body">
        <div class="panel intel dk-tmwrap"><div id="dkTm" class="tmap"><div class="tm-empty"><span><span class="loader"></span> Loading…</span></div></div></div>
        <div class="dk-rail" id="dkRail"></div>
      </div></div>`;
    const root = document.getElementById('dkMap');
    fitHeight(root);
    root.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>{ store.set('dkMapMode',b.dataset.mode); renderMap(); });
    root.querySelectorAll('[data-per]').forEach(b=>b.onclick=()=>{ store.set('dkMapPer',b.dataset.per); renderMap(); });
    let items;
    try{ items = await mapItems(mode, per); }
    catch(e){ const t=document.getElementById('dkTm'); if(t) t.innerHTML=`<div class="tm-empty">Couldn't load the map data: ${esc(e.message)}. Check your connection, then reopen this page.</div>`; return; }
    if(STATE.view!=='map' || !document.getElementById('dkTm')) return;
    const empty = mode==='holdings' ? `<div>No holdings yet.<br><button class="sm" style="margin-top:8px" onclick="go('portfolio')">Add holdings on the Portfolio page</button></div>`
      : mode==='signals' ? 'No signals yet. Run a scan (press S) and the map fills in.' : 'Sector data is unavailable right now.';
    if(mapTM) mapTM.destroy();
    mapTM = SF.treemap(document.getElementById('dkTm'), items, {clamp:P[2], groups: mode!=='holdings', empty});
    // rail: breadth, leaders, laggards
    const has = items.filter(i=>i.change!=null), up = has.filter(i=>i.change>0).length, dn = has.filter(i=>i.change<0).length;
    const tw = has.reduce((s,i)=>s+i.value,0), wavg = tw ? has.reduce((s,i)=>s+i.value*i.change,0)/tw : null;
    const sorted = has.slice().sort((a,b)=>b.change-a.change), fmt = v=>pct1(v);
    const nm = mode==='sectors'?'sectors':mode==='holdings'?'holdings':'signals';
    document.getElementById('dkRail').innerHTML = `
      <div class="panel ${mode==='holdings'?'yours':'intel'}"><div class="dk-breadth">
        <div class="lbl mutc" style="font-size:11.5px">Weighted move ${esc(P[3])}</div>
        <div class="dk-big num ${cls(wavg)}">${wavg==null?'—':pct(wavg)}</div>
        <div class="bar"><i style="width:${has.length?up/has.length*100:0}%;background:var(--gain,#22E5A0)"></i><i style="flex:1"></i><i style="width:${has.length?dn/has.length*100:0}%;background:var(--loss,#FF4D78)"></i></div>
        <div class="mutc" style="font-size:12px"><b class="pos">${up}</b> up · <b class="neg">${dn}</b> down of ${has.length} ${nm}</div></div></div>
      <div class="panel">${ph('trend','Leaders')}${sorted.filter(i=>i.change>0).slice(0,5).map(i=>railRow(i,fmt)).join('')||'<div class="pad mutc">Nothing is up '+esc(P[3])+'.</div>'}</div>
      <div class="panel">${ph('trend','Laggards')}${sorted.filter(i=>i.change<0).reverse().slice(0,5).map(i=>railRow(i,fmt)).join('')||'<div class="pad mutc">Nothing is down '+esc(P[3])+'.</div>'}</div>`;
    const sum = document.getElementById('dkMapSum');
    if(sum && mode==='sectors') sum.innerHTML = `${ic('tmap',13)} Sector size is its approximate S&amp;P 500 weight · themes are equal-sized · colour is the move ${esc(P[3])}`;
  }
  addEventListener('resize', ()=>{ if(STATE && STATE.view==='map') fitHeight(document.getElementById('dkMap')); });

  SF.views.map = {icon:'tmap', label:'Market map', section:'Intel', title:'Market map',
    sub:'The whole market in one picture — size is weight, colour is the move', render: renderMap};

  // ========================================================== Compare ======
  const CMP = {tickers:[], range:'3mo', data:null, req:0};
  const RANGES = [['1mo','1M'],['3mo','3M'],['6mo','6M'],['1y','1Y'],['5y','5Y']];
  const RLBL = Object.fromEntries(RANGES);
  const colorOf = i => cvar(PAL[i % PAL.length]);

  function parseList(s){ s=String(s||''); try{ s=decodeURIComponent(s); }catch{} return [...new Set(s.toUpperCase().split(/[\s,;+]+/).map(x=>x.replace(/^\$/,'')).filter(x=>x && x!=='VS' && TK_RE.test(x)))].slice(0,5); }
  function setHash(){ const h = '#compare/'+CMP.tickers.join(','); STATE.sub = CMP.tickers.join(',')||null; if(location.hash!==h) history.replaceState(null,'',h); store.set('dkCmpT', CMP.tickers); }
  function openCompare(list){ const t = parseList(Array.isArray(list)?list.join(','):list); if(typeof closeDrawer==='function') closeDrawer(); go('compare', t.join(',')||undefined); }
  SF.desk = Object.assign(SF.desk||{}, {compare: openCompare});

  function chipsHtml(){
    return CMP.tickers.map((t,i)=>`<span class="dk-chip" style="--c:${colorOf(i)}">${esc(t)}<button data-rm="${esc(t)}" aria-label="Remove ${esc(t)}" title="Remove">×</button></span>`).join('')
      + (CMP.tickers.length<5?`<input id="dkCmpIn" placeholder="${CMP.tickers.length?'Add ticker':'Type a ticker, e.g. NVDA'}" aria-label="Add a ticker to compare" maxlength="40" spellcheck="false" autocomplete="off">`:'<span class="mutc" style="font-size:11.5px;padding:0 6px">5 max</span>');
  }
  function quickHtml(){
    const pool = ['SPY','QQQ'].concat([...(STATE.held||[])].slice(0,4)).concat((STATE.recs||[]).filter(r=>/Buy/.test(r.rating||'')).slice(0,3).map(r=>r.ticker));
    const q = [...new Set(pool)].filter(t=>!CMP.tickers.includes(t)).slice(0,7);
    return q.length && CMP.tickers.length<5 ? `<span class="mutc" style="font-size:11.5px">Add</span>${q.map(t=>`<button class="sm ghost" data-add="${esc(t)}">${ic('plus',11)} ${esc(t)}</button>`).join('')}` : '';
  }
  function bindCtl(){
    const box = document.getElementById('dkChips'); if(!box) return;
    box.innerHTML = chipsHtml();
    const qk = document.getElementById('dkQuick'); if(qk) qk.innerHTML = quickHtml();
    const inp = document.getElementById('dkCmpIn');
    if(inp){
      const commit = () => { const add = parseList(inp.value); inp.value=''; if(!add.length) return false;
        const next = [...new Set(CMP.tickers.concat(add))];
        if(next.length>5) toast('Compare up to 5 tickers at a time — remove one first.');
        CMP.tickers = next.slice(0,5); setHash(); bindCtl(); loadCompare(); document.getElementById('dkCmpIn')?.focus(); return true; };
      inp.onkeydown = e => {
        if(e.key==='Enter' || e.key===',' || (e.key===' ' && inp.value.trim())){ e.preventDefault(); if(!commit() && e.key==='Enter' && inp.value.trim()) toast('That doesn\'t look like a ticker. Use symbols like NVDA or BRK.B.'); }
        else if(e.key==='Backspace' && !inp.value && CMP.tickers.length){ CMP.tickers.pop(); setHash(); bindCtl(); loadCompare(); document.getElementById('dkCmpIn')?.focus(); }
      };
      inp.onblur = () => { if(inp.value.trim()) commit(); };
    }
    box.onclick = e => { const b = e.target.closest('[data-rm]'); if(b){ CMP.tickers = CMP.tickers.filter(t=>t!==b.dataset.rm); setHash(); bindCtl(); loadCompare(); }
      else document.getElementById('dkCmpIn')?.focus(); };
    if(qk) qk.onclick = e => { const b = e.target.closest('[data-add]'); if(!b) return; CMP.tickers = [...new Set(CMP.tickers.concat(b.dataset.add))].slice(0,5); setHash(); bindCtl(); loadCompare(); };
  }

  async function renderCompare(){
    const fromHash = parseList(STATE.sub);
    CMP.tickers = fromHash.length ? fromHash : (store.get('dkCmpT',null) || ['NVDA','AMD','SPY']).slice(0,5);
    CMP.range = store.get('dkCmpR','3mo');
    setHash();
    V().innerHTML = `<div class="dk-cmp" id="dkCmp">
      <div class="panel intel">
        <div class="dk-ctl"><div class="dk-chips" id="dkChips"></div><div class="dk-quick" id="dkQuick"></div><span class="spacer" style="flex:1"></span>
          <span id="dkDemo"></span>
          <div class="segs">${RANGES.map(([k,l])=>`<button class="seg ${CMP.range===k?'on':''}" data-rng="${k}">${l}</button>`).join('')}</div></div>
        <div class="dk-chart" id="dkChart"><div class="pad mutc"><span class="loader"></span> Loading prices…</div></div>
        <div id="dkMiss"></div>
      </div>
      <div class="dk-grid2">
        <div class="panel">${ph('scale','Side by side','',`<span class="mutc" style="font-size:11.5px">Volatility, drawdown and correlation use the selected range</span>`)}<div class="scroll" id="dkMetrics"><div class="pad mutc"><span class="loader"></span></div></div></div>
        <div class="panel">${ph('layers',`${T('correlation','Correlation')}`,'daily returns')}<div id="dkCorr"><div class="pad mutc"><span class="loader"></span></div></div></div>
      </div></div>`;
    document.querySelectorAll('#dkCmp [data-rng]').forEach(b=>b.onclick=()=>{ CMP.range=b.dataset.rng; store.set('dkCmpR',CMP.range);
      document.querySelectorAll('#dkCmp [data-rng]').forEach(x=>x.classList.toggle('on', x===b)); loadCompare(); });
    bindCtl();
    const ch = document.getElementById('dkChart');
    new ResizeObserver(()=>{ if(CMP.data && document.getElementById('dkChart')===ch) drawChart(); }).observe(ch);
    await loadCompare();
  }

  async function loadCompare(){
    const my = ++CMP.req, ch = document.getElementById('dkChart'); if(!ch) return;
    if(!CMP.tickers.length){ CMP.data=null; ch.innerHTML = `<div class="tm-empty">Add two to five tickers above to compare how they've moved.</div>`;
      ['dkMetrics','dkCorr','dkMiss'].forEach(id=>{ const e=document.getElementById(id); if(e) e.innerHTML=''; }); return; }
    ch.style.opacity = CMP.data ? .55 : 1;
    let d;
    try{ d = await api(`/api/desk/compare?tickers=${encodeURIComponent(CMP.tickers.join(','))}&range=${CMP.range}`); }
    catch(e){ if(my!==CMP.req) return; ch.style.opacity=1; ch.innerHTML = `<div class="tm-empty">Couldn't load prices: ${esc(e.message)}</div>`; return; }
    if(my!==CMP.req || STATE.view!=='compare') return;
    CMP.data = d; ch.style.opacity = 1;
    document.getElementById('dkDemo').innerHTML = d.demo ? `<span class="chip" title="Offline demo mode: these are made-up, deterministic prices">Demo prices</span>` : '';
    document.getElementById('dkMiss').innerHTML = (d.missing||[]).length ? `<div class="dk-note">${ic('help',12)} No price history for ${d.missing.map(esc).join(', ')} — check the symbol, or Yahoo may not cover it.</div>` : '';
    drawChart(); drawMetrics(); drawCorr();
  }

  function niceStep(span, n){ const raw = span/Math.max(1,n), p = Math.pow(10, Math.floor(Math.log10(raw))), f = raw/p;
    return (f<=1?1:f<=2?2:f<=2.5?2.5:f<=5?5:10)*p; }

  function drawChart(){
    const d = CMP.data, ch = document.getElementById('dkChart'); if(!d || !ch) return;
    const W = ch.clientWidth, H = ch.clientHeight, n = d.dates.length;
    if(!n || !d.series.length){ ch.innerHTML = `<div class="tm-empty">No overlapping price history for these tickers in this range.</div>`; return; }
    const m = {l:54, r:128, t:14, b:28}, pw = Math.max(10, W-m.l-m.r), phh = Math.max(10, H-m.t-m.b);
    let lo = 0, hi = 0;
    d.series.forEach(s=>s.pct.forEach(v=>{ if(v!=null){ if(v<lo) lo=v; if(v>hi) hi=v; } }));
    const padY = (hi-lo)*0.08 || 1; lo -= padY; hi += padY;
    const step = niceStep(hi-lo, Math.max(3, Math.round(phh/70)));
    const X = i => m.l + (n<2?0:i/(n-1)*pw), Y = v => m.t + (hi-v)/(hi-lo)*phh;
    let g = '';
    for(let v = Math.ceil(lo/step)*step; v <= hi; v += step){ const y = Y(v).toFixed(1), z = Math.abs(v) < step/1e3;
      g += `<line class="${z?'zero':'grid'}" x1="${m.l}" x2="${m.l+pw}" y1="${y}" y2="${y}"/><text class="ax" x="${m.l-8}" y="${y}" dy="4" text-anchor="end">${(v>0?'+':'')+(Math.round(v*100)/100)}%</text>`; }
    const long = CMP.range==='5y' || CMP.range==='1y';
    const fmtX = iso => { const dt = new Date(iso+'T12:00:00'); return long ? dt.toLocaleDateString(undefined,{month:'short'})+" '"+String(dt.getFullYear()).slice(2) : dt.toLocaleDateString(undefined,{month:'short',day:'numeric'}); };
    const nt = Math.max(2, Math.min(9, Math.floor(pw/120)));
    for(let k=0;k<=nt;k++){ const i = Math.round(k/nt*(n-1)); g += `<text class="ax" x="${X(i).toFixed(1)}" y="${m.t+phh+18}" text-anchor="${k===0?'start':k===nt?'end':'middle'}">${esc(fmtX(d.dates[i]))}</text>`; }
    const idxOf = tk => CMP.tickers.indexOf(tk) >= 0 ? CMP.tickers.indexOf(tk) : d.tickers.indexOf(tk);
    const ends = [];
    const lines = d.series.map(s=>{
      const c = colorOf(idxOf(s.ticker)); let p = '', on = false, last = null;
      s.pct.forEach((v,i)=>{ if(v==null){ on=false; return; } p += (on?'L':'M')+X(i).toFixed(1)+' '+Y(v).toFixed(1); on=true; last=[i,v]; });
      if(last) ends.push({tk:s.ticker, c, y:Y(last[1]), v:last[1], x:X(last[0])});
      return `<path d="${p}" fill="none" style="stroke:${c}" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>`;
    }).join('');
    ends.sort((a,b)=>a.y-b.y);
    for(let k=1;k<ends.length;k++) if(ends[k].y - ends[k-1].y < 18) ends[k].y = ends[k-1].y + 18;
    const over = ends.length ? ends[ends.length-1].y - (m.t+phh) : 0;
    if(over > 0) ends.forEach(e=>e.y -= over);
    const endl = ends.map(e=>`<circle cx="${e.x.toFixed(1)}" cy="${Y(e.v).toFixed(1)}" r="3.5" style="fill:${e.c}"/>
      <text class="endl" x="${m.l+pw+10}" y="${e.y.toFixed(1)}" dy="4" style="fill:${e.c}">${esc(e.tk)} <tspan dx="4">${esc(pct1(e.v))}</tspan></text>`).join('');
    ch.innerHTML = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Normalised performance chart">
      ${g}${lines}${endl}<line class="dk-xh" id="dkXh" y1="${m.t}" y2="${m.t+phh}" style="display:none"/><g id="dkXd"></g>
      <rect x="${m.l}" y="${m.t}" width="${pw}" height="${phh}" fill="transparent" id="dkHit"/></svg><div class="dk-ctip" id="dkCtip"></div>`;
    const hit = document.getElementById('dkHit'), xh = document.getElementById('dkXh'), xd = document.getElementById('dkXd'), tip = document.getElementById('dkCtip');
    hit.onmousemove = e => {
      const r = ch.getBoundingClientRect(), mx = e.clientX - r.left;
      const i = Math.max(0, Math.min(n-1, Math.round((mx-m.l)/pw*(n-1)))), x = X(i);
      xh.setAttribute('x1', x); xh.setAttribute('x2', x); xh.style.display = '';
      const pts = d.series.map(s=>({tk:s.ticker, v:s.pct[i], p:s.close[i], c:colorOf(idxOf(s.ticker))})).filter(p=>p.v!=null).sort((a,b)=>b.v-a.v);
      xd.innerHTML = pts.map(p=>`<circle cx="${x}" cy="${Y(p.v).toFixed(1)}" r="4" style="fill:${p.c};stroke:var(--bg,#0D0A1C);stroke-width:2"/>`).join('');
      tip.innerHTML = `<div class="d">${esc(new Date(d.dates[i]+'T12:00:00').toLocaleDateString(undefined,{weekday:'short',month:'short',day:'numeric',year:'numeric'}))}</div>`
        + pts.map(p=>`<div class="r"><i style="background:${p.c}"></i><b>${esc(p.tk)}</b><span class="num ${cls(p.v)}">${esc(pct(p.v))}</span><span class="mutc num">${money(p.p)}</span></div>`).join('');
      tip.style.display = 'block';
      const tw = tip.offsetWidth; tip.style.left = (x + 16 + tw > W ? x - tw - 16 : x + 16) + 'px';
    };
    hit.onmouseleave = () => { xh.style.display='none'; xd.innerHTML=''; tip.style.display='none'; };
  }

  function drawMetrics(){
    const d = CMP.data, box = document.getElementById('dkMetrics'); if(!d || !box) return;
    const tks = d.tickers; if(!tks.length){ box.innerHTML = '<div class="pad mutc">No data.</div>'; return; }
    const M = d.metrics, R = RLBL[d.range]||d.range;
    const best = (k, hiGood=true) => { const v = tks.map(t=>M[t][k]).filter(x=>x!=null); if(v.length<2) return null; return hiGood ? Math.max(...v) : Math.min(...v); };
    const bRet = best('ret'), bVol = best('vol', false), bDd = best('mdd');
    const qb = (t) => { const g = M[t].quality_grade; return M[t].quality_score==null ? '<span class="mutc">—</span>' : `<span class="bdg q q-${esc((g||'na').toLowerCase())}">Q·${esc(g||'?')}</span> <span class="num">${M[t].quality_score}</span>`; };
    box.innerHTML = `<table class="dk-mt"><thead><tr><th>Ticker</th><th>Price</th><th>1D</th><th>1M</th><th>YTD</th><th>${esc(R)} return</th>
      <th>${T('volatility','Volatility')}</th><th>${T('max_drawdown','Max drawdown')}</th><th>Signal</th><th>${T('quality_score','Quality')}</th></tr></thead><tbody>
      ${tks.map(t=>{ const x = M[t], i = CMP.tickers.indexOf(t);
        return `<tr class="click" ${tkAttr(t)}><td><span class="sw" style="background:${colorOf(i<0?tks.indexOf(t):i)}"></span><span class="tk">${esc(t)}</span>${x.name?` <span class="mutc" style="font-size:11.5px">${esc(x.name)}</span>`:''}</td>
        <td class="num">${money(x.price)}</td><td class="num ${cls(x.d1)}">${pct(x.d1)}</td><td class="num ${cls(x.m1)}">${pct(x.m1)}</td><td class="num ${cls(x.ytd)}">${pct(x.ytd)}</td>
        <td class="num ${cls(x.ret)}"><b class="${x.ret!=null&&x.ret===bRet?'best':''}">${pct(x.ret)}</b></td>
        <td class="num"><span class="${x.vol!=null&&x.vol===bVol?'best':''}" title="Annualised standard deviation of ${d.interval==='1wk'?'weekly':'daily'} returns">${x.vol==null?'—':x.vol.toFixed(1)+'%'}</span></td>
        <td class="num neg"><span class="${x.mdd!=null&&x.mdd===bDd?'best':''}" title="${x.mdd_from?esc(`Peak ${fmtDay(x.mdd_from)} → low ${fmtDay(x.mdd_to)}`):''}">${x.mdd==null?'—':x.mdd.toFixed(1)+'%'}</span></td>
        <td>${x.rating?`<span class="rating ${ratingClass(x.rating)}">${esc(x.rating)}</span> <b class="num">${x.score}</b>`:'<span class="mutc">not scanned</span>'}</td>
        <td>${qb(t)}</td></tr>`; }).join('')}</tbody></table>
      <div class="dk-note">Underlined = best in the group (highest return, lowest volatility, shallowest drawdown). Signal and quality come from your latest scan.</div>`;
  }

  function drawCorr(){
    const d = CMP.data, box = document.getElementById('dkCorr'); if(!d || !box) return;
    const t = d.corr.tickers, M = d.corr.matrix, n = t.length;
    if(n < 2){ box.innerHTML = '<div class="pad mutc">Add a second ticker to see how they move together.</div>'; return; }
    const hi = tok('violet','#9B6BFF'), lo = tok('gold','#FFB338'), mid = tok('s2','#1C1735');
    const cell = v => { if(v==null) return `<div style="background:${mid}" class="mutc">—</div>`;
      const c = TM.diverge(v, 1, hi, lo, mid), dark = TM.lum(c.rgb) > 0.42;
      return `<div style="background:rgb(${c.rgb.join(',')});color:${dark?'var(--bg,#0D0A1C)':'var(--txt,#EEEAFF)'}" title="${v.toFixed(2)}">${v.toFixed(2)}</div>`; };
    const tkc = k => `<div class="h" style="color:${colorOf(CMP.tickers.indexOf(t[k])<0?k:CMP.tickers.indexOf(t[k]))}">${esc(t[k])}</div>`;
    let pairs = [];
    for(let i=0;i<n;i++) for(let j=i+1;j<n;j++) if(M[i][j]!=null) pairs.push([t[i],t[j],M[i][j]]);
    pairs.sort((a,b)=>b[2]-a[2]);
    const top = pairs[0], low = pairs[pairs.length-1];
    box.innerHTML = `<div class="dk-corr" style="grid-template-columns:56px repeat(${n},minmax(0,1fr))"><div class="h"></div>${t.map((_,k)=>tkc(k)).join('')}
      ${t.map((_,i)=>tkc(i)+M[i].map((v,j)=>i===j?`<div style="background:${mid}" class="mutc" title="Same ticker">1.00</div>`:cell(v)).join('')).join('')}</div>
      <div class="dk-note">1 = move in lockstep, 0 = unrelated, below 0 = tend to move opposite.
        ${top?`Most alike: <b>${esc(top[0])}</b>/<b>${esc(top[1])}</b> (${top[2].toFixed(2)})`:''}${low&&low!==top?` · least alike: <b>${esc(low[0])}</b>/<b>${esc(low[1])}</b> (${low[2].toFixed(2)})`:''}.
        Two holdings above ~0.8 don't diversify each other much.</div>`;
  }

  SF.views.compare = {icon:'compare', label:'Compare', section:'Intel', title:'Compare',
    sub:'Line up 2–5 tickers: performance, risk and how they move together', render: renderCompare};
  SF.cmds.push({label:'Compare tickers', icon:'compare', hint:'action', run:()=>go('compare')});

  // command palette: "compare NVDA AMD", "cmp nvda,amd" or "NVDA vs AMD"
  function parseCmd(q){
    q = String(q||'').trim();
    let m = /^(?:compare|cmp)\s+(.+)$/i.exec(q);
    if(!m){ m = /^\$?([a-z.]{1,6})\s+vs\.?\s+(.+)$/i.exec(q); if(m) m = [q, m[1]+' '+m[2]]; }
    if(!m) return null;
    const t = parseList(m[1].replace(/\bvs\.?\b/ig,' '));
    return t.length ? t : null;
  }
  document.addEventListener('keydown', e=>{
    if(e.key!=='Enter' || !e.target || e.target.id!=='q') return;
    const t = parseCmd(e.target.value); if(!t) return;
    e.preventDefault(); e.stopImmediatePropagation();
    e.target.value=''; e.target.blur(); document.getElementById('sres')?.classList.remove('open');
    openCompare(t);
  }, true);
  const sres = document.getElementById('sres'), qIn = document.getElementById('q');
  if(sres && qIn) new MutationObserver(()=>{
    const t = parseCmd(qIn.value), have = sres.querySelector('.dk-cmpq');
    if(!t){ if(have) have.remove(); return; }
    const lbl = `Compare ${t.join(', ')}`;
    if(have && have.dataset.l===lbl && sres.firstElementChild===have) return;
    if(have) have.remove();
    sres.insertAdjacentHTML('afterbegin', `<div class="sres dk-cmpq" data-l="${esc(lbl)}" onmousedown="SF.desk.compare(${esc(JSON.stringify(t))})">${ic('compare',14)}<span style="flex:1">${esc(lbl)}</span><span class="chip">action</span></div>`);
    sres.classList.add('open');
  }).observe(sres, {childList:true});

  // ========================================================== Streaks ======
  let STREAKS = null, streakReq = null;
  function loadStreaks(force){
    if(streakReq && !force) return streakReq;
    streakReq = fetch('/api/desk/streaks').then(r=>r.ok?r.json():null).then(d=>{ if(d) STREAKS=d; return STREAKS; }).catch(()=>STREAKS);
    return streakReq;
  }
  loadStreaks().then(()=>{   // first paint may have beaten us: redraw the table once so the badges appear
    try{ if(STATE.view==='signals' && STREAKS && Object.keys(STREAKS.tickers||{}).length && !document.querySelector('#view :focus')) renderSignals(); }catch{}
  });
  const flame = (sz=11) => ic('streak', sz);

  SF.badges.push(r => {
    const s = STREAKS && STREAKS.tickers && STREAKS.tickers[r.ticker];
    if(!s || !s.on_buy || s.buy_streak_days < 3) return '';
    const n = s.buy_streak_days;
    return `<span class="bdg dk-streak${n>=7?' hot':''}" title="${esc(`Rated Buy or better ${n} scan days running, since ${fmtDay(s.streak_since)}`)}">${flame(10)}${n}d</span>`;
  });

  function streakStrip(){
    const s = STREAKS, open = store.get('dkStreakOpen', true);
    const head = `<div class="panel-h"><h2>${flame(15)}Streaks</h2><span class="sub">${s&&s.as_of?`Scan days in a row rated Buy or better · as of ${fmtDay(s.as_of)}`:'Scan days in a row rated Buy or better'}</span><span class="spacer"></span>
      <button class="sm ghost" id="dkStrTog" aria-expanded="${open}">${open?'Hide':'Show'}</button></div>`;
    if(!open) return head;
    if(!s || (s.scan_days||0) < 2) return head + `<div class="pad mutc">Streaks need scans on at least two different days. ${s&&s.scan_days?'Come back after tomorrow\'s scan.':'Run a scan to start tracking.'}</div>`;
    const chip = (r, extra) => `<span class="dk-sc" ${tkAttr(r.ticker)}><b>${esc(r.ticker)}</b>${extra}</span>`;
    const lead = (s.leaders||[]).filter(r=>r.buy_streak_days>=2).slice(0,12).map(r=>chip(r, `<span class="fl">${flame(11)}${r.buy_streak_days}d</span><span class="rating ${ratingClass(r.rating)}" style="font-size:10px">${esc(r.rating)}</span>`)).join('');
    const nw = (s.new_today||[]).slice(0,10).map(r=>chip(r, `<span class="rating ${ratingClass(r.rating)}" style="font-size:10px">${esc(r.rating)}</span>${r.first_time?'<span class="chip">first time</span>':''}`)).join('');
    const dr = (s.dropped_today||[]).slice(0,10).map(r=>chip(r, `<span class="was">was ${esc(r.prev_rating)} ${r.prev_streak_days}d</span><span class="mutc">→ ${esc(r.rating||'off the list')}</span>`)).join('');
    return head + `<div class="cols">
      <div class="col"><h4>${ic('trend',12)} Longest current Buy streaks</h4><div class="dk-sl">${lead||`<span class="mutc">${(s.leaders||[]).length?'No streaks longer than a day yet.':'Nothing is on the Buy list right now.'}</span>`}</div></div>
      <div class="col"><h4>${ic('plus',12)} New to the Buy list ${s.prev_day?'since '+fmtDay(s.prev_day):'today'}</h4><div class="dk-sl">${nw||'<span class="mutc">No newcomers.</span>'}</div></div>
      <div class="col"><h4>${ic('x',12)} Dropped off</h4><div class="dk-sl">${dr||'<span class="mutc">Nobody fell off.</span>'}</div></div></div>`;
  }
  function bindStrip(){ const tog = document.getElementById('dkStrTog');
    if(tog) tog.onclick = () => { store.set('dkStreakOpen', !store.get('dkStreakOpen', true)); paintStrip(); }; }
  function paintStrip(){ const b = document.getElementById('dkStreaks'); if(b){ b.innerHTML = streakStrip(); bindStrip(); } }
  function ensureStrip(){
    if(STATE.view!=='signals') return;
    const v = V(); if(!v || document.getElementById('dkStreaks')) return;
    v.insertAdjacentHTML('afterbegin', `<div class="panel intel dk-streaks" id="dkStreaks" style="margin-bottom:14px">${streakStrip()}</div>`);
    bindStrip();
  }
  let strObs = null;
  (SF.after.signals = SF.after.signals || []).push(async () => {
    const before = STREAKS && STREAKS.as_of + '|' + STREAKS.scan_days + '|' + (STREAKS.leaders||[]).length;
    ensureStrip();
    if(!strObs){ strObs = new MutationObserver(()=>{ if(STATE.view==='signals' && !document.getElementById('dkStreaks')) ensureStrip(); }); strObs.observe(V(), {childList:true}); }
    await loadStreaks(true);
    const after = STREAKS && STREAKS.as_of + '|' + STREAKS.scan_days + '|' + (STREAKS.leaders||[]).length;
    if(after !== before && STATE.view==='signals'){
      paintStrip();
      if(!document.querySelector('#view :focus')) renderSignals();
    }
  });

  // ============================================================ drawer =====
  SF.drawer.push(async (tk, d, body) => {
    if(!body) return;
    // Compare button next to the drawer's actions
    const row = body.querySelector('button.sm') && body.querySelector('button.sm').parentElement;
    const other = tk==='SPY' ? 'QQQ' : 'SPY';
    if(row && !row.querySelector('.dk-cmpbtn')) row.insertAdjacentHTML('beforeend', `<button class="sm dk-cmpbtn" title="Compare ${esc(tk)} with ${other}" onclick="SF.desk.compare(${esc(JSON.stringify([tk, other]))})">${ic('compare',13)} Compare</button>`);
    // streak line
    const s0 = await loadStreaks();
    if(STATE.drawerTk!==tk) return;
    const s = s0 && s0.tickers && s0.tickers[tk]; if(!s || body.querySelector('.dk-dline')) return;
    let txt, cold = false;
    if(s.on_buy && s.buy_streak_days >= 2) txt = `On the Buy list <b>${s.buy_streak_days} days running</b> · first seen ${fmtDay(s.first_seen)}`;
    else if(s.on_buy) txt = `New to the Buy list today${s.first_seen!==s0.as_of?` · first seen ${fmtDay(s.first_seen)}`:''}`;
    else { cold = true; txt = `Seen on ${s.days_on_list} scan day${s.days_on_list===1?'':'s'} · best rating ${esc(s.best_rating||'—')} · first seen ${fmtDay(s.first_seen)}`; }
    if(!cold && s.best_rating==='Strong Buy' && s.rating!=='Strong Buy') txt += ' · peaked at Strong Buy';
    const html = `<div class="dk-dline${cold?' cold':''}"><span class="fl">${flame(14)}</span><span>${txt}</span></div>`;
    const anchor = body.querySelector('#extBox');
    if(anchor) anchor.insertAdjacentHTML('afterend', html); else body.insertAdjacentHTML('afterbegin', html);
  });

  SF.prefetch.push('/api/desk/streaks');

  // ========================================================== glossary =====
  SF.terms.push(
    {id:'correlation', term:'Correlation', cat:'risk', short:'How closely two stocks move together, from −1 (opposite) through 0 (unrelated) to 1 (lockstep).',
     body:'<p>Correlation compares the daily returns of two tickers. At 0.9 they rise and fall on the same days; at 0.1 one tells you little about the other; below 0 they tend to move opposite.</p>',
     why:'Owning five stocks that all correlate at 0.9 is closer to owning one big position. The Compare page shows the full matrix.', watch:'Correlations change — they tend to jump toward 1 in a crash, exactly when you wanted diversification.',
     where:['compare','Compare'], related:['volatility','max_drawdown']},
    {id:'volatility', term:'Volatility', cat:'risk', short:'How violently a price swings, as an annualised percentage.',
     body:'<p>The standard deviation of daily returns, scaled to a year (×√252). The S&amp;P 500 runs around 15–20%; a meme stock can top 100%.</p>',
     why:'Higher volatility means wider stops and smaller positions for the same risk.', watch:'It measures swings both ways, not just losses.',
     where:['compare','Compare'], related:['max_drawdown','correlation']},
    {id:'signal_streak', term:'Signal streak', cat:'scoring', short:'How many scan days in a row a ticker has been rated Buy or better.',
     body:'<p>A day counts when the ticker was rated Buy or Strong Buy in any scan that day. Days without a scan (weekends, app closed) don\'t break a streak unless the gap is longer than four days.</p>',
     why:'A one-day Buy is often a buzz spike. A streak means the case held up scan after scan.', watch:'Long streaks can also mean a crowded trade — check the price chart and quality score.',
     where:['signals','Signals'], related:[]}
  );
})();
