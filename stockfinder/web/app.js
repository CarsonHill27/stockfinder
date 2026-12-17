// StockFinder v2 dashboard
'use strict';
const $ = (s, r=document) => r.querySelector(s);
const $$ = (s, r=document) => [...r.querySelectorAll(s)];
const rawApi = async (path, opts) => {
  const r = await fetch(path, opts);
  if (!r.ok) { let e; try { e = (await r.json()).error || r.statusText; } catch { e = r.statusText; } throw new Error(e); }
  return r.json();
};
// ---- client cache (stale-while-revalidate) --------------------------------
// GETs are remembered per URL. Revisit a tab within FRESH ms → instant, no
// request. Older → the remembered data renders instantly AND a quiet refetch
// runs; if the answer changed, the current tab re-renders in place.
// Any POST/DELETE (saving, adding, scanning…) wipes the cache so nothing stale
// survives a change you made.
const SWR = { m:new Map(), inflight:new Map(), FRESH:20000, dirty:false, t:null };
const READ_POSTS = /\/api\/(earnings\/moves|ai\/brief|notify\/test|journal\/bear)/;   // POSTs that only read
const NOCACHE = /\/api\/(scan\/status|search|health|ai\/|ticker\/)/;
const swrFetch = path => {
  if(SWR.inflight.has(path)) return SWR.inflight.get(path);
  const p = rawApi(path).then(d=>{ SWR.m.set(path,{t:Date.now(), d, j:JSON.stringify(d)}); return d; })
                        .finally(()=>SWR.inflight.delete(path));
  SWR.inflight.set(path,p); return p;
};
const api = async (path, opts) => {
  const method = (opts && opts.method || 'GET').toUpperCase();
  if(method!=='GET'){ if(!READ_POSTS.test(path)){ SWR.m.clear(); TKC.clear(); } return rawApi(path, opts); }
  if(NOCACHE.test(path)) return rawApi(path, opts);
  const hit = SWR.m.get(path);
  if(!hit) return swrFetch(path);
  if(Date.now()-hit.t > SWR.FRESH && !SWR.inflight.has(path)){
    const view = STATE.view, old = hit.j;
    swrFetch(path).then(()=>{ const n=SWR.m.get(path);
      if(n && n.j!==old && STATE.view===view) quietRerender(); }).catch(()=>{});
  }
  return hit.d;
};
const LIVE_VIEWS = new Set(['dashboard','signals','degen','buzz','smart','earnings','crypto','perf','watch','alerts','paper']);
function quietRerender(){
  clearTimeout(SWR.t);
  SWR.t = setTimeout(()=>{
    if(!LIVE_VIEWS.has(STATE.view) || document.querySelector('#view :focus')) return;
    const c=$('#content'), y=c.scrollTop; go(STATE.view, STATE.sub); c.scrollTop=y;
    requestAnimationFrame(()=>{ c.scrollTop=y; });
  }, 250);
}
// ticker drawer: hovering a ticker for ~120ms starts loading its details, so
// by the time you click, the drawer usually opens with data already there.
const TKC = new Map();   // tk -> {t, p}
function tkFetch(tk){
  const h=TKC.get(tk);
  if(h && Date.now()-h.t < 60000) return h.p;
  const p=rawApi('/api/ticker/'+encodeURIComponent(tk)); TKC.set(tk,{t:Date.now(), p});
  p.catch(()=>TKC.delete(tk)); return p;
}
let hovT=null;
document.addEventListener('mouseover', e=>{
  const el=e.target.closest('[onclick*="openTicker("]'); if(!el) return;
  const m=/openTicker\(("[^"]+")/.exec(el.getAttribute('onclick')||''); if(!m) return;
  clearTimeout(hovT); hovT=setTimeout(()=>{ try{ tkFetch(JSON.parse(m[1]).toUpperCase()); }catch{} }, 120);
});
document.addEventListener('mouseout', e=>{ if(e.target.closest('[onclick*="openTicker("]')) clearTimeout(hovT); });
// warm the cache for every tab while the user is on the first one
function prefetchViews(){
  const urls=['/api/pulse','/api/rotation','/api/smartmoney','/api/buzz','/api/earnings?days=14','/api/earnings?days=7','/api/earnings/results',
              '/api/crypto','/api/portfolio','/api/watchlist','/api/alerts','/api/performance',
              '/api/backtest/sources','/api/tuning','/api/paper','/api/movers','/api/session'].concat((window.SF&&SF.prefetch)||[]);
  let i=0; const next=()=>{ if(i>=urls.length) return;
    const u=urls[i++]; if(!SWR.m.has(u)) swrFetch(u).catch(()=>{}).finally(()=>setTimeout(next,120)); else next(); };
  (window.requestIdleCallback||setTimeout)(()=>{ next(); next(); }, {timeout:1500});
}
// background pollers: fetch fresh, seed the cache, but never trigger a quiet
// re-render (clock fields like et_time change every minute)
const pollGet = async u => { const d=await rawApi(u); SWR.m.set(u,{t:Date.now(), d, j:JSON.stringify(d)}); return d; };
const post = (path, body) => api(path, {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body||{})});
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const safeUrl = u => /^https?:\/\//i.test(u||'') ? esc(u) : '#';
const money = n => { if(n==null||isNaN(n)) return '—'; const v=Number(n), a=Math.abs(v);
  return (v<0?'-':'')+'$'+a.toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:a!==0&&a<1?4:2}); };
const pct = n => (n==null||isNaN(n)) ? '—' : (n>=0?'+':'')+Number(n).toFixed(2)+'%';
const pct1 = n => (n==null||isNaN(n)) ? '—' : (n>=0?'+':'')+Number(n).toFixed(1)+'%';
const sgn = (n,d=2) => (n==null||isNaN(n)) ? '—' : (n>=0?'+':'')+Number(n).toFixed(d);
const cls = n => n==null?'mutc':(n>0?'pos':n<0?'neg':'mutc');
const big = n => { if(n==null||isNaN(n)) return '—'; const a=Math.abs(n);
  if(a>=1e12) return (n/1e12).toFixed(2)+'T'; if(a>=1e9) return (n/1e9).toFixed(2)+'B';
  if(a>=1e6) return (n/1e6).toFixed(1)+'M'; if(a>=1e3) return (n/1e3).toFixed(1)+'K'; return Math.round(n)+''; };
const capM = n => n==null?'—':(n<0?'-$':'$')+big(Math.abs(n));
const usd = n => (n==null||isNaN(n)) ? '—' : (n<0?'-$':'$')+big(Math.abs(n));
const ratingClass = r => 'r-'+(r||'').toLowerCase().replace(/\s/g,'');
const ago = ts => { if(!ts) return '—'; const s=(Date.now()-new Date(ts).getTime())/1000;
  if(isNaN(s)) return esc(ts); if(s<90) return 'just now'; if(s<3600) return Math.round(s/60)+'m ago';
  if(s<86400) return Math.round(s/3600)+'h ago'; return Math.round(s/86400)+'d ago'; };
const store = { get(k,d){ try{ const v=localStorage.getItem('sf_'+k); return v==null?d:JSON.parse(v);}catch{return d;} },
                set(k,v){ try{ localStorage.setItem('sf_'+k, JSON.stringify(v)); }catch{} } };
const tkLink = t => `<a href="#" onclick='openTicker(${JSON.stringify(t)});return false' class="tk">${esc(t)}</a>`;
const PLAT = {reddit:'Reddit', stocktwits:'ST', news:'News', x:'X', tiktok:'TikTok', youtube:'YT', apewisdom:'Ape'};
const srcPills = list => (list||[]).map(s=>`<span class="src ${esc(s)}">${esc(PLAT[s]||s)}</span>`).join('') || '<span class="mutc">—</span>';

// Consistent line icons (Lucide-style, 24px grid) instead of mixed emoji.
const ICONS = {
  dashboard:'<rect x="3" y="3" width="7" height="9" rx="1"/><rect x="14" y="3" width="7" height="5" rx="1"/><rect x="14" y="12" width="7" height="9" rx="1"/><rect x="3" y="16" width="7" height="5" rx="1"/>',
  signals:'<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>',
  degen:'<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.2" fill="currentColor"/><circle cx="15.5" cy="15.5" r="1.2" fill="currentColor"/><circle cx="12" cy="12" r="1.2" fill="currentColor"/>',
  buzz:'<path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/>',
  smart:'<path d="M3 22h18"/><path d="M6 18v-7"/><path d="M10 18v-7"/><path d="M14 18v-7"/><path d="M18 18v-7"/><path d="m12 2 8 5H4Z"/>',
  earnings:'<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
  crypto:'<circle cx="12" cy="12" r="9"/><path d="M9.5 8h4a2 2 0 0 1 0 4h-4m0 0h4.5a2 2 0 0 1 0 4H9.5V8m1.5-2v2m2-2v2m-2 8v2m2-2v2"/>',
  portfolio:'<rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/>',
  watch:'<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
  alerts:'<path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/>',
  perf:'<path d="M3 3v18h18"/><path d="M8 17v-5M13 17V8M18 17v-9"/>',
  settings:'<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
  scan:'<path d="M21 12a9 9 0 1 1-9-9c2.5 0 4.9 1 6.7 2.7L21 8"/><path d="M21 3v5h-5"/>',
  search:'<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
  zap:'<path d="M13 2 3 14h9l-1 8 10-12h-9l1-8Z"/>',
  flame:'<path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.4-.5-2-1-3-1-2.1-.2-4 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.2.4-2.3 1-3.3.3 1.6 1.3 2.8 2.5 2.8Z"/>',
  trend:'<path d="m22 7-8.5 8.5-5-5L2 17"/><path d="M16 7h6v6"/>',
  user:'<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  cloud:'<path d="M17.5 19H9a7 7 0 1 1 6.7-9h1.8a4.5 4.5 0 1 1 0 9Z"/>',
  key:'<circle cx="7.5" cy="15.5" r="4.5"/><path d="m21 2-9.6 9.6M15.5 7.5l3 3L22 7l-3-3"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  monitor:'<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/>',
  gift:'<path d="M20 12v10H4V12M2 7h20v5H2zM12 22V7"/><path d="M12 7H7.5a2.5 2.5 0 0 1 0-5C11 2 12 7 12 7Zm0 0h4.5a2.5 2.5 0 0 0 0-5C13 2 12 7 12 7Z"/>',
  scale:'<path d="M12 3v18M7 21h10M3 7h18M6 7l-3 7a3 3 0 0 0 6 0L6 7Zm12 0-3 7a3 3 0 0 0 6 0l-3-7Z"/>',
  sparkles:'<path d="M12 3l1.9 5.8L20 11l-6.1 2.2L12 19l-1.9-5.8L4 11l6.1-2.2Z"/><path d="M19 3v4M21 5h-4"/>',
  download:'<path d="M12 3v12m0 0-4-4m4 4 4-4M4 21h16"/>',
  upload:'<path d="M12 21V9m0 0-4 4m4-4 4 4M4 3h16"/>',
  sync:'<path d="M3 12a9 9 0 0 1 15-6.7L21 8M21 3v5h-5M21 12a9 9 0 0 1-15 6.7L3 16M3 21v-5h5"/>',
  plus:'<path d="M12 5v14M5 12h14"/>', x:'<path d="M18 6 6 18M6 6l12 12"/>',
  ext:'<path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>',
  play:'<path d="m6 3 14 9-14 9Z"/>', check:'<path d="M20 6 9 17l-5-5"/>',
  shield:'<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10Z"/>', rocket:'<path d="M4.5 16.5c-1.5 1.3-2 5-2 5s3.7-.5 5-2c.7-.8.7-2.1-.1-2.9a2.2 2.2 0 0 0-2.9-.1ZM12 15l-3-3a22 22 0 0 1 2-4A12.9 12.9 0 0 1 22 2c0 2.7-.8 7.5-6 11a22.4 22.4 0 0 1-4 2Z"/>',
  diff:'<path d="M12 3v14M5 10h14M5 21h14"/>',
  book:'<path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20"/>',
  help:'<circle cx="12" cy="12" r="9"/><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3M12 17h.01"/>',
  keyboard:'<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M6 9h.01M10 9h.01M14 9h.01M18 9h.01M6 13h.01M18 13h.01M8 16h8"/>',
  left:'<path d="m15 18-6-6 6-6"/>', right:'<path d="m9 18 6-6-6-6"/>',
  rotate:'<path d="M12 3a9 9 0 1 0 9 9"/><path d="M21 3v6h-6"/><path d="M12 8v4l3 2"/>',
  cards:'<rect x="3" y="6" width="14" height="14" rx="2"/><path d="M7 2h12a2 2 0 0 1 2 2v12"/>',
  flask:'<path d="M10 2v7.5L4.2 19a2 2 0 0 0 1.7 3h12.2a2 2 0 0 0 1.7-3L14 9.5V2"/><path d="M8.5 2h7M6.5 15h11"/>',
  moon:'<path d="M20.5 13.5A8.5 8.5 0 1 1 10.5 3.5a6.5 6.5 0 0 0 10 10Z"/>',
  gap:'<path d="M3 18l4-4 3 2"/><path d="M14 9l3-4 4 2"/><path d="M12 3v2M12 9v2M12 15v2M12 21v0"/>',
  flag:'<path d="M5 21V4"/><path d="M5 4h12l-2.5 4.5L17 13H5"/>',
  layers:'<path d="m12 2 10 5-10 5L2 7Z"/><path d="m2 17 10 5 10-5M2 12l10 5 10-5"/>', target:'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
};
const ic = (n, size=16, extra='') => `<svg class="ico ${extra}" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[n]||''}</svg>`;
const FLAG = (tip='Big move — past the alert threshold') => `<span class="flagm" title="${esc(tip)}">${ic('flag',12)}</span>`;
const FLAME = () => `<span class="hot" title="mention spike vs last scan">${ic('flame',13)}</span>`;
const TREND = () => `<span class="trend" title="trending on StockTwits">${ic('trend',13)}</span>`;
// Glossary-linked label: dotted underline, hover = one-line definition, click = full card.
const T = (id, label) => (typeof LEARN!=='undefined' && LEARN.byId[id])
  ? `<span class="term" data-term="${id}" tabindex="0">${label ?? esc(LEARN.byId[id].term)}</span>` : (label ?? id);
// Small "?" glyph for places where the label itself must stay clickable (sortable headers).
const Q = id => (typeof LEARN!=='undefined' && LEARN.byId[id]) ? `<span class="qh" data-term="${id}" tabindex="0" aria-label="What is this?">?</span>` : '';
const ph = (icon, title, sub='', right='') => `<div class="panel-h"><h2>${icon?ic(icon,15):''}${title}</h2>${sub?`<span class="sub">${sub}</span>`:''}${right?`<span class="spacer"></span>${right}`:''}</div>`;

let STATE = { held:new Set(), watched:new Set(), newSet:new Set(), chips:{}, ctx:[], recs:[], degen:[], summary:{}, portfolio:null, alerts:[], cfg:{}, sort:{col:'score',dir:-1},
  filter:'', minScore:0, ratingFilter:'', srcFilter:'', tuning:null, view:'dashboard', settings:null };

function toast(msg, ms=2800){ const t=$('#toast'); t.textContent=msg; t.classList.add('show');
  clearTimeout(toast._t); toast._t=setTimeout(()=>t.classList.remove('show'), ms); }

function sparkline(values, w=260, h=54, labels=true){
  if(!values || values.length < 2) return '<span class="mutc">No price history.</span>';
  const min=Math.min(...values), max=Math.max(...values), rng=(max-min)||1;
  const pts=values.map((v,i)=>[i/(values.length-1)*w, h-((v-min)/rng)*(h-6)-3]);
  const d=pts.map((p,i)=>(i?'L':'M')+p[0].toFixed(1)+' '+p[1].toFixed(1)).join(' ');
  const up=values[values.length-1]>=values[0], col=up?'var(--green)':'var(--red)';
  const id='g'+Math.random().toString(36).slice(2,8);
  return `<svg width="100%" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" style="display:block">
    <defs><linearGradient id="${id}" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="${col}" stop-opacity=".28"/>
    <stop offset="100%" stop-color="${col}" stop-opacity="0"/></linearGradient></defs>
    <path d="${d} L ${w} ${h} L 0 ${h} Z" fill="url(#${id})"/>
    <path d="${d}" fill="none" stroke="${col}" stroke-width="1.8" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>`
    + (labels?`<div style="display:flex;justify-content:space-between;font-size:10px" class="mutc"><span>low ${money(min)}</span><span>high ${money(max)}</span></div>`:'');
}
const miniSpark = v => (v&&v.length>1) ? `<div style="width:80px;height:22px">${sparkline(v,80,22,false)}</div>` : '<span class="mutc">·</span>';

// ================================================================= nav =====
const VIEWS = [
  ['sec','Overview'], ['dashboard','dashboard','Dashboard'], ['signals','signals','Signals','cRecs'], ['degen','degen','Degen plays','cDegen'],
  ['sec','Intel'], ['buzz','buzz','Social buzz'], ['smart','smart','Smart money'], ['earnings','earnings','Earnings'], ['crypto','crypto','Crypto'],
  ['sec','Yours'], ['portfolio','portfolio','Portfolio'], ['paper','flask','Paper'], ['watch','watch','Watchlist','cWatch'], ['alerts','alerts','Alerts','cAlerts'],
  ['sec','System'], ['perf','perf','Performance'], ['learn','book','Learn'], ['settings','settings','Settings'],
];
const TITLES = {dashboard:['Dashboard','The tape, your book and the top signals at a glance'],
  signals:['Signals','Every scored ticker — click a row for the full breakdown'],
  degen:['Degen plays','Meme momentum & squeeze setups — sized as gambles, not investments'],
  buzz:['Social buzz','Reddit · StockTwits · X · TikTok · YouTube'], smart:['Smart money','Insiders · Congress · unusual options · analysts'],
  earnings:['Earnings','Upcoming reports — yours first'], crypto:['Crypto','Trending coins and crypto chatter'],
  portfolio:['Portfolio','Holdings, P/L and sell rules'], paper:['Paper trading','Fake-money account — test the signals risk-free'], watch:['Watchlist','Names you\'re stalking'],
  alerts:['Alerts','Sell rules, watchlist targets, gaps and extended-hours moves'],
  perf:['Performance','Did the calls work? Auto-tune the weights from real returns'],
  learn:['Learning hub','What every number means, and how to use it — hover any dotted label in the app'],
  settings:['Settings','Sources, Apify, keys, notifications, schedule & the desktop app']};
// ---- v2.5 plugin views (registered by /static/mods/*.js) ----
const SYS_TICKERS = new Set(['DATA','RISK','PORTFOLIO','JOURNAL','SYSTEM']);   // alert sources that aren't stocks
Object.assign(ICONS, (window.SF&&SF.icons)||{});
(function mergeModViews(){
  const SECS={Overview:'Overview',Intel:'Intel',Yours:'Yours',System:'System'};
  for(const [id,m] of Object.entries((window.SF&&SF.views)||{})){
    TITLES[id]=[m.title||m.label, m.sub||''];
    let i=m.after?VIEWS.findIndex(v=>v[0]===m.after):-1;
    if(i<0){ const sec=VIEWS.findIndex(v=>v[0]==='sec'&&v[1]===(SECS[m.section]||'Yours'));
      i=sec; while(i+1<VIEWS.length && VIEWS[i+1][0]!=='sec') i++; }
    VIEWS.splice(i+1,0,[id,m.icon||'flask',m.label]);
    if(m.live) LIVE_VIEWS.add(id);
  }
})();
function sfAfter(v){ for(const fn of ((window.SF&&SF.after[v])||[])){ try{ Promise.resolve(fn(V())).catch(e=>console.error('mod',v,e)); }catch(e){ console.error('mod',v,e); } } }
function sfBadges(r){ let h=''; for(const fn of ((window.SF&&SF.badges)||[])){ try{ h+=fn(r)||''; }catch(e){} } return h; }
function sfDrawer(tk,d){ for(const fn of ((window.SF&&SF.drawer)||[])){ try{ Promise.resolve(fn(tk,d,$('#drawerBody'))).catch(e=>console.error('mod drawer',e)); }catch(e){ console.error(e); } } }
function renderNav(){
  $('#nav').innerHTML = VIEWS.map(v => v[0]==='sec' ? `<div class="navsec">${v[1]}</div>` :
    `<button class="nav${STATE.view===v[0]?' active':''}" data-v="${v[0]}"><span class="ic">${ic(v[1],17)}</span><span class="lbl">${v[2]}</span>${v[3]?`<span class="ct" id="${v[3]}">0</span>`:''}</button>`).join('');
  $$('#nav .nav').forEach(b => b.onclick = () => go(b.dataset.v));
  updateCounts();
}
function updateCounts(){
  const set=(id,n,hot)=>{ const e=$('#'+id); if(e){ e.textContent=n; e.classList.toggle('hot',!!hot&&n>0);} };
  set('cWatch', STATE.watchN||0); set('cRecs', STATE.recs.length); set('cDegen', STATE.degen.length); set('cAlerts', STATE.alerts.length, true);
}
function go(v, sub){
  if(!TITLES[v]) v='dashboard';
  STATE.sub = sub || null;
  STATE.view=v; store.set('view',v);
  const h='#'+v+(sub?'/'+sub:'');
  if(location.hash!==h) history.replaceState(null,'',h);
  $$('#nav .nav').forEach(b=>b.classList.toggle('active', b.dataset.v===v));
  $('#vTitle').textContent=TITLES[v][0]; $('#vSub').textContent=TITLES[v][1];
  $('#content').scrollTop=0;
  const fn = {dashboard:renderDashboard, signals:renderSignals, degen:renderDegen, buzz:loadBuzz, smart:loadSmart,
    earnings:loadEarnings, crypto:loadCrypto, portfolio:loadPortfolio, paper:loadPaper, watch:loadWatch, alerts:loadAlerts,
    perf:loadPerf, settings:loadSettings, learn:renderLearn}[v] || (window.SF&&SF.views[v]&&SF.views[v].render);
  if(fn) Promise.resolve(fn()).then(()=>{ if(STATE.view===v) sfAfter(v); }).catch(e=>console.error(e));
}
const V = () => $('#view');
const loading = msg => V().innerHTML = `<div class="panel"><div class="note"><span class="loader"></span> ${esc(msg||'loading…')}</div></div>`;

// ============================================================ glossary help ===
let tipT=null;
function bindTerms(){
  const tip=$('#tip');
  const show=el=>{ const t=LEARN.byId[el.dataset.term]; if(!t) return;
    tip.innerHTML=`<b>${esc(t.term)}</b><div>${t.short}</div><small>Click to learn more</small>`;
    tip.classList.add('show');
    const r=el.getBoundingClientRect(), tw=tip.offsetWidth, th=tip.offsetHeight;
    let x=Math.min(window.innerWidth-tw-10, Math.max(10, r.left+r.width/2-tw/2));
    let y=r.top-th-8; if(y<8) y=r.bottom+8;
    tip.style.left=x+'px'; tip.style.top=y+'px'; };
  document.addEventListener('mouseover', e=>{ const el=e.target.closest('[data-term]'); if(!el) return;
    clearTimeout(tipT); tipT=setTimeout(()=>show(el), 280); });
  document.addEventListener('mouseout', e=>{ if(e.target.closest('[data-term]')){ clearTimeout(tipT); tip.classList.remove('show'); } });
  document.addEventListener('focusin', e=>{ const el=e.target.closest('[data-term]'); if(el) show(el); });
  document.addEventListener('focusout', ()=>tip.classList.remove('show'));
  document.addEventListener('click', e=>{ const el=e.target.closest('[data-term]'); if(!el) return;
    e.preventDefault(); e.stopPropagation(); tip.classList.remove('show'); openTerm(el.dataset.term); }, true);
}
function termCard(t, full=true){
  const rel=(t.related||[]).filter(r=>LEARN.byId[r]);
  return `<div class="tcard" id="term-${t.id}">
    <div class="tcard-h"><h3>${esc(t.term)}</h3><span class="chip">${esc((LEARN.cats.find(c=>c[0]===t.cat)||[])[1]||'')}</span></div>
    <p class="tshort">${t.short}</p>
    ${full?`<div class="tbody">${t.body}</div>
    ${t.why?`<div class="tsec"><span class="tl pos">${ic('check',13)} Why it matters in StockFinder</span><div>${t.why}</div></div>`:''}
    ${t.watch?`<div class="tsec"><span class="tl amb">${ic('shield',13)} Watch out</span><div>${t.watch}</div></div>`:''}
    <div class="tfoot">${t.where&&t.where[0]!=='learn'?`<button class="sm" onclick="closeDrawer();go('${t.where[0]}')">${ic('right',12)} See it: ${esc(t.where[1])}</button>`:''}
      ${rel.map(r=>`<button class="sm ghost" data-term="${r}">${esc(LEARN.byId[r].term)}</button>`).join('')}</div>`:''}
  </div>`;
}
function openTerm(id){
  const t=LEARN.byId[id]; if(!t) return;
  openDrawerRaw('Learn', termCard(t) + `<div style="margin-top:14px"><button class="sm" onclick="closeDrawer();go('learn','${t.id}')">${ic('book',13)} Open in Learning hub</button></div>`);
  $('#drawerTitle').innerHTML=`${ic('book',16)} <span style="margin-left:6px">Learn</span>`;
}

// ================================================================ search ===
let sTimer, sSel=-1;
function bindSearch(){
  const q=$('#q'), box=$('#sres');
  q.addEventListener('input', () => { clearTimeout(sTimer); sTimer=setTimeout(doSearch, 180); });
  q.addEventListener('keydown', e => {
    const items=$$('.sres', box);
    if(e.key==='ArrowDown'){ sSel=Math.min(items.length-1,sSel+1); e.preventDefault(); }
    else if(e.key==='ArrowUp'){ sSel=Math.max(0,sSel-1); e.preventDefault(); }
    else if(e.key==='Enter'){ const it=items[Math.max(0,sSel)];
      if(it?.dataset.act){ runCmd(it.dataset.act); box.classList.remove('open'); q.value=''; q.blur(); return; }
      const t=it?.dataset.t || q.value.trim().toUpperCase().replace('$','');
      if(t && /^[A-Z.]{1,6}$/.test(t)){ openTicker(t); box.classList.remove('open'); q.blur(); } return; }
    else if(e.key==='Escape'){ box.classList.remove('open'); q.blur(); return; }
    items.forEach((x,i)=>x.classList.toggle('sel', i===sSel));
  });
  q.addEventListener('blur', () => setTimeout(()=>box.classList.remove('open'), 150));
}
// Ctrl+K is a command palette: tickers, pages, actions and glossary terms.
function commands(){
  const views=VIEWS.filter(v=>v[0]!=='sec').map(v=>({k:'go:'+v[0], icon:v[1], label:'Go to '+v[2], hint:'page'}));
  const acts=[['scan:quick','scan','Run quick scan'],['scan:standard','scan','Run standard scan'],['scan:deep','scan','Run deep scan'],
    ['go:paper','flask','Open Paper trading'],['pbuy:','flask','Paper buy a ticker…'],
    ['learn:cards','cards','Practice flashcards'],['keys','keyboard','Keyboard shortcuts']].map(([k,i,l])=>({k,icon:i,label:l,hint:'action'}))
    .concat(((window.SF&&SF.cmds)||[]).map((c,i)=>({k:'mod:'+i, icon:c.icon||'flask', label:c.label, hint:c.hint||'action'})));
  const terms=LEARN.terms.map(t=>({k:'term:'+t.id, icon:'book', label:t.term, hint:'learn', extra:t.short}));
  return [...acts, ...views, ...terms];
}
function runCmd(k){
  const [a,b]=k.split(':');
  if(a==='go') go(b); else if(a==='scan'){ $('#depthSel').value=b; runScan(); }
  else if(a==='term') openTerm(b); else if(a==='learn'){ STATE.learnTab=b; store.set('learnTab',b); go('learn'); }
  else if(a==='keys') showKeys();
  else if(a==='mod'){ const c=(SF.cmds||[])[+b]; c&&c.run&&c.run(); }
  else if(a==='pbuy'){ if(b) paperBuyCmd(b); else { go('paper'); setTimeout(()=>$('#ptT')?.focus(), 200); } }
}
async function doSearch(){
  const q=$('#q').value.trim(), box=$('#sres'); sSel=-1;
  if(!q){ box.classList.remove('open'); return; }
  const ql=q.toLowerCase();
  const cmds=commands().filter(c=>c.label.toLowerCase().includes(ql)).slice(0,5);
  const pb=/^paper\s*(?:buy\s+)?\$?([a-z.]{1,6})$/i.exec(q);
  if(pb && pb[1].toLowerCase()!=='buy'){ const t=pb[1].toUpperCase(); cmds.unshift({k:'pbuy:'+t, icon:'flask', label:`Paper buy ${t} · ${money(paperDefaultUsd())}`, hint:'action'}); }
  let tickers=[];
  if(/^\$?[A-Za-z.]{1,6}$/.test(q)){ try{ tickers=(await api('/api/search?q='+encodeURIComponent(q))).results||[]; }catch{} }
  else { try{ tickers=(await api('/api/search?q='+encodeURIComponent(q))).results||[]; }catch{} }
  box.innerHTML = tickers.slice(0,6).map(r=>`<div class="sres" data-t="${esc(r.ticker)}" onmousedown='openTicker(${JSON.stringify(r.ticker)})'>
      <span class="tk" style="width:56px">${esc(r.ticker)}</span><span class="mutc" style="flex:1;overflow:hidden;text-overflow:ellipsis">${esc(r.name||'')}</span>
      ${r.rating?`<span class="rating ${ratingClass(r.rating)}">${esc(r.rating)}</span>`:''}<span class="num">${money(r.price)}</span></div>`).join('')
    + (cmds.length?`<div class="sgroup">Pages, actions & glossary</div>`:'')
    + cmds.map(c=>`<div class="sres" data-act="${c.k}" onmousedown="runCmd('${c.k}')">${ic(c.icon,14)}<span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(c.label)}${c.extra?` <span class="mutc" style="font-size:11.5px">— ${esc(c.extra.replace(/<[^>]+>/g,'').slice(0,70))}${c.extra.length>70?'…':''}</span>`:''}</span><span class="chip">${c.hint}</span></div>`).join('')
    || `<div class="sres mutc">No match — press Enter to look up ${esc(q.toUpperCase())}</div>`;
  box.classList.add('open');
}
// ================================================================== scan ===
let pollT=null;
async function runScan(){
  const depth=$('#depthSel').value||'standard';
  try{
    const r=await api('/api/scan?depth='+encodeURIComponent(depth),{method:'POST'});
    if(!r.started) toast('A scan is already running — following it');
    pollScan();
  }catch(e){ toast('Scan failed: '+e.message); }
}
async function pollScan(){
  clearTimeout(pollT);
  let st; try{ st=await api('/api/scan/status'); }catch{ pollT=setTimeout(pollScan,2000); return; }
  const btn=$('#scanBtn'), prog=$('#prog');
  if(st.running){
    btn.disabled=true; btn.innerHTML=`<span class="loader light"></span> Scanning`;
    const chip=$('#scanStatus'); chip.hidden=false; chip.textContent=`${st.step||'Working…'} · ${Math.round(st.elapsed||0)}s`; chip.title=chip.textContent;
    prog.classList.add('indet'); $('#modeDot').className='dot run';
    pollT=setTimeout(pollScan, 900); return;
  }
  prog.classList.remove('indet'); btn.disabled=false; btn.innerHTML=`${ic('scan',14)} Scan`; $('#scanStatus').hidden=true;
  setModeDot();
  if(st.error){ toast('Scan failed: '+st.error); return; }
  if(st.finished && st.finished*1000 > (STATE.lastFinished||0)){
    STATE.lastFinished=st.finished*1000;
    SWR.m.clear(); TKC.clear();
    await loadRecs(); await Promise.all([refreshPortfolio(), refreshAlerts()]);
    const s=st.summary||{}, n=(st.alerts_fired||[]).length;
    toast(`Scan done · ${s.tickers_discovered||0} found → ${s.tickers_found||0} scored`+(n?` · ${n} new alert(s)`:''));
    if(n) pushNotify(st.alerts_fired);
    if(STATE.view!=='settings') go(STATE.view);
  }
}
function pushNotify(alerts){
  if(!('Notification' in window) || Notification.permission!=='granted' || STATE.cfg.desktop) return;
  try{ new Notification('StockFinder: '+(alerts.length===1?alerts[0].ticker+' sell signal':alerts.length+' sell signals'),
    {body: alerts.slice(0,4).map(a=>a.message).join('\n'), icon:'/static/icons/icon-192.png'}); }catch{}
}
async function loadRecs(){
  const [r, c]=await Promise.all([api('/api/recommendations'), api('/api/changes').catch(()=>null)]);
  STATE.recs=r.recommendations||[]; STATE.degen=r.degen_plays||[]; STATE.summary=r.summary||{};
  if(c){ STATE.changes=c; STATE.newSet=new Set((c.new||[]).map(x=>x.ticker)); }
  updateCounts();
}
async function refreshMine(){
  try{ const p=STATE.portfolio||await api('/api/portfolio'); STATE.held=new Set((p.holdings||[]).map(h=>h.ticker)); }catch{}
  try{ const w=await api('/api/watchlist'); STATE.watched=new Set((w.watchlist||[]).map(x=>x.ticker)); STATE.watchN=STATE.watched.size; updateCounts(); }catch{}
}
// ============================================================ dashboard ====
async function renderDashboard(){
  const p=STATE.portfolio?.totals||{}, s=STATE.summary||{};
  const top=STATE.recs.slice(0,8), dg=STATE.degen.slice(0,4);
  STATE.ctx=[...top,...dg].map(r=>r.ticker);
  const buys=STATE.recs.filter(r=>/Buy/.test(r.rating)).length;
  V().innerHTML = `
    <div class="panel intel" style="margin-bottom:16px" id="pulseBox"><div class="note"><span class="loader"></span> reading the tape…</div></div>
    <div class="stats six">
      ${stat('Portfolio', money(p.market_value), '', `${p.positions??0} positions`)}
      ${stat('Today', money(p.day_change_val), cls(p.day_change_val), pct(p.day_change_pct))}
      ${stat('Unrealized P/L', money(p.unrealized), cls(p.unrealized), pct(p.unrealized_pct))}
      ${stat('Buy signals', buys, 'pos', `of ${STATE.recs.length} scored`)}
      ${stat('Degen plays', STATE.degen.length, 'amb', 'high-risk flagged')}
      ${stat('Active alerts', STATE.alerts.length, STATE.alerts.length?'neg':'', s.ran_at?'last scan '+ago(s.ran_at):'')}
    </div>
    <div class="grid g-dash dash-main">
      <div class="grid" style="align-content:start">
        <div class="panel gold">${ph('signals','Top signals','highest composite score, non-degen',`<button class="sm" onclick="go('signals')">All signals</button>`)}
          ${srcLine()}
          <div class="pad">${top.length?`<div class="cards">${top.map(sigCard).join('')}</div>`:emptyScan()}</div></div>
        <div class="panel gold">${ph('degen','Hottest degen plays','',`<button class="sm" onclick="go('degen')">All degen plays</button>`)}
          <div class="pad">${dg.length?`<div class="cards">${dg.map(sigCard).join('')}</div>`:'<div class="mutc">Nothing flagged yet.</div>'}</div></div>
      </div>
      <div class="grid" style="align-content:start">
        <div class="panel yours">${ph('alerts','Alerts','',`<button class="sm" onclick="go('alerts')">Open</button>`)}
          <div>${STATE.alerts.slice(0,5).map(a=>`<div class="post chg" onclick='openTicker(${JSON.stringify(a.ticker)})'>${esc(a.message)}</div>`).join('')||'<div class="pad mutc">No active sell signals.</div>'}</div></div>
        <div class="panel intel" id="dashMovers">${ph('moon','Overnight & gap movers')}<div class="pad mutc"><span class="loader"></span></div></div>
        <div class="panel intel" id="dashChanges">${ph('diff','Since last scan')}<div class="pad mutc"><span class="loader"></span></div></div>
        <div class="panel intel" id="dashRot">${ph('rotate','Sector rotation')}<div class="pad mutc"><span class="loader"></span></div></div>
        <div class="panel intel" id="dashEarn">${ph('earnings','Earnings this week')}<div class="pad mutc"><span class="loader"></span></div></div>
        <div class="panel intel" id="dashSmart">${ph('smart','Smart-money leaders')}<div class="pad mutc"><span class="loader"></span></div></div>
        <div class="panel sys" id="dashClock">${ph('clock','Market clock')}<div class="pad mutc"><span class="loader"></span></div></div>
      </div>
    </div>
    ${disclaimer()}`;
  loadPulseInto('#pulseBox').then(()=>renderRotationPanel());
  api('/api/movers').then(d=>{ STATE.moversData=d; renderMovers(d); })
    .catch(e=>{ const b=$('#dashMovers'); if(b) b.innerHTML=ph('moon','Overnight & gap movers')+`<div class="pad mutc">Unavailable right now (${esc(e.message)}).</div>`; });
  api('/api/session').then(renderClock).catch(()=>{ const b=$('#dashClock'); if(b) b.remove(); });
  api('/api/earnings?days=7').then(d=>{
    const rows=(d.mine.length?d.mine:d.earnings).slice(0,7);
    $('#dashEarn').innerHTML=`${ph('earnings','Earnings this week',d.mine.length?'yours & scored':'largest',`<button class="sm" onclick="go('earnings')">All</button>`)}
      <table><tbody>${rows.map(r=>`<tr class="click" onclick='openTicker(${JSON.stringify(r.ticker)})'><td><b>${esc(r.ticker)}</b> ${r.held?'<span class="chip">held</span>':''}${r.watched?'<span class="chip">watching</span>':''}</td>
        <td class="mutc">${esc(fmtDay(r.date))} ${esc(r.when||'')}</td><td>${r.rating?`<span class="rating ${ratingClass(r.rating)}">${esc(r.rating)}</span>`:''}</td></tr>`).join('')||'<tr><td class="mutc">None found.</td></tr>'}</tbody></table>`;
  }).catch(()=>{ $('#dashEarn .pad').textContent='Earnings calendar unavailable.'; });
  api('/api/changes').then(d=>{
    const box=$('#dashChanges'); if(!box) return;
    if(!d.ready){ box.innerHTML=ph('diff','Since last scan')+`<div class="pad mutc">${esc(d.note||'')}</div>`; return; }
    const line=(label,list,fmt)=>list.length?`<div class="subhead">${label}</div>${list.slice(0,4).map(x=>`<div class="chg" onclick='openTicker(${JSON.stringify(x.ticker)})'><b>${esc(x.ticker)}</b>${fmt(x)}</div>`).join('')}`:'';
    const body = line('New on the board', d.new, x=>` <span class="rating ${ratingClass(x.rating)}">${esc(x.rating)}</span><span class="spacer"></span><span class="num mutc">${x.score}</span>`)
      + line('Upgraded', d.upgrades, x=>` <span class="mutc">${esc(x.from)} →</span> <span class="rating ${ratingClass(x.rating)}">${esc(x.rating)}</span><span class="spacer"></span><span class="num pos">${sgn(x.delta,1)}</span>`)
      + line('Mention surges', d.surges, x=>`<span class="spacer"></span><span class="num">${x.prev_mentions} → <b class="amb">${x.mentions}</b></span>`)
      + line('Downgraded', d.downgrades, x=>` <span class="mutc">${esc(x.from)} →</span> <span class="rating ${ratingClass(x.rating)}">${esc(x.rating)}</span><span class="spacer"></span><span class="num neg">${sgn(x.delta,1)}</span>`)
      + line('Dropped off', d.dropped, x=>` <span class="mutc">was ${esc(x.rating)}</span>`);
    box.innerHTML = ph('diff','Since last scan', d.since?ago(d.since):'') + (body || '<div class="pad mutc">Quiet — nothing material moved.</div>');
  }).catch(()=>{});
  api('/api/smartmoney').then(d=>{
    $('#dashSmart').innerHTML=`${ph('smart','Smart-money leaders','',`<button class="sm" onclick="go('smart')">Open</button>`)}
      ${(d.leaders||[]).filter(l=>l.smart_money>0).slice(0,6).map(l=>`<div class="post" style="padding:8px 16px;cursor:pointer" onclick='openTicker(${JSON.stringify(l.ticker)})'>
        <b>${esc(l.ticker)}</b> <span class="${cls(l.smart_money)}">${sgn(l.smart_money)}</span><div class="mutc" style="font-size:11.5px">${esc((l.notes||[]).join(' · '))}</div></div>`).join('')||'<div class="pad mutc">Run a scan to compute smart-money scores.</div>'}`;
  }).catch(()=>{});
}
const stat=(k,v,c,s)=>`<div class="stat"><div class="k">${k}</div><div class="v ${c} num">${v}</div>${s?`<div class="s">${s}</div>`:''}</div>`;
const fmtDay = d => { try{ return new Date(d+'T12:00:00').toLocaleDateString(undefined,{weekday:'short',month:'short',day:'numeric'});}catch{return d;} };
const emptyScan = () => `<div class="note">No signals yet. Hit <b>Scan</b> (or press <kbd>S</kbd>).<br>
  Tip: add your Apify token in <a href="#" onclick="go('settings');return false">Settings</a> to pull X, TikTok and YouTube too.</div>`;
function sigCard(r){
  const why=[];
  if(r.velocity_spike) why.push('mention spike');
  if(r.smart_notes?.length) why.push(r.smart_notes[0]);
  if(r.short_pct_float>=15) why.push(`${r.short_pct_float.toFixed(0)}% short`);
  const plat=['x','tiktok','youtube'].filter(p=>r[p+'_mentions']);
  if(plat.length) why.push('on '+plat.map(p=>PLAT[p]).join('/'));
  if(r.ape_mentions) why.push(`${r.ape_mentions} Reddit mentions/24h`);
  if(!why.length) why.push(`${r.mentions} mentions · social ${sgn(r.social_sentiment)}`);
  return `<div class="card" onclick='openTicker(${JSON.stringify(r.ticker)})'>
    <div class="top"><div><span class="tk">${esc(r.ticker)}</span> <span class="px">${money(r.price)}</span> <span class="${cls(r.day_change_pct)} px">${pct(r.day_change_pct)}</span></div>
      ${r.is_degen?`<span class="risk risk-${esc(r.risk_tier)}">${esc(r.risk_tier)}</span>`:`<span class="rating ${ratingClass(r.rating)}">${esc(r.rating)}</span>`}</div>
    <div style="display:flex;align-items:center;gap:8px;margin-top:6px"><span class="scorebar" style="flex:1"><i style="width:${r.score}%"></i></span><b class="num">${r.score}</b></div>
    <div style="height:26px;margin-top:6px">${(r.spark||[]).length>1?sparkline(r.spark,260,26,false):''}</div>
    <div class="why">${esc(why.slice(0,3).join(' · '))}</div></div>`;
}
function srcLine(){
  const s=STATE.summary||{};
  if(!s.tickers_found && !s.posts_scanned) return '';
  const ai=s.apify_items||{};
  const bits=[`depth <b>${esc(s.depth||'—')}</b>`,
    s.reddit_blocked?'<span class="amb">Reddit blocked → ApeWisdom/Apify</span>':`<b>${s.posts_scanned||0}</b> posts · <b>${s.comments_scanned||0}</b> comments`,
    `<b>${s.apewisdom_tickers||0}</b> ape`, `<b>${s.stocktwits_messages||0}</b> ST`, `<b>${s.headlines_scanned||0}</b> headlines`];
  for(const [k,v] of Object.entries(ai)) bits.push(`<b>${v}</b> ${esc(PLAT[k]||k)}`);
  if(s.options_scanned) bits.push(`<b>${s.options_scanned}</b> option chains`);
  if(s.sec_insider_trades||s.apify_trades) bits.push(`<b>${(s.sec_insider_trades||0)+(s.apify_trades||0)}</b> insider/congress trades`);
  bits.push(`<b>${s.tickers_discovered||0}</b> found → <b>${s.tickers_found||0}</b> scored`);
  if(s.used_demo) bits.unshift('<span class="amb">DEMO DATA</span>');
  return `<div class="srcline">${bits.join('<span class="mutc">·</span>')}</div>`;
}
const disclaimer=()=>`<div class="disclaimer"><b>Not financial advice.</b> StockFinder aggregates social chatter, news, filings and price data into signals to help you do your own research. Sentiment can be gamed by pump campaigns, congress trades are disclosed weeks late, and option flow can be hedging. Degen plays can and do go to zero. Verify everything and size responsibly.</div>`;

// ---- market session, overnight & gap movers (v2.4) ----
const SESS = {overnight:['Overnight','ext'], pre:['Pre-market','ext'], open:['Market open','open'], post:['After-hours','ext'], closed:['Closed','closed']};
const MOVE_LBL = {pre:'pre', post:'post', overnight:'overnight', open:'gap'};
const sessChip = (s, title='') => { const [l,c]=SESS[s]||[s||'—','closed'];
  return `<span class="sesschip ${c}"${title?` title="${esc(title)}"`:''}><i></i>${esc(l)}</span>`; };
const etTime = iso => { try{ return new Date(iso).toLocaleTimeString([], {hour:'numeric', minute:'2-digit', timeZone:'America/New_York'})+' ET'; }catch{ return ''; } };
function setSessChip(ss){
  const el=$('#sessChip'); if(!el || !ss || !ss.session) return;
  const [l,c]=SESS[ss.session]||[ss.label||ss.session,'closed'];
  el.className='sesschip '+c; el.innerHTML=`<i></i>${esc(l)}`; el.hidden=false; el.setAttribute('aria-label','Market session: '+l);
  el.title=[ss.label && ss.label!==l ? ss.label : '', ss.note, ss.session!=='open' && ss.next_open ? 'Next open '+ss.next_open : '', ss.et_time]
    .filter(Boolean).join(' · ') + ' — click to learn more';
  el.onclick=()=>openTerm(ss.session==='overnight'?'overnight_session':'extended_hours');
}
function moverRow(r, thr){
  const g=r.move_session==='open';
  const main = g ? (r.gap_pct ?? r.move_pct) : r.move_pct;
  const sub = g ? (r.move_pct!=null?`now ${pct1(r.move_pct)}`:'') : (r.gap_pct!=null && Math.abs(r.gap_pct)>=thr ? `gap ${pct1(r.gap_pct)}` : '');
  const lbl = MOVE_LBL[r.move_session]||r.move_session||'';
  const tip = [r.name, r.note, r.last_time&&!g?'last print '+etTime(r.last_time):''].filter(Boolean).join(' · ');
  return `<div class="chg mover" onclick='openTicker(${JSON.stringify(r.ticker)})' title="${esc(tip)}">
    <span class="fl">${r.flag?FLAG(`Moved ≥ ${thr}% — past the alert threshold`):''}</span><b class="tk">${esc(r.ticker)}</b><span class="bdg ${esc(r.group)}">${esc(r.group)}</span>
    <span class="chip ${g?'':'amb'}">${esc(lbl)}</span><span class="spacer"></span>
    <div class="msp">${(r.spark||[]).length>1?sparkline(r.spark,64,20,false):''}</div>
    <div class="mv num"><b class="${cls(main)}">${pct(main)}</b>${sub?`<small class="mutc">${sub}</small>`:''}</div></div>`;
}
function renderMovers(d){
  const box=$('#dashMovers'); if(!box || !d) return;
  const rows=d.rows||[], thr=d.threshold_pct??4, all=!!STATE.moversAll;
  const demo=/^Demo data\./.test(d.note||''), note=(d.note||'').replace(/^Demo data\.\s*/,'');
  const more = rows.length>7 ? `<button class="sm ghost" onclick="STATE.moversAll=!STATE.moversAll;renderMovers(STATE.moversData)">${all?'Top 7':'All '+rows.length}</button>` : '';
  box.innerHTML = ph('moon', T('extended_hours','Overnight & gap movers'), sessChip(d.session), more)
    + (rows.length ? rows.slice(0, all?rows.length:7).map(r=>moverRow(r,thr)).join('')
       : `<div class="pad mutc">No extended-hours moves on your holdings, watchlist or top signals yet.</div>`)
    + `<div class="footnote">${demo?'<span class="amb">Demo data.</span> ':''}${esc(note)}${rows.some(r=>r.flag)?` ${FLAG()} = moved ≥ ${thr}%.`:''}</div>`;
}
function renderClock(ss){
  const box=$('#dashClock'); if(!box || !ss) return;
  const hol=(ss.holidays||[]).slice(0,4);
  box.innerHTML = ph('clock', T('overnight_session','Market clock'), esc(ss.et_time||''))
    + `<div class="chg" style="cursor:default">${sessChip(ss.session)}<span class="mutc">${esc(ss.note||ss.label||'')}</span></div>`
    + (ss.session!=='open' && ss.next_open ? `<div class="chg" style="cursor:default"><span class="mutc">Next regular open</span><span class="spacer"></span><b class="num" style="font-weight:600">${esc(ss.next_open)}</b></div>` : '')
    + (hol.length ? `<div class="subhead">Holidays & early closes</div>` + hol.map(h=>`<div class="chg" style="cursor:default"><span class="num" style="width:92px">${esc(fmtDay(h.date))}</span>
        <span class="ell">${esc(h.name)}</span><span class="spacer"></span>${h.kind==='early'?'<span class="chip amb">early close</span>':'<span class="chip">closed</span>'}</div>`).join('') : '')
    + '<div style="height:6px"></div>';
}
const moversMap = () => api('/api/movers').then(d=>{ STATE.moversData=d; return Object.fromEntries((d.rows||[]).map(r=>[r.ticker,r])); }).catch(()=>({}));
// compact second line for tables that have no room for a column (Portfolio → Day)
function extSub(r){
  if(!r) return '';
  const g=r.move_session==='open', v=g ? r.gap_pct : r.move_pct;
  if(v==null || (g && Math.abs(v)<0.05)) return '';
  return `<br><small><span class="mutc">${esc(MOVE_LBL[r.move_session]||r.move_session)}</span> <span class="${cls(v)}">${pct1(v)}</span>${r.flag?' '+FLAG():''}</small>`;
}
function extCell(r){
  if(!r) return '<span class="mutc">—</span>';
  const g=r.move_session==='open', v=g ? r.gap_pct : r.move_pct;
  if(v==null) return '<span class="mutc">—</span>';
  return `<span class="${cls(v)}">${pct1(v)}</span> <span class="mutc" style="font-size:11px">${esc(MOVE_LBL[r.move_session]||r.move_session)}</span>${r.flag?' '+FLAG():''}`;
}

// ---- sector rotation panel ----
const ROT_LABEL={inflow:['Inflow','pos','▲'], outflow:['Outflow','neg','▼'], reversal_up:['Turning up','pos','↗'], reversal_down:['Rolling over','neg','↘']};
function renderRotationPanel(){
  const box=$('#dashRot'), r=STATE.rotation; if(!box) return;
  if(!r){ box.innerHTML=ph('rotate','Sector rotation')+'<div class="pad mutc">Unavailable right now.</div>'; return; }
  const live=(r.sectors||[]).filter(x=>x.state!=='neutral').sort((a,b)=>Math.abs(b.rs_1w)-Math.abs(a.rs_1w));
  const row=x=>{ const [l,c,a]=ROT_LABEL[x.state]||[x.state,'mutc','']; return `<div class="chg"><b>${esc(x.label)}</b> <span class="mutc" style="font-size:11px">${esc(x.symbol)}</span>
    <span class="spacer"></span><span class="chip ${c}">${a} ${l}</span><span class="num ${cls(x.rs_1w)}" style="width:62px;text-align:right">${sgn(x.rs_1w,1)} pts</span></div>`; };
  box.innerHTML = ph('rotate', `${T('rotation','Sector rotation')}`, `1-week vs S&P · ±${r.threshold} pts`)
    + (live.length ? live.slice(0,6).map(row).join('') : '<div class="pad mutc">No sector is moving more than ±'+r.threshold+' pts vs the S&P this week.</div>')
    + ((r.log||[]).length ? `<div class="subhead">Recent shifts</div>${r.log.slice(0,4).map(e=>{ const [l,c,a]=ROT_LABEL[e.state]||[e.state,'mutc',''];
        return `<div class="chg" style="cursor:default"><span class="${c}">${a}</span> <b>${esc(e.label)}</b> <span class="mutc">${l.toLowerCase()}</span><span class="spacer"></span><span class="mutc" style="font-size:11px">${ago(e.at)}</span></div>`; }).join('')}` : '');
}

// ---- pulse (indexes, sectors, fear & greed) ----
async function loadPulseInto(sel){
  try{
    const [d, rot] = await Promise.all([api('/api/pulse'), api('/api/rotation').catch(()=>null)]);
    const box=$(sel); if(!box) return;
    STATE.pulse=d; STATE.rotation=rot; STATE.pulseAt=Date.now();
    const fg=d.fear_greed, rg=d.regime||{};
    const rgCol = rg.label==='Risk-on'?'var(--green)':rg.label==='Risk-off'?'var(--red)':'var(--amber)';
    box.innerHTML=`<div class="regime">
      ${fg?gauge(fg):''}
      <div style="min-width:160px"><div class="mutc" style="font-size:12.5px">${T('regime','Market regime')}</div>
        <div class="bigstat" style="color:${rgCol}">${esc(rg.label||'—')}</div>
        <div class="mutc" style="font-size:12px">${esc((rg.notes||[]).join(' · '))}</div>
        ${fg?`<div class="mutc" style="font-size:11.5px;margin-top:4px">F&G week ago ${fg.week_ago??'—'} · month ago ${fg.month_ago??'—'}</div>`:''}
        <div class="mutc" style="font-size:10.5px;margin-top:6px" id="pulseAge">updated just now</div></div>
      <div class="tiles idx">${(d.indexes||[]).map(t=>`<div class="tile"><div class="l"><span>${t.symbol==='^VIX'?T('vix','VIX'):t.symbol==='^TNX'?T('yield10','10Y yield'):esc(t.label)}</span><span class="${cls(t.day)}">${pct(t.day)}</span></div>
        <div class="p num">${t.symbol==='^TNX'?(t.price??'—')+'%':t.price==null?'—':Number(t.price).toLocaleString(undefined,{maximumFractionDigits:2})}</div>
        <div style="height:20px">${(t.spark||[]).length>1?sparkline(t.spark,140,20,false):''}</div></div>`).join('')}</div></div>
      <div style="padding:0 16px 14px"><div class="heat-h"><span class="mutc" style="font-size:12.5px">${T('sector_etf','Sectors')}</span>
        <span class="spacer"></span><div class="segs sm">${[['day','1D'],['w1','1W'],['m1','1M'],['rs','vs S&P']].map(([k,l])=>`<button class="seg ${heatMode()===k?'on':''}" onclick="store.set('heat','${k}');loadPulseInto('${sel}')">${l}</button>`).join('')}</div>
        ${Q('relative_strength')}</div>
      <div class="heat">${(d.sectors||[]).map(t=>heatCell(t, rot)).join('')}</div></div>`;
  }catch(e){ const b=$(sel); if(b) b.innerHTML=`<div class="note">Market pulse unavailable: ${esc(e.message)}</div>`; }
}
const heatMode = () => store.get('heat','m1');
function heatCell(t, rot){
  const mode=heatMode();
  const r=(rot?.sectors||[]).find(x=>x.symbol===t.symbol)||{};
  const v = mode==='rs' ? r.rs_1w : t[mode];
  const scale = mode==='day'?3:mode==='w1'?5:8;
  const a=Math.min(1,Math.abs(v??0)/scale);
  const bg = `color-mix(in srgb, ${(v??0)>=0?'var(--gain)':'var(--loss)'} ${Math.round(10+a*30)}%, var(--s1))`;
  const st = r.state && r.state!=='neutral' ? `<span class="rot ${r.state}" title="${esc(r.state.replace('_',' '))}">${r.state==='inflow'||r.state==='reversal_up'?'▲':'▼'}</span>` : '';
  const sub = mode==='rs' ? `<small class="mutc">1M ${sgn(r.rs_1m,1)}</small>` : `<small class="mutc">${pct1(t.day)} today</small>`;
  return `<div class="hcell" style="background:${bg}" title="${esc(t.symbol)}"><b>${esc(t.label)} ${st}</b><span class="num">${mode==='rs'?sgn(v,1)+' pts':pct1(v)} ${mode==='day'?'':sub}</span></div>`;
}
function gauge(fg){
  return gaugeSvg(fg).replace('Fear & Greed ·', `${T('fear_greed','Fear & Greed')} ·`);
}
function gaugeSvg(fg){
  const s=Math.max(0,Math.min(100,fg.score||0)), ang=Math.PI*(1-s/100);
  const x=75+58*Math.cos(ang), y=78-58*Math.sin(ang);
  const col = s<25?'var(--loss)':s<45?'var(--orange)':s<55?'var(--gold)':s<75?'#7CF0C4':'var(--gain)';
  return `<div class="gauge"><svg viewBox="0 0 150 84" width="150" height="84">
    <defs><linearGradient id="fgg" x1="0" x2="1"><stop offset="0" style="stop-color:var(--loss)"/><stop offset=".5" style="stop-color:var(--gold)"/><stop offset="1" style="stop-color:var(--gain)"/></linearGradient></defs>
    <path d="M17 78 A58 58 0 0 1 133 78" fill="none" stroke="url(#fgg)" stroke-width="10" stroke-linecap="round" opacity=".85"/>
    <line x1="75" y1="78" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" style="stroke:var(--txt)" stroke-width="3" stroke-linecap="round"/>
    <circle cx="75" cy="78" r="5" style="fill:var(--txt)"/></svg>
    <div style="position:absolute;left:0;right:0;top:34px;text-align:center"><div style="font-size:20px;font-weight:700;color:${col}">${Math.round(s)}</div></div>
    <div style="text-align:center;font-size:11px;margin-top:-2px" class="mutc">Fear & Greed · <span style="color:${col}">${esc(fg.rating)}</span></div></div>`;
}

// ============================================================== signals ====
function sortRows(rows){
  const {col,dir}=STATE.sort;
  return [...rows].sort((a,b)=>{ let x=a[col],y=b[col];
    if(Array.isArray(x)) { x=x.length; y=(y||[]).length; }
    if(typeof x==='string') return dir*(''+x).localeCompare(''+y);
    return dir*(((x??-1e9))-((y??-1e9))); });
}
function applyFilters(list){
  const q=STATE.filter.trim().toUpperCase(), chips=STATE.chips||{};
  return list.filter(r => (!q || r.ticker.includes(q) || (r.name||'').toUpperCase().includes(q) || (r.subs||[]).some(s=>s.toUpperCase().includes(q)))
    && (r.score >= STATE.minScore) && (!STATE.ratingFilter || r.rating === STATE.ratingFilter)
    && (!STATE.srcFilter || (r.sources||[]).includes(STATE.srcFilter))
    && (!chips.spike || r.velocity_spike) && (!chips.smart || (r.smart_money||0) > 0.1)
    && (!chips.flow || (r.options?.unusual_count||0) > 0) && (!chips.mine || STATE.held.has(r.ticker) || STATE.watched.has(r.ticker))
    && (!chips.fresh || STATE.newSet.has(r.ticker)) && (!chips.earn || earningsSoon(r)));
}
const earningsSoon = r => r.earnings_date && (r.earnings_date*1000 - Date.now()) < 8*864e5 && (r.earnings_date*1000 - Date.now()) > -864e5;
const QUICK_CHIPS = [['spike','flame','Mention spike'],['smart','smart','Smart money +'],['flow','zap','Unusual options'],
  ['earn','earnings','Earnings ≤7d'],['fresh','plus','New this scan'],['mine','portfolio','Held / watching']];
const badges = r => sfBadges(r)+`${STATE.held.has(r.ticker)?'<span class="bdg held" title="In your portfolio">held</span>':''}${STATE.watched.has(r.ticker)?'<span class="bdg watch" title="On your watchlist">watch</span>':''}${STATE.newSet.has(r.ticker)?'<span class="bdg new" title="New since the previous scan">new</span>':''}${earningsSoon(r)?'<span class="bdg earn" title="Reports earnings within a week">earn</span>':''}`;
function persistFilters(){ store.set('sig', {sort:STATE.sort, minScore:STATE.minScore, rating:STATE.ratingFilter, src:STATE.srcFilter, chips:STATE.chips}); }
function renderSignals(){
  const all=sortRows(STATE.recs), rows=applyFilters(all);
  STATE.ctx = rows.map(r=>r.ticker);
  const head=[['rating','Rating','rating'],['ticker','Ticker',''],['score','Signal','signal_score'],['price','Price',''],['day_change_pct','Day',''],
    ['spark','30d',''],['mentions','Mentions','mention_volume'],['sources','Sources','apewisdom'],['social_sentiment','Social','sentiment'],['news_sentiment','News','sentiment'],
    ['momentum','Momo','momentum'],['smart_money','Smart $','smart_money'],['short_pct_float','Short %','short_interest'],['chg_1mo','1M','']];
  const th=head.map(([c,l,t])=>`<th onclick="setSort('${c}')">${l}${t?Q(t):''}${STATE.sort.col===c?(STATE.sort.dir<0?' ▾':' ▴'):''}</th>`).join('');
  const body = rows.length ? rows.map(r=>`<tr class="click" onclick='openTicker(${JSON.stringify(r.ticker)})'>
      <td><span class="rating ${ratingClass(r.rating)}">${esc(r.rating)}</span></td>
      <td><span class="tk">${esc(r.ticker)}</span>${badges(r)}${r.name?`<span class="nm">${esc(r.name)}</span>`:''}</td>
      <td><span class="scorebar"><i style="width:${r.score}%"></i></span> <b class="num">${r.score}</b></td>
      <td class="num">${money(r.price)}</td><td class="num ${cls(r.day_change_pct)}">${pct(r.day_change_pct)}</td>
      <td>${miniSpark(r.spark)}</td>
      <td class="num">${r.mentions}${r.velocity_spike?' '+FLAME():''}${r.is_trending_stocktwits?' '+TREND():''}</td>
      <td><span class="srcs left">${srcPills(r.sources)}</span></td>
      <td class="num ${cls(r.social_sentiment)}">${sgn(r.social_sentiment)}</td>
      <td class="num ${cls(r.news_sentiment)}">${sgn(r.news_sentiment)}</td>
      <td class="num ${cls(r.momentum)}">${sgn(r.momentum)}</td>
      <td class="num ${cls(r.smart_money)}" title="${esc((r.smart_notes||[]).join(' · '))}">${r.smart_money?sgn(r.smart_money):'<span class="mutc">·</span>'}</td>
      <td class="num ${r.short_pct_float>=20?'amb':''}">${r.short_pct_float!=null?r.short_pct_float.toFixed(1)+'%':'—'}</td>
      <td class="num ${cls(r.chg_1mo)}">${pct(r.chg_1mo)}</td></tr>`).join('')
    : `<tr><td colspan="14">${all.length?`<div class="empty">Nothing matches those filters. <button class="sm" onclick="clearFilters()">Clear filters</button></div>`:emptyScan()}</td></tr>`;
  const srcOpts=['reddit','apewisdom','stocktwits','news','x','tiktok','youtube'];
  const chips=STATE.chips||{};
  const active = STATE.filter||STATE.minScore||STATE.ratingFilter||STATE.srcFilter||Object.values(chips).some(Boolean);
  V().innerHTML = `<div class="panel">
      ${srcLine()}
      <div class="toolbar">
        <input type="search" id="fQ" placeholder="Filter ticker, name or sub…" value="${esc(STATE.filter)}" style="min-width:200px">
        <label class="chk" style="font-size:12px">Min score <input type="range" id="fS" min="0" max="100" step="5" value="${STATE.minScore}" style="width:110px"> <span class="mutc num" id="fSv" style="width:18px">${STATE.minScore}</span></label>
        <select id="fR"><option value="">All ratings</option>${['Strong Buy','Buy','Watch','Neutral','Avoid'].map(r=>`<option ${STATE.ratingFilter===r?'selected':''}>${r}</option>`).join('')}</select>
        <select id="fSrc"><option value="">Any source</option>${srcOpts.map(s=>`<option value="${s}" ${STATE.srcFilter===s?'selected':''}>Seen on ${PLAT[s]||s}</option>`).join('')}</select>
        <span class="mutc">${rows.length} of ${all.length}</span>${active?'<button class="sm ghost" onclick="clearFilters()">Clear</button>':''}<span class="spacer"></span>
        <button class="sm" onclick="location.href='/api/export/recommendations'">${ic('download',13)} CSV</button></div>
      <div class="chipbar">${QUICK_CHIPS.map(([k,i,l])=>`<button class="qchip ${chips[k]?'on':''}" onclick="toggleChip('${k}')">${ic(i,12)} ${l}</button>`).join('')}</div>
      <div class="scroll" style="max-height:calc(100vh - 270px)"><table><thead><tr>${th}</tr></thead><tbody>${body}</tbody></table></div></div>`;
  const q=$('#fQ'); q.oninput=e=>{ STATE.filter=e.target.value; renderSignals(); const n=$('#fQ'); n.focus(); n.setSelectionRange(n.value.length,n.value.length); };
  $('#fS').oninput=e=>{ STATE.minScore=+e.target.value; $('#fSv').textContent=STATE.minScore; };
  $('#fS').onchange=e=>{ STATE.minScore=+e.target.value; persistFilters(); renderSignals(); };
  $('#fR').onchange=e=>{ STATE.ratingFilter=e.target.value; persistFilters(); renderSignals(); };
  $('#fSrc').onchange=e=>{ STATE.srcFilter=e.target.value; persistFilters(); renderSignals(); };
}
function toggleChip(k){ STATE.chips=STATE.chips||{}; STATE.chips[k]=!STATE.chips[k]; persistFilters(); renderSignals(); }
function clearFilters(){ STATE.filter=''; STATE.minScore=0; STATE.ratingFilter=''; STATE.srcFilter=''; STATE.chips={}; persistFilters(); renderSignals(); }
function setSort(col){ const s=STATE.sort; s.dir = s.col===col ? -s.dir : -1; s.col=col; persistFilters(); renderSignals(); }
// ================================================================ degen ====
function renderDegen(){
  STATE.ctx = STATE.degen.map(r=>r.ticker);
  const flame=FLAME();
  const cards = STATE.degen.length ? STATE.degen.map(r=>`<div class="dcard">
      <div class="top"><div class="ttl">${tkLink(r.ticker)} <span class="mutc num">${money(r.price)}</span> <span class="${cls(r.day_change_pct)} num" style="font-size:12px">${pct(r.day_change_pct)}</span></div>
        <span class="risk risk-${esc(r.risk_tier)}" data-term="risk_tier">${esc(r.risk_tier)} · ${r.risk_score}</span></div>
      <div class="warn">${esc((r.position_warning||'').replace(/^\u26a0\s*/,''))}</div>
      <div class="body">
        <div class="cardspark">${(r.spark||[]).length>1?sparkline(r.spark,260,30,false):''}</div>
        <div class="metrics">
          <div class="metric"><span class="l">${T('mention_volume','Mentions')}</span><span class="n">${r.mentions}${r.velocity_spike?' '+flame:''}</span></div>
          <div class="metric"><span class="l">${T('rel_volume','Rel vol')}</span><span class="n">${r.rel_volume?r.rel_volume+'x':'—'}</span></div>
          <div class="metric"><span class="l">${T('short_interest','Short')}</span><span class="n ${r.short_pct_float>=20?'amb':''}">${r.short_pct_float!=null?r.short_pct_float.toFixed(0)+'%':'—'}</span></div>
          <div class="metric"><span class="l">1M</span><span class="n ${cls(r.chg_1mo)}">${pct1(r.chg_1mo)}</span></div>
          <div class="metric"><span class="l">${T('sentiment','Social')}</span><span class="n ${cls(r.social_sentiment)}">${sgn(r.social_sentiment)}</span></div>
        </div>
        ${r.options?.unusual_count?`<div class="flowchip">${ic('zap',12)} ${r.options.unusual_count} unusual option prints · C/P ${r.options.call_put_ratio??'—'}</div>`:''}
        <ul class="reasons">${(r.risk_reasons||[]).map(x=>`<li>${esc(x)}</li>`).join('')||'<li>Momentum / meme-driven</li>'}</ul>
      </div>
      <div class="foot"><button class="sm" onclick='openTicker(${JSON.stringify(r.ticker)})'>Details</button>
        <button class="sm" onclick='addWatchQuick(${JSON.stringify(r.ticker)})'>${ic('plus',12)} Watch</button>
        <span class="spacer"></span><span class="srcs">${srcPills(r.sources)}</span></div></div>`).join('') : emptyScan();
  V().innerHTML = `<div class="cards degen">${cards}</div>${disclaimer()}`;
}

// ================================================================= buzz ====
async function loadBuzz(){
  loading('pulling social buzz…');
  try{
    const d=await api('/api/buzz');
    const bp=d.by_platform||{};
    const platCard=(k,label)=>`<div class="panel"><div class="panel-h"><h2><span class="src ${k}" style="margin-right:6px">${PLAT[k]||k}</span>${label}</h2><span class="sub">by mentions</span></div>
      <table class="tight"><tbody>${(bp[k]||[]).slice(0,10).map(r=>`<tr class="click" onclick='openTicker(${JSON.stringify(r.ticker)})'><td class="tk">${esc(r.ticker)}</td><td class="num">${r.mentions}</td>
        <td class="num ${cls(r.sentiment)}">${sgn(r.sentiment)}</td><td class="num ${cls(r.day)}">${pct(r.day)}</td></tr>`).join('')
        ||`<tr><td class="mutc wrap">${k==='stocktwits'?'Nothing yet — run a scan.':(d.apify_configured?'No mentions cached yet — run a Deep scan or "Run now" in Settings → Apify.':'Needs Apify — add your token in Settings.')}</td></tr>`}</tbody></table></div>`;
    V().innerHTML=`
      ${d.apify_configured?'':`<div class="infobox" style="margin-bottom:14px">X, TikTok and YouTube come from Apify. Paste your Apify API token in <a href="#" onclick="go('settings');return false">Settings → Apify</a> to light those up — ApeWisdom and StockTwits work without it.</div>`}
      <div class="grid g-dash">
        <div class="panel"><div class="panel-h"><h2>${ic('buzz',15)}Reddit + 4chan leaderboard</h2><span class="sub">ApeWisdom · last 24h vs the 24h before</span></div>
          <div class="scroll"><table><thead><tr><th>#</th><th>Ticker</th><th>Mentions</th><th>24h ago</th><th>Change</th><th>Upvotes</th><th>Rank Δ</th></tr></thead><tbody>
          ${(d.apewisdom||[]).map(r=>`<tr class="click" onclick='openTicker(${JSON.stringify(r.ticker)})'><td class="mutc">${r.rank}</td><td><span class="tk">${esc(r.ticker)}</span><span class="nm">${esc(r.name)}</span></td>
            <td class="num">${r.mentions}</td><td class="num mutc">${r.mentions_24h_ago??'—'}</td><td class="num ${cls(r.mention_change_pct)}">${pct1(r.mention_change_pct)}</td>
            <td class="num mutc">${big(r.upvotes)}</td><td class="num ${cls(r.rank_change)}">${r.rank_change==null?'—':sgn(r.rank_change,0)}</td></tr>`).join('')||'<tr><td colspan="7" class="empty">ApeWisdom unreachable right now.</td></tr>'}
          </tbody></table></div></div>
        <div class="panel"><div class="panel-h"><h2>${ic('rocket',15)}Biggest attention gainers</h2><span class="sub">mentions vs 24h ago</span></div>
          <table><tbody>${(d.ape_movers||[]).map(r=>`<tr class="click" onclick='openTicker(${JSON.stringify(r.ticker)})'><td class="tk">${esc(r.ticker)}</td>
            <td class="num">${r.mentions_24h_ago} → ${r.mentions}</td><td class="num pos">${pct1(r.mention_change_pct)}</td></tr>`).join('')||'<tr><td class="mutc pad">—</td></tr>'}</tbody></table></div>
      </div>
      <div class="grid gauto" style="margin-top:14px">${platCard('x','X / Twitter')}${platCard('tiktok','TikTok')}${platCard('youtube','YouTube')}${platCard('stocktwits','StockTwits')}</div>
      <div class="panel" style="margin-top:14px"><div class="panel-h"><h2>${ic('signals',15)}Live feed</h2><span class="sub">top-engagement posts from your Apify jobs</span>
        <span class="spacer"></span><select id="feedF"><option value="">All platforms</option><option value="x">X</option><option value="tiktok">TikTok</option><option value="youtube">YouTube</option><option value="reddit">Reddit</option></select></div>
        <div class="feed scroll" id="feedBox"></div></div>`;
    const renderFeed=f=>{ const items=(d.feed||[]).filter(p=>!f||p.platform===f).slice(0,80);
      $('#feedBox').innerHTML = items.map(p=>`<div class="item"><span class="src ${esc(p.platform)}" style="height:fit-content">${esc(PLAT[p.platform]||p.platform)}</span>
        <div style="min-width:0"><div class="txt">${p.title?`<b>${esc(p.title)}</b> `:''}${esc((p.text||'').slice(0,320))}</div>
        <div class="meta">${p.author?'@'+esc(p.author)+' · ':''}${ic('flame',11)} ${big(p.score)}${p.views?` · ${ic('watch',11)} ${big(p.views)}`:''} · <a href="${safeUrl(p.url)}" target="_blank" rel="noopener">open ${ic('ext',11)}</a></div></div></div>`).join('')
        || '<div class="empty">No Apify social items cached yet.</div>'; };
    renderFeed(''); $('#feedF').onchange=e=>renderFeed(e.target.value);
  }catch(e){ V().innerHTML=`<div class="panel"><div class="note">Couldn't load buzz: ${esc(e.message)}</div></div>`; }
}

// =========================================================== smart money ===
async function loadSmart(){
  loading('following the money…');
  try{
    const d=await api('/api/smartmoney');
    STATE.ctx=[...new Set([...(d.leaders||[]).map(l=>l.ticker),...(d.flow||[]).map(f=>f.ticker)])];
    const trades=(list,cong)=>`<table><thead><tr><th>Date</th><th>Ticker</th><th>Side</th><th>${cong?'Member':'Insider'}</th><th>${cong?'Chamber':'Role'}</th><th>Amount</th><th>Now</th><th>Src</th></tr></thead><tbody>
      ${list.map(t=>`<tr class="click" onclick='openTicker(${JSON.stringify(t.ticker)})'><td class="mutc">${esc((t.date||'').slice(0,10))}</td><td class="tk">${esc(t.ticker)}</td>
        <td class="${t.side==='buy'?'pos':t.side==='sell'?'neg':'mutc'}"><b>${esc((t.side||'').toUpperCase())}</b></td><td>${esc(t.who||'')}</td><td class="mutc">${esc(t.role||'')}</td>
        <td class="num">${t.amount_usd?'$'+big(t.amount_usd):esc(t.amount||'—')}${t.shares?` <span class="mutc">(${big(t.shares)} sh @ ${money(t.price)})</span>`:''}</td>
        <td class="num">${money(t.price_now)}</td><td><span class="chip">${esc(t.source||'')}</span></td></tr>`).join('')||'<tr><td colspan="8" class="empty">None in the current window.</td></tr>'}</tbody></table>`;
    V().innerHTML=`
      <div class="grid g2">
        <div class="panel"><div class="panel-h"><h2>${ic('trend',15)}Leaders</h2><span class="sub">insiders, congress, options & analysts leaning bullish ${Q('smart_money')}</span></div>
          ${(d.leaders||[]).filter(l=>l.smart_money>0).map(l=>`<div class="post" style="padding:8px 16px;cursor:pointer" onclick='openTicker(${JSON.stringify(l.ticker)})'>
            <b>${esc(l.ticker)}</b> <span class="${cls(l.smart_money)} num">${sgn(l.smart_money)}</span> ${l.rating?`<span class="rating ${ratingClass(l.rating)}">${esc(l.rating)}</span>`:''}
            <div class="mutc" style="font-size:11.5px">${esc((l.notes||[]).join(' · '))}</div></div>`).join('')||'<div class="pad mutc">No bullish smart-money reads in the last scan.</div>'}
          ${(d.laggards||[]).length?`<div class="subhead neg">Leaning bearish</div>${d.laggards.map(l=>`<div class="post" style="padding:8px 16px;cursor:pointer" onclick='openTicker(${JSON.stringify(l.ticker)})'>
            <b>${esc(l.ticker)}</b> <span class="neg num">${sgn(l.smart_money)}</span><div class="mutc" style="font-size:11.5px">${esc((l.notes||[]).join(' · '))}</div></div>`).join('')}`:''}</div>
        <div class="panel"><div class="panel-h"><h2>${ic('zap',15)}Unusual options flow</h2><span class="sub">volume ≫ ${T('open_interest','open interest')} on near expiries ${Q('unusual_options')}</span></div>
          <div class="scroll"><table><thead><tr><th>Ticker</th><th>Price</th><th>${T('cp_ratio','C/P vol')}</th><th>Unusual</th><th>${T('premium','Call prem')}</th><th>${T('premium','Put prem')}</th><th>${T('flow_skew','Skew')}</th></tr></thead><tbody>
          ${(d.flow||[]).map(f=>`<tr class="click" onclick='openTicker(${JSON.stringify(f.ticker)})'><td class="tk">${esc(f.ticker)}</td><td class="num">${money(f.price)}</td><td class="num">${f.call_put_ratio??'—'}</td>
            <td class="num">${f.unusual_count}</td><td class="num pos">$${big(f.unusual_call_premium)}</td><td class="num neg">$${big(f.unusual_put_premium)}</td>
            <td class="num ${cls(f.flow_skew)}">${sgn(f.flow_skew)}</td></tr>`).join('')||'<tr><td colspan="7" class="empty">No unusual prints in the scanned names.</td></tr>'}</tbody></table></div></div>
      </div>
      <div class="panel" style="margin-top:14px"><div class="panel-h"><h2>${ic('user',15)}Insider trades</h2><span class="sub">open-market buys/sells · ${T('form4','SEC Form 4')} + Finviz (Apify)</span></div><div class="scroll">${trades(d.insider||[])}</div></div>
      <div class="panel" style="margin-top:14px"><div class="panel-h"><h2>${ic('smart',15)}Congress trades</h2><span class="sub">${T('congress','STOCK Act disclosures')} (Apify) — filed up to 45 days after the trade</span></div><div class="scroll">${trades(d.congress||[],true)}</div></div>
      ${disclaimer()}`;
  }catch(e){ V().innerHTML=`<div class="panel"><div class="note">Couldn't load smart money: ${esc(e.message)}</div></div>`; }
}

// ============================================================= earnings ====
async function loadEarnings(){
  loading('loading the earnings calendar…');
  try{
    const [d, res] = await Promise.all([api('/api/earnings?days=14'), api('/api/earnings/results').catch(()=>({results:[]}))]);
    const rows=[...d.earnings].sort((a,b)=>(a.date||'').localeCompare(b.date||'') || (b.held+b.watched)-(a.held+a.watched) || (b.market_cap||0)-(a.market_cap||0));
    STATE.earnRows=rows; STATE.moves=STATE.moves||{};
    const mineOnly = store.get('earnMine', true);
    V().innerHTML=`
      <div class="grid g-dash">
        <div class="panel">${ph('earnings','Upcoming reports','next 14 days')}
          <div class="toolbar"><input id="eQ" type="search" placeholder="Filter…">
            <label class="chk"><input type="checkbox" id="eMine" ${mineOnly?'checked':''}> Only mine / scored</label><span class="mutc" id="eCt"></span>
            <span class="spacer"></span><span class="mutc" style="font-size:11.5px" id="eMovesNote"></span></div>
          <div class="scroll" style="max-height:calc(100vh - 230px)"><table><thead><tr><th>Date</th><th>${T('bmo_amc','When')}</th><th>Ticker</th><th>Company</th>
            <th>${T('eps','EPS est.')}</th><th>${T('implied_move','Implied')}</th><th>${T('typical_move','Typical')}</th><th>${T('typical_move','Impl vs typ')}</th><th>Signal</th></tr></thead><tbody id="eBody"></tbody></table></div></div>
        <div class="grid col">
          <div class="panel">${ph('target','Implied vs actual', res.count?`${res.count} reports tracked`:'builds up automatically')}
            ${res.count?`<div class="pad" style="padding-bottom:4px"><div class="bigstat">${res.moved_more_pct}%</div>
              <div class="mutc" style="font-size:12px">of tracked reports moved <b>more</b> than options priced in. Around 30–35% is normal; much higher means options here keep underpricing earnings.</div></div>
              <table class="tight"><thead><tr><th>Ticker</th><th>Date</th><th>Implied</th><th>Actual</th><th></th></tr></thead><tbody>
              ${res.results.slice(0,12).map(r=>`<tr class="click" onclick='openTicker(${JSON.stringify(r.ticker)})'><td class="tk">${esc(r.ticker)}</td><td class="mutc">${esc(fmtDay(r.report_date))}</td>
                <td class="num">±${(r.implied_pct??0).toFixed(1)}%</td><td class="num ${cls(r.actual_pct)}">${pct1(r.actual_pct)}</td>
                <td>${r.beat_implied?'<span class="chip amb">bigger</span>':'<span class="chip">within</span>'}</td></tr>`).join('')}</tbody></table>`
            : `<div class="pad mutc">Every implied move StockFinder computes is saved, then checked against the real move after the report. This fills in as reports pass. ${T('iv_crush','Why it matters')}</div>`}</div>
          <div class="panel">${ph('book','How to read this')}<div class="pad" style="font-size:12.5px;line-height:1.6">
            <b>Implied</b> is the move options are pricing (ATM straddle ÷ price). <b>Typical</b> is the average size of the last few earnings moves.
            <b>Impl vs typ</b> above 1 means options look <span class="amb">rich</span>; below 0.8 means <span class="pos">cheap</span> versus history.<br>
            <a href="#" onclick="go('learn');STATE.learnTab='guides';return false">Earnings season playbook →</a></div></div>
        </div></div>`;
    const draw=()=>{ const q=($('#eQ').value||'').toUpperCase(), mine=$('#eMine').checked;
      const list=rows.filter(r=>(!q||r.ticker.includes(q)||(r.name||'').toUpperCase().includes(q))&&(!mine||r.held||r.watched||r.signal_score!=null));
      STATE.ctx=list.map(r=>r.ticker);
      $('#eCt').textContent=list.length+' reports';
      $('#eBody').innerHTML=list.slice(0,400).map(r=>{ const m=STATE.moves[r.ticker+'|'+r.date];
        return `<tr class="click" onclick='openTicker(${JSON.stringify(r.ticker)})'><td>${esc(fmtDay(r.date))}</td><td class="mutc">${esc(r.when||'')}</td>
        <td><span class="tk">${esc(r.ticker)}</span>${r.held?'<span class="bdg held">held</span>':''}${r.watched?'<span class="bdg watch">watch</span>':''}</td>
        <td class="mutc" style="max-width:220px;overflow:hidden;text-overflow:ellipsis">${esc(r.name||'')}</td><td class="num">${r.eps_est!=null?r.eps_est:'—'}</td>
        ${moveCells(m)}
        <td>${r.rating?`<span class="rating ${ratingClass(r.rating)}">${esc(r.rating)} ${r.signal_score}</span>`:''}</td></tr>`; }).join('')||'<tr><td colspan="9" class="empty">No reports found. Untick “Only mine / scored” to see everything.</td></tr>';
      return list; };
    STATE.earnDraw=draw;
    $('#eQ').oninput=draw; $('#eMine').onchange=()=>{ store.set('earnMine',$('#eMine').checked); fetchMoves(draw()); };
    fetchMoves(draw());
  }catch(e){ V().innerHTML=`<div class="panel"><div class="note">Couldn't load earnings: ${esc(e.message)}</div></div>`; }
}
function moveCells(m){
  if(m===undefined) return '<td class="mutc"><span class="loader sm"></span></td><td></td><td></td>';
  if(!m || m.implied_move_pct==null && m.avg_abs_move==null) return '<td class="mutc">—</td><td class="mutc">—</td><td></td>';
  const r=m.ratio, tag = r==null?'':r>=1.2?`<span class="chip amb">${r}× rich</span>`:r<=0.8?`<span class="chip pos">${r}× cheap</span>`:`<span class="chip">${r}×</span>`;
  const hist=(m.history||[]).map(h=>`${fmtDay(h.date)}: ${pct1(h.move_pct)}`).join('\n');
  return `<td class="num">${m.implied_move_pct!=null?'±'+m.implied_move_pct.toFixed(1)+'%':'—'}</td>
    <td class="num" title="${esc(hist)}">${m.avg_abs_move!=null?'±'+m.avg_abs_move.toFixed(1)+'%':'—'}</td><td>${tag}</td>`;
}
async function fetchMoves(list){
  const want=list.filter(r=>STATE.moves[r.ticker+'|'+r.date]===undefined).slice(0,30);
  if(!want.length) return;
  const note=$('#eMovesNote'); if(note) note.innerHTML='<span class="loader sm"></span> pricing options for '+want.length+' reports…';
  try{
    const d=await post('/api/earnings/moves',{rows:want.map(r=>({ticker:r.ticker,date:r.date,when:r.when}))});
    for(const m of d.moves||[]) STATE.moves[m.ticker+'|'+m.date]=m;
    for(const r of want) if(STATE.moves[r.ticker+'|'+r.date]===undefined) STATE.moves[r.ticker+'|'+r.date]=null;
  }catch{ for(const r of want) STATE.moves[r.ticker+'|'+r.date]=null; }
  if(note) note.textContent='';
  if(STATE.view==='earnings' && $('#eBody') && STATE.earnDraw){ const l=STATE.earnDraw(); fetchMoves(l); }
}
// =============================================================== crypto ====
async function loadCrypto(){
  loading('checking the coins…');
  try{
    const d=await api('/api/crypto');
    V().innerHTML=`<div class="grid g3">
      <div class="panel" style="grid-column:span 2"><div class="panel-h"><h2>${ic('crypto',15)}Majors</h2><span class="sub">CoinGecko</span></div><div class="scroll"><table><thead><tr><th>Coin</th><th>Price</th><th>24h</th><th>7d</th><th>Mkt cap</th></tr></thead><tbody>
        ${(d.majors||[]).map(c=>`<tr><td><b>${esc(c.symbol)}</b> <span class="mutc">${esc(c.name)}</span></td><td class="num">${money(c.price)}</td>
          <td class="num ${cls(c.change_24h)}">${pct(c.change_24h)}</td><td class="num ${cls(c.change_7d)}">${pct(c.change_7d)}</td><td class="num">${capM(c.market_cap)}</td></tr>`).join('')||'<tr><td class="empty">CoinGecko unreachable.</td></tr>'}</tbody></table></div></div>
      <div class="grid" style="align-content:start">
        <div class="panel"><div class="panel-h"><h2>${ic('flame',15)}Trending searches</h2></div><table><tbody>
          ${(d.trending||[]).map(c=>`<tr><td><b>${esc(c.symbol)}</b> <span class="mutc">${esc(c.name)}</span></td><td class="mutc">#${c.rank??'—'}</td><td class="num ${cls(c.change_24h)}">${pct1(c.change_24h)}</td></tr>`).join('')||'<tr><td class="mutc">—</td></tr>'}</tbody></table></div>
        <div class="panel"><div class="panel-h"><h2>${ic('buzz',15)}Reddit crypto buzz</h2></div><table><tbody>
          ${(d.reddit_buzz||[]).slice(0,12).map(c=>`<tr><td><b>${esc(c.ticker)}</b></td><td class="num">${c.mentions}</td><td class="num ${cls(c.mention_change_pct)}">${pct1(c.mention_change_pct)}</td></tr>`).join('')||'<tr><td class="mutc">—</td></tr>'}</tbody></table></div>
      </div></div>`;
  }catch(e){ V().innerHTML=`<div class="panel"><div class="note">Couldn't load crypto: ${esc(e.message)}</div></div>`; }
}

// ============================================================ portfolio ====
async function refreshPortfolio(){ try{ STATE.portfolio = await api('/api/portfolio'); STATE.held=new Set((STATE.portfolio.holdings||[]).map(h=>h.ticker)); }catch{} }
async function loadPortfolio(){ await Promise.all([refreshPortfolio(), moversMap().then(m=>{ STATE.mvMap=m; })]); renderPortfolio(); }
function renderPortfolio(){
  const p=STATE.portfolio||{holdings:[],totals:{}}, t=p.totals||{};
  const sig=Object.fromEntries([...STATE.recs,...STATE.degen].map(r=>[r.ticker,r]));
  const rows = p.holdings.length ? p.holdings.map(h=>{ const s=sig[h.ticker]; return `<tr>
      <td>${tkLink(h.ticker)}</td><td class="num">${h.shares}</td><td class="num">${money(h.cost_basis)}</td><td class="num">${money(h.price)}</td>
      <td class="num">${money(h.market_value)}</td><td class="num ${cls(h.unrealized)}">${money(h.unrealized)}<br><small>${pct(h.unrealized_pct)}</small></td>
      <td class="num"><span class="${cls(h.day_change_pct)}">${pct(h.day_change_pct)}</span>${extSub((STATE.mvMap||{})[h.ticker])}</td><td class="num">${h.weight_pct}%</td>
      <td>${s&&s.rating?`<span class="rating ${ratingClass(s.rating)}">${esc(s.rating)} ${s.score??''}</span>`:'<span class="mutc">—</span>'}</td>
      <td><button class="sm" onclick='editRules(${h.id},${JSON.stringify(h.ticker)},${h.take_profit_pct??'null'},${h.stop_loss_pct??'null'},${h.trailing_stop_pct??'null'})'>Rules</button>
          <button class="sm danger" onclick="delHolding(${h.id})">✕</button></td></tr>`; }).join('')
    : `<tr><td colspan="10" class="empty">No holdings yet. Add one below, import a CSV, or sync from Alpaca.</td></tr>`;
  V().innerHTML = `
    <div class="stats">${stat('Value',money(t.market_value),'',`${t.positions??0} positions`)}${stat('Cost',money(t.cost),'','')}
      ${stat('Unrealized',money(t.unrealized),cls(t.unrealized),pct(t.unrealized_pct))}${stat('Today',money(t.day_change_val),cls(t.day_change_val),pct(t.day_change_pct))}</div>
    <div class="panel"><div class="panel-h"><h2>${ic('portfolio',15)}Holdings</h2><span class="spacer"></span>
        <button class="sm" onclick="syncAlpaca()">${ic('sync',13)} Sync from Alpaca</button>
        <button class="sm" onclick="location.href='/api/export/portfolio'">${ic('download',13)} CSV</button></div>
      <form class="toolbar" onsubmit="return addHolding(event)" style="align-items:end">
        <label class="f">Ticker<input id="hT" placeholder="AAPL" required style="width:90px"></label>
        <label class="f">Shares<input id="hS" type="number" step="any" placeholder="10" required style="width:90px"></label>
        <label class="f">Avg cost<input id="hC" type="number" step="any" placeholder="185.50" style="width:100px"></label>
        <label class="f">Bought<input id="hD" type="date" style="width:140px"></label>
        <button class="primary" type="submit">${ic('plus',13)} Add</button><span class="spacer"></span>
        <input id="hCSV" type="file" accept=".csv" hidden onchange="importCSV()"><button type="button" onclick="$('#hCSV').click()">${ic('upload',13)} Import CSV</button></form>
      <div style="overflow-x:auto"><table><thead><tr><th>Ticker</th><th>Shares</th><th>Cost</th><th>Price</th><th>Value</th><th>Unrealized</th><th>Day · ext.${Q('extended_hours')}</th><th>Weight</th><th>Signal</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>
      <div class="pad mutc" style="font-size:11.5px">CSV columns: ticker/symbol, shares/qty, cost_basis/avg_cost/price, date. Optional per-holding sell rules: take_profit_pct, stop_loss_pct, trailing_stop_pct.</div></div>`;
}
async function addHolding(e){ e.preventDefault();
  try{ await post('/api/portfolio/add',{ticker:$('#hT').value,shares:$('#hS').value,cost_basis:$('#hC').value,bought_at:$('#hD').value});
    toast('Added'); await loadPortfolio(); }catch(err){ toast(err.message); } return false; }
async function delHolding(id){ if(!confirm('Remove this holding?')) return; await api('/api/portfolio/'+id,{method:'DELETE'}); await loadPortfolio(); toast('Removed'); }
async function importCSV(){ const f=$('#hCSV').files[0]; if(!f){toast('Choose a CSV first');return;}
  const res=await post('/api/portfolio/import',{csv:await f.text()}); toast(`Imported ${res.added} (${res.skipped} skipped)`); await loadPortfolio(); }
async function syncAlpaca(){ const r=await post('/api/alpaca/sync'); toast(r.ok?`Alpaca: ${r.added} added, ${r.updated} updated`:r.error); if(r.ok) loadPortfolio(); }
function editRules(id,tk,tp,sl,ts){
  openDrawerRaw(tk+' · Sell rules', `<p class="mutc">Leave blank to use the global defaults (Settings → Alerts). Values are percentages.</p>
    <div class="grid" style="max-width:320px"><label class="f">Take-profit % (alert when up this much)<input id="rTP" type="number" step="any" value="${tp??''}"></label>
    <label class="f">Stop-loss % (negative, e.g. -12)<input id="rSL" type="number" step="any" value="${sl??''}"></label>
    <label class="f">Trailing-stop % (drop from peak)<input id="rTS" type="number" step="any" value="${ts??''}"></label>
    <button class="primary" onclick="saveRules(${id})">Save rules</button></div>`);
}
async function saveRules(id){
  await post('/api/portfolio/update/'+id,{take_profit_pct:$('#rTP').value||null,stop_loss_pct:$('#rSL').value||null,trailing_stop_pct:$('#rTS').value||null});
  toast('Rules saved'); closeDrawer(); await loadPortfolio();
}

// ================================================================ paper ====
// Fake-money account: KPIs, equity vs SPY, positions, trade log, quick trade,
// auto-trader rules. Every trade goes through POST /api/paper/trade.
const fmtSh = n => n==null ? '—' : Number(n).toLocaleString(undefined,{maximumFractionDigits:4});
const paperDefaultUsd = () => STATE.paper?.auto?.position_usd || 500;
async function loadPaper(){
  if(!SWR.m.has('/api/paper')) loading('opening the paper account…');
  try{ const d=await api('/api/paper'); STATE.paper=d; if(STATE.view==='paper') renderPaper(d); }
  catch(e){ if(STATE.view==='paper') V().innerHTML=`<div class="panel"><div class="note">Couldn't load paper trading: ${esc(e.message)}</div></div>`; }
}
function renderPaper(d){
  const a=d.account||{}, pos=d.positions||[], trades=d.trades||[], au=d.auto||{};
  STATE.ctx=pos.map(p=>p.ticker);
  const invested=pos.reduce((t,p)=>t+(p.value||0),0);
  const dd=a.max_drawdown_pct;
  const keep={t:$('#ptT')?.value||'', a:$('#ptA')?.value, r:$('#ptR')?.value||''};
  const posRows = pos.length ? pos.map(p=>`<tr>
      <td>${tkLink(p.ticker)}<span class="bdg ${p.source==='auto'?'auto':'manual'}" title="${p.source==='auto'?'Opened by the auto-trader':'Opened by hand'}">${esc(p.source)}</span>
        ${p.reason?`<span class="rsn">${esc(p.reason)}</span>`:''}</td>
      <td class="num">${fmtSh(p.shares)}</td>
      <td class="num">${money(p.price)}<br><small class="mutc">avg ${money(p.avg_cost)}</small></td>
      <td class="num">${money(p.value)}</td>
      <td class="num ${cls(p.pnl)}">${money(p.pnl)}<br><small>${pct(p.pnl_pct)}</small></td>
      <td class="num mutc" title="opened ${esc(new Date(p.opened_at).toLocaleString())}">${p.days_held!=null?Number(p.days_held).toFixed(p.days_held<10?1:0)+'d':'—'}</td>
      <td><button class="sm" onclick='paperSellAsk(${JSON.stringify(p.ticker)})'>Sell</button></td></tr>`).join('')
    : `<tr><td colspan="7" class="empty">No open positions. Buy something with Quick trade, or switch on the auto-trader.</td></tr>`;
  const tradeRows = trades.length ? trades.map(t=>`<tr>
      <td class="mutc" title="${esc(new Date(t.ts).toLocaleString())}">${ago(t.ts)}</td>
      <td class="${t.side==='buy'?'pos':'neg'}"><b>${esc((t.side||'').toUpperCase())}</b></td>
      <td>${tkLink(t.ticker)}<span class="bdg ${t.source==='auto'?'auto':'manual'}">${esc(t.source)}</span></td>
      <td class="num">${fmtSh(t.shares)} <span class="mutc">@ ${money(t.price)}</span></td>
      <td class="num">${money(t.value)}</td>
      <td class="num ${cls(t.pnl)}">${t.pnl==null?'<span class="mutc">·</span>':money(t.pnl)}</td>
      <td class="wrap mutc" style="font-size:12px">${esc(t.reason||'')}</td></tr>`).join('')
    : `<tr><td colspan="7" class="empty">No trades yet.</td></tr>`;
  const num=(k,step='any',w=90)=>`<input type="number" step="${step}" data-a="${k}" value="${au[k]??''}" style="width:${w}px">`;
  const chkA=k=>`<input type="checkbox" data-a="${k}" ${au[k]?'checked':''}>`;
  const row=(h,sub,ctl,full)=>`<div class="setrow${full?' full':''}"><div class="h">${h}${sub?`<small>${sub}</small>`:''}</div><div>${ctl}</div></div>`;
  const rat=new Set(au.ratings||[]);
  V().innerHTML = `
    <div class="stats six">
      ${stat(`Equity${Q('paper_trading')}`, money(a.equity), '', `started with ${money(a.starting_cash)}`)}
      ${stat('P&L', money(a.pnl), cls(a.pnl), `${pct(a.pnl_pct)} · realized ${money(a.realized)}`)}
      ${stat(`vs S&P${Q('benchmark')}`, a.vs_spy_pct==null?'—':sgn(a.vs_spy_pct,1)+' pts', cls(a.vs_spy_pct), a.spy_pct==null?'S&P n/a yet':`S&P ${pct1(a.spy_pct)} same period`)}
      ${stat(`Win rate${Q('win_rate')}`, a.win_rate==null?'—':Number(a.win_rate).toFixed(0)+'%', a.win_rate==null?'':a.win_rate>=50?'pos':'neg', `${a.trades_closed||0} closed trade${a.trades_closed===1?'':'s'}`)}
      ${stat(`Max drawdown${Q('max_drawdown')}`, dd?'−'+Number(dd).toFixed(1)+'%':'0%', dd>=10?'neg':dd?'amb':'', 'worst peak-to-trough')}
      ${stat('Cash', money(a.cash), '', `${a.equity?Math.round(a.cash/a.equity*100):0}% of equity · ${pos.length} open`)}
    </div>
    <div class="grid g-dash">
      <div class="grid" style="align-content:start">
        <div class="panel">${ph('perf','Equity curve', `paper account vs the same ${money(a.starting_cash)} in the S&P 500 ${Q('benchmark')}`)}
          <div class="pad">${equityChart(d.equity_curve||[], a.starting_cash)}</div></div>
        <div class="panel">${ph('portfolio','Open positions', pos.length?`${pos.length} · ${money(invested)} invested`:'')}
          <div style="overflow-x:auto"><table><thead><tr><th>Ticker</th><th>Shares</th><th>Price</th><th>Value</th><th>P&L</th><th>Held</th><th></th></tr></thead><tbody>${posRows}</tbody></table></div></div>
        <div class="panel">${ph('signals','Trade log', trades.length?`newest first · ${trades.length} trade${trades.length===1?'':'s'}`:'')}
          <div class="scroll" style="max-height:440px"><table><thead><tr><th>When</th><th>Side</th><th>Ticker</th><th>Fill</th><th>Value</th><th>P&L</th><th>Reason</th></tr></thead><tbody>${tradeRows}</tbody></table></div></div>
      </div>
      <div class="grid" style="align-content:start">
        <div class="panel">${ph('zap','Quick trade', sessChip(d.session))}
          <form class="pad" onsubmit="return paperQuick(event,'buy')" autocomplete="off">
            <div class="qt2"><label class="f">Ticker<input id="ptT" placeholder="NVDA" required spellcheck="false" value="${esc(keep.t)}"></label>
              <label class="f">Amount ($)<input id="ptA" type="number" step="any" min="1" value="${esc(keep.a ?? au.position_usd ?? 500)}"></label></div>
            <label class="f" style="margin-top:8px"><span>Reason · optional, shows in the log</span><input id="ptR" maxlength="200" placeholder="why this trade?" value="${esc(keep.r)}"></label>
            <div style="display:flex;gap:8px;margin-top:10px;align-items:center;flex-wrap:wrap"><button class="primary" type="submit">${ic('plus',13)} Buy</button>
              <button type="button" onclick="paperQuick(null,'sell')">Sell all</button><span class="spacer"></span><span class="mutc" style="font-size:11.5px">${money(a.cash)} cash</span></div>
          </form>
          <div class="footnote" style="border-top:none;padding-top:0">Fills instantly at the last price${d.session&&d.session!=='open'?' (market '+esc((SESS[d.session]||[d.session])[0].toLowerCase())+' — that\'s the last print)':''}, minus a small simulated ${T('slippage','slippage')}${a.slippage_bps?' ('+(a.slippage_bps/100).toFixed(2)+'%)':''}. No commissions; real fills in thin markets can be worse.</div></div>
        <div class="panel pset" id="autoBox">${ph('sparkles','Auto-trader', au.enabled?'<span class="chip pos">on</span>':'<span class="chip">off</span>')}
          <div class="pad mutc" style="font-size:12px;padding-bottom:8px">After each scan it buys new signals that match these rules, then exits on take-profit, stop-loss, the time limit or a downgrade. Only positions it opened are touched.</div>
          ${row('Enabled','Trades automatically after scans',chkA('enabled'))}
          ${row(`Buy ratings${Q('rating')}`,'',`<label class="chk"><input type="checkbox" data-r="Strong Buy" ${rat.has('Strong Buy')?'checked':''}> Strong Buy</label><label class="chk"><input type="checkbox" data-r="Buy" ${rat.has('Buy')?'checked':''}> Buy</label>`)}
          ${row(`Min score${Q('signal_score')}`,'',num('min_score',1,80))}
          ${row(`$ per position${Q('position_size')}`,'',num('position_usd','any',100))}
          ${row('Max positions','',num('max_positions',1,80))}
          ${row('Exits','Percent from cost · time limit in days',`<span class="inl wrapok"><label class="f">Take profit %${num('take_profit_pct','any',72)}</label><label class="f">Stop loss %${num('stop_loss_pct','any',72)}</label><label class="f">Max days${num('max_hold_days',1,72)}</label></span>`, true)}
          ${row('Exit on downgrade','Sell when the rating drops below your list',chkA('exit_on_downgrade'))}
          ${row(`Regular hours only${Q('extended_hours')}`,'Skip thin pre/post/overnight prices',chkA('regular_hours_only'))}
          ${row(`Allow degen plays${Q('degen')}`,'Off = never auto-buy flagged gambles',chkA('allow_degen'))}
          <div class="pad" style="display:flex;gap:8px;flex-wrap:wrap;border-top:1px solid var(--line)"><button class="sm" id="autoSave" onclick="paperSaveAuto()">${ic('check',12)} Save rules</button>
            <button class="sm" id="autoRun" onclick="paperRunAuto()">${ic('play',12)} Run auto-trader now</button></div></div>
        <div class="panel">${ph('rotate','Account')}
          <div class="pad" style="font-size:12.5px;line-height:1.7">Started <b>${a.started_at?esc(new Date(a.started_at).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'})):'—'}</b> with <b>${money(a.starting_cash)}</b>.<br>
            Realized <b class="${cls(a.realized)}">${money(a.realized)}</b> · unrealized <b class="${cls(a.unrealized)}">${money(a.unrealized)}</b></div>
          <div class="pad" style="padding-top:0;display:flex;align-items:center;gap:8px"><button class="sm danger" onclick="paperResetAsk()">${ic('rotate',12)} Reset account…</button>
            <a href="#" class="mutc" style="font-size:11.5px" onclick="go('learn','paper_trading');return false">How to use this</a></div></div>
      </div>
    </div>
    <div class="disclaimer"><b>Paper money only.</b> Nothing here places real orders. Paper fills only model a small fixed slippage — not wide spreads in thin markets, and not nerves — so expect real trading to do somewhat worse.</div>`;
  $$('#autoBox [data-a], #autoBox [data-r]').forEach(el=>el.addEventListener('change', ()=>$('#autoSave').classList.add('primary')));
  $('#ptT').addEventListener('input', e=>{ const v=e.target.value.toUpperCase().replace(/[^A-Z.$]/g,''); if(v!==e.target.value) e.target.value=v; });
  bindEqChart();
}
function equityChart(pts, start){
  pts=(pts||[]).filter(p=>p && p.equity!=null && !isNaN(Date.parse(p.ts)));
  if(pts.length<2) return '<div class="mutc" style="padding:20px 0;text-align:center">The curve fills in as the account is marked to market — check back after the next scan.</div>';
  const W=600, H=180, eq=pts.map(p=>p.equity), sp=pts.map(p=>p.spy).filter(v=>v!=null);
  let lo=Math.min(...eq,...sp,start??eq[0]), hi=Math.max(...eq,...sp,start??eq[0]);
  const pad=(hi-lo)*0.12||Math.max(1,hi*0.01); lo-=pad; hi+=pad;
  const t0=Date.parse(pts[0].ts), t1=Date.parse(pts[pts.length-1].ts), span=(t1-t0)||1;
  const X=p=>(Date.parse(p.ts)-t0)/span*W, Y=v=>H-(v-lo)/(hi-lo)*H;
  const line=k=>pts.filter(p=>p[k]!=null).map((p,i)=>(i?'L':'M')+X(p).toFixed(1)+' '+Y(p[k]).toFixed(1)).join(' ');
  const de=line('equity'), ds=sp.length>1?line('spy'):'';
  const grid=[0.25,0.5,0.75].map(f=>`<line x1="0" x2="${W}" y1="${(H*f).toFixed(1)}" y2="${(H*f).toFixed(1)}" stroke="var(--line)" stroke-width="1" vector-effect="non-scaling-stroke"/>`).join('');
  const base=start!=null?`<line x1="0" x2="${W}" y1="${Y(start).toFixed(1)}" y2="${Y(start).toFixed(1)}" stroke="var(--dim)" stroke-width="1" stroke-dasharray="2 4" vector-effect="non-scaling-stroke"/>`:'';
  const labs=[0.08,0.5,0.92].map(f=>`<span style="top:${f*100}%">${usd(hi-(hi-lo)*f)}</span>`).join('');
  const last=pts[pts.length-1], e1=last.equity, s1=[...pts].reverse().find(p=>p.spy!=null)?.spy;
  const rel=v=>start?pct1((v/start-1)*100):'';
  const fmtD=ts=>new Date(ts).toLocaleDateString(undefined,{month:'short',day:'numeric'});
  STATE.eqPts={pts, t0, span, W, Y, H};
  return `<div class="eqleg"><span><i style="background:var(--accent)"></i>Paper equity <b class="num">${money(e1)}</b> <span class="${cls(e1-start)}">${rel(e1)}</span></span>
      ${s1!=null?`<span><i class="dash"></i>S&P 500 (SPY) <b class="num">${money(s1)}</b> <span class="${cls(s1-start)}">${rel(s1)}</span></span>`:''}
      ${start!=null?`<span><i class="dot2"></i>Starting cash</span>`:''}</div>
    <div class="eqwrap"><div class="eqplot" id="eqWrap"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" width="100%" height="100%" style="display:block;overflow:visible">
      <defs><linearGradient id="eqg" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="var(--accent)" stop-opacity=".22"/><stop offset="100%" stop-color="var(--accent)" stop-opacity="0"/></linearGradient></defs>
      ${grid}${base}<path d="${de} L ${W} ${H} L 0 ${H} Z" fill="url(#eqg)"/>
      ${ds?`<path d="${ds}" fill="none" stroke="#8b97a7" stroke-width="1.5" stroke-dasharray="5 4" vector-effect="non-scaling-stroke"/>`:''}
      <path d="${de}" fill="none" stroke="var(--accent)" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>
      <div class="eqx" hidden></div><div class="eqtip" hidden></div></div><div class="eqlabs">${labs}</div></div>
    <div class="eqdates mutc"><span>${fmtD(pts[0].ts)}</span><span>${fmtD(pts[Math.floor(pts.length/2)].ts)}</span><span>${fmtD(last.ts)}</span></div>`;
}
function bindEqChart(){
  const w=$('#eqWrap'), c=STATE.eqPts; if(!w || !c) return;
  const x=$('.eqx',w), tip=$('.eqtip',w);
  w.onmousemove=e=>{ const r=w.getBoundingClientRect(), f=Math.min(1,Math.max(0,(e.clientX-r.left)/r.width)), t=c.t0+f*c.span;
    let best=c.pts[0]; for(const p of c.pts) if(Math.abs(Date.parse(p.ts)-t)<Math.abs(Date.parse(best.ts)-t)) best=p;
    const px=(Date.parse(best.ts)-c.t0)/c.span*r.width;
    x.hidden=tip.hidden=false; x.style.left=px+'px';
    tip.innerHTML=`<div class="mutc">${esc(new Date(best.ts).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}))}</div>
      <div><i style="background:var(--accent)"></i>Paper <b class="num">${money(best.equity)}</b></div>${best.spy!=null?`<div><i style="background:#8b97a7"></i>SPY <b class="num">${money(best.spy)}</b></div>`:''}`;
    const tw=tip.offsetWidth; tip.style.left=Math.min(r.width-tw, Math.max(0, px+(px>r.width/2?-tw-10:10)))+'px'; };
  w.onmouseleave=()=>{ x.hidden=tip.hidden=true; };
}
async function paperTrade(body){
  const r=await post('/api/paper/trade', body); const t=r.trade||{};
  toast(`Paper ${t.side==='sell'?'sold':'bought'} ${fmtSh(t.shares)} ${t.ticker||body.ticker} @ ${money(t.price)}`+(r.note?` · ${r.note}`:''), r.note?5500:3200);
  STATE.paper=null; return r;
}
async function paperQuick(e, side){
  e && e.preventDefault();
  const tk=($('#ptT').value||'').trim().toUpperCase().replace('$','');
  if(!tk){ toast('Type a ticker first'); $('#ptT').focus(); return false; }
  const body={ticker:tk, side, reason:($('#ptR').value||'').trim()||undefined};
  if(side==='buy'){ const amt=parseFloat($('#ptA').value); if(!(amt>0)){ toast('Enter a dollar amount above $0'); $('#ptA').focus(); return false; } body.dollars=amt; }
  try{ await paperTrade(body); $('#ptT').value=''; $('#ptR').value=''; document.activeElement?.blur(); await loadPaper(); }
  catch(err){ toast('Paper trade failed: '+err.message, 5000); }
  return false;
}
async function paperBuyCmd(tk){
  try{ await paperTrade({ticker:tk, side:'buy', dollars:paperDefaultUsd(), reason:'Command palette'}); if(STATE.view==='paper') loadPaper(); }
  catch(err){ toast('Paper buy failed: '+err.message, 5000); }
}
function paperBuyBox(tk){
  const box=$('#pbBox'); if(!box) return;
  if(box.innerHTML){ box.innerHTML=''; return; }
  const draw=()=>{ const cash=STATE.paper?.account?.cash;
    box.innerHTML=`<form class="extbox" style="margin-top:10px" onsubmit='return paperBuyGo(event,${JSON.stringify(tk)})'>${ic('flask',14)}<span>Paper buy <b>${esc(tk)}</b></span>
      <span class="mutc">$</span><input id="pbAmt" type="number" step="any" min="1" value="${paperDefaultUsd()}" style="width:96px;padding:4px 8px">
      <button class="sm primary" type="submit">Buy</button><button class="sm ghost" type="button" onclick="$('#pbBox').innerHTML=''">Cancel</button>
      <span class="spacer"></span><span class="mutc" style="font-size:11.5px">${cash!=null?money(cash)+' paper cash':'fake money'}</span></form>`;
    const i=$('#pbAmt'); i.focus(); i.select(); i.oninput=()=>{ i.dataset.touched='1'; }; };
  draw();
  if(!STATE.paper) api('/api/paper').then(d=>{ STATE.paper=d; if($('#pbAmt') && !$('#pbAmt').dataset.touched) draw(); }).catch(()=>{});
}
async function paperBuyGo(e, tk){
  e.preventDefault();
  const amt=parseFloat($('#pbAmt').value); if(!(amt>0)){ toast('Enter a dollar amount above $0'); return false; }
  try{ await paperTrade({ticker:tk, side:'buy', dollars:amt, reason:'Ticker drawer'}); $('#pbBox').innerHTML='';
    api('/api/paper').then(d=>{ STATE.paper=d; }).catch(()=>{}); if(STATE.view==='paper') loadPaper(); }
  catch(err){ toast('Paper buy failed: '+err.message, 5000); }
  return false;
}
function paperSellAsk(tk){
  const p=(STATE.paper?.positions||[]).find(x=>x.ticker===tk); if(!p) return;
  openModal(ph('portfolio',`Sell ${esc(tk)}`,'paper position','<button class="sm" onclick="closeModal()">✕</button>')+`
    <form class="pad" onsubmit='return paperSellGo(event,${JSON.stringify(tk)})'>
      <div style="font-size:12.5px">You hold <b>${fmtSh(p.shares)}</b> shares worth <b>${money(p.value)}</b> at ${money(p.price)} ·
        <span class="${cls(p.pnl)}">${money(p.pnl)} (${pct(p.pnl_pct)})</span></div>
      <div class="segs" style="margin-top:12px" id="slSegs">${[[0.25,'25%'],[0.5,'50%'],[0.75,'75%'],[1,'All']].map(([f,l])=>`<button type="button" class="seg ${f===1?'on':''}" data-f="${f}">${l}</button>`).join('')}</div>
      <div style="display:flex;gap:10px;margin-top:10px;align-items:end;flex-wrap:wrap">
        <label class="f">Shares to sell<input id="slSh" type="number" step="any" min="0" max="${p.shares}" value="${p.shares}" style="width:140px"></label>
        <span class="mutc num" id="slVal" style="padding-bottom:8px">≈ ${money(p.value)}</span></div>
      <label class="f" style="margin-top:10px"><span>Reason · optional</span><input id="slR" maxlength="200" placeholder="why sell?"></label>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px"><button type="button" class="ghost" onclick="closeModal()">Cancel</button>
        <button type="submit" class="primary" id="slGo">Sell all</button></div></form>`);
  const sh=$('#slSh'), upd=()=>{ const n=Math.min(p.shares, Math.max(0, parseFloat(sh.value)||0)), all=n>=p.shares*0.9999;
    $('#slVal').textContent='≈ '+money(n*p.price); $('#slGo').textContent=all?'Sell all':`Sell ${fmtSh(n)} sh`;
    $$('#slSegs .seg').forEach(b=>b.classList.toggle('on', Math.abs(+b.dataset.f*p.shares-n)<1e-6)); };
  $$('#slSegs .seg').forEach(b=>b.onclick=()=>{ sh.value=+(p.shares*+b.dataset.f).toFixed(4); upd(); });
  sh.oninput=upd; sh.focus(); sh.select();
}
async function paperSellGo(e, tk){
  e.preventDefault();
  const p=(STATE.paper?.positions||[]).find(x=>x.ticker===tk), n=parseFloat($('#slSh').value);
  if(!(n>0)){ toast('Enter how many shares to sell'); return false; }
  const body={ticker:tk, side:'sell', reason:($('#slR').value||'').trim()||undefined};
  if(!p || n<p.shares*0.9999) body.shares=n;          // omit = sell all (no rounding dust left behind)
  try{ await paperTrade(body); closeModal(); await loadPaper(); }catch(err){ toast('Sell failed: '+err.message, 5000); }
  return false;
}
async function paperSaveAuto(){
  const body={ratings:$$('#autoBox [data-r]').filter(x=>x.checked).map(x=>x.dataset.r)};
  if(!body.ratings.length){ toast('Pick at least one rating for the auto-trader to buy'); return; }
  for(const el of $$('#autoBox [data-a]')){ const k=el.dataset.a;
    if(el.type==='checkbox') body[k]=el.checked;
    else { if(el.value===''){ toast('Fill in every number first'); el.focus(); return; } body[k]=Number(el.value); } }
  try{ const r=await post('/api/paper/auto', body); if(STATE.paper) STATE.paper.auto=r.auto;
    toast('Auto-trader rules saved'+(r.auto?.enabled?' — it runs after each scan':'')); await loadPaper(); }
  catch(err){ toast('Couldn\'t save: '+err.message, 5000); }
}
async function paperRunAuto(){
  const b=$('#autoRun'); if(b){ b.disabled=true; b.innerHTML='<span class="loader sm"></span> Running…'; }
  try{ const r=await post('/api/paper/run-auto'); const acts=r.actions||[];
    toast(acts.length ? `Auto-trader: ${acts.length} trade${acts.length===1?'':'s'} — `+acts.slice(0,4).map(x=>`${(x.side||'').toUpperCase()} ${x.ticker}`).join(', ')+(acts.length>4?'…':'')
      : 'Auto-trader ran — nothing matched the rules right now', 5000);
    await loadPaper(); }
  catch(err){ toast('Auto-trader: '+err.message, 5000); if(b){ b.disabled=false; b.innerHTML=`${ic('play',12)} Run auto-trader now`; } }
}
function paperResetAsk(){
  const a=STATE.paper?.account||{};
  openModal(ph('rotate','Reset paper account','','<button class="sm" onclick="closeModal()">✕</button>')+`
    <form class="pad" onsubmit="return paperResetGo(event)">
      <div style="font-size:12.5px;line-height:1.55">This closes every paper position and wipes the trade log and equity curve, then starts a fresh account.
        Your real portfolio, watchlist and auto-trader rules aren't touched.</div>
      <label class="f" style="margin-top:12px">Starting cash ($)<input id="rsCash" type="number" step="any" min="1" value="${a.starting_cash||10000}" style="width:160px"></label>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px"><button type="button" class="ghost" onclick="closeModal()">Cancel</button>
        <button type="submit" class="dangerfill">${ic('rotate',13)} Reset account</button></div></form>`);
  $('#rsCash').focus();
}
async function paperResetGo(e){
  e.preventDefault();
  const c=parseFloat($('#rsCash').value); if(!(c>0)){ toast('Starting cash must be above $0'); return false; }
  try{ await post('/api/paper/reset',{starting_cash:c}); closeModal(); toast(`Paper account reset with ${money(c)}`); STATE.paper=null; await loadPaper(); }
  catch(err){ toast('Reset failed: '+err.message, 5000); }
  return false;
}
// generic modal (same look as the shortcuts dialog) — never window.confirm/alert
function openModal(html){ $('#sfModalBody').innerHTML=html; $('#sfModal').classList.add('open'); }
function closeModal(){ $('#sfModal')?.classList.remove('open'); }

// ============================================================ watchlist ====
async function loadWatch(){
  loading();
  const [d, mv]=await Promise.all([api('/api/watchlist'), moversMap()]), list=d.watchlist||[]; STATE.watchN=list.length; STATE.watched=new Set(list.map(w=>w.ticker)); updateCounts();
  V().innerHTML=`<div class="panel">
    <form class="toolbar" onsubmit="return addWatch(event)" style="align-items:end">
      <label class="f">Ticker<input id="wT" placeholder="NVDA" required style="width:90px"></label>
      <label class="f">Target price<input id="wP" type="number" step="any" placeholder="optional" style="width:110px"></label>
      <label class="f">Note<input id="wN" placeholder="optional" style="width:240px"></label><button class="primary" type="submit">${ic('plus',13)} Add</button></form>
    <div style="overflow-x:auto"><table><thead><tr><th>Ticker</th><th>Price</th><th>Day</th><th>Ext. hrs${Q('extended_hours')}</th><th>30d</th><th>Target</th><th>To target</th><th>Signal</th><th>Note</th><th></th></tr></thead><tbody>
    ${list.map(w=>`<tr><td>${tkLink(w.ticker)}</td><td class="num">${money(w.price)}</td><td class="num ${cls(w.day_change_pct)}">${pct(w.day_change_pct)}</td><td class="num">${extCell(mv[w.ticker])}</td>
      <td>${miniSpark(w.spark)}</td><td class="num">${w.target_price?money(w.target_price):'—'}</td><td class="num ${w.to_target_pct!=null&&Math.abs(w.to_target_pct)<=3?'amb':cls(w.to_target_pct)}">${pct1(w.to_target_pct)}</td>
      <td>${w.rating?`<span class="rating ${ratingClass(w.rating)}">${esc(w.rating)} ${w.score}</span>`:'<span class="mutc">—</span>'}</td><td>${esc(w.note||'')}</td>
      <td><button class="sm danger" onclick='delWatch(${JSON.stringify(w.ticker)})'>✕</button></td></tr>`).join('')||'<tr><td colspan="10" class="empty">Nothing on your watchlist yet.</td></tr>'}
    </tbody></table></div></div>`;
}
async function addWatch(e){ e.preventDefault(); await post('/api/watchlist/add',{ticker:$('#wT').value,target_price:$('#wP').value,note:$('#wN').value}); toast('Added'); await loadWatch(); return false; }
async function addWatchQuick(tk){ await post('/api/watchlist/add',{ticker:tk}); toast(tk+' added to watchlist'); }
async function delWatch(tk){ await api('/api/watchlist/'+encodeURIComponent(tk),{method:'DELETE'}); await loadWatch(); }

// =============================================================== alerts ====
async function refreshAlerts(){ try{ STATE.alerts=(await api('/api/alerts')).alerts||[]; updateCounts(); }catch{} }
async function loadAlerts(){
  await refreshAlerts();
  const icon={take_profit:['target','pos'],stop_loss:['shield','neg'],trailing_stop:['trend','amb'],sentiment_reversal:['buzz','amb'],target_hit:['target','pos'],gap:['gap','amb'],ext_move:['moon','amb']};
  const label={take_profit:'Take profit',stop_loss:'Stop loss',trailing_stop:'Trailing stop',sentiment_reversal:'Sentiment flip',target_hit:'Target hit',gap:'Gap at open',ext_move:'Extended-hours move'};
  for(const [k,m] of Object.entries((window.SF&&SF.alertKinds)||{})){ icon[k]=[m.icon||'alerts',m.tone||'amb']; label[k]=m.label||k; }
  V().innerHTML=`<div class="panel"><div class="panel-h"><h2>${ic('alerts',15)}Active alerts</h2><span class="sub">sell rules, watchlist targets, ${T('gap','gaps')} & ${T('extended_hours','extended-hours moves')} · also pushed to desktop / Discord / ntfy</span>
    ${STATE.alerts.length>1?'<span class="spacer"></span><button class="sm" onclick="ackAll()">Dismiss all</button>':''}</div>
    <table><tbody>${STATE.alerts.map(a=>`<tr><td class="${(icon[a.kind]||[])[1]||''}">${ic((icon[a.kind]||['alerts'])[0],15)}</td><td>${SYS_TICKERS.has(a.ticker)?`<span class="mutc">${esc(a.ticker)}</span>`:tkLink(a.ticker)}</td><td><span class="chip">${label[a.kind]?(a.kind==='gap'?T('gap',label[a.kind]):a.kind==='ext_move'?T('extended_hours',label[a.kind]):label[a.kind]):esc(a.kind)}</span></td><td class="wrap">${esc(a.message)}</td>
      <td class="mutc">${esc(new Date(a.created_at).toLocaleString())}</td><td><button class="sm" onclick="ackAlert(${a.id})">Dismiss</button></td></tr>`).join('')
      ||'<tr><td class="empty">No active alerts. Sell signals appear here after scans.</td></tr>'}</tbody></table></div>`;
}
async function ackAll(){ for(const a of STATE.alerts) await api('/api/alerts/ack/'+a.id,{method:'POST'}); await loadAlerts(); }
async function ackAlert(id){ await api('/api/alerts/ack/'+id,{method:'POST'}); await loadAlerts(); }

// ========================================================== performance ====
const COMP_LABEL={mention_volume:'Mention volume',mention_velocity:'Mention velocity',social_sentiment:'Social sentiment',
  news_sentiment:'News sentiment',price_momentum:'Price momentum',smart_money:'Smart money'};
async function loadPerf(){
  loading('crunching past calls…');
  try{
    const d=await api('/api/performance');
    if(d.note){ V().innerHTML=`<div class="panel"><div class="note">${esc(d.note)}</div></div><div class="panel" id="srcBox" style="margin-top:14px"></div><div class="panel" id="tuneBox" style="margin-top:14px"></div>`; loadSources(); loadTuning(); return; }
    const o=d.overall||{};
    V().innerHTML=`<div class="stats">${stat('Calls tracked',o.total_calls,'','')}${stat(T('win_rate','Win rate'),(o.win_rate??0)+'%',o.win_rate>=50?'pos':'neg','')}
      ${stat('Avg return',pct(o.avg_return),cls(o.avg_return),'')}${stat('Buy-side calls',o.buy_calls??0,'','')}
      ${stat('Buy win rate',o.buy_win_rate==null?'—':o.buy_win_rate+'%',o.buy_win_rate>=50?'pos':'neg','')}${stat('Buy avg return',o.buy_avg_return==null?'—':pct(o.buy_avg_return),cls(o.buy_avg_return),'')}</div>
      <div class="panel" style="margin-bottom:14px"><div class="panel-h"><h2>${ic('perf',15)}Performance by rating</h2><span class="sub">does a “Strong Buy” beat a “Watch”? ${Q('rating')}</span></div>
        <table><thead><tr><th>Rating</th><th>Calls</th><th>Win rate</th><th>Avg</th><th>Median</th><th>Best</th><th>Worst</th></tr></thead><tbody>
        ${(d.buckets||[]).map(b=>`<tr><td><span class="rating ${ratingClass(b.rating)}">${esc(b.rating)}</span></td><td>${b.calls}</td>
          <td><b class="${b.win_rate>=50?'pos':'neg'}">${b.win_rate}%</b></td><td class="${cls(b.avg_return)}">${pct(b.avg_return)}</td>
          <td class="${cls(b.median_return)}">${pct(b.median_return)}</td><td class="pos">${pct(b.best)}</td><td class="neg">${pct(b.worst)}</td></tr>`).join('')}</tbody></table></div>
      <div class="panel" id="srcBox" style="margin-bottom:14px"></div>
      <div class="panel" id="tuneBox" style="margin-bottom:14px"></div>
      <div class="panel"><div class="panel-h"><h2>${ic('signals',15)}Call ledger</h2><span class="sub">first time each ticker earned each rating</span></div><div class="scroll"><table><thead><tr>
        <th>Ticker</th><th>Rating</th><th>Score</th><th>Price then</th><th>Price now</th><th>Return</th><th>Age</th></tr></thead><tbody>
        ${(d.calls||[]).map(c=>`<tr><td>${tkLink(c.ticker)}</td><td><span class="rating ${ratingClass(c.rating)}">${esc(c.rating)}</span></td><td>${c.score}</td>
          <td class="num">${money(c.price_then)}</td><td class="num">${money(c.price_now)}</td><td class="num ${cls(c.return_pct)}"><b>${pct(c.return_pct)}</b></td><td class="mutc">${c.age_days}d</td></tr>`).join('')}</tbody></table></div></div>`;
    loadSources(); loadTuning();
  }catch(e){ V().innerHTML=`<div class="panel"><div class="note">Couldn't load performance: ${esc(e.message)}</div></div>`; }
}
const VERDICT={predictive:['Predictive','pos','Seen-on-source tickers clearly beat the rest (|t| ≥ 2).'],
  promising:['Promising','pos','Leaning positive; needs more data to be sure.'],
  contrarian:['Contrarian','neg','Tickers seen here did clearly WORSE: treat buzz here as a warning.'],
  weak:['Weak','amb','Leaning negative; not conclusive yet.'], noise:['Noise','mutc','No measurable difference vs the baseline.'],
  early:['Early read','amb','Edge measured, but under 30 observations. Don\'t act on it yet.'],
  'not enough data':['Collecting','mutc','Needs more scans where this source fired.']};
async function loadSources(){
  const el=$('#srcBox'); if(!el) return;
  el.innerHTML=ph('layers','Which sources predict?')+'<div class="note"><span class="loader"></span> comparing sources against forward returns…</div>';
  try{
    const d=await api('/api/backtest/sources');
    const head=ph('layers', `Which sources predict? ${Q('excess_return')}`, d.observations?`${d.observations} calls · baseline ${pct1(d.baseline?.avg)} avg, ${d.baseline?.win_rate??'—'}% win`:'',
      '<button class="sm" onclick="loadSources()">↻</button>');
    if(!d.sources?.length){ el.innerHTML=head+`<div class="note">${esc(d.note||'No data yet.')}</div>`; return; }
    const maxAbs=Math.max(1,...d.sources.map(x=>Math.abs(x.edge||0)));
    el.innerHTML = head + `<div class="pad mutc" style="font-size:12px;padding-bottom:0">Each row compares tickers <b>seen on that source</b> with tickers <b>not seen</b> in the same scans. The difference is the source's ${T('excess_return','edge')}; the ${T('t_stat','t-stat')} says whether it's bigger than luck.</div>
      <div style="overflow-x:auto"><table><thead><tr><th>Source</th><th>Seen</th><th>Avg when seen</th><th>Win %</th><th>Avg when not</th><th style="min-width:200px">Edge</th><th>t</th><th>Verdict</th></tr></thead><tbody>
      ${d.sources.map(x=>{ const [vl,vc,vd]=VERDICT[x.verdict]||[x.verdict,'mutc','']; const e=x.edge;
        const bar = e==null?'<span class="mutc">—</span>':`<div class="ebar"><span class="mid"></span><i class="${e>=0?'p':'n'}" style="${e>=0?'left':'right'}:50%;width:${Math.abs(e)/maxAbs*50}%"></i></div><span class="num ${cls(e)}">${sgn(e,1)} pts</span>`;
        return `<tr><td><b>${esc(x.label)}</b>${x.apify_job?' <span class="chip" title="Paid Apify job">Apify</span>':''}</td>
          <td class="num">${x.present.n||0}</td><td class="num ${cls(x.present.avg)}">${x.present.n?pct1(x.present.avg):'—'}</td>
          <td class="num">${x.present.n?x.present.win_rate+'%':'—'}</td><td class="num mutc">${x.absent.n?pct1(x.absent.avg):'—'}</td>
          <td><div class="ecell">${bar}</div></td><td class="num">${x.t!=null?sgn(x.t,1):'—'}</td>
          <td><span class="chip ${vc}" title="${esc(vd)}">${vl}</span>${x.need?` <span class="mutc" style="font-size:11px">need ${x.need} more</span>`:''}</td></tr>`; }).join('')}
      </tbody></table></div>
      <div class="pad mutc" style="font-size:11.5px">Returns are clipped to −90%/+300% and one call per ticker per 3 days. A paid Apify source still at <i>Noise</i> after 50+ sightings is a candidate to switch off in Settings → Apify.</div>`;
  }catch(e){ el.innerHTML=ph('layers','Which sources predict?')+`<div class="note">Couldn't run source backtests: ${esc(e.message)}</div>`; }
}
async function loadTuning(){
  const el=$('#tuneBox'); if(!el) return;
  el.innerHTML='<div class="note"><span class="loader"></span> correlating components against forward returns…</div>';
  try{
    const d=await api('/api/tuning'); STATE.tuning=d;
    const corr=(d.correlations||[]).slice().sort((a,b)=>b.spearman-a.spearman).map(c=>{ const v=c.spearman, w=Math.min(100,Math.abs(v)*100);
      return `<tr><td>${COMP_LABEL[c.component]||c.component}</td><td><span class="scorebar" style="width:120px"><i style="width:${w}%;background:${v>=0?'var(--green)':'var(--red)'}"></i></span>
        <b class="${v>=0?'pos':'neg'}">${sgn(v,3)}</b></td><td class="mutc">${Math.abs(v)<0.1?'noise':Math.abs(v)<0.3?'weak':Math.abs(v)<0.5?'moderate':'strong'}</td></tr>`; }).join('');
    const head=`<div class="panel-h"><h2>${ic('scale',15)}Weight tuning</h2><span class="sub">${d.ok?`${d.observations} observations · step ${d.step}`:'what measured returns say the weights should be'}</span>
      ${d.ok?'<span class="spacer"></span><button class="sm" onclick="loadTuning()">↻</button><button class="primary sm" id="applyW" onclick="applyWeights()">Apply suggested weights</button>':''}</div>`;
    if(!d.ok){ el.innerHTML=head+`<div class="note">${esc(d.reason)}</div>${corr?`<table><tbody>${corr}</tbody></table>`:''}`; return; }
    const imp=d.improvement;
    const verdict = !imp ? '<div class="warnbox">Not enough history for an out-of-sample check yet — treat as provisional.</div>'
      : imp.delta>0.02 ? `<div class="okbox">Held up out-of-sample (trained on older ${imp.train_n} calls, tested on newer ${imp.test_n}). Reasonable to apply.</div>`
      : imp.delta>0 ? `<div class="warnbox">Marginal out-of-sample gain (${imp.delta.toFixed(4)}) — probably noise.</div>`
      : '<div class="warnbox">No out-of-sample improvement. Applying is not recommended yet.</div>';
    el.innerHTML=head+`<div class="pad">${verdict}</div><table><thead><tr><th>Component</th><th>Rank corr. with forward return ${Q('spearman')}</th><th>Strength</th></tr></thead><tbody>${corr}</tbody></table>
      <table style="border-top:1px solid var(--line)"><thead><tr><th>Component</th><th>Current</th><th>Suggested</th><th>Change</th></tr></thead><tbody>
      ${Object.keys(COMP_LABEL).map(c=>{ const cur=d.current[c]??0, nw=d.suggested[c]??0, dl=nw-cur;
        return `<tr><td>${COMP_LABEL[c]}</td><td>${(cur*100).toFixed(1)}%</td><td><b>${(nw*100).toFixed(1)}%</b></td><td class="${dl>0.001?'pos':dl<-0.001?'neg':'mutc'}">${dl>=0?'+':''}${(dl*100).toFixed(1)} pts</td></tr>`; }).join('')}</tbody></table>`;
  }catch(e){ el.innerHTML=`<div class="note">Couldn't load tuning: ${esc(e.message)}</div>`; }
}
async function applyWeights(){ const d=STATE.tuning; if(!d?.ok) return; await post('/api/tuning/apply',{weights:d.suggested}); toast('Weights applied — next scan uses them'); loadTuning(); }

// ========================================================= ticker drawer ====
async function openTicker(tk){
  tk=String(tk).toUpperCase();
  STATE.drawerTk=tk;
  openDrawerRaw(tk, '<span class="loader"></span> loading…');
  setDrawerNav();
  try{
    const d=await tkFetch(tk);
    if(STATE.drawerTk!==tk) return;   // user already moved on to another ticker
    const s=d.signal||{}, q=d.quote||{}, f=d.fundamentals||{}, o=d.options||{}, sec=d.sec||{};
    const price=q.price??s.price;
    $('#drawerTitle').innerHTML=`${esc(tk)} <span class="mutc" style="font-size:13px;font-weight:400">${esc(f.name||s.name||'')}</span>`;
    const comp=s.components||{};
    const mix=[['Reddit',(s.serious_mentions||0)+(s.degen_mentions||0)],['ApeWisdom 24h',s.ape_mentions],['StockTwits',s.stocktwits_mentions],
      ['X',s.x_mentions],['TikTok',s.tiktok_mentions],['YouTube',s.youtube_mentions],['News',s.news_mentions]].filter(x=>x[1]);
    const trades=[...(sec.trades||[]),...(s.insider_trades||[]).filter(t=>t.source!=='sec'),...(s.congress_trades||[])];
    const series=(q.spark||s.spark||[]);
    const ms=(d.series||[]).map(x=>x.mentions||0);
    $('#drawerBody').innerHTML=`
      <div style="display:flex;align-items:baseline;gap:10px;flex-wrap:wrap">
        <span style="font-size:26px;font-weight:700" class="num">${money(price)}</span>
        <span class="${cls(q.day_change_pct??s.day_change_pct)}">${pct(q.day_change_pct??s.day_change_pct)} today</span>
        ${s.rating?`<span class="rating ${ratingClass(s.rating)}">${esc(s.rating)}</span> <b>${s.score}</b><span class="mutc">signal</span>`:'<span class="mutc">not in the last scan</span>'}
        ${s.is_degen?`<span class="risk risk-${esc(s.risk_tier)}">${esc(s.risk_tier)} RISK</span>`:''}</div>
      <div id="extBox"></div>
      <div style="margin:10px 0 4px">${sparkline(series)}</div>
      <div class="mgrid" style="margin-top:10px">
        ${mb('1 week',pct1(q.chg_5d),cls(q.chg_5d))}${mb('1 month',pct1(q.chg_1mo),cls(q.chg_1mo))}${mb('3 months',pct1(q.chg_3mo),cls(q.chg_3mo))}${mb(T('rel_volume','Rel volume'),q.rel_volume?q.rel_volume+'x':'—')}
        ${mb(T('market_cap','Mkt cap'),capM(f.market_cap??s.market_cap))}${mb(T('float','Float'),big(f.shares_float??s.shares_float))}${mb(T('short_interest','Short % float'),f.short_pct_float!=null?f.short_pct_float+'%':'—',f.short_pct_float>=20?'amb':'')}${mb(T('days_to_cover','Days to cover'),f.short_ratio??'—')}
        ${mb(T('pe','P/E'),f.pe?Number(f.pe).toFixed(1):'—')}${mb(T('analyst','Analyst target'),f.target_mean?money(f.target_mean):'—')}${mb(T('analyst','Consensus'),esc((f.rec_key||'—').replace('_',' '))+(f.analysts?` (${f.analysts})`:''))}${mb(T('eps','Earnings'),f.earnings_date?new Date(f.earnings_date*1000).toLocaleDateString():'—')}
      </div>
      ${mine(tk, price)}
      ${s.is_degen&&s.position_warning?`<div class="warnbox" style="margin-top:12px">${esc(s.position_warning)}</div>`:''}
      ${sec.dilution_risk?'<div class="warnbox" style="margin-top:8px">Recent S-1/S-3/424B filing — the company may be issuing new shares (dilution).</div>':''}
      <div style="display:flex;gap:6px;margin-top:12px;flex-wrap:wrap">
        <button class="sm" onclick='addWatchQuick(${JSON.stringify(tk)})'>${ic('watch',13)} Watchlist</button>
        <button class="sm" onclick='quickHold(${JSON.stringify(tk)},${price??0})'>${ic('plus',13)} Holding</button>
        <button class="sm" onclick='paperBuyBox(${JSON.stringify(tk)})'>${ic('flask',13)} Paper buy</button>
        <button class="sm primary" onclick='aiBrief(${JSON.stringify(tk)})'>${ic('sparkles',13)} Explain this</button>
        <a class="btnlink" href="https://finance.yahoo.com/quote/${encodeURIComponent(tk)}" target="_blank" rel="noopener">Yahoo ${ic('ext',11)}</a>
        <a class="btnlink" href="https://finviz.com/quote.ashx?t=${encodeURIComponent(tk)}" target="_blank" rel="noopener">Finviz ${ic('ext',11)}</a>
        <a class="btnlink" href="https://www.tradingview.com/symbols/${encodeURIComponent(tk)}/" target="_blank" rel="noopener">TradingView ${ic('ext',11)}</a></div>
      <div id="pbBox"></div>
      <div id="aiBox"></div>
      ${Object.keys(comp).length?`<h4>${T('signal_score','Signal breakdown')}</h4>${Object.entries(comp).map(([k,v])=>`<div style="display:flex;align-items:center;gap:8px;margin:3px 0"><span class="mutc" style="width:140px">${COMP_LABEL[k]||k}</span><span class="scorebar" style="flex:1"><i style="width:${v*100}%"></i></span><span class="num" style="width:28px;text-align:right">${(v*100).toFixed(0)}</span></div>`).join('')}`:''}
      <div id="dmQuality"></div><div id="dmJournal"></div><div id="dmRisk"></div>
      ${mix.length?`<h4>Where it's being talked about</h4><div class="chips">${mix.map(([k,v])=>`<span class="chip" style="font-size:11px">${k} <b style="color:var(--txt)">${v}</b></span>`).join('')}
        ${s.explicit_bull||s.explicit_bear?`<span class="chip" style="font-size:11px">ST bulls <b class="pos">${s.explicit_bull||0}</b> / bears <b class="neg">${s.explicit_bear||0}</b></span>`:''}</div>
        <div class="chips" style="margin-top:6px">${(s.subs||[]).slice(0,14).map(x=>`<span class="chip">r/${esc(x)}</span>`).join('')}</div>`:''}
      ${ms.length>1 && new Set(ms).size>1?`<h4>Mentions over past scans <span class="mutc" style="text-transform:none;letter-spacing:0">${ms[0]} → ${ms[ms.length-1]} across ${ms.length} scans</span></h4><div style="height:40px">${sparkline(ms,520,40,false)}</div>`:''}
      ${(s.smart_notes||[]).length||trades.length?`<h4>${T('smart_money','Smart money')}</h4>${(s.smart_notes||[]).length?`<div class="chips" style="margin-bottom:6px">${s.smart_notes.map(n=>`<span class="chip" style="font-size:11px">${esc(n)}</span>`).join('')}</div>`:''}
        <table><tbody>${trades.slice(0,10).map(t=>`<tr><td class="mutc">${esc((t.date||'').slice(0,10))}</td><td class="${t.side==='buy'?'pos':'neg'}"><b>${esc((t.side||'').toUpperCase())}</b></td><td>${esc(t.who||'')}</td><td class="mutc">${esc(t.role||'')}</td><td class="num">${t.amount_usd?'$'+big(t.amount_usd):esc(t.amount||'')}</td><td><span class="chip">${esc(t.source||'')}</span></td></tr>`).join('')}</tbody></table>`:''}
      ${o&&(o.call_volume||o.put_volume)?`<h4>${T('unusual_options','Options flow')} (nearest expiry)</h4>
        <div><span class="metric"><span class="l">Call vol</span><span class="n pos">${big(o.call_volume)}</span></span><span class="metric"><span class="l">Put vol</span><span class="n neg">${big(o.put_volume)}</span></span>
        <span class="metric"><span class="l">${T('cp_ratio','C/P')}</span><span class="n">${o.call_put_ratio??'—'}</span></span><span class="metric"><span class="l">${T('flow_skew','Skew')}</span><span class="n ${cls(o.flow_skew)}">${sgn(o.flow_skew)}</span></span></div>
        ${(o.unusual||[]).length?`<table style="margin-top:6px"><thead><tr><th>Side</th><th>Strike</th><th>Vol</th><th>OI</th><th>Vol/OI</th><th>IV</th><th>Premium</th></tr></thead><tbody>${o.unusual.map(u=>`<tr><td class="${u.side==='call'?'pos':'neg'}">${u.side}</td><td class="num">${money(u.strike)}</td><td class="num">${big(u.volume)}</td><td class="num">${big(u.open_interest)}</td><td class="num">${u.vol_oi}x</td><td class="num">${u.iv}%</td><td class="num">$${big(u.premium)}</td></tr>`).join('')}</tbody></table>`:''}`:''}
      ${(d.social||[]).length?`<h4>On X / TikTok / YouTube</h4>${d.social.map(p=>`<div class="post"><span class="src ${esc(p.platform)}">${esc(PLAT[p.platform]||p.platform)}</span> ${esc((p.title?p.title+' — ':'')+(p.text||'')).slice(0,240)}
        <div class="mutc" style="font-size:11px">${ic('flame',11)} ${big(p.score)}${p.views?' · '+ic('watch',11)+' '+big(p.views):''} · <a href="${safeUrl(p.url)}" target="_blank" rel="noopener">open ${ic('ext',11)}</a></div></div>`).join('')}`:''}
      ${(s.sample_posts||[]).length?`<h4>Sample posts</h4>${s.sample_posts.map(p=>`<div class="post"><a href="${safeUrl(p.url)}" target="_blank" rel="noopener">${esc(p.title)}</a><br><span class="mutc">${p.platform&&p.platform!=='reddit'?esc(PLAT[p.platform]||p.platform):'r/'+esc(p.sub)} · ${p.score} pts${p.kind==='comment'?' · comment':''}</span></div>`).join('')}`:''}
      ${(s.news||[]).length?`<h4>News</h4>${s.news.map(n=>`<div class="post"><a href="${safeUrl(n.link)}" target="_blank" rel="noopener">${esc(n.title)}</a>${n.source?` <span class="mutc">· ${esc(n.source)}</span>`:''}</div>`).join('')}`:''}
      ${(sec.filings||[]).length?`<h4>${T('sec_edgar','Recent SEC filings')}</h4>${sec.filings.map(x=>`<div class="post"><span class="chip">${esc(x.form)}</span> <a href="${safeUrl(x.url)}" target="_blank" rel="noopener">${esc(x.desc||x.form)}</a> <span class="mutc">${esc(x.date)}</span></div>`).join('')}`:''}
      ${(s.risk_reasons||[]).length?`<h4>${T('risk_tier','Risk flags')}</h4><ul class="reasons">${s.risk_reasons.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:''}`;
    loadExtMove(tk);
    sfDrawer(tk, d);
  }catch(e){ $('#drawerBody').innerHTML='Error: '+esc(e.message); }
}
// extended-hours / gap line in the drawer; quietly absent when the API has nothing
async function loadExtMove(tk){
  let r; try{ r=await api('/api/movers/'+encodeURIComponent(tk)); }catch{ return; }
  const box=$('#extBox'); if(!box || STATE.drawerTk!==tk || !r) return;
  const g=r.move_session==='open', v=g ? (r.gap_pct ?? r.move_pct) : r.move_pct;
  if(v==null) return;
  const lbl={pre:'Pre-market',post:'After-hours',overnight:'Overnight',open:'Gap at open'}[r.move_session]||r.move_session;
  const detail = g ? `opened vs ${money(r.reg_close)} prior close${r.move_pct!=null?` · now ${pct1(r.move_pct)}`:''}`
    : `${money(r.last)} vs ${money(r.reg_close)} close${r.last_time?' · '+etTime(r.last_time):''}${r.gap_pct!=null&&Math.abs(r.gap_pct)>=1?` · last gap ${pct1(r.gap_pct)}`:''}`;
  box.innerHTML=`<div class="extbox"${r.note?` title="${esc(r.note)}"`:''}>${ic(g?'gap':'moon',14)}<span class="mutc">${T(g?'gap':r.move_session==='overnight'?'overnight_session':'extended_hours', lbl)}</span>
    <b class="${cls(v)} num">${pct(v)}</b>${r.flag?FLAG():''}<span class="mutc ell" style="font-size:11.5px">${detail}</span><span class="spacer"></span>
    <div style="width:90px;height:22px;flex:none">${(r.spark||[]).length>1?sparkline(r.spark,90,22,false):''}</div></div>`;
}
function mine(tk, price){
  const h=(STATE.portfolio?.holdings||[]).find(x=>x.ticker===tk);
  const bits=[];
  if(h) bits.push(`You hold <b>${h.shares}</b> @ ${money(h.cost_basis)} · <span class="${cls(h.unrealized)}">${money(h.unrealized)} (${pct(h.unrealized_pct)})</span>`);
  if(STATE.watched.has(tk)) bits.push('On your watchlist');
  const pp=(STATE.paper?.positions||[]).find(x=>x.ticker===tk);
  if(pp) bits.push(`Paper: <b>${fmtSh(pp.shares)}</b> sh <span class="${cls(pp.pnl)}">${pct(pp.pnl_pct)}</span>`);
  return bits.length?`<div class="minebox">${ic('portfolio',13)} ${bits.join(' · ')}</div>`:'';
}
function setDrawerNav(){
  const i=STATE.ctx.indexOf(STATE.drawerTk);
  $('#dPrev').hidden = $('#dNext').hidden = i<0;
  if(i>=0){ $('#dPrev').disabled=i===0; $('#dNext').disabled=i===STATE.ctx.length-1;
    $('#dPos').textContent=`${i+1} / ${STATE.ctx.length}`; } else $('#dPos').textContent='';
}
function stepDrawer(d){ const i=STATE.ctx.indexOf(STATE.drawerTk); const n=STATE.ctx[i+d]; if(i>=0&&n) openTicker(n); }
const mb=(l,n,c='')=>`<div class="mbox"><div class="l">${l}</div><div class="n ${c}">${n}</div></div>`;
async function aiBrief(tk){
  const box=$('#aiBox'); box.innerHTML='<div class="infobox" style="margin-top:10px"><span class="loader"></span> asking Claude…</div>';
  try{ const r=await post('/api/ai/brief/'+encodeURIComponent(tk));
    box.innerHTML = r.ok ? `<div class="panel md" style="margin-top:10px;padding:10px 14px">${mdLite(r.markdown)}</div>` : `<div class="warnbox" style="margin-top:10px">${esc(r.error)}</div>`;
  }catch(e){ box.innerHTML=`<div class="warnbox" style="margin-top:10px">${esc(e.message)}</div>`; }
}
function mdLite(md){
  const lines=esc(md||'').split('\n'); let out='', inList=false;
  for(let l of lines){ l=l.replace(/\*\*(.+?)\*\*/g,'<b>$1</b>').replace(/\*(.+?)\*/g,'<i>$1</i>');
    if(/^\s*[-*•]\s+/.test(l)){ if(!inList){out+='<ul>';inList=true;} out+='<li>'+l.replace(/^\s*[-*•]\s+/,'')+'</li>'; }
    else { if(inList){out+='</ul>';inList=false;} if(/^#+\s/.test(l)) out+='<p><b>'+l.replace(/^#+\s/,'')+'</b></p>'; else if(l.trim()) out+='<p>'+l+'</p>'; } }
  return out+(inList?'</ul>':'');
}
function quickHold(tk,price){ closeDrawer(); go('portfolio'); setTimeout(()=>{ $('#hT').value=tk; $('#hC').value=price||''; $('#hS').focus(); },250); }
function openDrawerRaw(title,html){ if(title!==STATE.drawerTk){ STATE.drawerTk=null; setDrawerNav(); } $('#drawerTitle').textContent=title; $('#drawerBody').innerHTML=html; $('#drawer').classList.add('open'); $('#overlay').classList.add('open'); }
function closeDrawer(){ $('#drawer').classList.remove('open'); $('#overlay').classList.remove('open'); }

// ============================================================== learning ===
function renderLearn(){
  const tab = STATE.learnTab || store.get('learnTab','guides');
  const known = new Set(store.get('known',[]));
  const focus = STATE.sub && LEARN.byId[STATE.sub] ? STATE.sub : null;
  const tabs = [['guides','layers','Guides'],['glossary','book','Glossary'],['cards','cards','Flashcards']];
  V().innerHTML = `
    <div class="learn-hero panel"><div class="pad" style="display:flex;gap:18px;align-items:center;flex-wrap:wrap">
      <div style="flex:1;min-width:260px"><div style="font-size:18px;font-weight:700">Learn what every number means</div>
        <div class="mutc" style="margin-top:2px">${LEARN.terms.length} terms · ${LEARN.guides.length} guides. Any <span class="term" style="cursor:default">dotted label</span> or <span class="qh" style="cursor:default">?</span> in the app opens its definition.</div></div>
      <div class="progressbox"><div class="mutc" style="font-size:12.5px">Flashcards known</div><div class="bigstat">${known.size}<span class="mutc" style="font-size:13px"> / ${LEARN.terms.length}</span></div>
        <div class="pbar"><i style="width:${Math.round(100*known.size/LEARN.terms.length)}%"></i></div></div></div>
      <div class="segs">${tabs.map(([k,i,l])=>`<button class="seg ${tab===k&&!focus?'on':''}" onclick="STATE.sub=null;STATE.learnTab='${k}';store.set('learnTab','${k}');renderLearn()">${ic(i,14)} ${l}</button>`).join('')}</div></div>
    <div id="learnBody" style="margin-top:14px"></div>`;
  const body=$('#learnBody');
  if(focus || tab==='glossary') return renderGlossary(body, focus);
  if(tab==='cards') return renderFlashcards(body);
  body.innerHTML = `<div class="guides">${LEARN.guides.map((g,gi)=>`<details class="guide panel" ${gi===0?'open':''}>
      <summary><span class="gnum">${gi+1}</span><span class="gt">${esc(g.title)}</span><span class="mutc" style="font-size:11.5px">${g.mins} min</span></summary>
      <ol class="gsteps">${g.steps.map(([h,b])=>`<li><b>${esc(h)}</b><div>${b}</div></li>`).join('')}</ol></details>`).join('')}</div>`;
}
function renderGlossary(body, focus){
  const q=(STATE.gq||'').toLowerCase(), cat=STATE.gcat||'';
  const rank=t=> !q?0 : t.term.toLowerCase().includes(q)?0 : t.short.toLowerCase().includes(q)?1 : 2;
  const list=LEARN.terms.filter(t=>(!cat||t.cat===cat) && (!q || (t.term+' '+t.short+' '+t.body).toLowerCase().includes(q)))
    .sort((a,b)=>rank(a)-rank(b));
  body.innerHTML = `<div class="gloss">
    <div class="gside panel">
      <input type="search" id="gq" placeholder="Search terms…" value="${esc(STATE.gq||'')}" style="width:100%">
      <div class="gcats"><button class="gcat ${!cat?'on':''}" data-c="">All <span>${LEARN.terms.length}</span></button>
      ${LEARN.cats.map(([k,l])=>`<button class="gcat ${cat===k?'on':''}" data-c="${k}">${esc(l)} <span>${LEARN.terms.filter(t=>t.cat===k).length}</span></button>`).join('')}</div></div>
    <div class="glist">${list.map(t=>termCard(t, focus===t.id || !!q)).join('') || '<div class="panel note">No terms match.</div>'}</div></div>`;
  $('#gq').oninput=e=>{ STATE.gq=e.target.value; STATE.sub=null; renderGlossary(body); const n=$('#gq'); n.focus(); n.setSelectionRange(n.value.length,n.value.length); };
  $$('.gcat',body).forEach(b=>b.onclick=()=>{ STATE.gcat=b.dataset.c; STATE.sub=null; renderGlossary(body); });
  // collapsed cards expand on click
  $$('.tcard',body).forEach(c=>{ if(!c.querySelector('.tbody')) c.classList.add('collapsed'); c.addEventListener('click', e=>{
    if(e.target.closest('button,[data-term]')) return; const id=c.id.slice(5);
    if(c.classList.contains('collapsed')){ c.outerHTML=termCard(LEARN.byId[id]); renderGlossaryRebind(body); } }); });
  if(focus){ const el=$('#term-'+focus); if(el){ el.classList.add('flash'); el.scrollIntoView({block:'center'}); } }
}
function renderGlossaryRebind(body){ $$('.tcard',body).forEach(c=>{ if(c.querySelector('.tbody')) c.classList.remove('collapsed'); }); }
function renderFlashcards(body){
  const known=new Set(store.get('known',[]));
  const pool=LEARN.terms.filter(t=>!known.has(t.id));
  const deck = pool.length ? pool : LEARN.terms;
  if(STATE.card==null || !deck.find(t=>t.id===STATE.card)) STATE.card=deck[Math.floor(Math.random()*deck.length)].id;
  const t=LEARN.byId[STATE.card];
  body.innerHTML = `<div class="flash-wrap">
    <div class="fcard panel ${STATE.flipped?'flipped':''}" onclick="STATE.flipped=!STATE.flipped;renderFlashcards($('#learnBody'))">
      <div class="fc-cat">${esc((LEARN.cats.find(c=>c[0]===t.cat)||[])[1]||'')}</div>
      ${STATE.flipped ? `<div class="fc-term">${esc(t.term)}</div><div class="fc-def">${t.short}</div><div class="fc-why">${t.why||''}</div>`
                      : `<div class="fc-term big">${esc(t.term)}</div><div class="mutc">What does it mean, and why does StockFinder care? Click to flip.</div>`}
    </div>
    <div class="fc-actions">
      <button onclick="nextCard(false)">${ic('rotate',14)} Still learning</button>
      <button class="primary" onclick="nextCard(true)">${ic('check',14)} Got it</button>
      <button class="ghost" onclick="openTerm('${t.id}')">${ic('book',14)} Full card</button></div>
    <div class="mutc" style="text-align:center;font-size:12px;margin-top:8px">${pool.length ? `${pool.length} left to learn` : 'You know them all — shuffling the full deck.'}
      ${known.size?` · <a href="#" onclick="store.set('known',[]);STATE.card=null;renderLearn();return false">reset progress</a>`:''} · keys: <kbd>Space</kbd> flip, <kbd>K</kbd> got it, <kbd>J</kbd> again</div></div>`;
}
function nextCard(gotIt){
  if(gotIt){ const k=new Set(store.get('known',[])); k.add(STATE.card); store.set('known',[...k]); }
  STATE.card=null; STATE.flipped=false; renderLearn();
}

// ============================================================= settings ====
async function loadSettings(){
  loading('loading settings…');
  try{
    const [s, jobs] = await Promise.all([api('/api/settings'), api('/api/apify/jobs')]);
    STATE.settings=s;
    const sch=await api('/api/scheduler').catch(()=>({}));
    const row=(h,sub,ctl)=>`<div class="setrow"><div class="h">${h}${sub?`<small>${sub}</small>`:''}</div><div>${ctl}</div></div>`;
    const chk=(path,val)=>`<input type="checkbox" data-p="${path}" ${val?'checked':''}>`;
    const txt=(path,val,ph='',w=320,type='text')=>`<input type="${type}" data-p="${path}" value="${esc(val??'')}" placeholder="${esc(ph)}" style="width:${w}px;max-width:100%">`;
    const num=(path,val,w=100,step='any')=>`<input type="number" step="${step}" data-p="${path}" data-num="1" value="${val??''}" style="width:${w}px">`;
    const sel=(path,val,opts)=>`<select data-p="${path}">${opts.map(o=>`<option ${o===val?'selected':''}>${o}</option>`).join('')}</select>`;
    const secret=(path,obj,key,ph)=>`<input type="password" data-p="${path}" value="${esc(obj[key]||'')}" placeholder="${esc(ph)}" style="width:320px;max-width:100%" autocomplete="off"><span class="keystate ${obj[key+'_set']?'ok':''}">${obj[key+'_set']?ic('check',12)+' saved':'not set'}</span>`;
    const w=s.weights||{};
    const nav=[['set-app','monitor','App'],['set-sched','clock','Auto-scan'],['set-notify','alerts','Notifications'],['set-keys','key','Keys'],
      ['set-apify','cloud','Apify'],['set-free','gift','Free sources'],['set-rot','rotate','Rotation'],['set-score','scale','Scoring']];
    V().innerHTML=`
      <div class="setnav">${nav.map(([id,i,l])=>`<button class="qchip" onclick="document.getElementById('${id}').scrollIntoView({behavior:'smooth',block:'start'})">${ic(i,12)} ${l}</button>`).join('')}</div>
      <div class="grid g-set">
      <div class="grid col">
        <div class="panel" id="set-app"><div class="panel-h"><h2>${ic('monitor',15)}Desktop app</h2><span class="sub">pin it, tray it, auto-start it</span></div>
          ${row('Shortcuts','Adds StockFinder to the Start menu and Desktop — then right-click → Pin to taskbar.',`<button class="sm" onclick="makeShortcuts()">${ic('plus',12)} Create shortcuts</button>`)}
          ${row('Close button hides to tray','Keeps auto-scans and alerts running in the background.',chk('app.close_to_tray',s.app.close_to_tray))}
          ${row('Launch at Windows startup','Starts quietly in the tray when you log in.',chk('app.launch_at_startup',s.app.launch_at_startup))}
          ${row('Start minimized','',chk('app.start_minimized',s.app.start_minimized))}
          ${row('Port','Fixed so the window/app URL never changes. Restart to apply.',num('app.port',s.app.port,100,1))}
          <div class="pad" id="installHint"></div></div>
        <div class="panel" id="set-sched"><div class="panel-h"><h2>${ic('clock',15)}Auto-scan</h2><span class="sub">${esc(sch.et_time||'')} · ${esc((sch.session_label||('market '+(sch.session||''))).toLowerCase())}${sch.next_due_in_s!=null?' · next in '+Math.round(sch.next_due_in_s/60)+'m':''}</span></div>
          ${row('Scan automatically','',chk('schedule.auto_scan',s.schedule.auto_scan))}
          ${row('Every (minutes)','',num('schedule.every_minutes',s.schedule.every_minutes,90,1))}
          ${row('Depth','',sel('schedule.depth',s.schedule.depth,['quick','standard','deep','max']))}
          ${row('Market hours only','9:30–16:00 ET, Mon–Fri',chk('schedule.market_hours_only',s.schedule.market_hours_only))}
          ${row(`Include pre/post market${Q('extended_hours')}`,'4:00–9:30 AM and 4:00–8:00 PM ET',chk('schedule.extended_hours',s.schedule.extended_hours))}
          ${row(`Include overnight session${Q('overnight_session')}`,'9 PM–4 AM ET, Sun–Thu · thin volume',chk('schedule.overnight',s.schedule.overnight))}</div>
        <div class="panel" id="set-notify"><div class="panel-h"><h2>${ic('alerts',15)}Notifications</h2><span class="spacer"></span><button class="sm" onclick="testNotify()">Send test</button></div>
          ${row('Windows notifications','From the tray icon.',chk('notify.desktop',s.notify.desktop))}
          ${row('Discord webhook','Server Settings → Integrations → Webhooks → Copy URL.',secret('notify.discord_webhook',s.notify,'discord_webhook','https://discord.com/api/webhooks/…'))}
          ${row('ntfy topic','Free phone push: install the ntfy app, subscribe to a hard-to-guess topic.',txt('notify.ntfy_topic',s.notify.ntfy_topic,'stockfinder-carson-x7q2'))}
          ${row('Notify on','',`<div class="grid" style="gap:6px"><label class="chk">${chk('notify.on_sell_alerts',s.notify.on_sell_alerts)} Sell alerts on holdings</label>
            <label class="chk">${chk('notify.on_new_strong_buy',s.notify.on_new_strong_buy)} New Strong Buy signals</label><label class="chk">${chk('notify.on_watch_targets',s.notify.on_watch_targets)} Watchlist price targets hit</label>
            <label class="chk">${chk('notify.on_rotation',s.notify.on_rotation)} Sector rotation shifts</label>
            <label class="chk">${chk('notify.on_degen_spike',s.notify.on_degen_spike)} Degen mention spikes</label></div>`)}</div>
        <div class="panel" id="set-keys"><div class="panel-h"><h2>${ic('key',15)}Optional API keys</h2><span class="sub">all free tiers</span></div>
          ${row('Finnhub','finnhub.io → free key. Better earnings calendar.',secret('keys.finnhub',s.keys,'finnhub','paste key'))}
          ${row('Anthropic (Claude)','console.anthropic.com → API key. Powers “Explain this”.',secret('keys.anthropic',s.keys,'anthropic','sk-ant-…'))}
          ${row('Claude model','',txt('keys.anthropic_model',s.keys.anthropic_model,'claude-haiku-5-5',200))}
          ${row('Alpaca key / secret','alpaca.markets → paper or live keys. Read-only position sync.',secret('keys.alpaca_key',s.keys,'alpaca_key','key id')+'<br><br>'+secret('keys.alpaca_secret',s.keys,'alpaca_secret','secret'))}
          ${row('Alpaca paper account','',chk('keys.alpaca_paper',s.keys.alpaca_paper))}</div>
      </div>
      <div class="grid col">
        <div class="panel" id="set-apify"><div class="panel-h"><h2>${ic('cloud',15)}Apify</h2><span class="sub">cloud scrapers for X, TikTok, YouTube, congress & insiders ${Q('apify')}</span><span class="spacer"></span><span id="apUsage" class="mutc"></span></div>
          ${row('API token','console.apify.com → Settings → API & Integrations.',secret('apify.token',s.apify,'token','apify_api_…'))}
          ${row('Enabled','',chk('apify.enabled',s.apify.enabled))}
          ${row('Tickers fed to {cashtags}','Top N names from the last scan.',num('apify.top_n_tickers',s.apify.top_n_tickers,80,1))}
          ${row('Max $ per run','Hard cap Apify enforces on pay-per-event Actors.',num('apify.max_charge_usd_per_run',s.apify.max_charge_usd_per_run,90))}
          <div class="pad mutc" style="font-size:11.5px">Jobs re-run only after their interval, so frequent scans reuse cached results. <b>Quick</b> scans never call Apify, <b>Standard</b> refreshes due jobs in the background, <b>Deep/Max</b> wait for them.</div>
          <div id="jobs">${jobs.jobs.map(jobHtml).join('')}</div></div>
        <div class="panel" id="set-free"><div class="panel-h"><h2>${ic('gift',15)}Free sources</h2></div>
          ${row('ApeWisdom','Reddit + 4chan mention leaderboard',chk('extras.apewisdom',s.extras.apewisdom))}
          ${row('Yahoo fundamentals','Short interest, float, analyst targets, earnings date',chk('extras.yahoo_fundamentals',s.extras.yahoo_fundamentals))}
          ${row('Options flow','Unusual call/put activity',`<span class="inl">${chk('extras.options_flow',s.extras.options_flow)}<span class="mutc">top</span>${num('extras.options_tickers',s.extras.options_tickers,70,1)}<span class="mutc">tickers</span></span>`)}
          ${row('SEC insider trades','Form 4 open-market buys & sells',`<span class="inl">${chk('extras.sec_insiders',s.extras.sec_insiders)}<span class="mutc">top</span>${num('extras.sec_tickers',s.extras.sec_tickers,70,1)}<span class="mutc">tickers</span></span>`)}
          ${row('SEC contact','The SEC asks for a name + email in requests.',txt('extras.sec_contact',s.extras.sec_contact,'StockFinder you@email.com'))}
          ${row('StockTwits','',chk('stocktwits.enabled',s.stocktwits.enabled))}
          ${row('Fear & Greed','CNN index on the dashboard',chk('extras.fear_greed',s.extras.fear_greed))}
          ${row('CoinGecko','Crypto tab',chk('extras.coingecko',s.extras.coingecko))}</div>
        <div class="panel" id="set-rot"><div class="panel-h"><h2>${ic('rotate',15)}Sector rotation</h2><span class="sub">${Q('rotation')}</span></div>
          ${row('Threshold (pts vs S&P)','How far a sector must beat/lag the S&P 500 over a week to count as a rotation. Lower = more alerts.',num('rotation.threshold_pct',s.rotation?.threshold_pct??2.5,80,0.5))}</div>
        <div class="panel" id="set-score"><div class="panel-h"><h2>${ic('scale',15)}Scoring</h2><span class="sub">weights auto-normalise · Performance can tune these from real returns</span></div>
          ${Object.keys(COMP_LABEL).map(k=>row(COMP_LABEL[k],'',`<span class="inl"><input type="range" min="0" max="0.5" step="0.01" data-p="weights.${k}" data-num="1" value="${w[k]??0}" style="flex:1;max-width:220px" oninput="this.nextElementSibling.textContent=(this.value*100).toFixed(0)+'%'"><span class="num" style="width:38px;text-align:right">${((w[k]??0)*100).toFixed(0)}%</span></span>`)).join('')}
          ${row('Rating thresholds','Score needed for each rating',`<span class="inl wrapok"><label class="f">Strong Buy${num('thresholds.strong_buy',s.thresholds.strong_buy,70,1)}</label><label class="f">Buy${num('thresholds.buy',s.thresholds.buy,70,1)}</label><label class="f">Watch${num('thresholds.watch',s.thresholds.watch,70,1)}</label></span>`)}
          ${row('Default sell rules','Used unless a holding has its own',`<span class="inl wrapok"><label class="f">Take profit %${num('alerts.take_profit_pct',s.alerts.take_profit_pct,80)}</label><label class="f">Stop loss %${num('alerts.stop_loss_pct',s.alerts.stop_loss_pct,80)}</label><label class="f">Trailing %${num('alerts.trailing_stop_pct',s.alerts.trailing_stop_pct,80)}</label></span>`)}
          ${row('Degen price ceiling','',num('degen.max_price',s.degen.max_price,80))}</div>
      </div></div>
      <div style="height:70px"></div><div class="savebar" id="saveBar"><span>${ic('settings',14)} Unsaved changes</span><span class="spacer"></span>
        <button class="sm ghost" onclick="loadSettings()">Discard</button><button class="primary" onclick="saveSettings()">${ic('check',14)} Save settings</button></div>`;
    const dirty=()=>$('#saveBar')?.classList.add('show');
    $$('[data-p], .job [data-j]').forEach(el=>{ el.addEventListener('input',dirty); el.addEventListener('change',dirty); });
    api('/api/apify/usage').then(u=>{ if(u.ok) $('#apUsage').innerHTML=`this month <b>$${(u.usage_usd??0).toFixed(2)}</b>${u.limit_usd?' / $'+u.limit_usd:''}`; }).catch(()=>{});
    if(!STATE.cfg.desktop) $('#installHint').innerHTML='<div class="infobox">Running in a browser tab. For the pinnable app window, launch <b>StockFinder.exe</b> — or use your browser menu → <b>Apps → Install StockFinder</b>.</div>';
  }catch(e){ V().innerHTML=`<div class="panel"><div class="note">Couldn't load settings: ${esc(e.message)}</div></div>`; }
}
function jobHtml(j){
  const st = j.last_ran ? (j.last_ok?`<span class="pill-ok">● ${j.last_count} items · ${ago(j.last_ran)}</span>`:`<span class="pill-bad">● failed ${ago(j.last_ran)}</span>`) : '<span class="mutc">never run</span>';
  return `<div class="job" data-job="${esc(j.name)}"><div class="jh">
      <label class="chk"><input type="checkbox" data-j="enabled" ${j.enabled?'checked':''}> <b>${esc(j.label)}</b></label>
      <span class="chip">${esc(j.kind)}</span>${j.fallback_only?'<span class="chip">fallback</span>':''}<span class="spacer"></span>${st}</div>
    ${j.last_error&&!j.last_ok?`<div class="warnbox" style="margin-top:6px;font-size:11.5px">${esc(j.last_error)}</div>`:''}
    <details style="margin-top:6px"><summary class="mutc" style="cursor:pointer;font-size:12px">Configure · <code>${esc(j.actor)}</code></summary>
      <div class="jobgrid">
        <label class="f">Actor<input data-j="actor" value="${esc(j.actor)}"></label>
        <label class="f">Every (min)<input type="number" data-j="every_minutes" value="${j.every_minutes??120}"></label>
        <label class="f">Max items<input type="number" data-j="max_items" value="${j.max_items??100}"></label></div>
      <label class="f" style="margin-top:8px">Input JSON ${Q('placeholders')} <span>(placeholders: {cashtags} {tickers} {cashtag_query} {today} {days_ago_7} {days_ago_30})</span>
        <textarea data-j="input">${esc(JSON.stringify(j.input||{},null,2))}</textarea></label>
      <div style="display:flex;gap:6px;margin-top:8px"><button class="sm" onclick="saveJob('${esc(j.name)}')">Save job</button>
        <button class="sm primary" onclick="runJob('${esc(j.name)}')">${ic('play',12)} Run now</button>
        <a class="btnlink" href="https://apify.com/${esc(j.actor)}" target="_blank" rel="noopener">Actor page ${ic('ext',11)}</a></div>
      <div class="jres" style="margin-top:8px"></div></details></div>`;
}
function collectJob(name){
  const el=$(`.job[data-job="${CSS.escape(name)}"]`), g=k=>el.querySelector(`[data-j="${k}"]`);
  let input; try{ input=JSON.parse(g('input').value||'{}'); }catch(e){ throw new Error('Input JSON is invalid: '+e.message); }
  return {enabled:g('enabled').checked, actor:g('actor').value.trim(), every_minutes:+g('every_minutes').value, max_items:+g('max_items').value, input};
}
async function saveJob(name){ try{ await post('/api/apify/job/'+encodeURIComponent(name), collectJob(name)); toast('Job saved'); }catch(e){ toast(e.message); } }
async function runJob(name){
  const el=$(`.job[data-job="${CSS.escape(name)}"] .jres`);
  try{ await post('/api/apify/job/'+encodeURIComponent(name), collectJob(name)); }catch(e){ toast(e.message); return; }
  el.innerHTML='<div class="infobox"><span class="loader"></span> running on Apify… (up to a few minutes)</div>';
  try{ const r=await post('/api/apify/run/'+encodeURIComponent(name));
    el.innerHTML = r.ok ? `<div class="okbox">${r.raw} items returned, ${r.kept} usable. Fields seen: <code style="font-size:11px">${esc((r.sample_keys||[]).join(', '))}</code></div>`
      : `<div class="warnbox">${esc(r.error)}</div>`;
  }catch(e){ el.innerHTML=`<div class="warnbox">${esc(e.message)}</div>`; }
}
async function saveSettings(){
  const patch={};
  $$('[data-p]').forEach(el=>{ const [a,b]=el.dataset.p.split('.'); patch[a]=patch[a]||{};
    let v = el.type==='checkbox' ? el.checked : el.value;
    if(el.dataset.num) v = v===''?null:Number(v);
    if(el.type==='password' && v==='' ) return;      // blank = leave unchanged
    patch[a][b]=v; });
  if(patch.weights){ const t=Object.values(patch.weights).reduce((x,y)=>x+(+y||0),0)||1; for(const k in patch.weights) patch.weights[k]=+(patch.weights[k]/t).toFixed(4); }
  try{ await post('/api/settings', patch);
    for(const j of $$('.job')){ try{ await post('/api/apify/job/'+encodeURIComponent(j.dataset.job), collectJob(j.dataset.job)); }catch(e){ toast(e.message); return; } }
    toast('Settings saved');
    STATE.cfg=await api('/api/config'); setModeDot(); loadSettings();
  }catch(e){ toast('Save failed: '+e.message); }
}
async function testNotify(){ const r=await post('/api/notify/test'); const k=Object.entries(r.sent||{});
  toast(k.length?k.map(([c,ok])=>`${c}: ${ok?'✓':'✗'}`).join(' · '):'No channels configured yet — save settings first'); }
async function makeShortcuts(){ const r=await post('/api/app/shortcuts'); toast(r.ok?'Shortcuts created — right-click one → Pin to taskbar':(r.error||'Could not create shortcuts')); }

// ================================================================= PWA =====
let deferredPrompt=null;
window.addEventListener('beforeinstallprompt', e=>{ e.preventDefault(); deferredPrompt=e; $('#installRow').hidden=false; });
async function installPWA(){ if(!deferredPrompt) return; deferredPrompt.prompt(); await deferredPrompt.userChoice; deferredPrompt=null; $('#installRow').hidden=true; }
if('serviceWorker' in navigator && location.protocol.startsWith('http')){ navigator.serviceWorker.register('/sw.js').catch(()=>{}); }

// ================================================================ boot =====
function setModeDot(){
  const c=STATE.cfg||{}; $('#modeDot').className='dot '+(c.demo_mode?'demo':'live');
  const srcs=c.sources||{};
  $('#modeTxt').innerHTML = (c.demo_mode?'Demo data':'Live')+` · ${srcs.apify?`Apify ${srcs.apify_jobs} jobs`:'no Apify'}`;
}
async function refreshSched(){
  pollGet('/api/session').then(setSessChip).catch(()=>{});
  try{ const s=await pollGet('/api/scheduler');
  if(!$('#sessChip') || $('#sessChip').hidden) setSessChip({session:s.session, label:s.session_label, note:s.session_note, et_time:s.et_time});
  $('#schedTxt').textContent = s.auto_scan ? `auto every ${s.every_minutes}m${s.next_due_in_s!=null?' · next '+Math.max(1,Math.round(s.next_due_in_s/60))+'m':''} · ${s.session}` : `auto-scan off · market ${s.session}`;
}catch{} }
const KEYS=[['Ctrl K','Search tickers, pages, actions & glossary'],['/','Focus search'],['S','Run a scan'],['1 – 9','Jump to the first nine pages'],
  ['G then L','Open the Learning hub'],['← / →','Previous / next ticker in the open list'],['Esc','Close drawer / dialogs'],['?','This shortcut list'],
  ['Space · J · K','Flashcards: flip · again · got it']];
function showKeys(){
  $('#keysBody').innerHTML=ph('keyboard','Keyboard shortcuts','','<button class="sm" onclick="$(\'#keysModal\').classList.remove(\'open\')">✕</button>')
    + `<table class="tight"><tbody>${KEYS.map(([k,d])=>`<tr><td style="width:150px">${k.split(' ').map(x=>/^(then|·|\/)$/.test(x)?`<span class="mutc">${x}</span>`:`<kbd>${x}</kbd>`).join(' ')}</td><td>${d}</td></tr>`).join('')}</tbody></table>
       <div class="pad mutc" style="font-size:11.5px">Tip: hover any <span class="term" style="cursor:default">dotted label</span> or <span class="qh" style="cursor:default">?</span> to see what it means.</div>`;
  $('#keysModal').classList.add('open');
}
// back/forward + deep links like #learn/iv_crush
window.addEventListener('hashchange', ()=>{ const [h, sub]=location.hash.replace('#','').split('/');
  if(TITLES[h] && (h!==STATE.view || (sub||null)!==(STATE.sub||null))) go(h, sub); });
let gPending=false;
document.addEventListener('keydown', e=>{
  const typing=/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName||'');
  if((e.ctrlKey||e.metaKey) && e.key.toLowerCase()==='k'){ e.preventDefault(); $('#q').focus(); $('#q').select(); return; }
  if(e.key==='Escape'){ closeDrawer(); $('#keysModal').classList.remove('open'); closeModal(); }
  if(typing || e.ctrlKey || e.metaKey || e.altKey) return;
  const drawerOpen=$('#drawer').classList.contains('open');
  if(drawerOpen && STATE.drawerTk && (e.key==='ArrowLeft'||e.key==='ArrowRight')){ e.preventDefault(); stepDrawer(e.key==='ArrowLeft'?-1:1); return; }
  if(STATE.view==='learn' && (STATE.learnTab||store.get('learnTab'))==='cards' && !STATE.sub && !drawerOpen){
    if(e.key===' '){ e.preventDefault(); STATE.flipped=!STATE.flipped; renderFlashcards($('#learnBody')); return; }
    if(e.key==='k'||e.key==='K'){ nextCard(true); return; }
    if(e.key==='j'||e.key==='J'){ nextCard(false); return; }
  }
  if(gPending){ gPending=false; if(e.key==='l'||e.key==='L'){ go('learn'); return; } }
  if(e.key==='g'||e.key==='G'){ gPending=true; setTimeout(()=>gPending=false, 900); return; }
  if(e.key==='?'){ e.preventDefault(); showKeys(); return; }
  if(e.key==='/'){ e.preventDefault(); $('#q').focus(); }
  if(e.key==='s'||e.key==='S'){ e.preventDefault(); runScan(); }
  const n=parseInt(e.key,10); const order=VIEWS.filter(v=>v[0]!=='sec').map(v=>v[0]);
  if(n>=1&&n<=9) go(order[n-1]);
});
(async function init(){
  renderNav(); bindSearch(); bindTerms(); $('#scanBtn').innerHTML=`${ic('scan',14)} Scan`;
  const sf=store.get('sig',null); if(sf){ STATE.sort=sf.sort||STATE.sort; STATE.minScore=sf.minScore||0; STATE.ratingFilter=sf.rating||''; STATE.srcFilter=sf.src||''; STATE.chips=sf.chips||{}; }
  const dsel=$('#depthSel'); dsel.value=store.get('depth','standard'); dsel.onchange=()=>store.set('depth',dsel.value);
  // everything the first screen needs, requested at the same time
  await Promise.all([
    api('/api/config').then(c=>{ STATE.cfg=c; $('#ver').textContent='v'+(c.version||'2'); setModeDot(); }).catch(()=>{}),
    loadRecs().catch(()=>{}), refreshPortfolio(), refreshAlerts(), refreshMine()]);
  const [h, sub]=location.hash.replace('#','').split('/');
  if(h==='scan'){ go('dashboard'); runScan(); } else if(TITLES[h]) go(h, sub); else go(store.get('view','dashboard'));
  prefetchViews();
  if(!store.get('seenTour24',false)){ store.set('seenTour24',true); store.set('seenTour',true); setTimeout(()=>toast('New: Paper trading, overnight & gap movers and the market clock. Press ? for shortcuts.', 7000), 1200); }
  setInterval(()=>{ const a=$('#pulseAge'); if(a&&STATE.pulseAt) a.textContent='updated '+ago(new Date(STATE.pulseAt).toISOString()); }, 20000);
  try{ const st0=await api('/api/scan/status'); STATE.lastFinished=(st0.finished||0)*1000; if(st0.running) pollScan(); }catch{}
  refreshSched(); setInterval(refreshSched, 30000);
  // keep prices fresh on the money views without hammering anything (quotes are cached 5 min server-side)
  setInterval(()=>{ if(document.hidden || $('#drawer').classList.contains('open')) return;
    SWR.m.delete('/api/portfolio'); SWR.m.delete('/api/watchlist');
    if(STATE.view==='portfolio') loadPortfolio(); else if(STATE.view==='watch') loadWatch();
    else if(STATE.view==='paper') pollGet('/api/paper').then(d=>{ STATE.paper=d;
      if(STATE.view!=='paper' || document.querySelector('#view :focus') || $('#sfModal').classList.contains('open')) return;
      const c=$('#content'), y=c.scrollTop; renderPaper(d); c.scrollTop=y; }).catch(()=>{}); }, 120000);
  // pick up auto-scans that finish while the window is open
  setInterval(async()=>{ try{ const st=await api('/api/scan/status'); if(st.running) pollScan(); else if(st.finished && st.finished*1000>(STATE.lastFinished||0)) pollScan(); }catch{} }, 15000);
})();
