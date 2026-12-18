// StockFinder plugin registry (v2.5). Loaded BEFORE the feature modules in
// /static/mods/*.js and before app.js. Each module registers what it adds;
// app.js wires it in. Modules may use any app.js global (api, post, $, esc,
// ic, T, Q, money, pct, toast, openTicker, go, V, loading, sparkline, …) at
// call time — never at load time, because app.js loads after them.
'use strict';
const SF = {
  // New pages: SF.views.myview = {icon, label, section:'Yours'|'Intel'|'Overview'|'System',
  //   after:'portfolio' (nav id to insert after) or before:'portfolio', title, sub, render: async () => {...}, live: true}
  views: {},
  // Run after a built-in page renders: SF.after.dashboard.push(async viewEl => {...})
  after: {},
  // Ticker drawer additions: SF.drawer.push(async (tk, data, bodyEl) => {...})
  drawer: [],
  // Extra badges next to tickers in lists: SF.badges.push(row => '<span class="bdg …">…</span>')
  badges: [],
  // Command palette: SF.cmds.push({label, icon, hint:'action', run: () => {...}})
  cmds: [],
  // Prefetch URLs warmed at idle after launch
  prefetch: [],
  // Learning hub content (same shape as learn.js): SF.terms.push({id, term, cat, short, body, why, watch, where, related})
  terms: [], guides: [], learnCats: [],   // learnCats entries: [id, 'Label', 'icon']
  // Alert kinds for the Alerts page: SF.alertKinds.rebalance = {icon:'target', tone:'amb', label:'Rebalance'}
  alertKinds: {},
  // Extra icons (24px stroke paths, same format as ICONS in app.js), merged before the nav is drawn
  icons: {},
  css(text){ const s=document.createElement('style'); s.textContent=text; document.head.appendChild(s); },
};
window.SF = SF;
