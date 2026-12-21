// Shared chart kit. Draws into an element at real pixel size, redraws on resize,
// and gives every chart the same axes, colours and hover behaviour.
//
//   SFViz.line(el, {series:[{name, pts:[[x,y],…], color?, dash?, area?, width?, range?:[[x,lo,hi],…]}], height?, fmtY?, fmtX?, xType:'date'|'num',
//                   // area shades down to the axis, or to another line with lower:[[x,y],…]; range draws a band
//                   hlines:[{y,label,color?}], vlines:[{x,label}], bands:[{x0,x1,label,color?}], yMin?, yMax?, legend?})
//   SFViz.bars(el, {items:[{label, value, color?, tip?, onclick?}], fmt?, max?})                      horizontal, handles negatives
//   SFViz.cols(el, {items:[{label, value, color?, tip?, lo?, hi?}], height?, fmt?, xLabel?, hline?})            vertical (histograms, by-month)
//   SFViz.scatter(el, {points:[{x,y,label,color?,r?,tip?,trail?:[[x,y]],onclick?}], xLabel, yLabel, fmtX?, fmtY?, x0?, y0?, quads?:[TL,TR,BL,BR], height?})
//   SFViz.heat(el, {rows:[…], cols:[…], values:[[…]], fmt?, max?, tip?:(r,c,v)=>html})                diverging around 0
//
// Labels are escaped here; `tip` is HTML, so escape anything untrusted in it.
// `x` for dates is an ISO string or a ms timestamp. Points with y == null break the line.
'use strict';
const SFViz = (() => {
  // Checked for colour-blind separation on the panel background, in this order.
  const PAL = ['#1FA3CC', '#9B6BFF', '#D98A1F', '#E255B4', '#17A673'];
  const MUTED = 'var(--mut)', UP = 'var(--gain)', DOWN = 'var(--loss)';
  const live = new WeakMap();
  const h = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const def = v => v == null || isNaN(v) ? '—' : Math.abs(v) >= 1000 ? Math.round(v).toLocaleString() : (+Number(v).toFixed(2)).toString();
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

  const st = document.createElement('style');
  st.textContent = `
.vz{position:relative;width:100%}.vz svg{display:block;width:100%;overflow:visible}
.vz text{font:11px var(--f-ui);fill:var(--mut);font-variant-numeric:tabular-nums}
.vz .gl{stroke:var(--line);stroke-width:1}.vz .ref{stroke:var(--dim);stroke-width:1;stroke-dasharray:3 4}
.vz .lbl{fill:var(--txt);font-weight:600}
.vz-leg{display:flex;gap:6px 14px;flex-wrap:wrap;font-size:12px;color:var(--mut);margin-bottom:6px}
.vz-leg i{display:inline-block;width:12px;height:3px;border-radius:2px;margin-right:6px;vertical-align:middle}
.vz-leg b{color:var(--txt);font-weight:600;font-variant-numeric:tabular-nums}
.vz-tip{position:fixed;z-index:120;pointer-events:none;background:var(--s2);border:1px solid var(--line2);border-radius:10px;
 padding:8px 11px;font-size:12px;line-height:1.5;box-shadow:0 10px 30px rgba(0,0,0,.45);max-width:320px;font-variant-numeric:tabular-nums}
.vz-tip i{display:inline-block;width:8px;height:8px;border-radius:3px;margin-right:6px}
.vz-bars{display:grid;gap:6px}.vz-bar{display:grid;grid-template-columns:minmax(70px,auto) 1fr minmax(52px,auto);gap:10px;align-items:center;font-size:12.5px;min-height:20px}
.vz-bar .tr{position:relative;height:10px}.vz-bar .tr i{position:absolute;top:0;bottom:0;border-radius:3px;min-width:2px}
.vz-bar .tr u{position:absolute;top:-3px;bottom:-3px;width:1px;background:var(--line2)}
.vz-bar .v{text-align:right;font-variant-numeric:tabular-nums}.vz-bar.go{cursor:pointer}.vz-bar.go:hover{background:var(--s2);border-radius:6px}
.vz-heat{border-collapse:separate;border-spacing:2px;width:100%;font-size:11.5px;table-layout:fixed}
.vz-heat th{font-weight:500;color:var(--mut);padding:3px 4px;text-align:center;overflow:hidden;text-overflow:ellipsis}
.vz-heat th:first-child{text-align:left}.vz-heat td{text-align:center;padding:5px 2px;border-radius:4px;border:0;font-variant-numeric:tabular-nums}
.vz-empty{color:var(--mut);padding:22px 0;text-align:center;font-size:13px}`;
  document.head.appendChild(st);

  let tipEl;
  function showTip(html, ev){
    if(!tipEl){ tipEl = document.createElement('div'); tipEl.className = 'vz-tip'; document.body.appendChild(tipEl); }
    tipEl.innerHTML = html; tipEl.hidden = false;
    const w = tipEl.offsetWidth, t = tipEl.offsetHeight;
    tipEl.style.left = (ev.clientX + 16 + w > innerWidth ? ev.clientX - w - 14 : ev.clientX + 16) + 'px';
    tipEl.style.top = clamp(ev.clientY - t / 2, 6, Math.max(6, innerHeight - t - 6)) + 'px';
  }
  const hideTip = () => { if(tipEl) tipEl.hidden = true; };

  function ticks(lo, hi, n){
    const span = (hi - lo) || 1, raw = span / Math.max(1, n), mag = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || raw;
    const out = []; for(let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-6; v += step) out.push(+v.toPrecision(12)); return out;
  }
  const toMs = x => typeof x === 'number' ? x : Date.parse(x.length === 10 ? x + 'T12:00:00' : x);
  const dayFmt = (ms, span) => new Date(ms).toLocaleDateString(undefined, span > 400 * 864e5 ? {month:'short', year:'2-digit'} : {month:'short', day:'numeric'});
  const empty = (el, msg) => { el.innerHTML = `<div class="vz-empty">${h(msg || 'Not enough data yet.')}</div>`; };

  // draw now, and again whenever the element's width changes
  function mount(el, draw){
    if(!el) return;
    live.get(el)?.disconnect();
    let w = 0;
    const ro = new ResizeObserver(() => { const n = el.clientWidth; if(n && Math.abs(n - w) > 1){ w = n; draw(n); } });
    live.set(el, ro); ro.observe(el);
    w = el.clientWidth; if(w) draw(w);
  }

  function line(el, o){
    if(!el) return;
    const isDate = o.xType !== 'num', fY = o.fmtY || def;
    const S = (o.series || []).map((s, i) => ({...s, color: s.color || PAL[i % PAL.length],
      p: (s.pts || []).map(([x, y]) => [isDate ? toMs(x) : +x, y == null || isNaN(y) ? null : +y]).filter(p => !isNaN(p[0]))}));
    const all = S.flatMap(s => s.p.filter(p => p[1] != null));
    if(all.length < 2) return empty(el, o.empty);
    mount(el, W => {
      const H = o.height || 220, hl = o.hlines || [];
      const xs = all.map(p => p[0]), ys = all.map(p => p[1]).concat(hl.map(l => l.y), S.flatMap(s => (s.range || []).flatMap(r => [r[1], r[2]]).filter(v => v != null)));
      const x0 = Math.min(...xs), x1 = Math.max(...xs);
      let lo = o.yMin ?? Math.min(...ys), hi = o.yMax ?? Math.max(...ys);
      const pad = (hi - lo) * .06 || Math.abs(hi) * .02 || 1; if(o.yMin == null) lo -= pad; if(o.yMax == null) hi += pad;
      const yt = ticks(lo, hi, Math.max(2, Math.round(H / 55)));
      const R = Math.max(...yt.map(t => fY(t).length)) * 6.6 + 12, T = 8, B = 22, iw = W - R - 2, ih = H - T - B;
      const X = v => (v - x0) / ((x1 - x0) || 1) * iw + 1, Y = v => T + (1 - (v - lo) / ((hi - lo) || 1)) * ih;
      const span = x1 - x0, fX = o.fmtX || (isDate ? v => dayFmt(v, span) : def);
      const nx = Math.max(2, Math.floor(iw / 110)), xt = isDate ? Array.from({length:nx + 1}, (_, i) => x0 + span * i / nx) : ticks(x0, x1, nx);
      const path = p => { let d = '', pen = false; for(const [x, y] of p){ if(y == null){ pen = false; continue; } d += (pen ? 'L' : 'M') + X(x).toFixed(1) + ' ' + Y(y).toFixed(1); pen = true; } return d; };
      const area = s => { if(s.lower) return path(s.p) + s.lower.map(([x, y]) => `L${X(isDate ? toMs(x) : x).toFixed(1)} ${Y(y).toFixed(1)}`).reverse().join('') + 'Z';
        const q = s.p.filter(p => p[1] != null), b = Y(clamp(s.base ?? lo, lo, hi)).toFixed(1); return q.length ? path(q) + `L${X(q.at(-1)[0]).toFixed(1)} ${b}L${X(q[0][0]).toFixed(1)} ${b}Z` : ''; };
      const anchor = x => x < 24 ? 'start' : x > iw - 24 ? 'end' : 'middle';
      const showLeg = o.legend ?? S.length > 1;
      el.innerHTML = `${showLeg ? `<div class="vz-leg">${S.map(s => { const l = s.p.filter(p => p[1] != null).at(-1); return `<span><i style="background:${s.color}"></i>${h(s.name)} <b>${l ? h(fY(l[1])) : ''}</b></span>`; }).join('')}</div>` : ''}
        <div class="vz"><svg height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${h(o.label || S.map(s => s.name).join(', '))}">
        ${(o.bands || []).map(b => { const a = clamp(X(isDate ? toMs(b.x0) : b.x0), 0, iw), z = clamp(X(isDate ? toMs(b.x1) : b.x1), 0, iw); return z > a ? `<rect x="${a}" y="${T}" width="${z - a}" height="${ih}" fill="${b.color || 'var(--s3)'}" opacity=".45"><title>${h(b.label || '')}</title></rect>` : ''; }).join('')}
        ${yt.map(t => `<line class="gl" x1="0" x2="${iw}" y1="${Y(t)}" y2="${Y(t)}"/><text x="${iw + 8}" y="${Y(t) + 4}">${h(fY(t))}</text>`).join('')}
        ${xt.map(t => `<text x="${X(t)}" y="${H - 5}" text-anchor="${anchor(X(t))}">${h(fX(t))}</text>`).join('')}
        ${hl.map(l => `<line class="ref" x1="0" x2="${iw}" y1="${Y(l.y)}" y2="${Y(l.y)}" ${l.color ? `style="stroke:${l.color}"` : ''}/>${l.label ? `<text x="4" y="${Y(l.y) - 4}">${h(l.label)}</text>` : ''}`).join('')}
        ${(o.vlines || []).map(l => { const x = X(isDate ? toMs(l.x) : l.x); return x >= 0 && x <= iw ? `<line class="ref" x1="${x}" x2="${x}" y1="${T}" y2="${T + ih}"/>${l.label ? `<text x="${x + 4}" y="${T + 10}">${h(l.label)}</text>` : ''}` : ''; }).join('')}
        ${S.map(s => { const q = (s.range || []).filter(r => r[1] != null && r[2] != null).map(r => [isDate ? toMs(r[0]) : +r[0], r[1], r[2]]); return q.length > 1 ? `<path d="${path(q.map(r => [r[0], r[2]]))}${path(q.map(r => [r[0], r[1]]).reverse()).replace('M', 'L')}Z" fill="${s.color}" opacity=".14"/>` : ''; }).join('')}
        ${S.map(s => (s.area ? `<path d="${area(s)}" fill="${s.color}" opacity=".12"/>` : '') + `<path d="${path(s.p)}" fill="none" stroke="${s.color}" stroke-width="${s.width || 2}" stroke-linejoin="round" ${s.dash ? 'stroke-dasharray="5 4"' : ''}/>`).join('')}
        <line class="cx" stroke="var(--line2)" y1="${T}" y2="${T + ih}" visibility="hidden"/>
        ${S.map(s => `<circle r="4" fill="${s.color}" stroke="var(--s1)" stroke-width="2" visibility="hidden"/>`).join('')}
        <rect class="hit" x="0" y="0" width="${iw}" height="${H}" fill="transparent"/></svg></div>`;
      const svg = el.querySelector('svg'), cx = svg.querySelector('.cx'), dots = [...svg.querySelectorAll('circle')], hit = svg.querySelector('.hit');
      const grid = [...new Set(all.map(p => p[0]))].sort((a, b) => a - b), idx = S.map(s => new Map(s.p));
      hit.onmousemove = ev => {
        const v = x0 + (ev.clientX - svg.getBoundingClientRect().left - 1) / iw * span;
        let a = 0, b = grid.length - 1; while(b - a > 1){ const m = (a + b) >> 1; grid[m] < v ? a = m : b = m; }
        const g = Math.abs(grid[a] - v) < Math.abs(grid[b] - v) ? grid[a] : grid[b];
        cx.setAttribute('x1', X(g)); cx.setAttribute('x2', X(g)); cx.setAttribute('visibility', 'visible');
        const rows = S.map((s, i) => { const y = idx[i].get(g); dots[i].setAttribute('visibility', y == null ? 'hidden' : 'visible'); if(y == null) return ''; dots[i].setAttribute('cx', X(g)); dots[i].setAttribute('cy', Y(y)); return `<div><i style="background:${s.color}"></i>${h(s.name)} <b>${h(fY(y))}</b></div>`; }).join('');
        const head = isDate ? new Date(g).toLocaleDateString(undefined, {weekday:'short', month:'short', day:'numeric', year:'numeric'}) : (o.xLabel ? o.xLabel + ' ' : '') + fX(g);
        showTip(`<div style="color:var(--mut)">${h(head)}</div>${rows}`, ev);
      };
      hit.onmouseleave = () => { hideTip(); cx.setAttribute('visibility', 'hidden'); dots.forEach(d => d.setAttribute('visibility', 'hidden')); };
    });
  }

  function hover(el, sel, items){
    el.querySelectorAll(sel).forEach(n => { const it = items[+n.dataset.i]; if(!it) return;
      n.onmousemove = ev => showTip(it.tip || `${h(it.label)} <b>${h(it._v)}</b>`, ev); n.onmouseleave = hideTip;
      if(it.onclick) n.onclick = () => { hideTip(); it.onclick(); }; });
  }

  function bars(el, o){
    if(!el) return; const f = o.fmt || def, it = (o.items || []).map(x => ({...x, _v: f(x.value)}));
    if(!it.length) return empty(el, o.empty);
    const neg = it.some(x => x.value < 0), pos = it.some(x => x.value > 0), m = o.max || Math.max(...it.map(x => Math.abs(x.value || 0))) || 1;
    const zero = neg && pos ? 50 : neg ? 100 : 0, sc = neg && pos ? 50 : 100;
    el.innerHTML = `<div class="vz-bars">${it.map((x, i) => { const w = clamp(Math.abs(x.value || 0) / m, 0, 1) * sc, c = x.color || (neg ? (x.value < 0 ? DOWN : UP) : PAL[0]);
      return `<div class="vz-bar${x.onclick ? ' go' : ''}" data-i="${i}"><span class="ell">${h(x.label)}</span><span class="tr">${neg && pos ? '<u style="left:50%"></u>' : ''}<i style="background:${c};width:${w}%;left:${x.value < 0 ? zero - w : zero}%"></i></span><span class="v">${h(x._v)}</span></div>`; }).join('')}</div>`;
    hover(el, '.vz-bar', it);
  }

  function cols(el, o){
    if(!el) return; const f = o.fmt || def, it = (o.items || []).map(x => ({...x, _v: f(x.value)}));
    if(!it.length) return empty(el, o.empty);
    mount(el, W => {
      const H = o.height || 180, vs = it.flatMap(x => [x.value || 0, x.lo ?? 0, x.hi ?? 0]).concat(o.hline ? [o.hline.y] : []), hi0 = Math.max(0, ...vs), lo0 = Math.min(0, ...vs), pad = (hi0 - lo0) * .06 || 1;
      const hi = hi0 ? hi0 + pad : 0, lo = lo0 ? lo0 - pad : 0, yt = ticks(lo, hi, Math.max(2, Math.round(H / 55)));
      const R = Math.max(...yt.map(t => f(t).length)) * 6.6 + 12, T = 6, B = o.xLabel ? 36 : 22, iw = W - R, ih = H - T - B, bw = iw / it.length;
      const Y = v => T + (1 - (v - lo) / ((hi - lo) || 1)) * ih, every = Math.ceil(Math.max(...it.map(x => String(x.label).length)) * 6.6 / bw + .15), g = Math.min(bw * .3, 8);
      el.innerHTML = `<div class="vz"><svg height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${h(o.label || 'bar chart')}">
        ${yt.map(t => `<line class="gl" x1="0" x2="${iw}" y1="${Y(t)}" y2="${Y(t)}"/><text x="${iw + 8}" y="${Y(t) + 4}">${h(f(t))}</text>`).join('')}
        ${it.map((x, i) => { const y = Y(Math.max(0, x.value || 0)), y2 = Y(Math.min(0, x.value || 0)), c = x.color || (lo0 < 0 ? (x.value < 0 ? DOWN : UP) : PAL[0]);
          return `<rect x="${i * bw + g / 2}" y="${y}" width="${Math.max(1, bw - g)}" height="${Math.max(1, y2 - y)}" rx="${Math.min(3, bw / 4)}" fill="${c}"/>${x.lo != null && x.hi != null ? `<path d="M${(i + .5) * bw} ${Y(x.lo)}V${Y(x.hi)}M${(i + .5) * bw - 4} ${Y(x.lo)}h8M${(i + .5) * bw - 4} ${Y(x.hi)}h8" stroke="var(--txt)" stroke-width="1.5" opacity=".75" fill="none"/>` : ''}${i % every === 0 ? `<text x="${(i + .5) * bw}" y="${T + ih + 15}" text-anchor="middle">${h(x.label)}</text>` : ''}<rect class="hit" data-i="${i}" x="${i * bw}" y="0" width="${bw}" height="${T + ih}" fill="transparent"/>`; }).join('')}
        ${o.hline ? `<line class="ref" x1="0" x2="${iw}" y1="${Y(o.hline.y)}" y2="${Y(o.hline.y)}"/><text x="4" y="${Y(o.hline.y) - 4}">${h(o.hline.label || '')}</text>` : ''}
        ${o.xLabel ? `<text x="${iw / 2}" y="${H - 3}" text-anchor="middle">${h(o.xLabel)}</text>` : ''}</svg></div>`;
      hover(el, '.hit', it);
    });
  }

  function scatter(el, o){
    if(!el) return; const P = (o.points || []).filter(p => p.x != null && p.y != null && !isNaN(p.x) && !isNaN(p.y)), fX = o.fmtX || def, fY = o.fmtY || def;
    if(!P.length) return empty(el, o.empty);
    mount(el, W => {
      const H = o.height || 320, T = 10, B = 38, L = 52, iw = W - L - 10, ih = H - T - B;
      const xs = P.flatMap(p => [p.x, ...(p.trail || []).map(t => t[0])]).concat(o.x0 ?? []), ys = P.flatMap(p => [p.y, ...(p.trail || []).map(t => t[1])]).concat(o.y0 ?? []);
      const ext = a => { const lo = Math.min(...a), hi = Math.max(...a), pd = (hi - lo) * .08 || Math.abs(hi) * .1 || 1; return [lo - pd, hi + pd]; };
      const [xa, xb] = ext(xs), [ya, yb] = ext(ys), X = v => L + (v - xa) / (xb - xa) * iw, Y = v => T + (1 - (v - ya) / (yb - ya)) * ih;
      const q = o.quads || [], placed = [];
      // skip a label that would sit on another; hovering still names the dot
      const lab = p => { const w = String(p.label).length * 7.2 + 4, right = X(p.x) + w + 12 > L + iw, x = right ? X(p.x) - w - 6 : X(p.x) + 9, y = Y(p.y) + 4, box = [x, y - 11, x + w, y + 3];
        if(placed.some(b => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) return ''; placed.push(box); return `<text class="lbl" x="${x}" y="${y}">${h(p.label)}</text>`; };
      el.innerHTML = `<div class="vz"><svg height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${h(o.label || `${o.yLabel} against ${o.xLabel}`)}">
        ${ticks(ya, yb, Math.round(H / 60)).map(t => `<line class="gl" x1="${L}" x2="${L + iw}" y1="${Y(t)}" y2="${Y(t)}"/><text x="${L - 7}" y="${Y(t) + 4}" text-anchor="end">${h(fY(t))}</text>`).join('')}
        ${ticks(xa, xb, Math.round(iw / 90)).map(t => `<text x="${X(t)}" y="${T + ih + 15}" text-anchor="middle">${h(fX(t))}</text>`).join('')}
        ${o.x0 != null ? `<line class="ref" x1="${X(o.x0)}" x2="${X(o.x0)}" y1="${T}" y2="${T + ih}"/>` : ''}${o.y0 != null ? `<line class="ref" x1="${L}" x2="${L + iw}" y1="${Y(o.y0)}" y2="${Y(o.y0)}"/>` : ''}
        ${q.length ? [[L + 6, T + 13, 'start'], [L + iw - 6, T + 13, 'end'], [L + 6, T + ih - 6, 'start'], [L + iw - 6, T + ih - 6, 'end']].map((c, i) => `<text x="${c[0]}" y="${c[1]}" text-anchor="${c[2]}" opacity=".75">${h(q[i] || '')}</text>`).join('') : ''}
        <text x="${L + iw / 2}" y="${H - 3}" text-anchor="middle">${h(o.xLabel || '')}</text><text transform="translate(11 ${T + ih / 2}) rotate(-90)" text-anchor="middle">${h(o.yLabel || '')}</text>
        ${P.map(p => p.trail?.length ? `<path d="${p.trail.concat([[p.x, p.y]]).map((t, i) => (i ? 'L' : 'M') + X(t[0]).toFixed(1) + ' ' + Y(t[1]).toFixed(1)).join('')}" fill="none" stroke="${p.color || PAL[0]}" stroke-width="1.5" opacity=".5"/>` : '').join('')}
        ${P.map((p, i) => `<circle cx="${X(p.x)}" cy="${Y(p.y)}" r="${p.r || 5}" fill="${p.color || PAL[0]}" stroke="var(--s1)" stroke-width="2"/>`).join('')}${P.map(lab).join('')}
        ${P.map((p, i) => `<circle class="hit" data-i="${i}" cx="${X(p.x)}" cy="${Y(p.y)}" r="${Math.max(12, (p.r || 5) + 5)}" fill="transparent" ${p.onclick ? 'style="cursor:pointer"' : ''}/>`).join('')}</svg></div>`;
      hover(el, '.hit', P.map(p => ({...p, tip: p.tip || `<b>${h(p.label)}</b><div>${h(o.xLabel)} <b>${h(fX(p.x))}</b></div><div>${h(o.yLabel)} <b>${h(fY(p.y))}</b></div>`})));
    });
  }

  function heat(el, o){
    if(!el) return; const f = o.fmt || def, V = o.values || []; if(!V.length) return empty(el, o.empty);
    const m = o.max || Math.max(...V.flat().filter(v => v != null).map(Math.abs)) || 1;
    const bg = v => v == null ? 'transparent' : `color-mix(in srgb, ${v < 0 ? DOWN : UP} ${Math.round(clamp(Math.abs(v) / m, 0, 1) * 58)}%, var(--s2))`;
    el.innerHTML = `<table class="vz-heat"><thead><tr><th></th>${o.cols.map(c => `<th>${h(c)}</th>`).join('')}</tr></thead><tbody>${V.map((r, i) => `<tr><th>${h(o.rows[i])}</th>${r.map((v, j) => `<td data-r="${i}" data-c="${j}" style="background:${bg(v)}">${v == null ? '' : h(f(v))}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
    el.querySelectorAll('td').forEach(td => { const i = +td.dataset.r, j = +td.dataset.c, v = V[i][j]; if(v == null) return;
      td.onmousemove = ev => showTip(o.tip ? o.tip(i, j, v) : `${h(o.rows[i])} · ${h(o.cols[j])} <b>${h(f(v))}</b>`, ev); td.onmouseleave = hideTip; });
  }

  addEventListener('scroll', hideTip, true); addEventListener('keydown', hideTip, true);
  return {line, bars, cols, scatter, heat, PAL, MUTED, UP, DOWN, tip: showTip, hideTip};
})();
window.SFViz = SFViz;
