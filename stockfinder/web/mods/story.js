// "Your story" (v3.0.1): every ticker as one connected thread.
//  - drawer: stage + "on your radar" line, one stage-aware next-step button, and
//    a chronological timeline of everything that happened with the ticker in your data
//  - right-click / Shift+F10 on any ticker → small actions menu
//  - recently viewed tickers in the Ctrl+K palette and the drawer footer
'use strict';
(function(){
  const RECENT_KEY = 'recentTk', RECENT_N = 12, SHOW_N = 8;
  const S = window.SFS = { menu:null, origin:null, opened:0 };
  const TK_RE = /^[A-Z][A-Z0-9.\-]{0,9}$/;

  SF.icons.history = '<path d="M3 12a9 9 0 1 0 2.6-6.4L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l3 2"/>';
  SF.icons.copy = '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>';
  SF.icons.route = '<circle cx="6" cy="19" r="2.5"/><circle cx="18" cy="5" r="2.5"/><path d="M8.5 19H17a3.5 3.5 0 0 0 0-7H7a3.5 3.5 0 0 1 0-7h8.5"/>';

  // ------------------------------------------------------------ helpers ----
  const J = v => JSON.stringify(String(v));
  const day = ts => { const d=new Date(ts); if(isNaN(d)) return '';
    const o={month:'short', day:'numeric'}; if(d.getFullYear()!==new Date().getFullYear()) o.year='numeric';
    return d.toLocaleDateString(undefined, o); };
  const log = (tk, kind, detail='') => rawApi('/api/story/event', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({ticker:tk, kind, detail})}).catch(()=>{});
  S.log = log;

  // ------------------------------------------------------------ recents ----
  function recents(){ const l=store.get(RECENT_KEY, []); return Array.isArray(l) ? l.filter(t=>TK_RE.test(t)) : []; }
  function pushRecent(tk){ const l=recents().filter(t=>t!==tk); l.unshift(tk); store.set(RECENT_KEY, l.slice(0, RECENT_N)); }
  // app.js calls this when the palette opens with an empty query
  SF.paletteEmpty = () => { const l=recents(); if(!l.length) return '';
    return `<div class="sgroup st-rg">${ic('history',12)} Recently viewed</div><div class="st-rrow">${l.map(t=>
      `<div class="sres st-rchip" data-t="${esc(t)}" onmousedown='openTicker(${J(t)})'>${esc(t)}</div>`).join('')}</div>`; };
  document.addEventListener('focusin', e=>{
    if(e.target.id!=='q' || e.target.value.trim()) return;
    const h=SF.paletteEmpty(), box=document.getElementById('sres'); if(!h || !box) return;
    box.innerHTML=h; box.classList.add('open'); try{ sSel=-1; }catch{}
  });

  // ------------------------------------------------------------- stages ----
  const STAGE_KEY = s => (s||'').toLowerCase().replace(/[^a-z]+/g,'-').replace(/^-|-$/g,'');
  function nextStep(tk, s){
    const f=s.facts||{}, st=STAGE_KEY(s.stage), h=f.holding;
    if(f.review_due && window.SFJ) return {label:'Review the trade', icon:'journal', run:()=>SFJ.open(f.review_due,'review')};
    // a holding with no stop of its own: prefill from the plan's stop price when there is one
    const cb=h&&h.cost_basis, planStop=f.plan&&f.plan.stop&&cb&&f.plan.stop<cb ? f.plan.stop : null;   // above cost it isn't a loss stop
    if(h && h.id && !f.own_stop && (!f.default_stop || planStop)){
      const sl = planStop ? Math.round((planStop/cb-1)*1000)/10 : (h.stop_loss_pct??null);
      return {label:'Set a stop', icon:'shield', title: planStop ? `Prefilled from your plan's ${money(planStop)} stop (${sl}% from your cost)` : 'Give this holding its own stop-loss alert',
        run:()=>editRules(h.id, tk, h.take_profit_pct??null, sl, h.trailing_stop_pct??null)}; }
    if(f.plan && window.SFJ) return {label:'Open your plan', icon:'journal', run:()=>SFJ.open(f.plan.id)};
    if(h && window.SFJ) return {label:'Write the thesis', icon:'journal', run:()=>SFJ.plan(tk)};
    if(!f.watched && (!st || st==='spotted')) return {label:'Add to watchlist', icon:'watch', run:()=>watchToggle(tk, true)};
    if(window.SFJ) return {label:'Plan a trade', icon:'journal', run:()=>SFJ.plan(tk)};
    return null;
  }

  // ----------------------------------------------------------- timeline ----
  const KIND = {
    first_seen:['scan','cyan'], rating_up:['trend','pos'], rating_down:['trend','neg flip'], watch_add:['watch','cyan'],
    watch_remove:['watch','dim'], plan:['journal','gold'], bear:['bear','neg'], closed:['flag','violet'], review:['journal','pos'],
    holding_add:['portfolio','pos'], broker_buy:['bank','pos'], buy:['plus','pos'], sell:['upload','neg'],
    shares_change:['sync','violet'], alert:['alerts','amb'], desk:['chat','cyan'], compare:['compare','pink'],
  };
  function rowHtml(e){
    const [icon, tone]=KIND[e.kind]||['flag','dim'], r=e.ref||{};
    const act = r.id && ['plan','bear','closed','review'].includes(e.kind) && window.SFJ ? `SFJ.open(${+r.id}${e.kind==='review'?",'review'":''})`
      : r.thread ? `SFS.openThread(${+r.thread})` : e.kind==='alert' ? `closeDrawer();go('alerts')` : '';
    const rating = r.rating && /^rating_|first_seen/.test(e.kind) ? ` <span class="rating ${ratingClass(r.rating)}">${esc(r.rating)}</span>` : '';
    return `<li class="st-row${act?' click':''}" data-tone="${esc(e.tone||'')}"${act?` tabindex="0" role="button" onclick="${act}" onkeydown="if(event.key==='Enter')this.click()"`:''}>
      <span class="st-ic ${tone}">${ic(icon,13)}</span>
      <span class="st-tx"><span class="st-ti">${esc(e.title)}${rating}</span>${e.detail?`<span class="st-de">${esc(e.detail)}</span>`:''}</span>
      <time class="st-dt" datetime="${esc(e.ts)}" title="${esc(new Date(e.ts).toLocaleString())}">${esc(day(e.ts))}</time></li>`;
  }
  S.openThread = id => { if(window.SFD){ SFD.curId=id; SFD.fresh=false; } store.set('deskThread', id); closeDrawer(); go('desk'); };
  S.more = btn => { const ol=btn.previousElementSibling; ol.classList.add('all'); btn.remove(); };

  function radarLine(s){
    if(!s.first_seen) return 'Not on your radar yet';
    const n=s.days_on_radar||0;
    return `First seen ${esc(day(s.first_seen))} · ${n<1?'on your radar since today':`on your radar ${n} day${n===1?'':'s'}`}`;
  }

  async function render(tk, body){
    let s; try{ s=await rawApi('/api/story/'+encodeURIComponent(tk)); }catch{ s=null; }
    if(STATE.drawerTk!==tk || !body.isConnected) return;
    const head=body.querySelector('.st-head'), tl=body.querySelector('.st-story');
    if(!s){ head && head.remove(); tl && tl.remove(); return; }
    // the Pipeline owns stages and next steps; use its card when there is one so drawer and board agree
    let card=null;
    if(window.SFP){ try{ const b=await api('/api/pipeline'); card=(b.cards||[]).find(c=>c.ticker===tk)||null; }catch{} }
    if(STATE.drawerTk!==tk || !body.isConnected) return;
    if(card){ s.stage=card.stage_label||s.stage; }
    if(head){
      const nx = card&&card.next_action&&card.next_action.label
        ? {label:card.next_action.label, icon:'route', title:card.why||'', run:()=>SFP.act(card.next_action)}
        : nextStep(tk, s);
      S.next=nx;
      // one gold call to action per drawer: the next step outranks "Explain this"
      if(nx) body.querySelectorAll('button.sm.primary:not(.st-next)').forEach(b=>b.classList.remove('primary'));
      head.innerHTML=`${s.stage?`<span class="st-stage" data-s="${esc(STAGE_KEY(s.stage))}">${ic('route',12)} ${esc(s.stage)}</span>`:''}
        <span class="st-radar">${radarLine(s)}</span><span class="spacer"></span>
        ${nx?`<button class="primary sm st-next"${nx.title?` title="${esc(nx.title)}"`:''} onclick="SFS.next&&SFS.next.run()">${ic(nx.icon,13)} ${esc(nx.label)}</button>`:''}`;
    }
    if(tl){
      const ev=s.events||[];
      tl.innerHTML=`<h4>${ic('history',13)} Your story${ev.length?` <span class="st-n">${ev.length} event${ev.length===1?'':'s'}</span>`:''}</h4>`
        + (ev.length ? `<ol class="st-list">${ev.map(rowHtml).join('')}</ol>${ev.length>SHOW_N?`<button class="sm ghost st-more" onclick="SFS.more(this)">Show ${ev.length-SHOW_N} more</button>`:''}`
          : `<div class="mutc st-empty">Nothing yet. Scans, your watchlist, journal, holdings, alerts and desk chats about ${esc(tk)} will show up here.</div>`);
    }
  }
  S.refresh = () => { const b=document.getElementById('drawerBody'); if(STATE.drawerTk && b) render(STATE.drawerTk, b); };

  SF.drawer.push(async (tk, d, body)=>{
    if(!body) return;
    pushRecent(tk);
    if(!body.querySelector('.st-head')){
      const head=document.createElement('div'); head.className='st-head'; head.innerHTML='<span class="loader sm"></span>';
      const ext=body.querySelector('#extBox'); if(ext) ext.before(head); else body.prepend(head);
      const tl=document.createElement('div'); tl.className='st-story';
      const ai=body.querySelector('#aiBox'); if(ai) ai.before(tl); else body.append(tl);
      const others=recents().filter(t=>t!==tk).slice(0,10);
      if(others.length){ const rc=document.createElement('div'); rc.className='st-recents';
        rc.innerHTML=`<span class="mutc">${ic('history',12)} Recently viewed</span>${others.map(t=>`<button class="st-rc" onclick='openTicker(${J(t)})'>${esc(t)}</button>`).join('')}`;
        body.append(rc); }
    }
    await render(tk, body);
  });

  // ------------------------------------------------------ watchlist ops ----
  async function watchToggle(tk, add){
    if(add){
      try{ await post('/api/watchlist/add', {ticker:tk}); }catch(e){ toast('Could not add '+tk+': '+e.message); return; }
      STATE.watched.add(tk); STATE.watchN=STATE.watched.size; updateCounts();
      toast(tk+' added to your watchlist'); S.refresh();
      if(STATE.view==='watch') loadWatch();
    } else await delWatch(tk);
  }
  S.watchToggle = watchToggle;

  // log Compare uses (desk.js loads before this file)
  if(SF.desk && typeof SF.desk.compare==='function' && !SF.desk.compare._st){
    const orig=SF.desk.compare;
    SF.desk.compare = function(list){
      const t=(Array.isArray(list)?list:String(list||'').split(/[,\s]+/)).map(x=>String(x).toUpperCase()).filter(x=>TK_RE.test(x));
      t.forEach(x=>log(x, 'compare', 'with '+t.filter(y=>y!==x).join(', ')));
      return orig.apply(this, arguments);
    };
    SF.desk.compare._st=true;
  }

  // ------------------------------------------------------- context menu ----
  function tkFrom(el){
    if(!el || !el.closest) return null;
    if(el.closest('input,textarea,select,[contenteditable="true"]')) return null;
    const ok = t => { t=String(t||'').trim().toUpperCase().replace(/^\$/,''); return TK_RE.test(t) ? t : null; };
    const oc=el.closest('[onclick*="openTicker("]');
    if(oc){ const m=/openTicker\(("[^"]+")/.exec(oc.getAttribute('onclick')||''); if(m){ try{ const t=ok(JSON.parse(m[1])); if(t) return t; }catch{} } }
    const dt=el.closest('[data-tk]'); if(dt && ok(dt.dataset.tk)) return ok(dt.dataset.tk);
    const cell=el.closest('.tm-cell'); if(cell){ const map=cell.closest('.tmap'); const it=map&&map._vis&&map._vis[+cell.dataset.i]; if(it&&it.ticker) return ok(it.ticker); }
    const sr=el.closest('.sres[data-t]'); if(sr) return ok(sr.dataset.t);
    const k=el.closest('.tk'); if(k) return ok(k.textContent);
    return null;
  }
  function items(tk){
    const watched=STATE.watched.has(tk), other=tk==='SPY'?'QQQ':'SPY';
    return [
      ['open','search','Open', ()=>openTicker(tk)],
      watched ? ['unwatch','watch','Remove from watchlist', ()=>watchToggle(tk,false)] : ['watch','watch','Add to watchlist', ()=>watchToggle(tk,true)],
      window.SFJ && ['plan','journal','Plan a trade', ()=>SFJ.plan(tk)],
      SF.desk && SF.desk.compare && ['cmp','compare',`Compare with ${other}`, ()=>SF.desk.compare([tk, other])],
      window.SFD && SFD.askAbout && ['ask','chat','Ask the desk', ()=>{ closeDrawer(); SFD.askAbout(tk); }],
      ['copy','copy','Copy ticker', ()=>copy(tk)],
    ].filter(Boolean);
  }
  async function copy(tk){
    try{ await navigator.clipboard.writeText(tk); }
    catch{ const ta=document.createElement('textarea'); ta.value=tk; ta.style.cssText='position:fixed;opacity:0'; document.body.append(ta); ta.select();
      try{ document.execCommand('copy'); }catch{} ta.remove(); }
    toast(tk+' copied');
  }
  function closeMenu(restore){
    const m=S.menu; if(!m) return; S.menu=null; m.remove();
    if(restore && S.origin && S.origin.isConnected) try{ S.origin.focus({preventScroll:true}); }catch{}
    S.origin=null;
  }
  S.closeMenu = closeMenu;
  function openMenu(tk, x, y, origin){
    closeMenu(false);
    const list=items(tk);
    const m=document.createElement('div'); m.className='st-menu'; m.setAttribute('role','menu'); m.setAttribute('aria-label', tk+' actions');
    m.innerHTML=`<div class="st-mh">${esc(tk)}${STATE.held.has(tk)?' <span class="bdg held">held</span>':''}${STATE.watched.has(tk)?' <span class="bdg watch">watch</span>':''}</div>`
      + list.map(([k,i,l])=>`<button role="menuitem" tabindex="-1" data-k="${k}">${ic(i,14)}<span>${esc(l)}</span></button>`).join('');
    document.body.append(m);
    const W=innerWidth, H=innerHeight, r=m.getBoundingClientRect();
    m.style.left=Math.max(8, Math.min(x, W-r.width-8))+'px';
    m.style.top=Math.max(8, Math.min((y+r.height>H-8) ? y-r.height : y, H-r.height-8))+'px';
    m.addEventListener('click', e=>{ const b=e.target.closest('button[data-k]'); if(!b) return;
      const it=list.find(x=>x[0]===b.dataset.k); closeMenu(false); it && it[3](); });
    m.addEventListener('contextmenu', e=>e.preventDefault());
    S.menu=m; S.origin=origin||null; S.opened=Date.now();
    m.querySelector('button')?.focus({preventScroll:true});
  }
  S.openMenu = openMenu;
  document.addEventListener('contextmenu', e=>{
    if(e.shiftKey) return;                              // Shift+right-click keeps the browser menu
    if(Date.now()-S.opened<80) { e.preventDefault(); return; }   // keyboard path already opened it
    const tk=tkFrom(e.target); if(!tk){ closeMenu(false); return; }
    if(String(getSelection&&getSelection()).trim()) return;    // let people copy selected text
    e.preventDefault();
    let x=e.clientX, y=e.clientY;
    if(!x && !y){ const r=e.target.getBoundingClientRect(); x=r.left; y=r.bottom+4; }
    openMenu(tk, x, y, e.target.closest('[tabindex],a,button') || null);
  });
  window.addEventListener('keydown', e=>{
    const m=S.menu;
    if(m){
      const bs=[...m.querySelectorAll('button[data-k]')], i=bs.indexOf(document.activeElement);
      if(e.key==='Escape'){ e.preventDefault(); e.stopPropagation(); closeMenu(true); return; }
      if(e.key==='ArrowDown'||e.key==='ArrowUp'){ e.preventDefault(); e.stopPropagation();
        const n=bs.length, j=e.key==='ArrowDown' ? (i+1)%n : (i-1+n)%n; bs[j].focus(); return; }
      if(e.key==='Home'||e.key==='End'){ e.preventDefault(); bs[e.key==='Home'?0:bs.length-1].focus(); return; }
      if(e.key==='Tab'){ closeMenu(true); e.preventDefault(); return; }
      if(e.key.length===1 && /\w/.test(e.key)){   // first-letter jump, menu convention
        const k=e.key.toLowerCase(), hit=bs.find((b,j)=>j>i && b.textContent.trim().toLowerCase().startsWith(k)) || bs.find(b=>b.textContent.trim().toLowerCase().startsWith(k));
        if(hit){ e.preventDefault(); e.stopPropagation(); hit.focus(); } else { e.stopPropagation(); }
        return;
      }
      return;
    }
    if((e.shiftKey && e.key==='F10') || e.key==='ContextMenu'){
      const el=document.activeElement, tk=tkFrom(el); if(!tk) return;
      e.preventDefault(); const r=el.getBoundingClientRect(); openMenu(tk, r.left, r.bottom+4, el);
    }
  }, true);
  document.addEventListener('mousedown', e=>{ if(S.menu && !S.menu.contains(e.target)) closeMenu(false); }, true);
  window.addEventListener('resize', ()=>closeMenu(false));
  document.addEventListener('scroll', e=>{ if(S.menu && !S.menu.contains(e.target)) closeMenu(false); }, true);
  window.addEventListener('blur', ()=>closeMenu(false));

  SF.cmds.push({label:'Copy the open ticker', icon:'copy', hint:'action', run:()=>{ if(STATE.drawerTk) copy(STATE.drawerTk); else toast('Open a ticker first'); }});

  // --------------------------------------------------------------- styles ---
  SF.css(`
.st-head{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:10px 0 2px;padding:8px 10px 8px 12px;border:1px solid var(--line);border-radius:var(--r-in,8px);background:var(--s2)}
.st-head:has(> .loader:only-child){border-color:transparent;background:transparent;padding:4px 0}
.st-radar{color:var(--mut);font-size:12.5px;font-variant-numeric:tabular-nums}
.st-stage{--c:var(--cyan);display:inline-flex;align-items:center;gap:5px;font-size:11.5px;font-weight:650;padding:3px 9px;border-radius:20px;
  color:var(--c);border:1px solid color-mix(in srgb,var(--c) 45%,transparent);background:color-mix(in srgb,var(--c) 12%,transparent)}
.st-stage[data-s=spotted]{--c:var(--cyan)} .st-stage[data-s=researching]{--c:var(--violet)} .st-stage[data-s=planned]{--c:var(--gold)}
.st-stage[data-s=holding]{--c:var(--jade)} .st-stage[data-s=review-due]{--c:var(--orange)} .st-stage[data-s=done]{--c:var(--mut)}
.st-next{white-space:nowrap}
.st-story h4 .ico{vertical-align:-2px;margin-right:2px;color:var(--cyan)}
.st-n{font-weight:500;color:var(--dim);text-transform:none;letter-spacing:0;margin-left:4px}
.st-list{list-style:none;margin:0;padding:0 0 0 2px;position:relative}
.st-list::before{content:"";position:absolute;left:12px;top:10px;bottom:10px;width:1px;background:var(--line2)}
.st-list:not(.all) .st-row:nth-child(n+${SHOW_N+1}){display:none}
.st-row{position:relative;display:grid;grid-template-columns:22px minmax(0,1fr) auto;gap:10px;align-items:start;padding:5px 6px 5px 0;border-radius:var(--r-in,8px)}
.st-row.click{cursor:pointer}
.st-row.click:hover{background:var(--s3)}
.st-row:focus-visible{outline:2px solid var(--cyan);outline-offset:-2px}
.st-ic{--c:var(--mut);position:relative;z-index:1;display:grid;place-items:center;width:22px;height:22px;border-radius:50%;color:var(--c);
  background:var(--s1);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--c) 55%,transparent),0 0 0 3px var(--s1)}
.st-ic.cyan{--c:var(--cyan)} .st-ic.pos{--c:var(--gain)} .st-ic.neg{--c:var(--loss)} .st-ic.gold{--c:var(--gold)} .st-ic.amb{--c:var(--warn)}
.st-ic.violet{--c:var(--violet)} .st-ic.pink{--c:var(--pink)} .st-ic.dim{--c:var(--dim)}
.st-ic.flip .ico{transform:scaleY(-1)}
.st-tx{display:flex;flex-direction:column;min-width:0;padding-top:2px}
.st-ti{font-size:13px;line-height:1.35}
.st-ti .rating{margin-left:4px;vertical-align:1px;font-size:10.5px;padding:2px 7px}
.st-row[data-tone=pos] .st-ti{color:var(--txt)}
.st-de{font-size:12px;color:var(--mut);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.st-dt{font-size:11.5px;color:var(--dim);padding-top:3px;white-space:nowrap;font-variant-numeric:tabular-nums}
.st-more{margin:4px 0 0 30px}
.st-empty{font-size:12.5px;padding:2px 0 4px}
.st-recents{display:flex;align-items:center;flex-wrap:wrap;gap:6px;margin-top:22px;padding-top:12px;border-top:1px solid var(--line);font-size:12px}
.st-recents .mutc{display:inline-flex;align-items:center;gap:5px;margin-right:4px}
.st-rc{font:600 12px/1 var(--f-display,inherit);letter-spacing:.02em;padding:5px 9px;border-radius:20px;background:var(--s2);border:1px solid var(--line);color:var(--txt);cursor:pointer}
.st-rc:hover{border-color:var(--cyan-b);color:var(--info-txt);background:var(--cyan-t)}
.st-rg{border-top:0;display:flex;align-items:center;gap:6px}
.st-rrow{display:flex;flex-wrap:wrap;gap:6px;padding:6px 12px 10px}
.sres.st-rchip{display:inline-flex;padding:5px 10px;border-radius:20px;background:var(--s2);border:1px solid var(--line);font:600 12.5px/1 var(--f-display,inherit);letter-spacing:.02em}
.sres.st-rchip:hover,.sres.st-rchip.sel{background:var(--cyan-t);border-color:var(--cyan-b);color:var(--info-txt)}
.st-menu{position:fixed;z-index:120;min-width:210px;padding:5px;background:var(--s1);border:1px solid var(--line2);border-radius:12px;
  box-shadow:0 18px 50px rgba(4,2,12,.65),inset 0 2px 0 var(--cyan);animation:stIn .12s ease-out}
.st-mh{display:flex;align-items:center;gap:6px;padding:6px 10px 7px;font:700 14px/1 var(--f-display,inherit);letter-spacing:.02em;border-bottom:1px solid var(--line);margin-bottom:4px}
.st-menu button{display:flex;align-items:center;gap:9px;width:100%;padding:7px 10px;border:0;background:transparent;color:var(--txt);font-size:13px;text-align:left;border-radius:7px;cursor:pointer}
.st-menu button .ico{color:var(--mut)}
.st-menu button:hover,.st-menu button:focus-visible,.st-menu button:focus{background:var(--s3);outline:none}
.st-menu button:hover .ico,.st-menu button:focus .ico{color:var(--cyan)}
.toast .toast-act{margin-left:12px;padding:3px 10px;font-weight:650;color:var(--gold);border-color:var(--warn-b);background:var(--gold-t)}
@keyframes stIn{from{opacity:0;transform:translateY(-3px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){.st-menu{animation:none}}
`);
})();
