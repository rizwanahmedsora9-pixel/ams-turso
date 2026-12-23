/* AMS offline shell - the service worker.
 *
 * What it does, in plain words:
 *   1. Keeps a small copy of the offline pages (the "shell": /offline, /offline/promise,
 *      /offline/outbox, their scripts, style sheet and icons) so they open with no signal.
 *   2. When a person opens ANY other page and the server cannot be reached, it shows the
 *      /offline hub instead of the browser's "no internet" error.
 *
 * What it never does:
 *   - It never keeps an ERP page, a report, a ledger or any data.  Those always come from the
 *     server, so nobody ever sees stale money figures or someone else's page.
 *   - It never touches a POST, a form, /api/* or anything on another site.
 *   - It never sends entries.  The page does that (static/offline-queue.js), because that works
 *     on every browser, including iPhone and iPad, which have no background sync.
 *
 * The server serves this file with its settings on the very first line (self.AMS_SW_CONFIG):
 * the build id, the list of addresses to keep and the fallback page.  A new build id = a new
 * service worker: the browser installs it, fetches the new files and deletes the old copies.
 */
"use strict";

const CONFIG = self.AMS_SW_CONFIG;
if (!CONFIG || !CONFIG.build) {
  throw new Error("sw.js has to be served by the ERP: it adds the settings on its first line.");
}

const CACHE_PREFIX = "ams-shell-";
const CACHE_NAME = CACHE_PREFIX + CONFIG.build;
const SHELL = new Set(CONFIG.pages.concat(CONFIG.files));
const MATCH = { cacheName: CACHE_NAME, ignoreVary: true };

// ---------------------------------------------------------------- install ----
// Fetch every shell address fresh from the server (not from the browser's HTTP cache), one after
// the other: the server has a single worker and these are tiny.  If any one fails, this
// service worker is not installed and the browser tries again on a later visit.
async function keepShell() {
  const cache = await caches.open(CACHE_NAME);
  for (const url of SHELL) {
    const response = await fetch(new Request(url, { cache: "reload", credentials: "same-origin" }));
    if (!response.ok || response.redirected) {
      throw new Error("Could not fetch " + url + " (HTTP " + response.status + ")");
    }
    await cache.put(url, response);
  }
}

self.addEventListener("install", (event) => {
  event.waitUntil(keepShell().then(() => self.skipWaiting()));
});

// --------------------------------------------------------------- activate ----
// Delete the copies of older builds, then take over the pages that are already open.
self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(
        names.filter((name) => name.startsWith(CACHE_PREFIX) && name !== CACHE_NAME).map((name) => caches.delete(name))
      );
      await self.clients.claim();
    })()
  );
});

// ------------------------------------------------------------------ fetch ----
async function hub() {
  const page = await caches.match(CONFIG.fallback, MATCH);
  return (
    page ||
    new Response("You are offline. Open this page again when the connection is back.", {
      status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" }
    })
  );
}

// The shell comes from the copy; only if it is somehow missing do we ask the server.
async function fromShell(request, path) {
  const kept = await caches.match(path, MATCH);
  if (kept) return kept;
  try {
    return await fetch(request);
  } catch (err) {
    return request.mode === "navigate" ? hub() : Response.error();
  }
}

// Any other page: the server first, always.  Only when it cannot be reached, the hub.
async function pageOrHub(request) {
  try {
    return await fetch(request);
  } catch (err) {
    return hub();
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return; // forms and sync calls go straight to the server
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return; // other sites: not ours
  if (SHELL.has(url.pathname)) {
    event.respondWith(fromShell(request, url.pathname));
    return;
  }
  if (request.mode === "navigate") {
    event.respondWith(pageOrHub(request));
  }
  // everything else (/api/*, /static/*, data): not touched
});

// A page can ask which build is running (shown on the /offline hub).
self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "version" && event.source) {
    event.source.postMessage({ type: "version", build: CONFIG.build });
  }
});
