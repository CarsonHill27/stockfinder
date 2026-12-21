// desk module (v3.0) — see /static/sf-registry.js
// Market map (squarified treemap plus the sector rotation graph), Compare (seven chart
// modes, statistics, fundamentals) and Signal streaks (badges, Signals strip, drawer line).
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
  font-size:12px;min-width:200px;max-width:340px;opacity:0;transition:opacity .1s;box-shadow:0 12px 32px rgba(0,0,0,.45)}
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
.dk-plot{padding:12px 16px 6px;min-height:320px}
.dk-set{display:inline-flex;align-items:center;background:var(--s2);border:1px solid var(--line);border-radius:8px;font-size:12px;overflow:hidden}
.dk-set.on{border-color:var(--cyan)}.dk-set button{border:0;background:transparent;border-radius:0;padding:3px 8px;min-width:0;font-size:12px}.dk-set button+button{padding:3px 7px 3px 2px;color:var(--mut)}
.dk-bm td{color:var(--mut)}.dk-mt td{white-space:nowrap}#dkMetrics td,#dkMetrics th{padding-left:8px;padding-right:10px}#dkMetrics td:first-child,#dkMetrics th:first-child{padding-left:16px}#dkFund td{padding-top:5px;padding-bottom:5px}
.dk-br{flex-basis:100%;height:0}.dk-find{width:170px}.dk-bar label.lbl{display:inline-flex;align-items:center;gap:6px}.dk-bar select,.dk-quick select{padding:4px 8px;font-size:12.5px}
.dk-f.on{color:var(--txt);border-color:var(--cyan);background:color-mix(in srgb,var(--cyan) 14%,var(--s2))}
.tm-cell.dim{opacity:.16}.tm-spark{height:44px;margin:4px 0 6px}.tm-2{display:grid;grid-template-columns:1fr 1fr;gap:0 18px;margin-bottom:4px}.tm-2 u{text-decoration-color:var(--cyan);text-underline-offset:2px}.tm-hint{font-size:11px;color:var(--mut);margin-top:5px}
.dk-rrg{position:relative;flex:1;min-height:360px}.dk-rrg svg{position:absolute;inset:0}.dk-rrg text{font:11px var(--f-ui);fill:var(--mut);font-variant-numeric:tabular-nums}
.dk-rrg text.q{font:700 14px var(--f-display);opacity:.8}.dk-rrg text.s{font-weight:600;font-size:12px;fill:var(--txt);paint-order:stroke;stroke:var(--s1);stroke-width:3px}
.dk-qh{padding:9px 14px 5px;border-top:1px solid var(--line)}.dk-qh b{font-size:13px}.dk-qh small{display:block;color:var(--mut);font-size:11.5px;line-height:1.35}
.dk-row .num{margin-left:auto}
@media (max-width:1100px){.dk-rail{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));align-items:start}.dk-rail>:first-child{grid-column:1/-1}}
.dk-row.flat{cursor:default}.dk-row input{margin:0}
.dk-grid2{display:grid;align-items:start;grid-template-columns:minmax(0,1.5fr) minmax(320px,1fr);gap:14px}
@media (max-width:1300px){.dk-grid2{grid-template-columns:1fr}}
.dk-mt td,.dk-mt th{text-align:right}.dk-mt td:first-child,.dk-mt th:first-child{text-align:left}
.dk-mt .sw{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:8px;vertical-align:-1px}
.dk-mt .tk{font-family:var(--f-display,"Bricolage Grotesque Variable",system-ui,sans-serif);font-weight:800;font-stretch:90%;font-size:14px}
.dk-mt .best{box-shadow:0 2px 0 var(--gain)}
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

  // items: [{id, label, sub?, value, change, disp?, dim?, group?, ticker?, tip?}]  (tip = trusted HTML built by the caller;
  // disp = text to show when the colour value isn't the number to print; dim fades a tile)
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
        const lbl = String(it.label||''), area = cw*ch, shown = it.disp ?? opts.fmt(it.change);
        let fs = Math.max(11, Math.min(46, Math.sqrt(area)/6.2));
        fs = Math.min(fs, cw / Math.max(2.4, lbl.length*0.62));
        const showL = cw >= 38 && ch >= 22 && fs >= 9.5;
        const showV = showL && ch >= fs*2.1 + 10;
        const showS = showV && it.sub && ch >= fs*2.1 + 30 && cw >= 80;
        return `<div class="tm-cell${dark?' dark':''}${it.dim?' dim':''}" tabindex="0" role="button" data-i="${c.i}" aria-label="${esc(lbl)} ${esc(shown)}"
          style="left:${c.x}px;top:${c.y}px;width:${cw}px;height:${ch}px;background:rgb(${col.rgb.join(',')})">
          ${showL?`<div class="tm-l" style="font-size:${fs.toFixed(1)}px">${esc(lbl)}</div>`:''}
          ${showV?`<div class="tm-v" style="font-size:${Math.max(11, fs*0.48).toFixed(1)}px">${esc(shown)}</div>`:''}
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
  const MODES = [['sectors','Sectors','layers'],['holdings','Your holdings','portfolio'],['signals','Scanned stocks','signals']];
  const p1 = v => pct1(v), pt = v => v==null ? '—' : sgn(v,1)+' pts', n0 = v => v==null ? '—' : Math.round(v)+'', x1 = v => v==null ? '—' : v.toFixed(1)+'×';
  // Colour metrics. `mid` is the value painted neutral and `span` the distance to full colour.
  const METRICS = [
    {k:'d1', l:'1 day', mid:0, span:3, f:p1, say:'move today'}, {k:'w1', l:'1 week', mid:0, span:8, f:p1, say:'move this week'},
    {k:'m1', l:'1 month', mid:0, span:15, f:p1, say:'move this month'}, {k:'m3', l:'3 months', mid:0, span:25, f:p1, say:'move over 3 months'},
    {k:'ytd', l:'This year', mid:0, span:40, f:p1, say:'move this year'},
    {k:'rs_1m', l:'vs S&P, 1M', mid:0, span:10, f:pt, say:'1-month return minus the S&P 500\'s', term:'relative_strength'},
    {k:'rs_3m', l:'vs S&P, 3M', mid:0, span:20, f:pt, say:'3-month return minus the S&P 500\'s', term:'relative_strength'},
    {k:'vs50', l:'vs 50-day', mid:0, span:15, f:p1, say:'distance from the 50-day average', term:'trend_filter'},
    {k:'from_high', l:'From 52-week high', mid:-15, span:15, f:p1, say:'distance below the 52-week high', ends:['−30%','at the high']},
    {k:'rsi', l:'RSI', mid:50, span:25, f:n0, say:'14-day RSI: above 70 is stretched up, below 30 stretched down', ends:['25','75'], term:'rsi'},
    {k:'rvol', l:'Volume', mid:1, span:1.5, f:x1, say:'volume against its usual level', ends:['quiet','2.5×'], term:'rel_volume'},
    {k:'score', l:'Signal score', mid:50, span:30, f:n0, say:'signal score from the last scan', ends:['20','80'], term:'signal_score'},
    {k:'quality', l:'Investor score', mid:50, span:40, f:n0, say:'business quality score', ends:['10','90'], term:'quality_score'},
  ];
  const SIZES = {sectors:[['weight','Index weight'],['equal','Equal']], holdings:[['mv','Value held'],['equal','Equal']],
    signals:[['score','Signal score'],['mcap','Market cap'],['mentions','Mentions'],['equal','Equal']]};
  const MAPF = {q:'', buys:false, mine:false, degen:true, up:false};
  let mapTM = null, mapReq = 0;

  function sizeOf(it, mode, size){
    if(size==='equal') return 1;
    if(mode==='sectors') return SECTOR_WEIGHTS[it.ticker] || THEME_WEIGHT;
    const v = Number(it[size]); if(!(v>0)) return 0;
    return size==='mcap' || size==='mentions' ? Math.sqrt(v) : v;      // root, or one giant fills the map
  }
  function tipRows(rows){ return rows.map(([k,v,c])=>`<div class="r"><span>${k}</span><b class="${c||''}">${v}</b></div>`).join(''); }
  function mapTip(it, met){
    const L = [['1 day','d1'],['1 week','w1'],['1 month','m1'],['3 months','m3'],['This year','ytd'],['vs S&amp;P, 3M','rs_3m',pt],['vs 50-day','vs50'],['From high','from_high'],['RSI','rsi',n0],['Volume','rvol',x1]];
    return `<h5>${esc(it.label||it.ticker)} <small>${esc(it.label?it.ticker:it.name||'')}</small></h5>
      <div class="tm-spark">${(it.spark||[]).length>1?sparkline(it.spark,260,44,false):''}</div>
      <div class="tm-2">${tipRows(L.map(([l,k,f])=>[k===met.k?`<u>${l}</u>`:l, esc((f||p1)(it[k])), k==='rsi'||k==='rvol'?'':cls(it[k])]))}</div>
      ${tipRows([it.rating?['Signal',`<span class="rating ${ratingClass(it.rating)}">${esc(it.rating)}</span> ${esc(it.score)}`]:null, it.quality!=null?['Investor score',`${esc(it.grade||'')} ${esc(it.quality)}`]:null,
        it.mv!=null?['You hold',`${money(it.mv)} (${it.weight==null?'—':it.weight.toFixed(1)+'%'})`]:null, it.pl_pct!=null?['Your gain',pct1(it.pl_pct),cls(it.pl_pct)]:null].filter(Boolean))}
      <div class="tm-hint">3-month price${it.price!=null?`, now ${money(it.price)}`:''}. Click for more.</div>`;
  }

  function fitHeight(el){
    const c = document.getElementById('content'); if(!el || !c) return;
    const pb = parseFloat(getComputedStyle(c).paddingBottom)||0;
    const h = c.getBoundingClientRect().bottom - el.getBoundingClientRect().top - Math.min(pb, 24) + c.scrollTop;
    el.style.setProperty('--dk-h', Math.max(420, Math.floor(h))+'px');
  }
  const openCell = it => { if(SECTOR_WEIGHTS[it.ticker] || it.theme) SF.market.sector(it.ticker); else openTicker(it.ticker); };
  const setMapView = v => { STATE.sub = v==='rrg' ? 'rrg' : null; history.replaceState(null,'','#map'+(v==='rrg'?'/rrg':'')); renderMap(); };
  const viewSegs = v => `<div class="segs"><button class="seg ${v==='map'?'on':''}" data-view="map">${ic('tmap',13)} Map</button><button class="seg ${v==='rrg'?'on':''}" data-view="rrg">${ic('rotate',13)} Rotation</button></div>`;

  async function renderMap(){
    stopRrg();
    if(mapTM){ mapTM.destroy(); mapTM = null; }
    if(STATE.sub==='rrg') return renderRrg();
    const my = ++mapReq, mode = MODES.some(m=>m[0]===store.get('dkMapMode')) ? store.get('dkMapMode') : 'sectors';
    const sizes = SIZES[mode]; let size = store.get('dkMapSize-'+mode, sizes[0][0]); if(!sizes.some(s=>s[0]===size)) size = sizes[0][0];
    V().innerHTML = `<div class="dk-map" id="dkMap">
      <div class="panel intel dk-bar">${viewSegs('map')}
        <div class="segs">${MODES.map(([k,l,i])=>`<button class="seg ${mode===k?'on':''}" data-mode="${k}">${ic(i,13)} ${l}</button>`).join('')}</div>
        <label class="lbl">Colour <select id="dkMet">${METRICS.map(m=>`<option value="${m.k}">${esc(m.l)}</option>`).join('')}</select></label>
        <label class="lbl">Size <select id="dkSize">${sizes.map(([k,l])=>`<option value="${k}" ${k===size?'selected':''}>${l}</option>`).join('')}</select></label>
        <span class="spacer" style="flex:1"></span>
        <input id="dkFind" class="dk-find" type="search" placeholder="Highlight a name" aria-label="Highlight a name on the map" value="${esc(MAPF.q)}" autocomplete="off" spellcheck="false">
        <div class="dk-br"></div>
        <div class="dk-legend" id="dkLeg"></div><span class="lbl" id="dkMapSum"></span>
        ${mode==='signals'?`<span class="spacer" style="flex:1"></span><div class="chips">${[['buys','Buy or better'],['mine','Held or watched'],['up','Above 50-day'],['degen','Include degen']].map(([k,l])=>`<button class="chip dk-f ${MAPF[k]?'on':''}" data-f="${k}" aria-pressed="${MAPF[k]}">${l}</button>`).join('')}</div>`:''}
      </div>
      <div class="dk-body">
        <div class="panel intel dk-tmwrap"><div id="dkTm" class="tmap"><div class="tm-empty"><span><span class="loader"></span> Loading…</span></div></div></div>
        <div class="dk-rail" id="dkRail"></div>
      </div></div>`;
    const root = document.getElementById('dkMap');
    fitHeight(root);
    root.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>setMapView(b.dataset.view));
    root.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>{ store.set('dkMapMode',b.dataset.mode); renderMap(); });
    let d;
    try{ d = await api('/api/market/map?mode='+mode); }
    catch(e){ const t=document.getElementById('dkTm'); if(t && my===mapReq) t.innerHTML=`<div class="tm-empty">Couldn't load the map data: ${esc(e.message)}. Check your connection, then reopen this page.</div>`; return; }
    if(my!==mapReq || STATE.view!=='map' || !document.getElementById('dkTm')) return;
    const all = d.items||[], has = k => all.some(i=>i[k]!=null), sel = document.getElementById('dkMet');
    [...sel.options].forEach(o=>{ o.disabled = all.length>0 && !has(o.value); });
    let mk = store.get('dkMapMet','d1'); if(!METRICS.some(m=>m.k===mk) || (all.length && !has(mk))) mk = 'd1';
    sel.value = mk;
    const draw = () => {
      const met = METRICS.find(m=>m.k===sel.value) || METRICS[0], q = MAPF.q.trim().toLowerCase();
      const rows = all.filter(i => mode!=='signals' || ((!MAPF.buys || /Buy/.test(i.rating||'')) && (!MAPF.mine || STATE.held.has(i.ticker) || STATE.watched.has(i.ticker)) && (!MAPF.up || i.vs50>0) && (MAPF.degen || !i.is_degen)));
      const items = rows.map(it=>{ const v = it[met.k];
        return {id:it.ticker, ticker:it.ticker, src:it, raw:v, label: mode==='sectors'?it.label:it.ticker, sub: mode==='sectors'?it.ticker: mode==='holdings'?money(it.mv):it.rating?`${it.rating} · ${it.score}`:'',
          value:sizeOf(it,mode,size), change: v==null?null:v-met.mid, disp:met.f(v), dim: !!q && !`${it.ticker} ${it.label||''} ${it.name||''}`.toLowerCase().includes(q),
          group: mode==='sectors' ? (it.theme?'Themes & factors':'S&P 500 sectors') : mode==='signals' ? (it.sector||'Sector unknown') : undefined, tip:mapTip(it,met)}; });
      const empty = mode==='holdings' ? `<div>No holdings yet.<br><button class="sm" style="margin-top:8px" onclick="go('portfolio')">Add holdings on the Portfolio page</button></div>`
        : mode==='signals' ? (all.length ? 'No names match these filters.' : 'No signals yet. Run a scan (press S) and the map fills in.') : 'Sector data is unavailable right now.';
      const o = {clamp:met.span, groups:mode!=='holdings', empty, onClick:c=>openCell(c.src)};
      if(mapTM) mapTM.update(items, o); else mapTM = SF.treemap(document.getElementById('dkTm'), items, o);
      const ends = met.ends || [`−${met.span}${met.f===pt?' pts':'%'}`, `+${met.span}${met.f===pt?' pts':'%'}`];
      document.getElementById('dkLeg').innerHTML = `<span>${ends[0]}</span><i></i><span>${ends[1]}</span>`;
      const hid = items.filter(i=>!(i.value>0)).length;
      document.getElementById('dkMapSum').innerHTML = `Colour: ${met.term?T(met.term, esc(met.say)):esc(met.say)}${size==='mcap'||size==='mentions'?' · size is the square root':''}${mode==='sectors'&&size==='weight'?' · themes overlap the sectors, so they are equal-sized':''}${hid?` · ${hid} without a size hidden`:''}${d.demo?' · <span class="chip amb">demo prices</span>':''}`;
      rail(items, met, mode);
    };
    sel.onchange = () => { store.set('dkMapMet', sel.value); draw(); };
    document.getElementById('dkSize').onchange = e => { size = e.target.value; store.set('dkMapSize-'+mode, size); draw(); };
    const find = document.getElementById('dkFind');
    find.oninput = () => { MAPF.q = find.value; draw(); };
    find.onkeydown = e => { if(e.key!=='Enter') return; const q = find.value.trim().toLowerCase(); if(!q) return;
      const hit = all.find(i=>i.ticker.toLowerCase()===q) || all.find(i=>`${i.ticker} ${i.label||''} ${i.name||''}`.toLowerCase().includes(q)); if(hit) openCell(hit); else toast('That name isn\'t on this map.'); };
    root.querySelectorAll('[data-f]').forEach(b=>b.onclick=()=>{ const k=b.dataset.f; MAPF[k]=!MAPF[k]; b.classList.toggle('on',MAPF[k]); b.setAttribute('aria-pressed',MAPF[k]); draw(); });
    draw();
  }

  function rail(items, met, mode){
    const box = document.getElementById('dkRail'); if(!box) return;
    const has = items.filter(i=>i.raw!=null), hi = has.filter(i=>i.change>0).length, lo = has.filter(i=>i.change<0).length, tw = has.reduce((s,i)=>s+i.value,0);
    // a size-weighted average of overlapping themes means nothing, so sectors use the 11 sectors only
    const base = mode==='sectors' ? has.filter(i=>!i.src.theme) : has, bw = base.reduce((s,i)=>s+i.value,0), avg = bw ? base.reduce((s,i)=>s+i.value*i.raw,0)/bw : null;
    const sorted = has.slice().sort((a,b)=>b.raw-a.raw), n = Math.min(6, Math.floor(sorted.length/2)), diff = met.mid===0;
    const row = i => `<div class="dk-row" data-go="${esc(i.ticker)}"><b>${esc(i.ticker)}</b><span class="nm">${esc(i.label!==i.ticker?i.label:(i.src.name||''))}</span><span class="num ${diff?cls(i.raw):''}">${esc(i.disp)}</span></div>`;
    box.innerHTML = `<div class="panel ${mode==='holdings'?'yours':'intel'}"><div class="dk-breadth">
        <div class="lbl mutc" style="font-size:11.5px">Average, weighted by size: ${esc(met.l)}</div>
        <div class="dk-big num ${diff?cls(avg):''}">${esc(met.f(avg))}</div>
        <div class="bar"><i style="width:${has.length?hi/has.length*100:0}%;background:var(--gain,#22E5A0)"></i><i style="flex:1"></i><i style="width:${has.length?lo/has.length*100:0}%;background:var(--loss,#FF4D78)"></i></div>
        <div class="mutc" style="font-size:12px"><b class="pos">${hi}</b> ${diff?'up':'above'} · <b class="neg">${lo}</b> ${diff?'down':'below '+esc(met.f(met.mid))}, of ${has.length}${has.length<items.length?` (${items.length-has.length} have no reading)`:''}</div></div></div>
      ${n?`<div class="panel">${ph('trend','Highest')}${sorted.slice(0,n).map(row).join('')}</div><div class="panel">${ph('trend','Lowest')}${sorted.slice(-n).reverse().map(row).join('')}</div>`:''}
      ${mode==='sectors'?'<div class="mutc" style="font-size:12px;padding:0 4px">Click a sector to see the scanned names inside it and your exposure.</div>':''}`;
    box.onclick = e => { const r = e.target.closest('[data-go]'); if(r){ const it = items.find(i=>i.ticker===r.dataset.go); if(it) openCell(it.src); } };
  }
  addEventListener('resize', ()=>{ if(STATE && STATE.view==='map') fitHeight(document.getElementById('dkMap')); });

  // ---- relative rotation graph ----
  const QUAD = {Leading:['var(--gain)','Stronger than the S&P 500 and still improving.'], Weakening:['var(--gold)','Still stronger than the S&P, but the lead is shrinking.'],
                Lagging:['var(--loss)','Weaker than the S&P and getting worse.'], Improving:['var(--cyan)','Weaker than the S&P, but catching up.']};
  const quadOf = p => p[0]>=100 ? (p[1]>=100?'Leading':'Weakening') : (p[1]>=100?'Improving':'Lagging');
  const RRG = {d:null, i:0, timer:0, hot:null};
  function stopRrg(){ clearInterval(RRG.timer); RRG.timer = 0; const b=document.getElementById('dkPlay'); if(b) b.innerHTML = `${ic('play',13)} Play the year`; }

  async function renderRrg(){
    const my = ++mapReq;
    V().innerHTML = `<div class="dk-map" id="dkMap"><div class="panel intel dk-bar">${viewSegs('rrg')}
        <button class="sm" id="dkPlay">${ic('play',13)} Play the year</button>
        <input type="range" id="dkScrub" min="0" max="0" value="0" aria-label="Week" style="flex:1;min-width:160px;max-width:520px"><b class="num" id="dkWk" style="min-width:150px"></b>
        <label class="lbl">Tail <select id="dkTail">${[4,8,12].map(n=>`<option value="${n}">${n} weeks</option>`).join('')}</select></label>
        <span class="spacer" style="flex:1"></span><span class="lbl">${T('rrg','How to read this')}</span></div>
      <div class="dk-body"><div class="panel intel dk-tmwrap"><div id="dkRrg" class="dk-rrg"><div class="tm-empty"><span><span class="loader"></span> Loading…</span></div></div></div>
        <div class="dk-rail" id="dkRail"></div></div></div>`;
    const root = document.getElementById('dkMap'); fitHeight(root);
    root.querySelectorAll('[data-view]').forEach(b=>b.onclick=()=>setMapView(b.dataset.view));
    let d;
    try{ d = await api('/api/market/rrg'); }catch(e){ d = {items:[], weeks:[], note:e.message}; }
    const el = document.getElementById('dkRrg'); if(my!==mapReq || STATE.view!=='map' || !el) return;
    if(!(d.items||[]).length){ el.innerHTML = `<div class="tm-empty">The rotation graph needs about two years of sector prices, which aren't available right now.<br>${esc(d.note||'')}</div>`; return; }
    RRG.d = d; RRG.i = d.weeks.length-1;
    const off = new Set(store.get('dkRrgOff', d.items.filter(i=>i.theme).map(i=>i.symbol))), scrub = document.getElementById('dkScrub'), tail = document.getElementById('dkTail');
    tail.value = String(store.get('dkRrgTail', 8)); if(!tail.value) tail.value = '8';
    scrub.max = d.weeks.length-1; scrub.value = RRG.i;
    const paint = () => { drawRrg(el, off, +tail.value); const w = d.weeks[RRG.i]; document.getElementById('dkWk').textContent = `Week to ${fmtDay(w)}${RRG.i===d.weeks.length-1&&d.partial_week?' (so far)':''}`; };
    const list = () => {
      const seen = Object.fromEntries(Object.keys(QUAD).map(q=>[q,[]]));
      d.items.forEach(s=>{ if(s.quadrant) seen[s.quadrant].push(s); });
      const it = s => `<div class="dk-row" data-s="${esc(s.symbol)}"><input type="checkbox" ${off.has(s.symbol)?'':'checked'} aria-label="Show ${esc(s.label)}"><b>${esc(s.symbol)}</b><span class="nm">${esc(s.label)}</span><span class="mutc" style="font-size:11.5px" title="${s.from?`Was ${esc(s.from)} before`:''}">${s.weeks_in?`${s.weeks_in} wk`:''}</span></div>`;
      document.getElementById('dkRail').innerHTML = `<div class="panel">${ph('layers','Now','',`<button class="sm ghost" data-all="1">All</button><button class="sm ghost" data-all="0">Sectors only</button>`)}
        ${Object.entries(QUAD).map(([q,[c,txt]])=>`<div class="dk-qh"><b style="color:${c}">${q}</b><small>${txt}</small></div>${seen[q].map(it).join('')||'<div class="dk-row flat mutc">None</div>'}`).join('')}</div>
        <div class="mutc" style="font-size:12px;padding:0 4px;line-height:1.5">Groups usually travel clockwise, but not always. "wk" is how many weeks each has been in its quadrant. An open approximation of the JdK method.${d.missing&&d.missing.length?` No data for ${d.missing.map(esc).join(', ')}.`:''}${d.demo?' <span class="chip amb">demo prices</span>':''}</div>`;
    };
    document.getElementById('dkRail').onclick = e => {
      const all = e.target.closest('[data-all]'), r = e.target.closest('[data-s]');
      if(all){ off.clear(); if(all.dataset.all==='0') d.items.forEach(i=>i.theme&&off.add(i.symbol)); }
      else if(r && e.target.matches('input')){ const s=r.dataset.s; off.has(s)?off.delete(s):off.add(s); }
      else { if(r) SF.market.sector(r.dataset.s); return; }
      store.set('dkRrgOff',[...off]); if(all) list(); paint();
    };
    document.getElementById('dkRail').onmouseover = e => { const s = e.target.closest('[data-s]')?.dataset.s||null; if(s!==RRG.hot){ RRG.hot=s; hot(el); } };
    document.getElementById('dkRail').onmouseleave = () => { RRG.hot=null; hot(el); };
    scrub.oninput = () => { stopRrg(); RRG.i = +scrub.value; paint(); };
    tail.onchange = () => { store.set('dkRrgTail', +tail.value); paint(); };
    document.getElementById('dkPlay').onclick = () => {
      if(RRG.timer) return stopRrg();
      if(RRG.i >= d.weeks.length-1) RRG.i = 0;
      document.getElementById('dkPlay').textContent = 'Pause';
      RRG.timer = setInterval(()=>{ if(!el.isConnected || STATE.view!=='map') return stopRrg(); RRG.i++; scrub.value = RRG.i; paint(); if(RRG.i >= d.weeks.length-1) stopRrg(); }, 260);
    };
    el.onclick = e => { const g = e.target.closest('[data-s]'); if(g) SF.market.sector(g.dataset.s); };
    el.onmousemove = e => { const g = e.target.closest('[data-s]'), s = g?.dataset.s||null; if(s!==RRG.hot){ RRG.hot = s; hot(el); }
      if(!s) return SFViz.hideTip(); const it = d.items.find(x=>x.symbol===s), p = it.points[RRG.i]; if(!p) return;
      SFViz.tip(`<b>${esc(it.label)}</b> ${esc(s)}<div style="color:${QUAD[quadOf(p)][0]}">${quadOf(p)}</div><div>RS-ratio <b>${p[0].toFixed(1)}</b></div><div>RS-momentum <b>${p[1].toFixed(1)}</b></div>`, e); };
    el.onmouseleave = () => { RRG.hot=null; hot(el); SFViz.hideTip(); };
    new ResizeObserver(()=>{ if(el.isConnected && RRG.d===d) paint(); }).observe(el);
    list(); paint();
  }
  function hot(el){ el.querySelectorAll('g[data-s]').forEach(g=>{ g.style.opacity = RRG.hot && g.dataset.s!==RRG.hot ? .18 : 1; }); }

  function drawRrg(el, off, tail){
    const d = RRG.d, W = el.clientWidth, H = el.clientHeight; if(W<60||H<60) return;
    const on = d.items.filter(i=>!off.has(i.symbol)), m = {l:46,r:14,t:14,b:36}, iw = W-m.l-m.r, ih = H-m.t-m.b;
    if(!on.length){ el.innerHTML = '<div class="tm-empty">Tick a sector on the right to plot it.</div>'; return; }
    // one fixed scale for the whole year, centred on 100, so the animation doesn't rescale under you
    const all = on.flatMap(i=>i.points.filter(Boolean)), ex = k => Math.max(1, ...all.map(p=>Math.abs(p[k]-100)))*1.08, rx = ex(0), ry = ex(1);
    const X = v => m.l+(v-100+rx)/(2*rx)*iw, Y = v => m.t+(100+ry-v)/(2*ry)*ih, cx = X(100), cy = Y(100);
    const box = (q,x,y,w,h,tx,ty,a) => `<rect x="${x}" y="${y}" width="${w}" height="${h}" style="fill:${QUAD[q][0]}" opacity=".06"/><text x="${tx}" y="${ty}" text-anchor="${a}" class="q" style="fill:${QUAD[q][0]}">${q}</text>`;
    const tick = r => { const s=niceStep(2*r,6), o=[]; for(let v=Math.ceil((100-r)/s)*s; v<=100+r; v+=s) o.push(+v.toFixed(2)); return o; };
    let g = box('Improving',m.l,m.t,cx-m.l,cy-m.t,m.l+10,m.t+20,'start')+box('Leading',cx,m.t,m.l+iw-cx,cy-m.t,m.l+iw-10,m.t+20,'end')+box('Lagging',m.l,cy,cx-m.l,m.t+ih-cy,m.l+10,m.t+ih-10,'start')+box('Weakening',cx,cy,m.l+iw-cx,m.t+ih-cy,m.l+iw-10,m.t+ih-10,'end')
      + `<path d="M${cx} ${m.t}V${m.t+ih}M${m.l} ${cy}H${m.l+iw}" style="stroke:var(--line2)"/>`
      + tick(rx).map(v=>`<text x="${X(v)}" y="${H-20}" text-anchor="middle">${v}</text>`).join('') + tick(ry).map(v=>`<text x="${m.l-8}" y="${Y(v)+4}" text-anchor="end">${v}</text>`).join('')
      + `<text x="${m.l+iw/2}" y="${H-4}" text-anchor="middle">RS-ratio: stronger than the S&amp;P to the right</text><text transform="translate(11 ${m.t+ih/2}) rotate(-90)" text-anchor="middle">RS-momentum: improving upwards</text>`;
    const used = [];
    const place = (x,y,w) => { for(const [dx,dy,a] of [[9,4,0],[-9,4,1],[0,-10,.5],[0,18,.5],[9,16,0],[-9,-8,1]]){ const bx=x+dx-w*a, by=y+dy, b=[bx,by-11,bx+w,by+3];
        if(b[0]>m.l && b[2]<m.l+iw && !used.some(u=>b[0]<u[2]&&b[2]>u[0]&&b[1]<u[3]&&b[3]>u[1])){ used.push(b); return [bx,by]; } } return null; };
    const heads = on.map(s=>s.points[RRG.i]).filter(Boolean); heads.forEach(p=>used.push([X(p[0])-5,Y(p[1])-5,X(p[0])+5,Y(p[1])+5]));
    g += on.map(s=>{ const p = s.points[RRG.i]; if(!p) return '';
      const t = s.points.slice(Math.max(0,RRG.i-tail), RRG.i+1).filter(Boolean), c = QUAD[quadOf(p)][0], x = X(p[0]), y = Y(p[1]), lab = s.theme?s.symbol:s.label, w = lab.length*7+4, at = place(x,y,w);
      return `<g data-s="${esc(s.symbol)}" style="cursor:pointer">${t.slice(1).map((q,i)=>`<line x1="${X(t[i][0]).toFixed(1)}" y1="${Y(t[i][1]).toFixed(1)}" x2="${X(q[0]).toFixed(1)}" y2="${Y(q[1]).toFixed(1)}" style="stroke:${c}" stroke-width="2" stroke-linecap="round" opacity="${(.15+.7*(i+1)/t.length).toFixed(2)}"/>`).join('')}
        ${t.slice(0,-1).map((q,i)=>`<circle cx="${X(q[0]).toFixed(1)}" cy="${Y(q[1]).toFixed(1)}" r="2" style="fill:${c}" opacity="${(.2+.6*(i+1)/t.length).toFixed(2)}"/>`).join('')}
        <circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="6" style="fill:${c};stroke:var(--s1);stroke-width:2"/><circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="14" fill="transparent"/>${at?`<text class="s" x="${at[0].toFixed(1)}" y="${at[1].toFixed(1)}">${esc(lab)}</text>`:''}</g>`; }).join('');
    el.innerHTML = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Relative rotation graph, week to ${esc(d.weeks[RRG.i])}">${g}</svg>`;
    hot(el);
  }

  SF.views.map = {icon:'tmap', label:'Market map', section:'Intel', title:'Market map',
    sub:'Sectors, your holdings and scanned stocks, coloured by whatever you want to see', render: renderMap};
  SF.cmds.push({label:'Sector rotation graph', icon:'rotate', hint:'action', run:()=>go('map','rrg')});

  // ========================================================== Compare ======
  // The page's whole state lives in the hash so a view can be bookmarked or shared:
  //   #compare/NVDA,AMD;r=1y;m=ratio;w=63;p=NVDA~AMD
  const CMP = {tickers:[], range:'1y', mode:'perf', win:63, pair:[], data:null, fund:{}, req:0};
  const RANGES = [['1mo','1M'],['3mo','3M'],['6mo','6M'],['ytd','YTD'],['1y','1Y'],['2y','2Y'],['5y','5Y']];
  const RLBL = Object.fromEntries(RANGES), WINS = [[21,'1 month'],[63,'3 months'],[126,'6 months']];
  const CMODES = [['perf','Performance'],['dd','Drawdown'],['ratio','Ratio'],['corr','Correlation'],['vol','Volatility'],['risk','Risk and return'],['months','By month']];
  const SPYC = '#8E86B5';
  const idxOf = tk => { const i = CMP.tickers.indexOf(tk); return i<0 && CMP.data ? CMP.data.tickers.indexOf(tk) : i; };
  const colorOf = i => i<0 ? SPYC : SFViz.PAL[i % SFViz.PAL.length], colT = tk => colorOf(idxOf(tk));

  function parseList(s){ s=String(s||''); try{ s=decodeURIComponent(s); }catch{} return [...new Set(s.toUpperCase().split(/[\s,;+]+/).map(x=>x.replace(/^\$/,'')).filter(x=>x && x!=='VS' && TK_RE.test(x)))].slice(0,5); }
  function parseSub(sub){
    let s = String(sub||''); try{ s = decodeURIComponent(s); }catch{}
    const [list, ...rest] = s.split(';'), o = {tickers:parseList(list)};
    for(const kv of rest){ const [k,v] = kv.split('='); if(k==='r' && RLBL[v]) o.range = v; if(k==='m' && CMODES.some(m=>m[0]===v)) o.mode = v; if(k==='w' && WINS.some(w=>w[0]===+v)) o.win = +v;
      if(k==='p') o.pair = String(v).toUpperCase().split('~').filter(x=>TK_RE.test(x)).slice(0,2); }
    return o;
  }
  const cmpSub = () => CMP.tickers.join(',')+`;r=${CMP.range};m=${CMP.mode}`+(CMP.mode==='corr'||CMP.mode==='vol'?`;w=${CMP.win}`:'')+(/ratio|corr|months/.test(CMP.mode)&&CMP.pair.length?`;p=${CMP.pair.join('~')}`:'');
  function setHash(){ const s = CMP.tickers.length ? cmpSub() : ''; STATE.sub = s||null; const h = '#compare'+(s?'/'+s:''); if(location.hash!==h) history.replaceState(null,'',h);
    store.set('dkCmp', {tickers:CMP.tickers, range:CMP.range, mode:CMP.mode, win:CMP.win, pair:CMP.pair}); }
  function openCompare(list){ const t = parseList(Array.isArray(list)?list.join(','):list); if(typeof closeDrawer==='function') closeDrawer(); go('compare', t.length ? t.join(',')+';m=perf' : undefined); }
  SF.desk = Object.assign(SF.desk||{}, {compare: openCompare});

  function chipsHtml(){
    return CMP.tickers.map((t,i)=>`<span class="dk-chip" style="--c:${colorOf(i)}">${esc(t)}<button data-rm="${esc(t)}" aria-label="Remove ${esc(t)}" title="Remove">×</button></span>`).join('')
      + (CMP.tickers.length<5?`<input id="dkCmpIn" placeholder="${CMP.tickers.length?'Add ticker':'Type a ticker, e.g. NVDA'}" aria-label="Add a ticker to compare" maxlength="40" spellcheck="false" autocomplete="off">`:'<span class="mutc" style="font-size:11.5px;padding:0 6px">5 max</span>');
  }
  function quickHtml(){
    const pool = ['SPY','QQQ'].concat([...(STATE.held||[])].slice(0,4)).concat((STATE.recs||[]).filter(r=>/Buy/.test(r.rating||'')).slice(0,3).map(r=>r.ticker));
    const q = [...new Set(pool)].filter(t=>!CMP.tickers.includes(t)).slice(0,3), a = CMP.tickers[0];
    return (q.length && CMP.tickers.length<5 ? `<span class="mutc" style="font-size:11.5px">Add</span>${q.map(t=>`<button class="sm ghost" data-add="${esc(t)}">${ic('plus',11)} ${esc(t)}</button>`).join('')}` : '')
      + (a ? `<span class="mutc" style="font-size:11.5px;margin-left:6px">${esc(a)} against</span><button class="sm ghost" data-pre="etf">its sector</button><button class="sm ghost" data-pre="peers">its peers</button>` : '');
  }
  function setTickers(list, focus){ CMP.tickers = [...new Set(list)].slice(0,5); CMP.pair = CMP.pair.filter(t=>CMP.tickers.includes(t)); setHash(); bindCtl(); loadCompare(); if(focus) document.getElementById('dkCmpIn')?.focus(); }
  function bindCtl(){
    const box = document.getElementById('dkChips'); if(!box) return;
    box.innerHTML = chipsHtml();
    const qk = document.getElementById('dkQuick'); if(qk) qk.innerHTML = quickHtml();
    const inp = document.getElementById('dkCmpIn');
    if(inp){
      const commit = () => { const add = parseList(inp.value); inp.value=''; if(!add.length) return false;
        const next = [...new Set(CMP.tickers.concat(add))];
        if(next.length>5) toast('You can compare up to 5 tickers. Remove one first.');
        setTickers(next, true); return true; };
      inp.onkeydown = e => {
        if(e.key==='Enter' || e.key===',' || (e.key===' ' && inp.value.trim())){ const had = inp.value.trim(); e.preventDefault(); if(!commit() && e.key==='Enter' && had) toast('That doesn\'t look like a ticker. Use symbols like NVDA or BRK.B.'); }
        else if(e.key==='Backspace' && !inp.value && CMP.tickers.length) setTickers(CMP.tickers.slice(0,-1), true);
      };
      inp.onblur = () => { if(inp.isConnected && inp.value.trim()) commit(); };
    }
    box.onclick = e => { const b = e.target.closest('[data-rm]'); if(b) setTickers(CMP.tickers.filter(t=>t!==b.dataset.rm)); else document.getElementById('dkCmpIn')?.focus(); };
    if(qk) qk.onclick = async e => {
      const b = e.target.closest('[data-add]'), p = e.target.closest('[data-pre]');
      if(b) return setTickers(CMP.tickers.concat(b.dataset.add));
      if(!p) return;
      const a = CMP.tickers[0]; let d; p.disabled = true;
      try{ d = await api('/api/market/peers/'+encodeURIComponent(a)); }catch(x){ return toast(x.message); }finally{ p.disabled = false; }
      if(p.dataset.pre==='etf'){ if(!d.etf) return toast(`No sector is on file for ${a}, so there's no sector fund to compare with.`); return setTickers([a, d.etf, 'SPY']); }
      if(!(d.peers||[]).length) return toast(`No other scanned stock shares a sector with ${a}. Peers come from your last scan.`);
      setTickers([a].concat(d.peers.slice(0,4)));
    };
    paintSets();
  }
  // saved sets are just remembered hashes
  function paintSets(){
    const box = document.getElementById('dkSets'); if(!box) return;
    const sets = store.get('dkCmpSets', []), cur = cmpSub(), saved = sets.includes(cur);
    const name = s => { const o = parseSub(s); return `${o.tickers.join(', ')} <span class="mutc">${esc(RLBL[o.range]||'')} ${esc((CMODES.find(m=>m[0]===o.mode)||[])[1]||'').toLowerCase()}</span>`; };
    box.innerHTML = `${sets.map((s,i)=>`<span class="dk-set${s===cur?' on':''}"><button data-open="${i}">${name(s)}</button><button data-del="${i}" aria-label="Remove this saved set">×</button></span>`).join('')}
      ${CMP.tickers.length&&!saved?`<button class="sm ghost" data-save="1">${ic('plus',11)} Save this view</button>`:''}<button class="sm ghost" data-copy="1">Copy link</button>`;
    box.onclick = e => {
      const o = e.target.closest('[data-open]'), x = e.target.closest('[data-del]');
      if(o) return go('compare', sets[+o.dataset.open]);
      if(x){ sets.splice(+x.dataset.del,1); store.set('dkCmpSets',sets); return paintSets(); }
      if(e.target.closest('[data-save]')){ store.set('dkCmpSets', [cur].concat(sets).slice(0,12)); return paintSets(); }
      if(e.target.closest('[data-copy]')) (navigator.clipboard?.writeText(location.href)||Promise.reject()).then(()=>toast('Link copied. It opens this exact view.'), ()=>toast('Copying is blocked here. The address bar has the same link.'));
    };
  }

  async function renderCompare(){
    const h = parseSub(STATE.sub), old = store.get('dkCmp', null) || {tickers:store.get('dkCmpT', null)}, ok = parseSub((old.tickers||[]).join(',')+`;r=${old.range};m=${old.mode};w=${old.win};p=${(old.pair||[]).join('~')}`);
    const base = Object.assign({range:'1y', mode:'perf', win:63, pair:[]}, ok);
    CMP.tickers = h.tickers.length ? h.tickers : base.tickers.length ? base.tickers : ['NVDA','AMD','SPY'];
    CMP.range = h.range||base.range; CMP.mode = h.mode||base.mode; CMP.win = h.win||base.win; CMP.pair = (h.pair||base.pair||[]).filter(t=>CMP.tickers.includes(t)||t==='SPY');
    CMP.data = null; setHash();
    V().innerHTML = `<div class="dk-cmp" id="dkCmp">
      <div class="panel intel">
        <div class="dk-ctl"><div class="dk-chips" id="dkChips"></div><div class="dk-quick" id="dkQuick"></div><span class="spacer" style="flex:1"></span><span id="dkDemo"></span>
          <div class="segs">${RANGES.map(([k,l])=>`<button class="seg ${CMP.range===k?'on':''}" data-rng="${k}">${l}</button>`).join('')}</div></div>
        <div class="dk-ctl"><div class="segs">${CMODES.map(([k,l])=>`<button class="seg ${CMP.mode===k?'on':''}" data-m="${k}">${l}</button>`).join('')}</div><div id="dkOpts" class="dk-quick"></div>
          <span class="spacer" style="flex:1"></span><div class="dk-quick" id="dkSets"></div></div>
        <div class="dk-plot"><div id="dkChart"><div class="mutc"><span class="loader"></span> Loading prices…</div></div></div>
        <div id="dkSay" class="dk-note"></div>
      </div>
      <div class="panel">${ph('scale','Side by side','',`<span class="mutc" style="font-size:11.5px" id="dkStatSub"></span>`)}<div class="scroll" id="dkMetrics"><div class="pad mutc"><span class="loader"></span></div></div></div>
      <div class="dk-grid2">
        <div class="panel">${ph('book','Fundamentals','latest reported figures')}<div class="scroll" id="dkFund"><div class="pad mutc"><span class="loader"></span></div></div></div>
        <div class="panel">${ph('layers',`${T('correlation','Correlation')}`,'daily returns over the range')}<div id="dkCorr"><div class="pad mutc"><span class="loader"></span></div></div></div>
      </div></div>`;
    const seg = (attr, fn) => document.querySelectorAll(`#dkCmp [data-${attr}]`).forEach(b=>b.onclick=()=>{ document.querySelectorAll(`#dkCmp [data-${attr}]`).forEach(x=>x.classList.toggle('on', x===b)); fn(b.dataset[attr]); });
    seg('rng', v=>{ CMP.range=v; setHash(); paintSets(); loadCompare(); });
    seg('m', v=>{ CMP.mode=v; setHash(); paintSets(); drawChart(); });
    bindCtl();
    await loadCompare();
  }

  async function loadCompare(){
    const my = ++CMP.req, ch = document.getElementById('dkChart'); if(!ch) return;
    const set = (id, html) => { const e=document.getElementById(id); if(e) e.innerHTML = html; };
    if(!CMP.tickers.length){ CMP.data=null; ch.innerHTML = `<div class="tm-empty">Add up to five tickers above to compare how they've moved.</div>`; ['dkMetrics','dkCorr','dkFund','dkSay','dkOpts'].forEach(i=>set(i,'')); return; }
    ch.style.opacity = CMP.data ? .55 : 1;
    let d;
    try{ d = await api(`/api/market/compare?tickers=${encodeURIComponent(CMP.tickers.join(','))}&range=${CMP.range}&win=${CMP.win}`); }
    catch(e){ if(my!==CMP.req) return; CMP.data=null; ch.style.opacity=1; ch.innerHTML = `<div class="tm-empty">Couldn't load prices: ${esc(e.message)}</div>`; ['dkMetrics','dkCorr','dkFund','dkSay','dkOpts'].forEach(i=>set(i,'')); return; }
    if(my!==CMP.req || STATE.view!=='compare') return;
    CMP.data = d; ch.style.opacity = 1;
    set('dkDemo', d.demo ? `<span class="chip amb" title="Offline demo mode: made-up prices">demo prices</span>` : '');
    drawChart(); drawMetrics(); drawCorr(); drawFund(my);
  }

  function niceStep(span, n){ const raw = span/Math.max(1,n), p = Math.pow(10, Math.floor(Math.log10(raw))), f = raw/p;
    return (f<=1?1:f<=2?2:f<=2.5?2.5:f<=5?5:10)*p; }
  const n2 = v => v==null ? '—' : v.toFixed(2), wLbl = () => (WINS.find(w=>w[0]===CMP.win)||[])[1];

  function drawChart(){
    const d = CMP.data, ch = document.getElementById('dkChart'), say = document.getElementById('dkSay'), opt = document.getElementById('dkOpts'); if(!d || !ch) return;
    const tk = d.tickers, m = CMP.mode, H = Math.max(300, Math.round(innerHeight*.42)), pts = a => d.dates.map((t,i)=>[t, a[i]]), S = (o,names) => names.map(t=>({name:t, color:colT(t), pts:pts(o[t])}));
    const notes = [];
    if((d.missing||[]).length) notes.push(`No price history for ${d.missing.map(esc).join(', ')}. Check the symbol, or Yahoo may not cover it.`);
    Object.entries(d.late||{}).forEach(([t,x])=>notes.push(`${esc(t)} only has prices from ${fmtDay(x)} ${x.slice(0,4)}, so its line starts there and its figures cover less time.`));
    if(!tk.length){ opt.innerHTML=''; ch.innerHTML = '<div class="tm-empty">None of these tickers have price history in this range.</div>'; say.innerHTML = notes.join(' '); return; }
    const other = tk.concat(tk.includes('SPY')?[]:['SPY']);
    let [A, B] = CMP.pair; if(!tk.includes(A)) A = tk[0]; if(m==='corr'){ B = null; } else if(!tk.includes(B) || B===A) B = tk.find(t=>t!==A);
    const pick = (id, list, v, lab) => `<select id="${id}" aria-label="${lab}">${list.map(t=>`<option ${t===v?'selected':''}>${esc(t)}</option>`).join('')}</select>`;
    opt.innerHTML = m==='ratio' && tk.length>1 ? `${pick('dkA',tk,A,'First ticker')}<span class="mutc">divided by</span>${pick('dkB',tk.filter(t=>t!==A),B,'Second ticker')}<button class="sm ghost" id="dkSwap">Swap</button>`
      : m==='corr' ? `${pick('dkA',tk,A,'Ticker')}<span class="mutc">with the others, window</span>${winSel()}` : m==='vol' ? `<span class="mutc">Window</span>${winSel()}` : m==='months' ? pick('dkA',tk,A,'Ticker') : '';
    function winSel(){ return `<select id="dkWin" aria-label="Rolling window">${WINS.map(([n,l])=>`<option value="${n}" ${n===CMP.win?'selected':''}>${l}</option>`).join('')}</select>`; }
    const on = (id, fn) => { const e=document.getElementById(id); if(e) e[id==='dkSwap'?'onclick':'onchange'] = () => { fn(e.value); setHash(); paintSets(); }; };
    on('dkA', v=>{ CMP.pair=[v, v===B?A:B].filter(Boolean); drawChart(); }); on('dkB', v=>{ CMP.pair=[A,v]; drawChart(); }); on('dkSwap', ()=>{ CMP.pair=[B,A]; drawChart(); });
    on('dkWin', v=>{ CMP.win=+v; loadCompare(); });
    const wk = d.range==='5y' ? ' The line uses weekly points.' : '', box = document.createElement('div'); ch.replaceChildren(box);
    let txt = '';
    if(m==='perf'){ SFViz.line(box, {height:H, fmtY:pct1, series:S(d.pct,tk), legend:true, hlines:[{y:0}]}); txt = `Everything starts at 0% on ${fmtDay(d.dates[0])} ${d.dates[0].slice(0,4)}. Prices are adjusted for splits.${wk}`; }
    else if(m==='dd'){ SFViz.line(box, {height:H, fmtY:pct1, series:S(d.dd,tk), legend:true, yMax:0}); txt = `How far each one was below its highest close since the range began. ${T('max_drawdown','Drawdown')} is the loss a holder who bought at the high was sitting on.${wk}`; }
    else if(m==='vol'){ SFViz.line(box, {height:H, fmtY:v=>v==null?'—':v.toFixed(0)+'%', series:S(d.vol,tk), legend:true, yMin:0}); txt = `${T('volatility','Volatility')} over the past ${wLbl()}, scaled to a year. It uses data from before the range too, so the line starts right away.`; }
    else if(m==='corr'){ const o = other.filter(t=>t!==A), c = d.corr[A]||{};
      if(!o.length) box.innerHTML = '<div class="tm-empty">Add another ticker to see how they move together.</div>';
      else { SFViz.line(box, {height:H, fmtY:n2, series:o.map(t=>({name:`${A} with ${t}`, color:colT(t), dash:t==='SPY'&&!tk.includes('SPY'), pts:pts(c[t]||[])})), legend:true, hlines:[{y:0,label:'unrelated'}], yMax:1.02, empty:'Not enough shared history for this window.'});
        txt = `${T('rolling_correlation','Rolling correlation')} of ${esc(A)}'s daily returns with each of the others over the past ${wLbl()}. 1 is lockstep, 0 is unrelated.`; } }
    else if(m==='ratio'){ const r = B && d.ratios[`${A}/${B}`];
      if(!r || !r.ratio) box.innerHTML = `<div class="tm-empty">${tk.length<2?'Add a second ticker to chart one divided by the other.':'These two don\'t share enough trading days in this range.'}</div>`;
      else { const L = k => r.mean + k*r.sd, f = v => v==null?'—':Math.abs(v)>=100?v.toFixed(0):Math.abs(v)>=1?v.toFixed(3):v.toFixed(4);
        SFViz.line(box, {height:H, fmtY:f, legend:false, series:[{name:`${A}/${B}`, color:colT(A), pts:pts(r.ratio)}], bands:[], hlines:[{y:r.mean,label:'Average',color:'var(--mut)'},{y:L(1),label:'+1σ'},{y:L(-1),label:'−1σ'},{y:L(2),label:'+2σ',color:'var(--warn)'},{y:L(-2),label:'−2σ',color:'var(--warn)'}]});
        txt = `${T('price_ratio','Ratio')} now ${f(r.last)}${r.z!=null?`, ${Math.abs(r.z).toFixed(1)} standard deviations ${r.z>=0?'above':'below'} its average for the range`:''}, and higher than or equal to ${Math.round(r.pct)}% of readings. ${esc(A)} ${r.chg>=0?'beat':'lagged'} ${esc(B)} by ${Math.abs(r.chg).toFixed(1)}% since the start. The average and bands use the whole range, so they describe the past and aren't a signal.`; } }
    else if(m==='risk'){ const yr = other.every(t=>d.stats[t]&&d.stats[t].cagr!=null), get = t => d.stats[t] ? (yr?d.stats[t].cagr:d.stats[t].ret) : null;
      SFViz.scatter(box, {height:H, xLabel:'Volatility, % a year', yLabel:yr?'Growth, % a year':'Return over the range, %', fmtX:v=>v==null?'—':v.toFixed(0)+'%', fmtY:v=>v==null?'—':v.toFixed(0)+'%', y0:0, points:other.map(t=>({x:d.stats[t]&&d.stats[t].vol, y:get(t), label:t, r:8, color:colT(t), onclick:()=>openTicker(t)})), empty:'Needs at least three weeks of prices.'});
      txt = `Up and to the left is more return for less swinging. ${yr?'':'Ranges under a year show the plain return, because scaling a short run up to a year exaggerates it. '}Where a dot lands depends a lot on the range, so try more than one.`; }
    else if(m==='months'){ const ms = d.months[A]||[], N = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'], ys = [...new Set(ms.map(x=>x.y))].sort((a,b)=>b-a);
      if(!ms.length) box.innerHTML = '<div class="tm-empty">Needs at least two month-ends of prices.</div>';
      else { const at = (y,k)=>ms.find(x=>x.y===y&&x.m===k+1), rows = ys.map(y=>N.map((_,k)=>{ const x=at(y,k); return x?x.ret:null; }));
        const full = k => ms.filter(x=>x.m===k+1&&!x.partial).map(x=>x.ret), avg = N.map((_,k)=>{ const v=full(k); return v.length>=2?v.reduce((s,x)=>s+x,0)/v.length:null; });
        const yr = ys.map(y=>{ const v=ms.filter(x=>x.y===y); return v.length?(v.reduce((s,x)=>s*(1+x.ret/100),1)-1)*100:null; }), yn = ys.map(y=>ms.filter(x=>x.y===y).length);
        SFViz.heat(box, {rows:ys.map((y,i)=>yn[i]<12?`${y}*`:String(y)).concat('Average'), cols:N.concat('Year'), values:rows.map((r,i)=>r.concat(yr[i])).concat([avg.concat(null)]), max:20, fmt:v=>sgn(v,1),
          tip:(r,c,v)=> r===ys.length ? `Average ${N[c]} over ${full(c).length} years <b>${sgn(v,1)}%</b>` : c===12 ? `${ys[r]}, ${yn[r]} months <b>${sgn(v,1)}%</b>` : `${N[c]} ${ys[r]}${at(ys[r],c)?.partial?' (month not finished)':''} <b>${sgn(v,1)}%</b>`});
        txt = `${esc(A)}'s return in each calendar month, using all ${ms.length} months loaded whatever range is picked. * marks a year with fewer than 12 months here. ${ys.length} years is far too few to call any month good or bad.`; } }
    say.innerHTML = [txt].concat(notes).filter(Boolean).join(' ');
  }

  // Marks the best value in a row or column. Ties share it; one value alone isn't "best".
  function bestOf(vals, dir){ const v = vals.filter(x=>x!=null&&isFinite(x)); if(!dir || v.length<2) return null; const b = dir>0?Math.max(...v):Math.min(...v); return v.every(x=>x===b)?null:b; }

  function drawMetrics(){
    const d = CMP.data, box = document.getElementById('dkMetrics'); if(!d || !box) return;
    if(!d.tickers.length){ box.innerHTML = '<div class="pad mutc">No data.</div>'; return; }
    const R = RLBL[d.range]||d.range, own = d.tickers, rows = own.concat(own.includes('SPY')?[]:['SPY']), M = d.stats, P = v => v==null?'—':v.toFixed(1)+'%', mon = x => x?`<span title="${esc(new Date(x.y,x.m-1,15).toLocaleDateString(undefined,{month:'long',year:'numeric'}))}">${pct1(x.ret)}</span>`:'—';
    document.getElementById('dkStatSub').innerHTML = `${esc(R)} to ${fmtDay(d.as_of)}`;
    const C = [['Return', s=>s.ret, 1, v=>`<b class="${cls(v)}">${pct1(v)}</b>`], [T('cagr','A year'), s=>s.cagr, 1, v=>pct1(v)], [T('volatility','Volatility'), s=>s.vol, -1, P], [T('sharpe','Return / risk'), s=>s.sharpe, 1, n2], [T('sortino','Sortino'), s=>s.sortino, 1, n2],
      [T('beta','Beta'), s=>s.beta, 0, n2], [T('max_drawdown','Max drawdown'), s=>s.dd&&s.dd.pct, 1, (v,s)=>v==null?'—':`<span title="${s.dd.peak?`${fmtDay(s.dd.peak)} ${s.dd.peak.slice(0,4)} to ${fmtDay(s.dd.trough)} ${s.dd.trough.slice(0,4)}`:''}">${P(v)}</span>`],
      [T('recovery_time','Recovery'), s=>null, 0, (v,s)=>!s.dd||!s.dd.peak?'—':s.dd.recovered?`${s.dd.recovery_days} days`:'<span class="amb">not yet</span>'],
      [T('capture','Up capture'), s=>s.capture&&s.capture.up, 1, (v,s)=>v==null?'—':`<span title="${s.capture.up_n} weeks">${v.toFixed(0)}</span>`], ['Down capture', s=>s.capture&&s.capture.down, -1, (v,s)=>v==null?'—':`<span title="${s.capture.down_n} weeks">${v.toFixed(0)}</span>`],
      ['Best month', s=>s.best_month&&s.best_month.ret, 0, (v,s)=>mon(s.best_month)], ['Worst month', s=>s.worst_month&&s.worst_month.ret, 0, (v,s)=>mon(s.worst_month)]];
    const best = C.map(c=>bestOf(own.map(t=>c[1](M[t]||{})), c[2]));
    box.innerHTML = `<table class="dk-mt"><thead><tr><th>Ticker</th><th>Price</th>${C.map(c=>`<th>${c[0]}</th>`).join('')}<th>Signal</th></tr></thead><tbody>
      ${rows.map(t=>{ const s = M[t]||{}, bm = !own.includes(t);
        return `<tr class="click${bm?' dk-bm':''}" ${tkAttr(t)}><td><span class="sw" style="background:${colT(t)}"></span><span class="tk">${esc(t)}</span> <span class="mutc" style="font-size:11.5px">${bm?'for reference':esc(s.name||'')}</span></td><td class="num">${money(s.price)}</td>
        ${C.map((c,i)=>{ const v = c[1](s); return `<td class="num">${!bm&&v!=null&&v===best[i]?`<span class="best">${c[3](v,s)}</span>`:c[3](v,s)}</td>`; }).join('')}
        <td>${s.rating?`<span class="rating ${ratingClass(s.rating)}">${esc(s.rating)}</span> <b class="num">${esc(s.score)}</b>`:'<span class="mutc">not scanned</span>'}</td></tr>`; }).join('')}</tbody></table>
      <div class="dk-note">Underlined is the best of your tickers. Return / risk needs about three months of data, yearly growth a full year, and up and down capture ten weeks each way. None of it adjusts for dividends or cash interest.</div>`;
  }

  const FROWS = [
    ['Investor score', d=>d.q.score, 1, (v,d)=>`${esc(d.q.grade||'')} ${v}`, 'quality_score'], ['Market cap', d=>d.f.market_cap, 0, v=>capM(v), 'market_cap'],
    ['Price / earnings', d=>d.f.pe>0?d.f.pe:null, -1, v=>v.toFixed(1), 'pe'], ['Forward P/E', d=>d.f.forward_pe>0?d.f.forward_pe:null, -1, v=>v.toFixed(1)], ['PEG', d=>d.f.peg>0?d.f.peg:null, -1, v=>v.toFixed(2), 'peg'],
    ['Price / sales', d=>d.f.price_to_sales, -1, v=>v.toFixed(1)], ['Free cash flow yield', d=>d.f.fcf_yield, 1, 'p'], ['Revenue growth', d=>d.f.revenue_growth, 1, 'p'], ['Earnings growth', d=>d.f.earnings_growth, 1, 'p'],
    ['Operating margin', d=>d.f.operating_margin, 1, 'p'], ['Net margin', d=>d.f.profit_margin, 1, 'p'], ['Return on equity', d=>d.f.roe, 1, 'p'], ['Debt / equity', d=>d.f.debt_to_equity>=0?d.f.debt_to_equity:null, -1, v=>v.toFixed(2)+'×'],
    ['Current ratio', d=>d.f.current_ratio, 0, v=>v.toFixed(1)]];
  async function drawFund(my){
    const box = document.getElementById('dkFund'), t = CMP.data.tickers; if(!box) return;
    const got = await Promise.all(t.map(k=>api('/api/quality/'+encodeURIComponent(k)).then(d=>({f:d.fundamentals||{}, q:d.quality||{}}), ()=>({f:{}, q:{}}))));
    if(my!==CMP.req || !box.isConnected) return;
    const has = got.map(g=>FROWS.some(r=>r[0]!=='Market cap'&&r[1](g)!=null)), none = t.filter((_,i)=>!has[i]), cols = t.map((k,i)=>[k,got[i]]).filter((_,i)=>has[i]);
    if(!cols.length){ box.innerHTML = '<div class="pad mutc">No company figures for these. Funds and coins don\'t report earnings, and Yahoo may be unavailable.</div>'; return; }
    const fmt = f => f==='p' ? v=>pct1(v*100) : f;
    box.innerHTML = `<table class="dk-mt"><thead><tr><th></th>${cols.map(([k])=>`<th style="color:${colT(k)}">${esc(k)}</th>`).join('')}</tr></thead><tbody>
      ${FROWS.map(([l,get,dir,f,term])=>{ const v = cols.map(([,g])=>{ const x=get(g); return x==null||!isFinite(x)?null:Number(x); }); if(v.every(x=>x==null)) return ''; const b = bestOf(v,dir);
        return `<tr><td>${term?T(term,l):l}</td>${v.map((x,i)=>`<td class="num">${x==null?'—':`<span class="${x===b?'best':''}">${fmt(f)(x,cols[i][1])}</span>`}</td>`).join('')}</tr>`; }).join('')}</tbody></table>
      <div class="dk-note">Underlined is the cheapest, fastest-growing or most profitable of the group. Cheap can be cheap for a reason, and ratios compare best within one industry. A dash means not reported, or a loss for P/E.${none.length?` No company figures for ${none.map(esc).join(', ')}.`:''}</div>`;
  }

  function drawCorr(){
    const d = CMP.data, box = document.getElementById('dkCorr'); if(!d || !box) return;
    const t = d.tickers, M = d.matrix, n = t.length;
    if(n < 2){ box.innerHTML = '<div class="pad mutc">Add a second ticker to see how they move together.</div>'; return; }
    const hi = tok('violet','#9B6BFF'), lo = tok('gold','#FFB338'), mid = tok('s2','#1C1735');
    const cell = v => { if(v==null) return `<div style="background:${mid}" class="mutc">—</div>`;
      const c = TM.diverge(v, 1, hi, lo, mid), dark = TM.lum(c.rgb) > 0.42;
      return `<div style="background:rgb(${c.rgb.join(',')});color:${dark?'var(--bg,#0D0A1C)':'var(--txt,#EEEAFF)'}">${v.toFixed(2)}</div>`; };
    const tkc = k => `<div class="h" style="color:${colT(t[k])}">${esc(t[k])}</div>`;
    let pairs = [];
    for(let i=0;i<n;i++) for(let j=i+1;j<n;j++) if(M[i][j]!=null) pairs.push([t[i],t[j],M[i][j]]);
    pairs.sort((a,b)=>b[2]-a[2]);
    const top = pairs[0], low = pairs[pairs.length-1];
    box.innerHTML = `<div class="dk-corr" style="grid-template-columns:56px repeat(${n},minmax(0,1fr))"><div class="h"></div>${t.map((_,k)=>tkc(k)).join('')}
      ${t.map((_,i)=>tkc(i)+M[i].map((v,j)=>i===j?`<div style="background:${mid}" class="mutc" title="Same ticker">1.00</div>`:cell(v)).join('')).join('')}</div>
      <div class="dk-note">1 means they move in lockstep, 0 unrelated, below 0 they tend to move opposite.
        ${top?`Most alike: <b>${esc(top[0])}</b> and <b>${esc(top[1])}</b> (${top[2].toFixed(2)})${low&&low!==top?`, least alike: <b>${esc(low[0])}</b> and <b>${esc(low[1])}</b> (${low[2].toFixed(2)})`:''}.`:'Too few shared days to measure.'}
        Two holdings above about 0.8 don't diversify each other much.</div>`;
  }

  SF.views.compare = {icon:'compare', label:'Compare', section:'Intel', title:'Compare',
    sub:'Up to five tickers: performance, drawdown, ratios, risk and fundamentals', render: renderCompare};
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
     why:'Owning five stocks that all correlate at 0.9 is closer to owning one big position. The Compare page shows the full matrix.', watch:'Correlations change, and they tend to jump toward 1 in a crash, right when you wanted diversification.',
     where:['compare','Compare'], related:['volatility','max_drawdown']},
    {id:'volatility', term:'Volatility', cat:'risk', short:'How violently a price swings, as an annualised percentage.',
     body:'<p>The standard deviation of daily returns, scaled to a year (×√252). The S&amp;P 500 runs around 15–20%; a meme stock can top 100%.</p>',
     why:'Higher volatility means wider stops and smaller positions for the same risk.', watch:'It measures swings both ways, not just losses.',
     where:['compare','Compare'], related:['max_drawdown','correlation']},
    {id:'rsi', term:'RSI (relative strength index)', cat:'stats', short:'A 0 to 100 gauge of how one-sided the past 14 days of price moves have been.',
     body:'<p>It compares the size of recent up days with recent down days. Above 70 is often called overbought, below 30 oversold.</p>',
     why:'It flags moves that have come a long way without a pause.', watch:'Strong trends can stay above 70 for weeks. It isn\'t a sell signal by itself.',
     where:['map','Market map'], related:['momentum','trend_filter']},
    {id:'signal_streak', term:'Signal streak', cat:'scoring', short:'How many scan days in a row a ticker has been rated Buy or better.',
     body:'<p>A day counts when the ticker was rated Buy or Strong Buy in any scan that day. Days without a scan (weekends, app closed) don\'t break a streak unless the gap is longer than four days.</p>',
     why:'A one-day Buy is often a buzz spike. A streak means the case held up scan after scan.', watch:'Long streaks can also mean a crowded trade. Check the price chart and quality score.',
     where:['signals','Signals'], related:[]}
  );
})();
