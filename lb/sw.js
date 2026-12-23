// Лидерборд Полигона без интернета: страница лидерборда и шрифты берутся из кэша, если сети нет.
// Данные турнира и неотправленные изменения хранит сама страница (localStorage), сюда они не попадают.
const C = 'polygon-lb-v1';
self.addEventListener('install', e => {
  self.skipWaiting();
  e.waitUntil(caches.open(C).then(c => c.addAll(['/lb/', '/lb/help/'])).catch(() => {}));
});
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith('polygon-lb-') && k !== C).map(k => caches.delete(k)))).then(() => self.clients.claim())
));
self.addEventListener('fetch', e => {
  const req = e.request, u = new URL(req.url);
  if (req.method !== 'GET' || u.origin !== location.origin) return;
  // страницы /lb/…: сначала сеть, без сети — сохранённая копия
  if (req.mode === 'navigate' && u.pathname.startsWith('/lb/')) {
    const key = u.pathname.endsWith('/') ? u.pathname : u.pathname + '/';
    e.respondWith(fetch(req).then(r => {
      if (r.ok) { const cp = r.clone(); caches.open(C).then(c => c.put(key, cp)); }
      return r;
    }).catch(() => caches.match(key).then(r => r || caches.match('/lb/'))));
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
