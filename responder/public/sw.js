// GoldenPath offline support (registered by main.tsx in production builds only).
// - The app shell and its hashed assets: the page opens with no signal.
// - Map tiles already seen: cached, capped at MAX_TILES.
// - The last hospital list and weather: served when offline, marked with x-gp-offline so the page says so.
// - Not cached: routes and traffic. Old traffic shown as current would mislead a crew; offline the page says "no route".
const VERSION = 'gp-v1'
const SHELL = `${VERSION}-shell`
const TILES = `${VERSION}-tiles`
const DATA = `${VERSION}-data`
const MAX_TILES = 3000
const TILE_HOST = 'tiles.openfreemap.org'
const LAST = { '/v1/hospitals': '/__last/hospitals', '/api/weather/current': '/__last/weather', '/api/weather/forecast': '/__last/forecast' }

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.add('/')))
  self.skipWaiting()
})

self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => !k.startsWith(VERSION)).map((k) => caches.delete(k)))))
  self.clients.claim()
})

async function trim(cache, max) {
  const keys = await cache.keys()
  for (const k of keys.slice(0, Math.max(0, keys.length - max))) await cache.delete(k) // oldest first
}

async function cacheFirst(req, name, max) {
  const cache = await caches.open(name)
  const hit = await cache.match(req)
  if (hit) return hit
  const res = await fetch(req)
  if (res.ok) {
    await cache.put(req, res.clone())
    if (max) trim(cache, max)
  }
  return res
}

/** Network first; keep the newest answer under one key (positions differ), serve it marked offline when the network fails. */
async function lastKnown(req, key) {
  const cache = await caches.open(DATA)
  try {
    const res = await fetch(req)
    if (res.ok) await cache.put(key, res.clone())
    return res
  } catch (err) {
    const hit = await cache.match(key)
    if (!hit) throw err
    const headers = new Headers(hit.headers)
    headers.set('x-gp-offline', '1')
    return new Response(hit.body, { status: 200, headers })
  }
}

self.addEventListener('fetch', (e) => {
  const req = e.request
  if (req.method !== 'GET') return
  const url = new URL(req.url)
  if (req.mode === 'navigate') {
    e.respondWith(fetch(req).catch(async () => (await caches.match('/')) ?? Response.error()))
    return
  }
  if (url.origin === self.location.origin && url.pathname.startsWith('/assets/')) {
    e.respondWith(cacheFirst(req, SHELL)) // file names change with content: safe to keep
    return
  }
  if (url.hostname === TILE_HOST) {
    e.respondWith(cacheFirst(req, TILES, MAX_TILES))
    return
  }
  const key = LAST[url.pathname]
  if (key) e.respondWith(lastKnown(req, key))
})
