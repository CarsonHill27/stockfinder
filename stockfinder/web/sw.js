// Minimal service worker: makes StockFinder installable as an app from Edge/Chrome,
// and shows a friendly page if the window is opened while the server is stopped.
const SHELL = 'sf-shell-v2';
self.addEventListener('install', e => {
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(['/static/icons/icon-192.png'])));
  self.skipWaiting();
});
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  if (req.mode === 'navigate') {
    e.respondWith(fetch(req).catch(() => new Response(
      `<!doctype html><meta charset=utf-8><title>StockFinder</title>
       <body style="background:#0b0e14;color:#e6edf3;font:15px Segoe UI,sans-serif;display:grid;place-items:center;height:100vh;margin:0">
       <div style="text-align:center"><img src="/static/icons/icon-192.png" width=72><h2>StockFinder isn't running</h2>
       <p style="color:#8b97a7">Start it from the Start menu or your pinned taskbar icon, then refresh.</p></div>`,
      {headers: {'Content-Type': 'text/html'}})));
  }
});
