// Checks for the browser queue (blueprints/offline_sync/static/offline-queue.js).
//
//   node tests/js/offline_queue_engine.js
//
// tests/test_offline_sync_pwa.py runs this script (and is skipped when node is missing).
//
// The real queue code runs against stand-ins for everything the browser and the server provide:
// an in-memory store (same methods as the IndexedDB store), a fake clock and fake timers, and a
// fake server that follows the /api/sync contract (09_API_AND_INTERFACE_SPEC.md, section 7):
// it keeps ONE row per client_uuid, answers synced_uuids / conflicts / errors / results, and can be
// told to fail, to be unreachable, or to lose its answers after it has saved the entries.
//
// The rules under test, in plain words:
//   * an entry leaves the device ONLY when the server lists it in synced_uuids;
//   * sending the same entry twice never makes a second row;
//   * with no connection nothing is sent and the badge says "Offline (Queued: N)".
"use strict";

const assert = require("assert");
const makeEngine = require("../../blueprints/offline_sync/static/offline-queue.js");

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
const flush = () => new Promise((resolve) => setImmediate(resolve));

// ------------------------------------------------------------ stand-ins ----
function memoryStore() {
  const data = { queue: new Map(), results: new Map(), meta: new Map() };
  const keyOf = { queue: "client_uuid", results: "client_uuid", meta: "key" };
  const copy = (v) => (v === undefined ? undefined : JSON.parse(JSON.stringify(v)));
  return {
    data,
    open: async () => true,
    getAll: async (n) => [...data[n].values()].map(copy),
    get: async (n, k) => copy(data[n].get(k)),
    put: async (n, v) => { data[n].set(v[keyOf[n]], copy(v)); },
    delete: async (n, k) => { data[n].delete(k); },
    count: async (n) => data[n].size,
    clear: async (n) => { data[n].clear(); },
    update: async (n, k, fn) => {
      const old = copy(data[n].get(k));
      const next = fn(old);
      if (next === null) data[n].delete(k);
      else if (next !== undefined) data[n].set(k, copy(next));
      return next === undefined ? old : next;
    }
  };
}

function fakeTimers() {
  let now = 0;
  let nextId = 1;
  const pending = new Map();
  return {
    setTimeout(fn, ms) { const id = nextId++; pending.set(id, { at: now + ms, fn }); return id; },
    clearTimeout(id) { pending.delete(id); },
    waiting() { return [...pending.values()].map((p) => p.at - now).sort((a, b) => a - b); },
    async advance(ms) {
      const end = now + ms;
      for (;;) {
        const due = [...pending.entries()].filter(([, p]) => p.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!due) break;
        pending.delete(due[0]);
        now = due[1].at;
        due[1].fn();
        await flush();
      }
      now = end;
    }
  };
}

function memoryLocalStorage() {
  const map = new Map();
  return { getItem: (k) => (map.has(k) ? map.get(k) : null), setItem: (k, v) => map.set(k, String(v)), removeItem: (k) => map.delete(k) };
}

const ADMIN = { id: 7, username: "ali", role: "admin" };

function fakeServer() {
  const s = {
    rows: new Map(), // client_uuid -> row (ONE row per id, like the unique key in Turso)
    calls: [],
    signedIn: true,
    user: ADMIN,
    csrf: "token-1",
    down: false,
    hang: false,
    enabled: true,
    loseAnswers: 0, // the next N POSTs are saved by the server, but the answer never arrives
    failWith: null, // {status, body, once}
    omit: new Set(), // saved but not listed in synced_uuids (should never happen; the device must keep them)
    errorFor: {},
    conflictFor: {},
    verdictFor: {}, // client_uuid -> {status: "rejected", note}
    holdPosting: false, // received, not added to the ERP yet ("pending")
    refCounter: 0,
    onPost: null
  };
  const reply = (status, body) => ({ status, json: async () => body });
  const failure = (status, code, message) =>
    reply(status, { ok: false, code, error: message, synced_uuids: [], conflicts: [], errors: [], results: [] });

  s.fetch = async (url, init) => {
    init = init || {};
    const call = { url, method: init.method || "GET", headers: init.headers || {}, body: init.body ? JSON.parse(init.body) : null, init };
    s.calls.push(call);
    if (s.down) throw new TypeError("Failed to fetch");
    if (s.hang) {
      await new Promise((resolve, reject) => init.signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))));
    }
    if (url === "/api/sync/hello") {
      if (!s.signedIn) return failure(401, "not_signed_in", "Please sign in again, then press Sync Now.");
      return reply(200, { ok: true, user: s.user, csrf_token: s.csrf, server_time: "x", sync_enabled: s.enabled });
    }
    if (url !== "/api/sync" || call.method !== "POST") return reply(404, null);
    if (!s.signedIn) return failure(401, "not_signed_in", "Please sign in again, then press Sync Now.");
    if (call.headers["X-CSRF-Token"] !== s.csrf) return reply(400, { error: "Invalid or expired form token. Reload the page and try again." });
    if (s.failWith) {
      const f = s.failWith;
      if (f.once) s.failWith = null;
      return reply(f.status, f.body);
    }
    if (s.onPost) s.onPost(call);
    const records = call.body.records;
    assert.ok(Array.isArray(records) && records.length <= 25, "the server takes at most 25 entries per request");

    const synced = [];
    const conflicts = [];
    const errors = [];
    const verdicts = {};
    for (const r of records) {
      const id = r.client_uuid;
      if (s.errorFor[id]) { errors.push(Object.assign({ client_uuid: id }, s.errorFor[id])); continue; }
      if (s.conflictFor[id]) { conflicts.push(Object.assign({ client_uuid: id }, s.conflictFor[id])); continue; }
      const old = s.rows.get(id);
      if (!old) s.rows.set(id, { ...r, owner: s.user.id, status: "pending", ref: null, note: null });
      else if (old.status !== "posted" && r.updated_at > old.updated_at) Object.assign(old, r, { status: "pending" });
      if (!s.omit.has(id)) synced.push(id);
    }
    // the ERP step: add everything that is waiting for this user
    for (const row of s.rows.values()) {
      if (row.owner !== s.user.id || row.status !== "pending" || s.holdPosting) continue;
      const verdict = s.verdictFor[row.client_uuid];
      if (verdict && verdict.status === "rejected") {
        row.status = "rejected"; row.note = verdict.note;
      } else {
        s.refCounter += 1; row.status = "posted"; row.ref = "PP-" + String(s.refCounter).padStart(6, "0");
      }
      verdicts[row.client_uuid] = { client_uuid: row.client_uuid, status: row.status, posted_ref: row.ref, note: row.note || "" };
    }
    const results = [];
    for (const r of records) {
      const row = s.rows.get(r.client_uuid);
      if (!row || !synced.includes(r.client_uuid)) continue;
      results.push(verdicts[r.client_uuid] || { client_uuid: row.client_uuid, status: row.status === "pending" ? "pending" : row.status, posted_ref: row.ref, note: row.note || "" });
    }
    for (const id of Object.keys(verdicts)) if (!results.find((x) => x.client_uuid === id)) results.push(verdicts[id]);
    if (s.loseAnswers > 0) { s.loseAnswers -= 1; throw new TypeError("Failed to fetch"); }
    return reply(200, { ok: true, server_time: "x", synced_uuids: synced, conflicts, errors, results });
  };
  s.posts = () => s.calls.filter((c) => c.url === "/api/sync" && c.method === "POST");
  s.hellos = () => s.calls.filter((c) => c.url === "/api/sync/hello");
  return s;
}

function setup(options) {
  options = Object.assign({}, options || {});
  const wrap = options.wrapFetch;
  delete options.wrapFetch;
  const store = memoryStore();
  const server = fakeServer();
  const timers = fakeTimers();
  const listeners = {};
  const local = memoryLocalStorage();
  const doc = { visibilityState: "visible", listeners: {}, addEventListener(n, f) { (this.listeners[n] = this.listeners[n] || []).push(f); }, removeEventListener() {} };
  const env = {
    fetch: server.fetch,
    navigator: { onLine: true },
    localStorage: local,
    document: doc,
    addEventListener(name, fn) { (listeners[name] = listeners[name] || []).push(fn); },
    removeEventListener(name, fn) { listeners[name] = (listeners[name] || []).filter((f) => f !== fn); }
  };
  const world = { online: true, clock: Date.parse("2026-12-22T09:30:00.000Z"), counter: 0 };
  const base = {
    store,
    timers,
    now: () => world.clock,
    uuid: () => "00000000-0000-4000-8000-" + String(++world.counter).padStart(12, "0"),
    online: () => world.online,
    channel: null,
    locks: null,
    soonMs: 0
  };
  const engine = makeEngine(env, Object.assign({}, base, { fetch: wrap ? wrap(server.fetch, server) : undefined }, options));
  // The next page load: a NEW engine on the same storage, clock and connection (what opening another page does).
  const nextPage = (extra) => makeEngine(env, Object.assign({}, base, extra || {}));
  const promise = (n) => ({ party_name: "Supplier " + n, party_type: "Supplier", amount_minor: 125050, due_at: "2026-12-30T10:30", note: "" });
  // let every pending promise and every due timer run to the end
  const settle = async () => { await flush(); await timers.advance(0); await flush(); await timers.advance(0); await flush(); };
  const fire = async (name) => { (listeners[name] || []).slice().forEach((f) => f()); await settle(); };
  // Save an entry the way a person does while there is no signal (so no automatic send is started behind the test's back).
  const add = async (n, extra) => {
    const was = world.online;
    world.online = false;
    try { return await engine.addEntry("payment_promise", promise(n), extra || { title: "Supplier " + n }); } finally { world.online = was; }
  };
  return { store, server, timers, env, world, engine, fire, settle, listeners, doc, local, promise, add, nextPage };
}

async function signedInWorld(options) {
  const w = setup(options);
  await w.engine.setUser(ADMIN);
  return w;
}

const queueSize = async (w) => (await w.store.getAll("queue")).length;
const UUID_FORM = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

// ------------------------------------------------------------- the checks ----
async function main() {
  // ---- saving while there is no signal ----
  await check("an entry is saved with its own id, owner and UTC times, and nothing is sent while offline", async () => {
    const w = await signedInWorld();
    w.world.online = false;
    const entry = await w.engine.addEntry("payment_promise", w.promise(1), { title: "Supplier 1" });
    assert.match(entry.client_uuid, UUID_FORM);
    assert.strictEqual(entry.created_at, "2026-12-22T09:30:00.000Z");
    assert.strictEqual(entry.updated_at, entry.created_at);
    assert.strictEqual(entry.deleted_at, null);
    assert.strictEqual(entry.owner_id, 7);
    assert.strictEqual(entry.state, "waiting");
    await w.timers.advance(600000);
    assert.strictEqual(w.server.calls.length, 0, "no request at all while offline");
    assert.strictEqual(await queueSize(w), 1);
  });

  await check("the badge says Offline (Queued: N) / Online / Syncing...", async () => {
    const w = await signedInWorld();
    w.world.online = false;
    await w.engine.addEntry("payment_promise", w.promise(1));
    await w.engine.addEntry("payment_promise", w.promise(2));
    await w.engine.refresh();
    assert.strictEqual(w.engine.badgeText(), "Offline (Queued: 2)");
    w.world.online = true;
    await w.engine.refresh();
    assert.strictEqual(w.engine.badgeText(), "Online");
    assert.strictEqual(w.engine.badgeText({ syncing: true, online: false, queued: 3 }), "Syncing...");
  });

  await check("while the request is on its way the badge says Syncing...", async () => {
    const w = await signedInWorld();
    await w.add(1);
    let seen = null;
    w.server.onPost = () => { seen = w.engine.badgeText(); };
    await w.engine.syncNow();
    assert.strictEqual(seen, "Syncing...");
    assert.strictEqual(w.engine.badgeText(), "Online");
  });

  await check("every entry has a different id; the queue refuses entries nobody could own or that are too big", async () => {
    const w = setup(); // nobody signed in
    await assert.rejects(() => w.engine.addEntry("payment_promise", w.promise(1)), (e) => e.code === "no_user");
    await w.engine.setUser(ADMIN);
    const a = await w.add(1);
    const b = await w.add(2);
    assert.notStrictEqual(a.client_uuid, b.client_uuid);
    await assert.rejects(() => w.engine.addEntry("payment_promise", { note: "x".repeat(9000) }), (e) => e.code === "too_large");
    await assert.rejects(() => w.engine.addEntry("", w.promise(1)), (e) => e.code === "bad_entry");
    await assert.rejects(() => w.engine.addEntry("payment_promise", null), (e) => e.code === "bad_entry");
  });

  // ---- the connection comes back ----
  await check("online again: the entry is sent, confirmed in synced_uuids, and then removed from the device", async () => {
    const w = await signedInWorld();
    w.world.online = false;
    await w.engine.addEntry("payment_promise", w.promise(1), { title: "Supplier 1" });
    w.engine.start();
    await w.settle();
    assert.strictEqual(w.server.calls.length, 0, "still offline: nothing sent");
    w.world.online = true;
    await w.fire("online");
    assert.strictEqual(w.server.rows.size, 1);
    assert.strictEqual(await queueSize(w), 0, "the device copy is cleaned");
    const results = await w.engine.listResults();
    assert.strictEqual(results.length, 1);
    assert.strictEqual(results[0].status, "posted");
    assert.strictEqual(results[0].ref, "PP-000001");
    assert.strictEqual(w.engine.getState().queued, 0);
    assert.match(w.engine.getState().message.text, /Added to the ERP: PP-000001/);
    assert.strictEqual(w.engine.badgeText(), "Online");
  });

  await check("what is sent follows the contract: six keys per entry, a stable device id, the token from hello", async () => {
    const w = await signedInWorld();
    await w.add(1);
    await w.engine.syncNow();
    await w.add(2);
    await w.engine.syncNow();
    const posts = w.server.posts();
    assert.strictEqual(posts.length, 2);
    assert.deepStrictEqual(Object.keys(posts[0].body.records[0]).sort(), ["client_uuid", "created_at", "deleted_at", "entity_type", "payload", "updated_at"]);
    assert.match(posts[0].body.device_id, /^web-[0-9a-f]{8}$/);
    assert.strictEqual(posts[0].body.device_id, posts[1].body.device_id);
    assert.strictEqual(posts[0].headers["X-CSRF-Token"], "token-1");
    assert.strictEqual(posts[0].headers["Content-Type"], "application/json");
    assert.strictEqual(posts[0].init.credentials, "same-origin");
    assert.strictEqual(posts[0].init.cache, "no-store");
    assert.strictEqual(w.server.hellos().length, 2, "hello comes first, every time");
    assert.strictEqual(w.server.calls[0].url, "/api/sync/hello");
  });

  await check("an entry the server did NOT list in synced_uuids stays on the device", async () => {
    const w = await signedInWorld();
    const a = await w.add(1);
    await w.add(2);
    w.server.omit.add(a.client_uuid);
    await w.engine.syncNow();
    const left = (await w.store.getAll("queue")).map((e) => e.client_uuid);
    assert.deepStrictEqual(left, [a.client_uuid]);
    assert.match(w.engine.getState().message.text, /did not confirm 1 entry/);
  });

  // ---- no duplicates ----
  await check("a LOST ANSWER never makes a duplicate: the same id is sent again and the server still has one row", async () => {
    const w = await signedInWorld();
    const entry = await w.add(1);
    w.server.loseAnswers = 1;
    const first = await w.engine.syncNow();
    assert.ok(first.offline, "the device could not tell it worked");
    assert.strictEqual(w.server.rows.size, 1, "the server did save it");
    assert.strictEqual(await queueSize(w), 1, "the device keeps it, because it never heard back");
    assert.strictEqual((await w.store.get("queue", entry.client_uuid)).attempts, 1);
    await w.timers.advance(30000); // the planned retry
    assert.strictEqual(w.server.posts().length, 2);
    assert.strictEqual(w.server.posts()[0].body.records[0].client_uuid, w.server.posts()[1].body.records[0].client_uuid);
    assert.strictEqual(w.server.rows.size, 1, "still exactly one row");
    assert.strictEqual(await queueSize(w), 0);
    assert.strictEqual((await w.engine.listResults()).length, 1);
  });

  await check("five offline sessions in a row: every entry arrives exactly once and the device is clean each time", async () => {
    const w = await signedInWorld();
    w.engine.start();
    let total = 0;
    for (let session = 1; session <= 5; session++) {
      w.world.online = false;
      for (let i = 0; i < session; i++) { total += 1; await w.add(total); w.world.clock += 1000; }
      assert.strictEqual(await queueSize(w), session);
      w.world.online = true;
      await w.fire("online");
      assert.strictEqual(await queueSize(w), 0, "clean slate after session " + session);
      assert.strictEqual(w.server.rows.size, total);
    }
    const ids = w.server.posts().flatMap((p) => p.body.records.map((r) => r.client_uuid));
    assert.strictEqual(new Set(ids).size, ids.length, "when nothing goes wrong no entry is sent twice");
  });

  // ---- what the server can answer instead of "ok" ----
  await check("errors with retry:true stay waiting and are retried; the reason is kept", async () => {
    const w = await signedInWorld();
    const entry = await w.add(1);
    w.server.errorFor[entry.client_uuid] = { code: "turso_error", message: "Try again in a moment.", retry: true };
    await w.engine.syncNow();
    const saved = await w.store.get("queue", entry.client_uuid);
    assert.strictEqual(saved.state, "waiting");
    assert.strictEqual(saved.message, "Try again in a moment.");
    assert.deepStrictEqual(w.timers.waiting(), [30000], "a retry is planned");
    delete w.server.errorFor[entry.client_uuid];
    await w.timers.advance(30000);
    assert.strictEqual(await queueSize(w), 0);
  });

  await check("errors with retry:false need the person: the entry waits, is NOT resent, and an edit makes it go again", async () => {
    const w = await signedInWorld();
    const entry = await w.add(1);
    w.server.errorFor[entry.client_uuid] = { code: "clock_wrong", message: "The date or time on this device looks wrong.", retry: false };
    await w.engine.syncNow();
    const saved = await w.store.get("queue", entry.client_uuid);
    assert.strictEqual(saved.state, "attention");
    assert.strictEqual(saved.code, "clock_wrong");
    const before = w.server.posts().length;
    await w.engine.syncNow();
    await w.engine.syncNow();
    assert.strictEqual(w.server.posts().length, before, "an entry that needs fixing is not sent again and again");
    delete w.server.errorFor[entry.client_uuid];
    w.world.clock -= 5000; // even a clock that went backwards must give a NEWER updated_at
    const edited = await w.engine.updateEntry(entry.client_uuid, w.promise(9), { title: "Supplier 9" });
    assert.ok(edited.updated_at > entry.updated_at);
    assert.strictEqual(edited.state, "waiting");
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 0);
    assert.strictEqual(w.server.rows.get(entry.client_uuid).payload.party_name, "Supplier 9");
  });

  await check("a conflict (the server kept its own copy) is shown and the entry waits for the person", async () => {
    const w = await signedInWorld();
    const entry = await w.add(1);
    w.server.conflictFor[entry.client_uuid] = { code: "already_posted", message: "Already added as PP-000009." };
    await w.engine.syncNow();
    const saved = await w.store.get("queue", entry.client_uuid);
    assert.strictEqual(saved.state, "attention");
    assert.match(saved.message, /PP-000009/);
  });

  await check("a REFUSED entry is safe in Turso: it leaves the queue, and the reason and the text are kept to fix it", async () => {
    const w = await signedInWorld();
    const entry = await w.add(1);
    w.server.verdictFor[entry.client_uuid] = { status: "rejected", note: "Only an admin can add payment promises." };
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 0);
    const [line] = await w.engine.listResults();
    assert.strictEqual(line.status, "rejected");
    assert.strictEqual(line.note, "Only an admin can add payment promises.");
    assert.strictEqual(line.payload.party_name, "Supplier 1");
    assert.match(w.engine.getState().message.text, /refused: Only an admin/);
    assert.strictEqual(w.engine.getState().message.kind, "warn");
  });

  await check("an entry received but not yet in the ERP (pending) leaves the queue; a later sync finishes it", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.server.holdPosting = true;
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 0);
    assert.strictEqual((await w.engine.listResults())[0].status, "pending");
    assert.strictEqual(w.engine.getState().pendingAtServer, 1);
    w.server.holdPosting = false;
    const out = await w.engine.syncNow(); // nothing new to send, but one entry to finish
    assert.strictEqual(out.sent, 0);
    assert.deepStrictEqual(w.server.posts()[1].body.records, []);
    const [line] = await w.engine.listResults();
    assert.strictEqual(line.status, "posted");
    assert.strictEqual(line.ref, "PP-000001");
    assert.strictEqual(w.engine.getState().pendingAtServer, 0);
  });

  await check("no work, no request: an empty queue never calls the server", async () => {
    const w = await signedInWorld();
    const out = await w.engine.syncNow();
    assert.ok(out.nothing);
    assert.strictEqual(w.server.calls.length, 0);
  });

  // ---- whole-request failures ----
  await check("not signed in (401 on hello): nothing is sent, the queue is kept, the person is told", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.server.signedIn = false;
    await w.engine.syncNow();
    assert.strictEqual(w.server.posts().length, 0);
    assert.strictEqual(await queueSize(w), 1);
    assert.strictEqual(w.engine.getState().needSignIn, true);
    assert.match(w.engine.getState().message.text, /sign in/i);
    w.server.signedIn = true;
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 0);
    assert.strictEqual(w.engine.getState().needSignIn, false);
  });

  await check("the session ends between hello and the post (401 on /api/sync): the queue is kept", async () => {
    let done = false;
    const w = await signedInWorld({ wrapFetch: (real, server) => async (url, init) => {
      if (url === "/api/sync" && !done) { done = true; server.signedIn = false; }
      return real(url, init);
    } });
    await w.add(1);
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 1);
    assert.strictEqual(w.engine.getState().needSignIn, true);
    assert.strictEqual(w.server.rows.size, 0);
  });

  await check("403 (read-only account): the queue is kept and the reason is shown", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.server.failWith = { status: 403, body: { success: false, error: "Your account is READ-ONLY. Changes are not permitted." } };
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 1);
    assert.match(w.engine.getState().message.text, /READ-ONLY/);
  });

  await check("503 (Turso down / not set up): the queue is kept, the server's words are shown, a retry is planned", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.server.failWith = { status: 503, once: true, body: { ok: false, code: "turso_unavailable", error: "The sync service is not reachable right now. Your entries are safe on this device.", synced_uuids: [], conflicts: [], errors: [], results: [] } };
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 1);
    assert.match(w.engine.getState().message.text, /not reachable right now/);
    await w.timers.advance(30000);
    assert.strictEqual(await queueSize(w), 0, "the retry succeeded");
  });

  await check("a refused form token (400): a fresh one is fetched from hello and the batch goes once more", async () => {
    let hellos = 0;
    const w = await signedInWorld({ wrapFetch: (real) => async (url, init) => {
      const reply = await real(url, init);
      if (url === "/api/sync/hello" && ++hellos === 1) {
        return { status: 200, json: async () => ({ ok: true, user: ADMIN, csrf_token: "stale-token", sync_enabled: true }) };
      }
      return reply;
    } });
    await w.add(1);
    await w.engine.syncNow();
    assert.strictEqual(hellos, 2, "a second hello fetched the right token");
    assert.strictEqual(w.server.posts().length, 2);
    assert.strictEqual(w.server.posts()[0].headers["X-CSRF-Token"], "stale-token");
    assert.strictEqual(w.server.posts()[1].headers["X-CSRF-Token"], "token-1");
    assert.strictEqual(await queueSize(w), 0);
    assert.strictEqual(w.server.rows.size, 1);
  });

  await check("a form token that stays refused stops after ONE retry (no endless loop)", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.server.failWith = { status: 400, body: { error: "Invalid or expired form token. Reload the page and try again." } };
    await w.engine.syncNow();
    assert.strictEqual(w.server.posts().length, 2, "one try, one retry with a fresh token, then stop");
    assert.strictEqual(await queueSize(w), 1);
    assert.match(w.engine.getState().message.text, /Reload this page/);
  });

  await check("413 (too much at once): the queue is kept", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.server.failWith = { status: 413, body: { ok: false, code: "too_large", error: "That is too much to send at once.", synced_uuids: [], conflicts: [], errors: [], results: [] } };
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 1);
    assert.match(w.engine.getState().message.text, /too much/);
  });

  await check("an answer that is not JSON (an error page) never loses an entry", async () => {
    let first = true;
    const w = await signedInWorld({ wrapFetch: (real) => async (url, init) => {
      if (url === "/api/sync" && first) { first = false; return { status: 500, json: async () => { throw new SyntaxError("not json"); } }; }
      return real(url, init);
    } });
    await w.add(1);
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 1);
    assert.match(w.engine.getState().message.text, /unexpected answer \(HTTP 500\)/);
    await w.timers.advance(30000);
    assert.strictEqual(await queueSize(w), 0, "and the retry gets through");
  });

  await check("the add-on is not set up on the server (sync_enabled false): nothing is sent, entries stay", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.server.enabled = false;
    await w.engine.syncNow();
    assert.strictEqual(w.server.posts().length, 0);
    assert.strictEqual(await queueSize(w), 1);
    assert.match(w.engine.getState().message.text, /not set up/);
  });

  await check("the server cannot be reached: a quiet offline state and a retry that slows down to 5 minutes", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.server.down = true;
    await w.engine.syncNow();
    assert.strictEqual(w.engine.getState().online, false);
    assert.strictEqual(w.engine.badgeText(), "Offline (Queued: 1)");
    const delays = [];
    for (let i = 0; i < 6; i++) {
      const next = w.timers.waiting();
      assert.strictEqual(next.length, 1, "exactly one retry is planned");
      delays.push(next[0]);
      await w.timers.advance(next[0]);
    }
    assert.deepStrictEqual(delays, [30000, 60000, 120000, 240000, 300000, 300000]);
    w.server.down = false;
    await w.timers.advance(300000);
    assert.strictEqual(await queueSize(w), 0);
    assert.strictEqual(w.engine.badgeText(), "Online");
  });

  await check("the browser's online event cancels the waiting and sends at once", async () => {
    const w = await signedInWorld();
    w.engine.start();
    await w.settle(); // start() looks for work once; there is none yet
    await w.add(1);
    w.server.down = true;
    await w.engine.syncNow();
    assert.deepStrictEqual(w.timers.waiting(), [30000]);
    w.server.down = false;
    await w.fire("online");
    assert.strictEqual(await queueSize(w), 0);
    assert.deepStrictEqual(w.timers.waiting(), [], "no leftover retry");
  });

  await check("a request that never answers is cut off after 60 seconds and the entry stays", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.server.hang = true;
    const running = w.engine.syncNow();
    await flush();
    assert.strictEqual(w.engine.badgeText(), "Syncing...");
    await w.timers.advance(60000);
    const outcome = await running;
    assert.ok(outcome.offline);
    assert.strictEqual(await queueSize(w), 1);
    assert.strictEqual(w.engine.badgeText(), "Offline (Queued: 1)");
  });

  await check("the browser's own fetch is used even after the page replaces window.fetch", async () => {
    const w = await signedInWorld();
    await w.add(1);
    let patchedCalls = 0;
    w.env.fetch = async () => { patchedCalls += 1; throw new Error("the page's patched fetch must not be used"); };
    await w.engine.syncNow();
    assert.strictEqual(patchedCalls, 0);
    assert.strictEqual(await queueSize(w), 0);
  });

  // ---- size, order, edits ----
  await check("60 entries go in batches of 25 / 25 / 10, oldest first, and all of them leave the device", async () => {
    const w = await signedInWorld();
    for (let i = 1; i <= 60; i++) { await w.add(i); w.world.clock += 10; }
    await w.engine.syncNow();
    const sizes = w.server.posts().map((p) => p.body.records.length);
    assert.deepStrictEqual(sizes, [25, 25, 10]);
    const order = w.server.posts().flatMap((p) => p.body.records.map((r) => r.payload.party_name));
    assert.strictEqual(order[0], "Supplier 1");
    assert.strictEqual(order[59], "Supplier 60");
    assert.strictEqual(w.server.rows.size, 60);
    assert.strictEqual(await queueSize(w), 0);
    assert.strictEqual((await w.engine.listResults()).length, 20, "only the last 20 answers are kept");
  });

  await check("the answer to batch 2 is lost: batch 1 is cleaned, 35 stay, and they arrive once (60 rows, not 75)", async () => {
    const w = await signedInWorld();
    for (let i = 1; i <= 60; i++) { await w.add(i); w.world.clock += 10; }
    w.server.onPost = () => { if (w.server.posts().length === 2) w.server.loseAnswers = 1; };
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 35, "batch 1 confirmed, batch 2 unconfirmed, batch 3 not sent");
    assert.strictEqual(w.server.rows.size, 50, "the server saved batch 2 even though the answer was lost");
    await w.timers.advance(30000);
    assert.strictEqual(await queueSize(w), 0);
    assert.strictEqual(w.server.rows.size, 60, "nothing doubled");
  });

  await check("an entry edited while it is on its way is NOT thrown away: its newer version is sent next", async () => {
    const w = await signedInWorld();
    const entry = await w.add(1);
    let edit = null;
    w.server.onPost = () => {
      w.world.clock += 1000;
      edit = w.engine.updateEntry(entry.client_uuid, w.promise(2), { title: "Supplier 2" });
    };
    await w.engine.syncNow();
    await edit;
    const left = await w.store.get("queue", entry.client_uuid);
    assert.ok(left, "the edited entry is still on the device");
    assert.strictEqual(left.payload.party_name, "Supplier 2");
    w.server.onPost = null;
    await w.timers.advance(0);
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 0);
    assert.strictEqual(w.server.rows.size, 1);
  });

  await check("updateEntry on an entry that is gone says so", async () => {
    const w = await signedInWorld();
    await assert.rejects(() => w.engine.updateEntry("00000000-0000-4000-8000-0000000000ff", w.promise(1)), (e) => e.code === "not_found");
  });

  await check("a person can delete an entry from the device, and nothing is sent for it", async () => {
    const w = await signedInWorld();
    const entry = await w.add(1);
    await w.engine.removeEntry(entry.client_uuid);
    assert.strictEqual(await queueSize(w), 0);
    await w.engine.syncNow();
    assert.strictEqual(w.server.calls.length, 0);
  });

  // ---- two syncs, two tabs, two people ----
  await check("two syncNow calls at the same moment run ONE send", async () => {
    const w = await signedInWorld();
    await w.add(1);
    const [a, b] = await Promise.all([w.engine.syncNow(), w.engine.syncNow()]);
    assert.ok([a, b].some((o) => o.skipped === "busy"));
    assert.strictEqual(w.server.posts().length, 1);
    assert.strictEqual(w.server.rows.size, 1);
  });

  await check("another tab already sending (Web Lock held): this tab does not send", async () => {
    const w = await signedInWorld({ locks: { request: (name, opts, fn) => Promise.resolve(fn(null)) } });
    await w.add(1);
    const out = await w.engine.syncNow();
    assert.strictEqual(out.skipped, "another tab is sending");
    assert.strictEqual(w.server.calls.length, 0);
  });

  await check("tabs tell each other: a change in one tab refreshes the count in another", async () => {
    const channels = [];
    class FakeChannel {
      constructor() { channels.push(this); }
      postMessage(m) { channels.filter((c) => c !== this).forEach((c) => c.onmessage && c.onmessage({ data: m })); }
      close() {}
    }
    const store = memoryStore();
    const a = await signedInWorld({ store, channel: FakeChannel });
    const b = makeEngine({ localStorage: memoryLocalStorage(), navigator: { onLine: true } }, { store, channel: FakeChannel, online: () => true, timers: fakeTimers() });
    b.start();
    await flush();
    await a.add(1);
    await flush();
    await flush();
    assert.strictEqual(b.getState().queued, 1);
  });

  await check("entries typed by someone else wait for that person; the signed-in person sends only their own", async () => {
    const w = await signedInWorld();
    await w.add(1); // typed by ali (id 7)
    w.server.user = { id: 8, username: "sara", role: "admin" };
    await w.engine.setUser(w.server.user);
    await w.add(2); // typed by sara
    await w.engine.syncNow();
    assert.strictEqual(w.server.rows.size, 1);
    assert.strictEqual([...w.server.rows.values()][0].payload.party_name, "Supplier 2");
    const left = await w.store.getAll("queue");
    assert.strictEqual(left.length, 1);
    assert.strictEqual(left[0].owner_name, "ali");
    assert.strictEqual(w.engine.getState().foreign, 1);
    w.server.user = ADMIN;
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 0);
    assert.strictEqual(w.server.rows.size, 2);
  });

  await check("after Log out nobody can add entries; entries already waiting stay and still go out for their owner", async () => {
    const w = await signedInWorld();
    await w.add(1);
    await w.engine.signedOut();
    assert.strictEqual(await w.engine.getUser(), null);
    await assert.rejects(() => w.engine.addEntry("payment_promise", w.promise(2)), (e) => e.code === "no_user");
    assert.strictEqual(await queueSize(w), 1);
    // a fresh engine on the same storage (the next page load) still knows nobody is signed in
    const again = makeEngine(w.env, { store: w.store, timers: w.timers, channel: null, locks: null, online: () => true, now: () => w.world.clock });
    assert.strictEqual(await again.getUser(), null);
    // the owner signs in again (an ERP page tells the boot script)
    await again.setUser(ADMIN);
    assert.strictEqual((await again.getUser()).id, 7);
    await again.syncNow();
    assert.strictEqual(await queueSize(w), 0);
  });

  // ---- found by deliberately breaking the code (mutation testing): each guard must work ALONE ----
  await check("the log-out mark alone blocks the next page, even though the remembered user was not deleted yet", async () => {
    const w = await signedInWorld();
    // the click wrote the mark at once; the page was left before the browser finished deleting the remembered user
    w.local.setItem("ams_signed_out", "1");
    assert.ok(await w.store.get("meta", "user"), "the remembered user is still there");
    const next = w.nextPage();
    assert.strictEqual(await next.getUser(), null);
    await assert.rejects(() => next.addEntry("payment_promise", w.promise(1)), (e) => e.code === "no_user");
    assert.strictEqual(await queueSize(w), 0);
  });

  await check("Log out deletes the remembered user, so nobody is signed in even if the mark is lost", async () => {
    const w = await signedInWorld();
    await w.engine.signedOut();
    assert.strictEqual(await w.store.get("meta", "user"), undefined);
    w.local.removeItem("ams_signed_out"); // the browser's small storage was cleared, its database was not
    assert.strictEqual(await w.nextPage().getUser(), null);
  });

  await check("when the server says someone is signed in, the log-out mark is lifted and the waiting entries go out", async () => {
    const w = await signedInWorld();
    await w.add(1);
    await w.engine.signedOut();
    assert.ok(w.local.getItem("ams_signed_out"));
    await w.engine.syncNow(); // the server still holds the session: the log-out request never reached it
    assert.strictEqual(w.local.getItem("ams_signed_out"), null);
    assert.strictEqual((await w.engine.getUser()).id, 7);
    assert.strictEqual(await queueSize(w), 0);
  });

  await check("a 200 whose body says ok:false is not an answer: nothing is removed, even if it lists ids", async () => {
    const w = await signedInWorld();
    const entry = await w.add(1);
    w.server.failWith = { status: 200, body: { ok: false, synced_uuids: [entry.client_uuid], conflicts: [], errors: [], results: [] }, once: true };
    await w.engine.syncNow();
    assert.strictEqual(await queueSize(w), 1);
    assert.match(w.engine.getState().message.text, /unexpected answer/);
  });

  await check("an answer about the OLD version of an entry edited on its way does not blame the new version", async () => {
    for (const kind of ["conflict", "error"]) {
      const w = await signedInWorld();
      const entry = await w.add(1);
      if (kind === "conflict") w.server.conflictFor[entry.client_uuid] = { code: "already_posted", message: "Already added as PP-000009." };
      else w.server.errorFor[entry.client_uuid] = { code: "invalid_record", message: "The old version is bad.", retry: false };
      let edit = null;
      w.server.onPost = () => {
        w.world.clock += 1000;
        edit = w.engine.updateEntry(entry.client_uuid, w.promise(2), { title: "Supplier 2" });
      };
      await w.engine.syncNow();
      await edit;
      const left = await w.store.get("queue", entry.client_uuid);
      assert.strictEqual(left.state, "waiting", kind + ": the new version is not marked 'needs fixing'");
      assert.strictEqual(left.payload.party_name, "Supplier 2");
      assert.strictEqual(left.message, "");
    }
  });

  await check("an answer about an entry that is already finished never replaces it with a stale one", async () => {
    const w = await signedInWorld();
    const old = "00000000-0000-4000-8000-0000000000aa";
    const stamp = "2026-12-22T09:00:00.000Z";
    await w.store.put("results", { client_uuid: old, owner_id: 7, entity_type: "payment_promise", title: "Old one", status: "posted", ref: "PP-000042", note: "", at: stamp });
    w.server.rows.set(old, { client_uuid: old, owner: 7, status: "pending", updated_at: stamp, ref: null, note: null });
    w.server.verdictFor[old] = { status: "rejected", note: "a stale verdict" };
    await w.add(1);
    await w.engine.syncNow();
    const line = await w.store.get("results", old);
    assert.strictEqual(line.status, "posted");
    assert.strictEqual(line.ref, "PP-000042");
  });

  await check("after a success the waiting time starts again at 30 seconds", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.server.down = true;
    await w.engine.syncNow();
    assert.deepStrictEqual(w.timers.waiting(), [30000]);
    await w.timers.advance(30000);
    assert.deepStrictEqual(w.timers.waiting(), [60000]);
    w.server.down = false;
    await w.timers.advance(60000);
    assert.strictEqual(await queueSize(w), 0, "the retry got through");
    assert.deepStrictEqual(w.timers.waiting(), [], "nothing left to wait for");
    await w.add(2);
    w.server.down = true;
    await w.engine.syncNow();
    assert.deepStrictEqual(w.timers.waiting(), [30000], "a new trouble starts at the short wait again");
  });

  // ---- housekeeping ----
  await check("answers: the last 20 are kept; 'Clear answers' keeps lines still waiting for the ERP", async () => {
    const w = await signedInWorld();
    for (let i = 1; i <= 23; i++) { await w.add(i); w.world.clock += 1000; await w.engine.syncNow(); }
    assert.strictEqual((await w.engine.listResults()).length, 20);
    await w.add(99);
    w.server.holdPosting = true;
    await w.engine.syncNow();
    await w.engine.clearResults();
    const left = await w.engine.listResults();
    assert.strictEqual(left.length, 1);
    assert.strictEqual(left[0].status, "pending");
  });

  await check("a 'received' line that never turns into an answer is forgotten after 3 days and stops causing requests", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.server.holdPosting = true;
    await w.engine.syncNow();
    assert.strictEqual(w.engine.getState().pendingAtServer, 1);
    w.world.clock += 4 * 24 * 3600 * 1000;
    const before = w.server.calls.length;
    const out = await w.engine.syncNow();
    assert.ok(out.nothing, "an expired line is not worth a request");
    assert.strictEqual(w.server.calls.length, before);
    assert.strictEqual(w.engine.getState().pendingAtServer, 0, "and the Sync Now button goes away");
  });

  await check("opening a page (start) sends what is waiting; saving while online and coming back to the tab do too", async () => {
    const w = await signedInWorld();
    await w.add(1);
    w.engine.start();
    await w.settle();
    assert.strictEqual(await queueSize(w), 0, "start() synced");
    await w.engine.addEntry("payment_promise", w.promise(2));
    await w.settle();
    assert.strictEqual(await queueSize(w), 0, "saving while online sends it by itself");
    w.world.online = false;
    await w.engine.addEntry("payment_promise", w.promise(3));
    w.world.online = true;
    (w.doc.listeners.visibilitychange || []).forEach((f) => f());
    await w.settle();
    assert.strictEqual(await queueSize(w), 0, "visibilitychange synced");
    assert.strictEqual(w.server.rows.size, 3);
  });

  await check("with the connection off and entries waiting, Sync Now makes no request and says why", async () => {
    const w = await signedInWorld();
    w.world.online = false;
    await w.engine.addEntry("payment_promise", w.promise(1));
    const out = await w.engine.syncNow();
    assert.ok(out.offline);
    assert.strictEqual(w.server.calls.length, 0);
    assert.match(w.engine.getState().message.text, /No connection/);
  });

  await check("the timestamps the server will read are always in the exact format 2026-12-22T09:30:00.123Z", async () => {
    const w = await signedInWorld();
    w.world.clock = Date.parse("2026-12-22T09:30:00.007Z");
    const e = await w.add(1);
    assert.match(e.created_at, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);
    assert.strictEqual(e.created_at, "2026-12-22T09:30:00.007Z");
  });

  // ------------------------------------------------------------- report ----
  const total = passed + failures.length;
  if (failures.length) {
    console.log("FAILED " + failures.length + " of " + total + " checks:\n");
    failures.forEach((f, i) => console.log("  " + (i + 1) + ") " + f + "\n"));
    process.exit(1);
  }
  console.log(passed + "/" + total + " checks passed");
}

main().catch((err) => { console.log("CRASH: " + ((err && err.stack) || err)); process.exit(1); });
