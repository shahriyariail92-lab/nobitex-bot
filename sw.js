// sw.js — Technicalist Pro Service Worker (Phase 2D-1)
const STATIC_CACHE = 'techpro-static-v1';
const API_CACHE = 'techpro-api-v1';

const STATIC_ASSETS = ['/', '/index.html', '/app.js', '/style.css', '/chart.umd.min.js', '/manifest.json'];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(STATIC_CACHE).then(cache =>
      Promise.all(STATIC_ASSETS.map(url =>
        fetch(url).then(resp => resp && resp.ok ? cache.put(url, resp) : null).catch(() => null)
      ))
    )
  );
  self.skipWaiting();
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys().then(keys => Promise.all(
      keys.filter(k => k !== STATIC_CACHE && k !== API_CACHE).map(k => caches.delete(k))
    )).then(() => self.clients.claim())
  );
});

const API_PREFIXES = [
  '/status', '/dashboard', '/wallet', '/signals', '/analytics', '/journal',
  '/alerts', '/risk_', '/correlation', '/market_', '/psychology', '/emotions',
  '/learn', '/grid', '/arb_bot', '/scan_'
];

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Navigation: network-first, fallback to cached index
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req).catch(() =>
        caches.match('/index.html').then(c => c || caches.match('/'))
      )
    );
    return;
  }

  // API: network-first, cache-fallback
  const isApi = API_PREFIXES.some(p => url.pathname.startsWith(p));
  if (isApi) {
    event.respondWith(
      fetch(req).then(resp => {
        if (resp && resp.status === 200) {
          const clone = resp.clone();
          caches.open(API_CACHE).then(cache => cache.put(req, clone));
        }
        return resp;
      }).catch(() =>
        caches.match(req).then(cached =>
          cached || new Response('{"offline":true,"cached":false}', {
            status: 200,
            headers: { 'Content-Type': 'application/json', 'X-SW-Offline': '1' }
          })
        )
      )
    );
    return;
  }

  // Static: cache-first
  event.respondWith(
    caches.match(req).then(cached => {
      if (cached) return cached;
      return fetch(req).then(resp => {
        if (resp && resp.status === 200 && resp.type === 'basic') {
          const clone = resp.clone();
          caches.open(STATIC_CACHE).then(cache => cache.put(req, clone));
        }
        return resp;
      }).catch(() => cached || new Response('Offline', { status: 503 }));
    })
  );
});
