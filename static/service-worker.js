/* Kaivor service worker — FP149 fast/offline + Web Push.
 *
 * Caching policy (conservative on purpose):
 * - App shell (manifest, icons): cache-first.
 * - Page navigations: network-first, last good page kept so the app
 *   opens offline with the last rendered news/brief (FP093 behaviour,
 *   kept). The homepage HTML contains public news + brief card only;
 *   personal Hub data is fetched by JS from PIN-gated APIs and is
 *   NEVER cached here.
 * - Public read APIs (football scores, ticker): stale-while-
 *   revalidate so tab switches feel instant.
 * - Everything else under /api/ (PIN-gated/personal: sleep, RAMS,
 *   receipts, memories, alerts, shopping, parcels, prompts, gigs,
 *   Todoist, saved, relevance profile, daily brief, widget feed,
 *   tools, quotes, deal keywords, system health, selling tracker,
 *   investing watchlist/scorecards/holdings):
 *   network only, never stored.
 * - FP163 offline reading is the one deliberate exception, and it
 *   is NOT this worker: articles Richie explicitly taps "Save
 *   offline" on are stored by the page in IndexedDB on his phone,
 *   with a clear-all button. This worker still caches no personal
 *   API responses.
 *
 * Push (FP149): payloads are empty by design. On push we fetch the
 * newest alert from the PIN-gated /api/alerts with the session
 * cookie and show it; if that fails (locked session), a generic
 * "open Kaivor" notification is shown instead.
 */
const VERSION = 'fp182f-v1';
const SHELL_CACHE = 'kaivor-shell-' + VERSION;
const PAGE_CACHE = 'kaivor-pages-' + VERSION;
const API_CACHE = 'kaivor-api-' + VERSION;
const KEEP = [SHELL_CACHE, PAGE_CACHE, API_CACHE];
const SHELL = [
  '/manifest.webmanifest',
  '/icons/kaivor-news-192-v4.png',
  '/icons/kaivor-news-512-v4.png'
];
const SWR_PATHS = ['/api/football/scores', '/api/ticker'];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(SHELL_CACHE)
      .then(cache => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(
        keys.filter(key => KEEP.indexOf(key) === -1)
            .map(key => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', event => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (SWR_PATHS.indexOf(url.pathname) !== -1) {
    event.respondWith(
      caches.open(API_CACHE).then(cache =>
        cache.match(request).then(cached => {
          const network = fetch(request).then(response => {
            if (response.ok) cache.put(request, response.clone());
            return response;
          }).catch(() => cached);
          return cached || network;
        })
      )
    );
    return;
  }

  if (url.pathname.startsWith('/api/')) return; // personal: network only

  if (request.mode === 'navigate') {
    // FP172: shared clean links (/share, /read, /?read=…) are
    // Richie's browsing — never store them in the page cache.
    const isSharedLink = url.pathname === '/share' ||
      url.pathname === '/read' || url.searchParams.has('read') ||
      url.pathname === '/investing'; // FP179: personal section
    event.respondWith(
      fetch(request).then(response => {
        if (response.ok && !isSharedLink) {
          const copy = response.clone();
          caches.open(PAGE_CACHE).then(cache => cache.put(request, copy));
        }
        return response;
      }).catch(() =>
        caches.open(PAGE_CACHE)
          .then(cache => cache.match(request).then(hit => hit || cache.match('/')))
      )
    );
    return;
  }

  if (SHELL.indexOf(url.pathname) !== -1) {
    event.respondWith(
      caches.open(SHELL_CACHE).then(cache =>
        cache.match(request).then(hit => hit || fetch(request)))
    );
    return;
  }

  event.respondWith(fetch(request).catch(() => caches.match(request)));
});

self.addEventListener('push', event => {
  event.waitUntil((async () => {
    let title = 'Kaivor';
    let body = 'Something new is waiting in Kaivor.';
    let target = '/?view=hub';
    let tag = 'kaivor-alert';
    try {
      const response = await fetch('/api/alerts', {credentials: 'same-origin'});
      if (response.ok) {
        const data = await response.json();
        const alert = data && data.alerts && data.alerts[0];
        if (alert) {
          title = alert.title || title;
          body = alert.body || body;
          target = alert.url || target;
          tag = 'kaivor-alert-' + (alert.id || alert.type || 'x');
        }
      }
    } catch (error) { /* generic notification below still shows */ }
    await self.registration.showNotification(title, {
      body: body,
      icon: '/icons/kaivor-news-192-v4.png',
      badge: '/icons/kaivor-news-192-v4.png',
      tag: tag,
      data: {url: target}
    });
  })());
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || '/?view=hub';
  event.waitUntil(
    self.clients.matchAll({type: 'window', includeUncontrolled: true})
      .then(clients => {
        for (const client of clients) {
          if ('focus' in client) {
            client.navigate(target).catch(() => {});
            return client.focus();
          }
        }
        return self.clients.openWindow(target);
      })
  );
});
