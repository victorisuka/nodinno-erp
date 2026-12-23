/*
 * Ouvre l'application sans réseau (point de vente, section 9). Ne garde que les fichiers de
 * l'application : jamais une réponse de l'API, ni rien d'un client.
 */
const CACHE = 'nodinno-app'
const SHELL = '/index.html'
/** Un en-tête « Vary: Origin » ferait manquer le fichier gardé, qui est pourtant le même. */
const SAME = { ignoreVary: true }

/** La page d'accueil et les fichiers qu'elle nomme ; ceux d'une version passée s'en vont. */
async function keep(response) {
  const cache = await caches.open(CACHE)
  const page = await response.clone().text()
  const files = [...page.matchAll(/(?:src|href)="(\/[^"]+)"/g)].map((found) => found[1])
  // Tous les fichiers d'abord : une page gardée sans son code ne s'ouvrirait pas.
  for (const file of files) if (!(await cache.match(file, SAME))) await cache.add(file)
  await cache.put(SHELL, response)
  for (const request of await cache.keys()) {
    const { pathname } = new URL(request.url)
    if (pathname !== SHELL && !files.includes(pathname)) await cache.delete(request)
  }
}

self.addEventListener('install', (event) => {
  self.skipWaiting()
  event.waitUntil(fetch('/', { cache: 'no-store' }).then(keep))
})
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()))

async function page(event) {
  try {
    const response = await fetch(event.request, { signal: AbortSignal.timeout(8000) })
    if (response.status >= 500) throw new Error('Serveur absent')
    if (response.ok) event.waitUntil(keep(response.clone()).catch(() => undefined))
    return response
  } catch (failure) {
    const kept = await caches.match(SHELL, SAME)
    if (kept) return kept
    throw failure
  }
}

self.addEventListener('fetch', (event) => {
  const { request } = event
  const { origin, pathname } = new URL(request.url)
  if (request.method !== 'GET' || origin !== self.location.origin) return
  if (/^\/(api|ws|admin|static|media)\//.test(pathname)) return
  if (request.mode === 'navigate') event.respondWith(page(event))
  else event.respondWith(caches.match(request, SAME).then((kept) => kept ?? fetch(request)))
})
