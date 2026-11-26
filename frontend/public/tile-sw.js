// A service worker that keeps the map tiles you've looked at, so going back
// to a place doesn't download them again.
//
// It follows the OpenStreetMap tile usage policy
// (https://operations.osmfoundation.org/policies/tiles/):
//   - It only ever stores tiles the map asked for while you were looking at
//     them. Nothing is downloaded ahead of time (no prefetching, no "offline
//     areas"), which the policy forbids.
//   - It honours the caching headers the tile server sends. Today those say:
//       Cache-Control: max-age≈1 day, stale-while-revalidate=7 days,
//                      stale-if-error=7 days
//     so a tile is served from here with no request for about a day; for the
//     next 7 days it's shown straight away and quietly refreshed in the
//     background; after that it's fetched again. If a tile ever came without
//     readable headers, it's kept for 7 days, the policy's minimum.
//   - It never sends "no-cache" headers or bypasses caches. Refreshes go
//     through the browser's normal cache, which re-checks the tile with the
//     server the usual way (If-None-Match / If-Modified-Since).
//   - Nothing is kept longer than 30 days, and at most MAX_TILES tiles are
//     kept (the least recently fetched go first), to bound disk use.
// The page's address is sent as the Referer as normal, which the policy needs.

const TILE_ORIGIN = "https://tile.openstreetmap.org";
const CACHE_NAME = "osm-tiles-v1";
const DAY = 24 * 60 * 60 * 1000;
const KEEP_AT_MOST = 30 * DAY;   // delete anything older than this
const FALLBACK_FRESH = 7 * DAY;  // when the server's headers can't be read
const MAX_TILES = 3000;          // roughly 50-60 MB of tiles
const FETCHED_AT = "x-tile-fetched-at"; // our own note of when a tile arrived

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => {
  event.waitUntil(Promise.all([self.clients.claim(), tidyUp()]));
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET" || !event.request.url.startsWith(TILE_ORIGIN + "/")) return;
  event.respondWith(serveTile(event));
});

async function serveTile(event) {
  const request = event.request;
  const cache = await caches.open(CACHE_NAME);
  const cached = await cache.match(request);
  if (!cached) return fetchAndStore(request, cache);

  const age = Date.now() - Number(cached.headers.get(FETCHED_AT) || 0);
  const rules = cacheRules(cached.headers);

  if (age >= KEEP_AT_MOST) return fetchAndStore(request, cache);
  if (age < rules.fresh) return cached;                     // fresh: no request at all
  if (age < rules.fresh + rules.staleWhileRevalidate) {     // show now, refresh quietly
    event.waitUntil(fetchAndStore(request, cache).catch(() => {}));
    return cached;
  }
  try {
    return await fetchAndStore(request, cache);             // too old: fetch first
  } catch (err) {
    if (age < rules.fresh + rules.staleIfError) return cached; // server unreachable
    throw err;
  }
}

// Fetches a tile the normal way and, if it's good, keeps a copy.
async function fetchAndStore(request, cache) {
  const response = await fetch(request);
  if (response.ok && response.type === "cors") {
    const headers = new Headers(response.headers);
    headers.set(FETCHED_AT, String(Date.now()));
    const copy = new Response(await response.clone().blob(), { status: response.status, headers });
    await cache.put(request, copy);
    if (Math.random() < 0.02) tidyUp(); // now and then, not on every tile
  }
  return response;
}

// How long a tile may be used, from the server's own headers.
function cacheRules(headers) {
  const rules = { fresh: FALLBACK_FRESH, staleWhileRevalidate: 0, staleIfError: 0 };
  const control = headers.get("cache-control") || "";
  const seconds = (name) => {
    const match = control.match(new RegExp(`(?:^|,)\\s*${name}=(\\d+)`, "i"));
    return match ? Number(match[1]) * 1000 : null;
  };
  if (/(?:^|,)\s*(no-store|no-cache)/i.test(control)) return { ...rules, fresh: 0 };
  const maxAge = seconds("max-age");
  if (maxAge !== null) {
    rules.fresh = maxAge;
  } else if (headers.get("expires")) {
    const fetchedAt = Number(headers.get(FETCHED_AT) || Date.now());
    rules.fresh = Math.max(0, Date.parse(headers.get("expires")) - fetchedAt) || 0;
  }
  rules.staleWhileRevalidate = seconds("stale-while-revalidate") || 0;
  rules.staleIfError = seconds("stale-if-error") || 0;
  return rules;
}

// Deletes tiles older than 30 days, then the oldest ones beyond MAX_TILES.
async function tidyUp() {
  const cache = await caches.open(CACHE_NAME);
  const entries = [];
  for (const request of await cache.keys()) {
    const response = await cache.match(request);
    entries.push({ request, fetchedAt: Number(response?.headers.get(FETCHED_AT) || 0) });
  }
  const now = Date.now();
  entries.sort((a, b) => a.fetchedAt - b.fetchedAt);
  const extra = Math.max(0, entries.length - MAX_TILES);
  await Promise.all(entries
    .filter((entry, i) => i < extra || now - entry.fetchedAt >= KEEP_AT_MOST)
    .map((entry) => cache.delete(entry.request)));
}
