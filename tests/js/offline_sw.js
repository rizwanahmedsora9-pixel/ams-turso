// Checks for the service worker (blueprints/offline_sync/static/sw.js).
//
//   node tests/js/offline_sw.js
//   AMS_SW_SOURCE=/path/to/served-sw.js node tests/js/offline_sw.js     (the text the ERP really serves)
//
// tests/test_offline_sync_pwa.py runs it both ways.  The real sw.js runs against stand-ins for the
// browser: an in-memory cache store, a network that can be switched off, and hand-made events.
//
// The rules under test, in plain words:
//   * the offline pages are kept ahead of time and open with no signal;
//   * any OTHER page always comes from the server; only when the server cannot be reached the hub shows;
//   * no ERP page, report or data is ever kept, and a form post / /api call / other site is never touched;
//   * a new build replaces the old copies completely, and a half-failed install changes nothing.
"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");

const SW_FILE = path.join(__dirname, "..", "..", "blueprints", "offline_sync", "static", "sw.js");
const ORIGIN = "https://erp.example";
const PAGES = ["/offline", "/offline/promise", "/offline/outbox"];
const FILES = ["/pwa/offline-queue.js", "/pwa/offline-kinds.js", "/pwa/pwa-boot.js", "/pwa/offline-pages.js", "/pwa/offline.css", "/manifest.json", "/pwa/icons/icon-192.png"];

let passed = 0;
const failures = [];
async function check(name, fn) {
  try {
    await fn();
    passed += 1;
  } catch (err) {
    failures.push(name + "\n      " + String((err && err.stack) || err).split("\n").slice(0, 6).join("\n      "));
  }
}

// ------------------------------------------------------------ stand-ins ----
class FakeResponse {
  constructor(body, init) {
    init = init || {};
    this.body = body === undefined ? "" : body;
    this.status = init.status === undefined ? 200 : init.status;
    this.headers = init.headers || {};
    this.redirected = !!init.redirected;
    this.type = init.type || "basic";
  }
  get ok() { return this.status >= 200 && this.status < 300; }
  clone() { return new FakeResponse(this.body, { status: this.status, headers: this.headers, redirected: this.redirected, type: this.type }); }
  static error() { return new FakeResponse("", { status: 0, type: "error" }); }
}

class FakeRequest {
  constructor(url, init) {
    this.url = new URL(url, ORIGIN).href;
    Object.assign(this, { method: "GET", mode: "cors" }, init || {});
  }
}

function fakeCaches() {
  const stores = new Map(); // cache name -> Map(path -> response)
  const keyOf = (url) => new URL(url, ORIGIN).pathname;
  return {
    stores,
    async open(name) {
      if (!stores.has(name)) stores.set(name, new Map());
      const store = stores.get(name);
      return {
        async put(url, response) { store.set(keyOf(url), response); },
        async keys() { return [...store.keys()].map((p) => ({ url: ORIGIN + p })); }
      };
    },
    async keys() { return [...stores.keys()]; },
    async delete(name) { return stores.delete(name); },
    async match(url, options) {
      const names = options && options.cacheName ? [options.cacheName] : [...stores.keys()];
      for (const name of names) {
        const hit = stores.has(name) ? stores.get(name).get(keyOf(url)) : undefined;
        if (hit) return hit;
      }
      return undefined;
    }
  };
}

function bootWorker(config, options) {
  options = options || {};
  const handlers = {};
  const calls = { fetch: [], skipWaiting: 0, claim: 0 };
  const cachesFake = options.caches || fakeCaches();
  const network = {
    up: true,
    missing: new Set(), // paths answered with 404
    broken: new Set(), // paths answered with 500
    redirected: new Set(), // paths that were redirected (to a login page)
    answer: (url) => new FakeResponse("server says hello to " + new URL(url).pathname)
  };
  const self = {
    AMS_SW_CONFIG: config,
    location: new URL(ORIGIN + "/sw.js"),
    addEventListener(type, fn) { handlers[type] = fn; },
    skipWaiting() { calls.skipWaiting += 1; return Promise.resolve(); },
    clients: { claim() { calls.claim += 1; return Promise.resolve(); } }
  };
  const fetchFake = async (request) => {
    const url = typeof request === "string" ? new URL(request, ORIGIN).href : request.url;
    calls.fetch.push({ url, cache: request.cache, credentials: request.credentials, method: request.method });
    if (!network.up) throw new TypeError("Failed to fetch");
    const p = new URL(url).pathname;
    if (network.missing.has(p)) return new FakeResponse("not found", { status: 404 });
    if (network.broken.has(p)) return new FakeResponse("oops", { status: 500 });
    if (network.redirected.has(p)) return new FakeResponse("login page", { redirected: true });
    return network.answer(url);
  };
  const source = options.source || fs.readFileSync(SW_FILE, "utf8");
  const run = new Function("self", "caches", "fetch", "Request", "Response", "URL", source);
  run(self, cachesFake, fetchFake, FakeRequest, FakeResponse, URL);

  return {
    self, caches: cachesFake, network, calls, handlers,
    // dispatch an install / activate event and wait for what the worker asked to wait for
    async lifecycle(type) {
      let waiting = Promise.resolve();
      handlers[type]({ waitUntil(p) { waiting = p; } });
      await waiting;
    },
    // dispatch a fetch event; returns null when the worker leaves the request alone
    async fetchEvent(urlOrRequest, init) {
      const request = typeof urlOrRequest === "string" ? new FakeRequest(urlOrRequest, init) : urlOrRequest;
      let answer = null;
      let handled = false;
      handlers.fetch({ request, respondWith(p) { handled = true; answer = p; } });
      return handled ? await answer : null;
    },
    async message(data) {
      const sent = [];
      handlers.message({ data, source: { postMessage: (m) => sent.push(m) } });
      await new Promise((resolve) => setImmediate(resolve));
      return sent;
    },
    cacheNames: () => [...cachesFake.stores.keys()],
    kept: (name) => [...cachesFake.stores.get(name).keys()].sort()
  };
}

function configFrom(source) {
  // the first line of what the ERP serves is:  self.AMS_SW_CONFIG = {...};
  const first = source.split("\n", 1)[0];
  const match = /^self\.AMS_SW_CONFIG\s*=\s*(\{.*\});\s*$/.exec(first);
  assert.ok(match, "the first line must hold the settings, found: " + first.slice(0, 80));
  return JSON.parse(match[1]);
}

const served = process.env.AMS_SW_SOURCE ? fs.readFileSync(process.env.AMS_SW_SOURCE, "utf8") : null;
const BUILD_A = "aaaaaaaaaaaa";
const BUILD_B = "bbbbbbbbbbbb";
const handConfig = (build) => ({ build, pages: PAGES, files: FILES, fallback: "/offline" });

// With AMS_SW_SOURCE the worker runs exactly as the ERP serves it (its own first line is its settings).
function world(build) {
  if (served) {
    const config = configFrom(served);
    if (build) config.build = build;
    const body = served.split("\n").slice(1).join("\n");
    return { w: bootWorker(config, { source: body }), config };
  }
  const config = handConfig(build || BUILD_A);
  return { w: bootWorker(config), config };
}

async function installed(build) {
  const { w, config } = world(build);
  await w.lifecycle("install");
  await w.lifecycle("activate");
  return { w, config, name: "ams-shell-" + config.build };
}

// ------------------------------------------------------------- the checks ----
async function main() {
  if (served) {
    await check("the served text starts with its settings and they are complete", async () => {
      const config = configFrom(served);
      assert.match(config.build, /^[0-9a-f]{12}$/);
      assert.deepStrictEqual(config.pages, PAGES);
      assert.strictEqual(config.fallback, "/offline");
      ["/manifest.json", "/pwa/offline-queue.js", "/pwa/offline-kinds.js", "/pwa/pwa-boot.js", "/pwa/offline-pages.js", "/pwa/offline.css", "/pwa/icons/icon-192.png", "/pwa/icons/icon-512.png", "/pwa/icons/icon-maskable-512.png", "/pwa/icons/apple-touch-icon.png"].forEach((file) => {
        assert.ok(config.files.includes(file), file + " must be kept");
      });
      assert.strictEqual(new Set(config.files.concat(config.pages)).size, config.files.length + config.pages.length, "no address twice");
    });
  }

  await check("a worker that is not served by the ERP (no settings line) refuses to start", async () => {
    assert.throws(() => bootWorker(undefined, { source: fs.readFileSync(SW_FILE, "utf8") }), /has to be served by the ERP/);
    assert.throws(() => bootWorker({ pages: [], files: [] }, { source: fs.readFileSync(SW_FILE, "utf8") }), /has to be served by the ERP/);
  });

  await check("install: every offline page and file is fetched fresh from the server and kept under the build's name", async () => {
    const { w, config } = world();
    const name = "ams-shell-" + config.build;
    await w.lifecycle("install");
    const expected = config.pages.concat(config.files).sort();
    assert.deepStrictEqual(w.kept(name), expected);
    assert.deepStrictEqual(w.calls.fetch.map((c) => new URL(c.url).pathname).sort(), expected);
    w.calls.fetch.forEach((c) => {
      assert.strictEqual(c.cache, "reload", "never from the browser's own HTTP copy");
      assert.strictEqual(c.credentials, "same-origin");
    });
    assert.strictEqual(w.calls.skipWaiting, 1, "takes over right after a complete install");
  });

  await check("install fails, and does NOT take over, when any single file cannot be fetched (404, 500 or no network)", async () => {
    for (const how of ["missing", "broken", "down"]) {
      const { w, config } = world();
      if (how === "down") w.network.up = false;
      else w.network[how].add(config.files[2]);
      await assert.rejects(() => w.lifecycle("install"), /Could not fetch|Failed to fetch/, how);
      assert.strictEqual(w.calls.skipWaiting, 0, "the old worker keeps serving (" + how + ")");
    }
  });

  await check("install fails when an address was redirected (for example to the login page)", async () => {
    const { w, config } = world();
    w.network.redirected.add(config.pages[1]);
    await assert.rejects(() => w.lifecycle("install"), /Could not fetch/);
    assert.strictEqual(w.calls.skipWaiting, 0);
  });

  await check("activate: copies of OLDER builds are deleted, the new one and foreign caches are kept, open pages are taken over", async () => {
    const shared = fakeCaches();
    for (const name of ["ams-shell-oldbuild00001", "ams-shell-oldbuild00002", "someone-elses-cache"]) {
      await (await shared.open(name)).put("/offline", new FakeResponse("old"));
    }
    const { config } = world(BUILD_A);
    const w = bootWorker(config, { caches: shared });
    await w.lifecycle("install");
    await w.lifecycle("activate");
    assert.deepStrictEqual(w.cacheNames().sort(), ["ams-shell-" + BUILD_A, "someone-elses-cache"]);
    assert.strictEqual(w.calls.claim, 1);
  });

  await check("a new build replaces the old one completely and never reads the old copy", async () => {
    const shared = fakeCaches();
    const { config: a } = world(BUILD_A);
    const first = bootWorker(a, { caches: shared });
    first.network.answer = (url) => new FakeResponse("OLD " + new URL(url).pathname);
    await first.lifecycle("install");
    await first.lifecycle("activate");
    assert.strictEqual((await first.fetchEvent("/offline")).body, "OLD /offline");

    const { config: b } = world(BUILD_B);
    const second = bootWorker(b, { caches: shared });
    second.network.answer = (url) => new FakeResponse("NEW " + new URL(url).pathname);
    await second.lifecycle("install");
    assert.deepStrictEqual(second.cacheNames().sort(), ["ams-shell-" + BUILD_A, "ams-shell-" + BUILD_B], "both exist while the new one waits");
    assert.strictEqual((await second.fetchEvent("/offline")).body, "NEW /offline");
    await second.lifecycle("activate");
    assert.deepStrictEqual(second.cacheNames(), ["ams-shell-" + BUILD_B]);
  });

  await check("a half-finished install of a new build never disturbs the working one", async () => {
    const shared = fakeCaches();
    const { config: a } = world(BUILD_A);
    const working = bootWorker(a, { caches: shared });
    await working.lifecycle("install");
    await working.lifecycle("activate");
    const { config: b } = world(BUILD_B);
    const broken = bootWorker(b, { caches: shared });
    broken.network.missing.add(b.files[0]);
    await assert.rejects(() => broken.lifecycle("install"), /Could not fetch/);
    assert.strictEqual((await working.fetchEvent("/offline/promise")).body, "server says hello to /offline/promise");
    assert.strictEqual(working.kept("ams-shell-" + BUILD_A).length, a.pages.length + a.files.length, "the working copy is complete");
  });

  await check("an offline page opens from the kept copy with NO network request, even when the server is gone", async () => {
    const { w, config } = await installed();
    w.network.up = false;
    const before = w.calls.fetch.length;
    for (const page of config.pages) {
      const answer = await w.fetchEvent(page, { mode: "navigate" });
      assert.strictEqual(answer.body, "server says hello to " + page, "the copy made at install time");
    }
    const script = await w.fetchEvent(config.files[0], { mode: "no-cors" });
    assert.ok(script && script.status === 200);
    assert.strictEqual(w.calls.fetch.length, before, "no request was made");
  });

  await check("the kept copy answers when the address carries ?v=<build> (that is how the ERP pages ask for the scripts)", async () => {
    const { w, config } = await installed();
    w.network.up = false;
    const answer = await w.fetchEvent(config.files[0] + "?v=" + config.build);
    assert.strictEqual(answer.status, 200);
    assert.strictEqual(w.calls.fetch.length, config.pages.length + config.files.length);
  });

  await check("if a kept copy is somehow missing, the server is asked; if that fails too: the hub for a page, an error for a file", async () => {
    const { w, config, name } = await installed();
    w.caches.stores.get(name).delete(config.pages[1]);
    w.caches.stores.get(name).delete(config.files[0]);
    assert.strictEqual((await w.fetchEvent(config.pages[1], { mode: "navigate" })).body, "server says hello to " + config.pages[1]);
    w.network.up = false;
    const page = await w.fetchEvent(config.pages[1], { mode: "navigate" });
    assert.strictEqual(page.body, "server says hello to /offline", "the hub");
    const script = await w.fetchEvent(config.files[0], { mode: "no-cors" });
    assert.strictEqual(script.type, "error");
  });

  await check("any other page comes from the SERVER, always; what the server answers (even an error page) is passed on untouched", async () => {
    const { w } = await installed();
    w.network.answer = (url) => new FakeResponse("live " + new URL(url).pathname);
    assert.strictEqual((await w.fetchEvent("/clients", { mode: "navigate" })).body, "live /clients");
    w.network.answer = (url) => new FakeResponse("changed " + new URL(url).pathname);
    assert.strictEqual((await w.fetchEvent("/clients", { mode: "navigate" })).body, "changed /clients", "never a stale copy");
    w.network.broken.add("/boom");
    const bad = await w.fetchEvent("/boom", { mode: "navigate" });
    assert.strictEqual(bad.status, 500, "an error page from the server is shown as it is, not replaced");
    assert.strictEqual(bad.body, "oops");
  });

  await check("any other page with the server unreachable shows the hub instead of the browser's error", async () => {
    const { w } = await installed();
    w.network.up = false;
    const answer = await w.fetchEvent("/ledger/clients?filter=due", { mode: "navigate" });
    assert.strictEqual(answer.body, "server says hello to /offline");
  });

  await check("with no hub copy either, a plain message (503) instead of a crash", async () => {
    const { w, name } = await installed();
    w.caches.stores.get(name).clear();
    w.network.up = false;
    const answer = await w.fetchEvent("/clients", { mode: "navigate" });
    assert.strictEqual(answer.status, 503);
    assert.match(answer.body, /You are offline/);
    assert.match(answer.headers["Content-Type"], /text\/plain/);
  });

  await check("NOTHING but the offline pages is ever kept: 60 different ERP pages, reports, data calls and files leave the copy unchanged", async () => {
    const { w, name } = await installed();
    const before = JSON.stringify(w.kept(name));
    const urls = [];
    for (let i = 0; i < 20; i++) urls.push(["/clients/" + i, { mode: "navigate" }], ["/api/thing/" + i, {}], ["/static/vendor/lib" + i + ".js", { mode: "no-cors" }]);
    for (const [url, init] of urls) await w.fetchEvent(url, init);
    w.network.up = false;
    for (const [url, init] of urls) await w.fetchEvent(url, init);
    assert.strictEqual(JSON.stringify(w.kept(name)), before);
    assert.deepStrictEqual(w.cacheNames(), [name]);
  });

  await check("a form post, a sync call or any write is never touched", async () => {
    const { w } = await installed();
    for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
      assert.strictEqual(await w.fetchEvent("/api/sync", { method, mode: "cors" }), null, method + " /api/sync");
      assert.strictEqual(await w.fetchEvent("/offline/promise", { method, mode: "navigate" }), null, method + " on an offline page address");
    }
  });

  await check("files and data that are not pages (/api/*, /static/*, images) are left to the browser", async () => {
    const { w } = await installed();
    for (const url of ["/api/sync/hello", "/static/theme.css", "/static/uploads/photo.jpg", "/clients/api/json"]) {
      assert.strictEqual(await w.fetchEvent(url, { mode: "cors" }), null, url);
      assert.strictEqual(await w.fetchEvent(url, { mode: "no-cors" }), null, url);
    }
  });

  await check("another site is never touched, even for a navigation", async () => {
    const { w } = await installed();
    assert.strictEqual(await w.fetchEvent("https://elsewhere.example/offline", { mode: "navigate" }), null);
    assert.strictEqual(await w.fetchEvent("https://elsewhere.example/pwa/offline-queue.js", { mode: "no-cors" }), null);
    assert.strictEqual(await w.fetchEvent("http://erp.example/offline", { mode: "navigate" }), null, "another scheme is another origin");
  });

  await check("a page can ask which build is running", async () => {
    const { w, config } = await installed();
    assert.deepStrictEqual(await w.message({ type: "version" }), [{ type: "version", build: config.build }]);
    assert.deepStrictEqual(await w.message({ type: "something-else" }), []);
    assert.deepStrictEqual(await w.message(null), []);
  });

  // ------------------------------------------------------------- report ----
  const total = passed + failures.length;
  if (failures.length) {
    console.log("FAILED " + failures.length + " of " + total + " checks:\n");
    failures.forEach((f, i) => console.log("  " + (i + 1) + ") " + f + "\n"));
    process.exit(1);
  }
  console.log(passed + "/" + total + " checks passed" + (served ? " (against the text the ERP serves)" : ""));
}

main().catch((err) => { console.log("CRASH: " + ((err && err.stack) || err)); process.exit(1); });
