// Service worker of the Coach Works phone page (/cw).
// It keeps the page shell (HTML, bundles, manifest, icons) for opening without network.
// It never keeps /api/ answers: the page keeps the card list itself in IndexedDB.
const CACHE_PREFIX = "cw-shell-";
const CACHE = CACHE_PREFIX + "{{ build_version }}";
const SHELL = "/cw";
const MANIFEST = "/cw-manifest.json";

async function precache() {
	const cache = await caches.open(CACHE);
	const response = await fetch(SHELL, { credentials: "same-origin", cache: "no-store" });
	if (!response.ok || response.redirected) return;
	await cache.put(SHELL, response.clone());
	const html = await response.text();
	const urls = Array.from(
		html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g),
		(match) => match[1]
	);
	urls.push(MANIFEST);
	await Promise.all(urls.map((url) => cache.add(url).catch(() => null)));
}

self.addEventListener("install", (event) => {
	event.waitUntil(
		precache()
			.catch(() => null)
			.then(() => self.skipWaiting())
	);
});

self.addEventListener("activate", (event) => {
	event.waitUntil(
		caches
			.keys()
			.then((keys) =>
				Promise.all(
					keys
						.filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE)
						.map((key) => caches.delete(key))
				)
			)
			.then(() => self.clients.claim())
	);
});

async function networkFirst(request, key) {
	const cache = await caches.open(CACHE);
	try {
		const response = await fetch(request);
		if (response.ok && !response.redirected && response.type === "basic") {
			await cache.put(key, response.clone());
		}
		return response;
	} catch (error) {
		const cached = await cache.match(key);
		if (cached) return cached;
		throw error;
	}
}

async function cacheFirst(request) {
	const cache = await caches.open(CACHE);
	const cached = await cache.match(request);
	if (cached) return cached;
	const response = await fetch(request);
	if (response.ok && response.type === "basic") {
		await cache.put(request, response.clone());
	}
	return response;
}

self.addEventListener("fetch", (event) => {
	const request = event.request;
	if (request.method !== "GET") return;
	const url = new URL(request.url);
	if (url.origin !== self.location.origin) return;
	if (url.pathname.startsWith("/api/")) return;
	if (url.pathname === SHELL && request.mode === "navigate") {
		event.respondWith(networkFirst(request, SHELL));
	} else if (url.pathname === MANIFEST) {
		event.respondWith(networkFirst(request, MANIFEST));
	} else if (url.pathname.startsWith("/assets/")) {
		// Bundles carry a hash in their name. Other files (the icons) do not, but every build
		// renames this cache and drops the old one, so a kept copy lasts only until the next deploy.
		event.respondWith(cacheFirst(request));
	}
});
