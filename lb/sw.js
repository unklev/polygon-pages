// Лидерборд Полигона без интернета: страница лидерборда и шрифты берутся из кэша, если сети нет.
// Данные турнира и неотправленные изменения хранит сама страница (localStorage), сюда они не попадают.
const C = 'polygon-lb-v2';
self.addEventListener('install', e => {
  self.skipWaiting();
  e.waitUntil(caches.open(C).then(c => Promise.all(['/lb/', '/lb/help/'].map(u => c.add(u).catch(() => {})))));
});
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith('polygon-lb-') && k !== C).map(k => caches.delete(k)))).then(() => self.clients.claim())
));
// слабая связь в зале: если страница не пришла за 6 секунд, открываем сохранённую копию
const within = (p, ms) => new Promise((ok, no) => { const t = setTimeout(() => no(new Error('slow')), ms); p.then(r => { clearTimeout(t); ok(r); }, x => { clearTimeout(t); no(x); }); });
self.addEventListener('fetch', e => {
  const req = e.request, u = new URL(req.url);
  if (req.method !== 'GET') return;
  // шрифты Google (Oswald, PT Serif): из кэша, обновляем в фоне
  if (/^fonts\.(googleapis|gstatic)\.com$/.test(u.hostname)) {
    e.respondWith(caches.open(C).then(c => c.match(req).then(hit => {
      const net = fetch(req).then(x => { if (x.ok || x.type === 'opaque') c.put(req, x.clone()); return x; }).catch(() => hit);
      return hit || net;
    })));
    return;
  }
  if (u.origin !== location.origin) return;
  // страницы /lb/…: сначала сеть, без сети или при очень медленной — сохранённая копия
  if (req.mode === 'navigate' && u.pathname.startsWith('/lb/')) {
    const key = u.pathname.endsWith('/') ? u.pathname : u.pathname + '/';
    const net = fetch(req).then(r => {
      if (r.ok) { const cp = r.clone(); caches.open(C).then(c => c.put(key, cp)); }
      return r;
    });
    e.respondWith(within(net, 6000).catch(() => caches.match(key).then(r => r || caches.match('/lb/')).then(r => r || net)));
    return;
  }
  // шрифты и картинки сайта: из кэша, иначе из сети с сохранением
  if (/\.(woff2?|ttf|otf|svg|png|jpe?g|webp)$/i.test(u.pathname) && !u.pathname.startsWith('/lb-data/')) {
    e.respondWith(caches.match(req).then(r => r || fetch(req).then(x => {
      if (x.ok) { const cp = x.clone(); caches.open(C).then(c => c.put(req, cp)); }
      return x;
    })));
  }
});
