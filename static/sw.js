// Sube el número al cambiar la lista: al activarse, el service worker borra la caché anterior
// (si no, cada versión vieja de cada fichero se queda guardada en el navegador).
const CACHE_NAME = 'dabot-pwa-v11';
const STATIC_ASSETS = [
  '/',
  '/static/css/style.css?v=7.6',
  '/static/css/dabot.css?v=1',
  '/static/css/dashboard.css?v=2',
  '/static/css/landing.css?v=2',
  '/static/img/dabot-128.webp',
  '/static/img/favicon.svg',
  '/static/js/i18n.js?v=5.7',
  '/static/js/cookies.js?v=2',
  '/static/js/dashboard/core.js?v=9.2',
  '/static/js/dashboard/moderation.js?v=9.1',
  '/static/js/dashboard/tickets.js?v=9.1',
  '/static/js/dashboard/discord.js?v=9.1',
  '/static/js/dashboard/admin.js?v=9.1',
  '/static/js/dashboard/music.js?v=9.3',
  '/static/js/dashboard/economy.js?v=9.1'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return cache.addAll(STATIC_ASSETS).catch(err => console.warn('PWA Precache partial fail', err));
    }).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => {
      return Promise.all(
        keys.map((key) => {
          if (key !== CACHE_NAME) {
            return caches.delete(key);
          }
        })
      );
    }).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  // 1. Skip non-GET requests
  if (event.request.method !== 'GET') {
    return;
  }

  const url = new URL(event.request.url);

  // 2. ONLY handle same-origin requests.
  // Cross-origin assets (e.g., Discord CDN avatars/icons, external fonts, cloudflare)
  // MUST NOT be intercepted by the Service Worker, allowing the browser to fetch them
  // natively via the image/network pipeline with full CORS/cache support.
  if (url.origin !== self.location.origin) {
    return;
  }

  // 3. Skip backend API, auth, OAuth, websockets, and widget endpoints
  if (
    url.pathname.startsWith('/api/') ||
    url.pathname.startsWith('/login') ||
    url.pathname.startsWith('/logout') ||
    url.pathname.startsWith('/oauth') ||
    url.pathname.startsWith('/widget') ||
    url.pathname.startsWith('/ws')
  ) {
    return;
  }

  // 4. Network-first with cache fallback for HTML pages / navigation
  if (event.request.mode === 'navigate' || event.request.headers.get('accept')?.includes('text/html')) {
    event.respondWith(
      fetch(event.request)
        .catch(async () => {
          const cached = await caches.match(event.request);
          if (cached) return cached;
          return caches.match('/');
        })
    );
    return;
  }

  // 5. Stale-while-revalidate only for local static assets (/static/...)
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      caches.match(event.request).then((cachedResponse) => {
        const fetchPromise = fetch(event.request)
          .then((networkResponse) => {
            if (networkResponse && networkResponse.status === 200 && networkResponse.type === 'basic') {
              const responseToCache = networkResponse.clone();
              caches.open(CACHE_NAME).then((cache) => {
                cache.put(event.request, responseToCache);
              });
            }
            return networkResponse;
          })
          .catch(() => cachedResponse);

        return cachedResponse || fetchPromise;
      })
    );
  }
});

// Push notification handling
self.addEventListener('push', (event) => {
  let data = { title: 'Dabot', body: 'Nueva actualización en Dabot.', icon: '/static/img/icon-192x192.png' };
  if (event.data) {
    try {
      data = event.data.json();
    } catch (e) {
      data.body = event.data.text();
    }
  }
  const options = {
    body: data.body,
    icon: data.icon || '/static/img/icon-192x192.png',
    badge: '/static/img/favicon.svg',
    vibrate: [100, 50, 100],
    data: { url: data.url || '/cuenta' }
  };
  event.waitUntil(self.registration.showNotification(data.title || 'Dabot', options));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl = event.notification.data?.url || '/';
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        if (client.url.includes(self.location.origin) && 'focus' in client) {
          client.navigate(targetUrl);
          return client.focus();
        }
      }
      if (clients.openWindow) {
        return clients.openWindow(targetUrl);
      }
    })
  );
});
