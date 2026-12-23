/* AMS offline queue.
 *
 * What this file does, in plain words:
 *   - keeps the entries a person typed while there was no signal (the "waiting list") in the
 *     browser's own storage (IndexedDB) on THIS device - never on the server's disk;
 *   - sends them to POST /api/sync when the connection is back (the "online" event, opening a
 *     page, coming back to the tab, or the Sync Now button);
 *   - takes an entry off the waiting list ONLY when the server lists its id in synced_uuids,
 *     i.e. it is safe in Turso.  Then the device holds nothing of it any more except one short
 *     line of the answer (added to the ERP as PP-000123 / refused because ...), 20 at most;
 *   - never makes a duplicate: every entry has its own id (a UUID made on the device).  If an
 *     answer gets lost and the entry is sent again, the server recognises the id and answers
 *     "already have it" instead of adding it a second time.
 *
 * It has no page (DOM) code, so it can be tested without a browser.  In a browser it becomes
 * window.AMSOffline; tests call require(...)(fakeEnvironment, options).
 *
 * Contract with the server (sdlc-software-development-loop-cycle/09_API_AND_INTERFACE_SPEC.md, section 7):
 *   GET  /api/sync/hello -> {ok, user:{id,username,role}, csrf_token, sync_enabled}   or 401
 *   POST /api/sync       {device_id, records:[{client_uuid, entity_type, payload, created_at,
 *                         updated_at, deleted_at}]}   (at most 25 per request)
 *                        -> {ok, synced_uuids, conflicts, errors, results}
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) {
    module.exports = factory; // tests: require() gives the maker, the test passes in fakes
  } else {
    root.AMSOffline = factory(root); // browser: one shared engine per page
  }
})(typeof self !== "undefined" ? self : this, function create(env, options) {
  "use strict";
  env = env || {};
  options = options || {};

  // ------------------------------------------------------------ settings ----
  var MAX_BATCH = 25; // the server takes at most 25 entries per request
  var MAX_PAYLOAD_BYTES = 8 * 1024; // ... and at most 8 KB per entry
  var RESULTS_KEPT = 20; // short lines of the server's answers kept on the device
  var PENDING_EXPIRES_MS = 3 * 24 * 3600 * 1000; // a "received, not yet added to the ERP" line is forgotten after 3 days
  var REQUEST_TIMEOUT_MS = options.requestTimeoutMs || 60000;
  var RETRY_STEPS_MS = options.retrySteps || [30000, 60000, 120000, 240000, 300000];
  var SOON_MS = options.soonMs === undefined ? 400 : options.soonMs;
  var DB_NAME = "ams-offline";
  var DB_VERSION = 1;
  var STORES = ["queue", "results", "meta"];

  // The browser's own fetch, taken NOW.  templates/layout.html later replaces window.fetch with
  // a version that stamps the page's form token on every POST; that token can be older than the
  // one /api/sync/hello hands out, so this engine keeps using the original function.
  var rawFetch = options.fetch || env.fetch;
  var nativeFetch = rawFetch ? rawFetch.bind(env) : null;
  var timers = options.timers || {
    setTimeout: function (fn, ms) { return setTimeout(fn, ms); },
    clearTimeout: function (id) { return clearTimeout(id); }
  };

  function QueueError(code, message) {
    this.name = "QueueError";
    this.code = code;
    this.message = message;
  }
  QueueError.prototype = Object.create(Error.prototype);
  QueueError.prototype.constructor = QueueError;

  function NetworkError(cause) {
    this.name = "NetworkError";
    this.cause = cause;
    this.message = "The server could not be reached.";
  }
  NetworkError.prototype = Object.create(Error.prototype);
  NetworkError.prototype.constructor = NetworkError;

  // ---------------------------------------------------------------- times ----
  function nowMs() { return options.now ? options.now() : Date.now(); }
  function iso(ms) { return new Date(ms).toISOString(); } // 2026-12-22T09:30:00.123Z: exactly what the server wants

  function makeUuid() {
    if (options.uuid) return options.uuid();
    var c = env.crypto;
    if (c && typeof c.randomUUID === "function") return c.randomUUID();
    var b = new Uint8Array(16);
    if (c && typeof c.getRandomValues === "function") {
      c.getRandomValues(b);
    } else {
      for (var i = 0; i < 16; i++) b[i] = Math.floor(Math.random() * 256); // last resort
    }
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    var h = Array.prototype.map.call(b, function (x) { return (x + 256).toString(16).slice(1); }).join("");
    return h.slice(0, 8) + "-" + h.slice(8, 12) + "-" + h.slice(12, 16) + "-" + h.slice(16, 20) + "-" + h.slice(20);
  }

  function byteLength(text) {
    if (typeof TextEncoder !== "undefined") return new TextEncoder().encode(text).length;
    return unescape(encodeURIComponent(text)).length;
  }

  // -------------------------------------------------------------- storage ----
  // The storage object has the same few methods whether it sits on IndexedDB (browsers) or in
  // memory (tests):  getAll, get, put, delete, count, clear, update.
  // update(name, key, fn): read, decide, write - in ONE transaction.  fn(old) returns
  //   undefined = leave it,  null = delete it,  an object = store it.
  function idbStore(indexedDB) {
    var opening = null;

    function open() {
      if (opening) return opening;
      opening = new Promise(function (resolve, reject) {
        if (!indexedDB) {
          reject(new QueueError("storage_unavailable", "This browser cannot keep entries while offline (is it in private mode?)."));
          return;
        }
        var request;
        try {
          request = indexedDB.open(DB_NAME, DB_VERSION);
        } catch (err) {
          reject(new QueueError("storage_unavailable", "This browser cannot keep entries while offline (is it in private mode?)."));
          return;
        }
        request.onupgradeneeded = function () {
          var db = request.result;
          if (!db.objectStoreNames.contains("queue")) db.createObjectStore("queue", { keyPath: "client_uuid" });
          if (!db.objectStoreNames.contains("results")) db.createObjectStore("results", { keyPath: "client_uuid" });
          if (!db.objectStoreNames.contains("meta")) db.createObjectStore("meta", { keyPath: "key" });
        };
        request.onsuccess = function () {
          var db = request.result;
          db.onversionchange = function () { db.close(); opening = null; };
          resolve(db);
        };
        request.onerror = function () {
          opening = null;
          reject(new QueueError("storage_unavailable", "This browser cannot keep entries while offline (is it in private mode?)."));
        };
        request.onblocked = function () { /* another tab holds an older version: wait */ };
      });
      return opening;
    }

    // Run one transaction.  work(objectStore, done) starts the requests; done(value) sets the answer.
    function run(name, mode, work) {
      return open().then(function (db) {
        return new Promise(function (resolve, reject) {
          var answer;
          var tx;
          try {
            tx = db.transaction(name, mode);
          } catch (err) {
            reject(new QueueError("storage_failed", "The browser storage could not be used."));
            return;
          }
          tx.oncomplete = function () { resolve(answer); };
          tx.onerror = function () { reject(tx.error || new QueueError("storage_failed", "The browser storage could not be used.")); };
          tx.onabort = function () { reject(tx.error || new QueueError("storage_failed", "The browser storage could not be used.")); };
          work(tx.objectStore(name), function (value) { answer = value; });
        });
      });
    }

    return {
      getAll: function (name) {
        return run(name, "readonly", function (os, done) {
          var r = os.getAll();
          r.onsuccess = function () { done(r.result); };
        });
      },
      get: function (name, key) {
        return run(name, "readonly", function (os, done) {
          var r = os.get(key);
          r.onsuccess = function () { done(r.result); };
        });
      },
      put: function (name, value) {
        return run(name, "readwrite", function (os) { os.put(value); });
      },
      delete: function (name, key) {
        return run(name, "readwrite", function (os) { os.delete(key); });
      },
      count: function (name) {
        return run(name, "readonly", function (os, done) {
          var r = os.count();
          r.onsuccess = function () { done(r.result); };
        });
      },
      clear: function (name) {
        return run(name, "readwrite", function (os) { os.clear(); });
      },
      update: function (name, key, fn) {
        return run(name, "readwrite", function (os, done) {
          var r = os.get(key);
          r.onsuccess = function () {
            var next = fn(r.result);
            if (next === null) os.delete(key);
            else if (next !== undefined) os.put(next);
            done(next === undefined ? r.result : next);
          };
        });
      },
      open: open
    };
  }

  var store = options.store || idbStore(env.indexedDB);
  var opened = null;
  function ready() {
    if (!opened) {
      opened = (store.open ? store.open() : Promise.resolve()).then(function () { return true; });
      opened.catch(function () { opened = null; });
    }
    return opened;
  }

  // ---------------------------------------------------------------- state ----
  var state = {
    online: true, // best guess: the browser says so, and the last attempt did not fail on the network
    syncing: false,
    queued: 0, // every entry on this device
    attention: 0, // entries that need fixing before they can be sent
    foreign: 0, // entries typed by another user (they wait for that user to sign in)
    pendingAtServer: 0, // safe in Turso, not yet added to the ERP
    user: null, // {id, username, role}: who used this device last
    needSignIn: false,
    message: null, // {kind: ok|info|warn|error, text}
    lastSyncAt: null,
    storageOk: true
  };
  var listeners = [];
  var networkDown = false;
  var syncing = false;

  function hintOnline() {
    if (options.online) return !!options.online();
    return !(env.navigator && env.navigator.onLine === false);
  }
  function isVisible() {
    if (options.visible) return !!options.visible();
    return !(env.document && env.document.visibilityState === "hidden");
  }
  function snapshot() { return Object.assign({}, state, { user: state.user ? Object.assign({}, state.user) : null }); }
  function emit() {
    state.online = hintOnline() && !networkDown;
    var copy = snapshot();
    listeners.slice().forEach(function (fn) {
      try { fn(copy); } catch (err) { /* a broken listener must not stop the others */ }
    });
  }
  function say(kind, text) { state.message = text ? { kind: kind, text: text } : null; }

  // The three texts a person sees on the badge.
  function badgeText(s) {
    s = s || state;
    if (s.syncing) return "Syncing...";
    if (!s.online) return "Offline (Queued: " + s.queued + ")";
    return "Online";
  }

  // ----------------------------------------------------------------- meta ----
  async function metaGet(key) {
    var row = await store.get("meta", key);
    return row ? row.value : undefined;
  }
  function metaSet(key, value) { return store.put("meta", { key: key, value: value }); }

  // "This person pressed Log out on this device."  Kept in localStorage because it can be written
  // in the same instant as the click, before the browser leaves the page (IndexedDB cannot promise that).
  var SIGNED_OUT_KEY = "ams_signed_out";
  function signedOutFlag() {
    try { return !!(env.localStorage && env.localStorage.getItem(SIGNED_OUT_KEY)); } catch (err) { return false; }
  }
  function setSignedOutFlag(on) {
    try {
      if (!env.localStorage) return;
      if (on) env.localStorage.setItem(SIGNED_OUT_KEY, "1");
      else env.localStorage.removeItem(SIGNED_OUT_KEY);
    } catch (err) { /* storage blocked: the sign-in check at sending time still protects the account */ }
  }

  async function getUser() {
    if (signedOutFlag()) { state.user = null; return null; }
    if (state.user) return state.user;
    var saved = await metaGet("user");
    if (saved) state.user = saved;
    return state.user;
  }

  // Remember who is signed in (called by pages that know: templates/layout.html tells the boot script).
  async function setUser(user) {
    await ready();
    if (!user || typeof user.id !== "number" || !isFinite(user.id)) return null;
    var clean = { id: user.id, username: String(user.username || ""), role: String(user.role || "") };
    setSignedOutFlag(false);
    state.user = clean;
    state.needSignIn = false;
    await metaSet("user", clean);
    await refresh();
    return clean;
  }

  // The person pressed Log out.  Nobody can add entries on this device until someone signs in
  // (online) again.  Entries already waiting stay, and are sent when their owner signs in.
  async function signedOut() {
    setSignedOutFlag(true);
    state.user = null;
    try { await ready(); await store.delete("meta", "user"); } catch (err) { /* the flag already did the job */ }
    await refresh();
    tellOtherTabs();
  }

  async function getDeviceId() {
    var id = await metaGet("device_id");
    if (id) return id;
    id = "web-" + makeUuid().replace(/-/g, "").slice(0, 8);
    await metaSet("device_id", id);
    return id;
  }

  // -------------------------------------------------------------- counting ----
  async function refresh() {
    try {
      await ready();
      await trimResults(); // forget answers nobody will ever finish, so the Sync Now button does not hang around
      var entries = await store.getAll("queue");
      var results = await store.getAll("results");
      var user = await getUser();
      state.queued = entries.length;
      state.attention = entries.filter(function (e) { return e.state === "attention"; }).length;
      state.foreign = user ? entries.filter(function (e) { return e.owner_id !== user.id; }).length : 0;
      state.pendingAtServer = results.filter(function (r) { return r.status === "pending"; }).length;
      state.storageOk = true;
    } catch (err) {
      state.storageOk = false;
    }
    emit();
    return snapshot();
  }

  // ---------------------------------------------------------- other tabs ----
  var channel = null;
  function openChannel() {
    if (channel !== null) return channel;
    var Maker = options.channel === undefined ? env.BroadcastChannel : options.channel;
    channel = false;
    if (Maker) {
      try {
        channel = new Maker("ams-offline");
        channel.onmessage = function () { refresh(); };
      } catch (err) { channel = false; }
    }
    return channel;
  }
  function tellOtherTabs() {
    var c = openChannel();
    if (c) { try { c.postMessage("changed"); } catch (err) { /* nothing to do */ } }
  }

  // ----------------------------------------------------- the waiting list ----
  function newerThan(previous, ms) {
    var before = previous ? Date.parse(previous) : 0;
    return iso(Math.max(ms, before + 1)); // an edit is always strictly newer than what came before
  }

  var askedForPersistence = false;
  function askForPersistence() {
    if (askedForPersistence) return;
    askedForPersistence = true;
    try {
      if (env.navigator && env.navigator.storage && env.navigator.storage.persist) env.navigator.storage.persist();
    } catch (err) { /* it is only a request */ }
  }

  async function addEntry(entityType, payload, extra) {
    await ready();
    var user = await getUser();
    if (!user) {
      throw new QueueError("no_user", "Sign in to the ERP while you are online first. After that you can add entries here without a connection.");
    }
    if (typeof entityType !== "string" || !entityType || !payload || typeof payload !== "object") {
      throw new QueueError("bad_entry", "This entry cannot be saved.");
    }
    if (byteLength(JSON.stringify(payload)) > MAX_PAYLOAD_BYTES) {
      throw new QueueError("too_large", "This entry is too large to save.");
    }
    var stamp = iso(nowMs());
    var entry = {
      client_uuid: makeUuid(),
      entity_type: entityType,
      payload: payload,
      title: (extra && extra.title) || entityType,
      created_at: stamp,
      updated_at: stamp,
      deleted_at: null,
      owner_id: user.id,
      owner_name: user.username,
      state: "waiting", // waiting = will be sent; attention = needs a fix first
      code: "",
      message: "",
      attempts: 0 // how often it may have reached the server
    };
    await store.put("queue", entry);
    askForPersistence();
    await refresh();
    tellOtherTabs();
    if (hintOnline()) syncSoon("saved");
    return entry;
  }

  async function updateEntry(uuid, payload, extra) {
    await ready();
    if (!payload || typeof payload !== "object") throw new QueueError("bad_entry", "This entry cannot be saved.");
    if (byteLength(JSON.stringify(payload)) > MAX_PAYLOAD_BYTES) throw new QueueError("too_large", "This entry is too large to save.");
    var changed = null;
    await store.update("queue", uuid, function (old) {
      if (!old) return undefined;
      changed = Object.assign({}, old, {
        payload: payload,
        title: (extra && extra.title) || old.title,
        updated_at: newerThan(old.updated_at, nowMs()),
        state: "waiting",
        code: "",
        message: ""
      });
      return changed;
    });
    if (!changed) throw new QueueError("not_found", "That entry is not on this device any more.");
    await refresh();
    tellOtherTabs();
    if (hintOnline()) syncSoon("saved");
    return changed;
  }

  async function removeEntry(uuid) {
    await ready();
    await store.delete("queue", uuid);
    await refresh();
    tellOtherTabs();
  }

  async function getEntry(uuid) {
    await ready();
    return (await store.get("queue", uuid)) || null;
  }

  async function listEntries() {
    await ready();
    var all = await store.getAll("queue");
    return all.sort(function (a, b) { return a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0; });
  }

  async function listResults() {
    await ready();
    var all = await store.getAll("results");
    return all.sort(function (a, b) { return a.at < b.at ? 1 : a.at > b.at ? -1 : 0; });
  }

  async function removeResult(uuid) {
    await ready();
    await store.delete("results", uuid);
    await refresh();
    tellOtherTabs();
  }

  async function clearResults() {
    await ready();
    var all = await store.getAll("results");
    for (var i = 0; i < all.length; i++) {
      if (all[i].status !== "pending") await store.delete("results", all[i].client_uuid);
    }
    await refresh();
    tellOtherTabs();
  }

  async function trimResults() {
    var every = await store.getAll("results");
    var cutoff = iso(nowMs() - PENDING_EXPIRES_MS);
    for (var p = 0; p < every.length; p++) { // a "received, not yet added" line that never resolves is dropped
      if (every[p].status === "pending" && every[p].at < cutoff) await store.delete("results", every[p].client_uuid);
    }
    var done = every.filter(function (r) { return r.status !== "pending"; });
    done.sort(function (a, b) { return a.at < b.at ? 1 : a.at > b.at ? -1 : 0; });
    for (var i = RESULTS_KEPT; i < done.length; i++) await store.delete("results", done[i].client_uuid);
  }

  // ------------------------------------------------------------- the wire ----
  function wire(entry) {
    return {
      client_uuid: entry.client_uuid,
      entity_type: entry.entity_type,
      payload: entry.payload,
      created_at: entry.created_at,
      updated_at: entry.updated_at,
      deleted_at: entry.deleted_at || null
    };
  }

  async function request(url, init) {
    if (!nativeFetch) throw new NetworkError(new Error("no fetch"));
    var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    var timer = controller ? timers.setTimeout(function () { controller.abort(); }, REQUEST_TIMEOUT_MS) : null;
    try {
      var settings = Object.assign({ credentials: "same-origin", cache: "no-store" }, init);
      if (controller) settings.signal = controller.signal;
      var response = await nativeFetch(url, settings);
      var body = null;
      try { body = await response.json(); } catch (err) { body = null; } // an error page is not JSON
      return { status: response.status, body: body };
    } catch (err) {
      throw new NetworkError(err);
    } finally {
      if (timer !== null) timers.clearTimeout(timer);
    }
  }

  function callHello() {
    return request("/api/sync/hello", { method: "GET", headers: { Accept: "application/json" } });
  }

  function postRecords(deviceId, records, csrf) {
    return request("/api/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json", "X-CSRF-Token": csrf || "" },
      body: JSON.stringify({ device_id: deviceId, records: records.map(wire) })
    });
  }

  function indexBy(list, key) {
    var map = {};
    (Array.isArray(list) ? list : []).forEach(function (item) {
      if (item && typeof item[key] === "string") map[item[key]] = item;
    });
    return map;
  }

  function resultLine(entry, verdict) {
    var line = {
      client_uuid: entry.client_uuid,
      owner_id: entry.owner_id,
      entity_type: entry.entity_type,
      title: entry.title || entry.entity_type,
      status: verdict.status === "posted" || verdict.status === "rejected" ? verdict.status : "pending",
      ref: verdict.posted_ref || null,
      note: verdict.note || "",
      at: iso(nowMs())
    };
    if (line.status === "rejected") line.payload = entry.payload; // so the person can fix it and send it again
    return line;
  }

  // Apply the server's answer for one request.  Returns what happened, in numbers.
  async function applyAnswer(sent, body) {
    var synced = {};
    (Array.isArray(body.synced_uuids) ? body.synced_uuids : []).forEach(function (id) { synced[id] = true; });
    var conflicts = indexBy(body.conflicts, "client_uuid");
    var errors = indexBy(body.errors, "client_uuid");
    var verdicts = indexBy(body.results, "client_uuid");
    var tally = { posted: [], rejected: [], pending: 0, attention: 0, waiting: 0, unanswered: 0, sent: sent.length };
    var sentIds = {};

    for (var i = 0; i < sent.length; i++) {
      var entry = sent[i];
      var id = entry.client_uuid;
      sentIds[id] = true;
      if (synced[id]) {
        var line = resultLine(entry, verdicts[id] || { status: "pending", note: "Received." });
        await store.put("results", line); // write the answer down first ...
        await store.update("queue", id, function (current) {
          // ... then drop the entry, unless the person edited it again while it was on its way
          return current && current.updated_at === entry.updated_at ? null : undefined;
        });
        if (line.status === "posted") tally.posted.push(line.ref || line.title);
        else if (line.status === "rejected") tally.rejected.push(line.note || "refused");
        else tally.pending += 1;
      } else if (conflicts[id]) {
        var c = conflicts[id];
        await markAttention(id, entry.updated_at, c.code || "conflict", c.message || "The server kept its own copy of this entry.");
        tally.attention += 1;
      } else if (errors[id]) {
        var e = errors[id];
        if (e.retry === false) {
          await markAttention(id, entry.updated_at, e.code || "invalid_record", e.message || "The server could not accept this entry.");
          tally.attention += 1;
        } else {
          await store.update("queue", id, function (current) {
            return current ? Object.assign({}, current, { code: e.code || "", message: e.message || "" }) : undefined;
          });
          tally.waiting += 1;
        }
      } else {
        tally.unanswered += 1; // the server said nothing about it: it stays on the list
      }
    }

    // Entries received earlier but not yet added to the ERP: the answer may carry their verdict now.
    var earlier = Object.keys(verdicts).filter(function (id) { return !sentIds[id]; });
    for (var j = 0; j < earlier.length; j++) {
      var old = await store.get("results", earlier[j]);
      if (old && old.status === "pending") {
        var v = verdicts[earlier[j]];
        var upgraded = Object.assign({}, old, {
          status: v.status === "posted" || v.status === "rejected" ? v.status : "pending",
          ref: v.posted_ref || null,
          note: v.note || "",
          at: iso(nowMs())
        });
        await store.put("results", upgraded);
        if (upgraded.status === "posted") tally.posted.push(upgraded.ref || upgraded.title);
        else if (upgraded.status === "rejected") tally.rejected.push(upgraded.note || "refused");
      }
    }
    await trimResults();
    return tally;
  }

  function markAttention(id, sentUpdatedAt, code, message) {
    return store.update("queue", id, function (current) {
      if (!current || current.updated_at !== sentUpdatedAt) return undefined; // edited meanwhile: its new version is untouched
      return Object.assign({}, current, { state: "attention", code: code, message: message });
    });
  }

  function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }

  function summarise(total) {
    var parts = [];
    if (total.posted.length) {
      var shown = total.posted.slice(0, 3).join(", ");
      var more = total.posted.length > 3 ? " and " + (total.posted.length - 3) + " more" : "";
      parts.push("Added to the ERP: " + shown + more + ".");
    }
    if (total.rejected.length) {
      parts.push(plural(total.rejected.length, "entry was", "entries were") + " refused: " + total.rejected[0] + (total.rejected.length > 1 ? " (more under Waiting entries)" : ""));
    }
    if (total.pending) parts.push(plural(total.pending, "entry is", "entries are") + " saved and will be added to the ERP shortly.");
    if (total.waiting) parts.push(plural(total.waiting, "entry", "entries") + " could not be saved yet. We will try again.");
    if (total.attention) parts.push(plural(total.attention, "entry needs", "entries need") + " fixing (open Waiting entries).");
    if (total.unanswered) parts.push("The server did not confirm " + plural(total.unanswered, "entry", "entries") + ". They stay on this device.");
    var kind = total.rejected.length || total.attention || total.unanswered || total.waiting ? "warn" : "ok";
    return { kind: kind, text: parts.join(" ") };
  }

  // -------------------------------------------------------------- syncing ----
  var retryIndex = 0;
  var retryTimer = null;
  var soonTimer = null;

  function clearRetry() {
    if (retryTimer !== null) { timers.clearTimeout(retryTimer); retryTimer = null; }
  }
  function scheduleRetry() {
    if (retryTimer !== null) return;
    var delay = RETRY_STEPS_MS[Math.min(retryIndex, RETRY_STEPS_MS.length - 1)];
    retryIndex += 1;
    retryTimer = timers.setTimeout(function () {
      retryTimer = null;
      syncNow({ reason: "retry" }).catch(function () { /* the next trigger tries again */ });
    }, delay);
  }
  function syncSoon(reason) {
    if (soonTimer !== null) return;
    soonTimer = timers.setTimeout(function () {
      soonTimer = null;
      syncNow({ reason: reason }).catch(function () { /* the next trigger tries again */ });
    }, SOON_MS);
  }

  function chunksOf(list, size) {
    var out = [];
    for (var i = 0; i < list.length; i += size) out.push(list.slice(i, i + size));
    return out;
  }

  var OFFLINE_TEXT = "No connection. Your entries are saved on this device and are sent automatically when it is back.";
  var SIGN_IN_TEXT = "Please sign in again, then press Sync Now. Your entries are safe on this device.";

  async function runOnce() {
    var entries = await store.getAll("queue");
    var results = await store.getAll("results");
    var waiting = entries.filter(function (e) { return e.state === "waiting"; });
    var fresh = iso(nowMs() - PENDING_EXPIRES_MS);
    var pendingResults = results.filter(function (r) { return r.status === "pending" && r.at >= fresh; });
    if (!waiting.length && !pendingResults.length) return { nothing: true }; // no work, no request

    if (!hintOnline()) {
      networkDown = true;
      say("info", OFFLINE_TEXT);
      return { offline: true };
    }

    // 1. Am I signed in, and what is my fresh form token?
    var hello = await callHello(); // throws NetworkError when the server cannot be reached
    networkDown = false;
    if (hello.status === 401) {
      state.needSignIn = true;
      say("warn", (hello.body && hello.body.error) || SIGN_IN_TEXT);
      return { signIn: true };
    }
    if (hello.status !== 200 || !hello.body || hello.body.ok !== true || !hello.body.user) {
      say("error", "The server gave an unexpected answer (HTTP " + hello.status + "). Your entries are safe on this device; we will try again.");
      scheduleRetry();
      return { failed: true };
    }
    state.needSignIn = false;
    var user = hello.body.user;
    setSignedOutFlag(false);
    state.user = { id: user.id, username: String(user.username || ""), role: String(user.role || "") };
    await metaSet("user", state.user);
    if (hello.body.sync_enabled === false) {
      say("warn", "Offline sync is not set up on the server yet. Your entries stay on this device.");
      scheduleRetry();
      return { notSetUp: true };
    }

    // 2. Whose entries can this login send?  Only its own.
    var mine = waiting.filter(function (e) { return e.owner_id === user.id; })
      .sort(function (a, b) { return a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0; });
    var others = waiting.length - mine.length;
    var myPending = pendingResults.filter(function (r) { return r.owner_id === user.id; });
    if (!mine.length && !myPending.length) {
      if (others) say("warn", plural(others, "entry on this device was", "entries on this device were") + " typed by someone else. They are sent when that person signs in here.");
      return { foreign: others };
    }

    // 3. Send in batches of at most 25.
    var csrf = hello.body.csrf_token;
    var deviceId = await getDeviceId();
    var total = { posted: [], rejected: [], pending: 0, attention: 0, waiting: 0, unanswered: 0, sent: 0 };
    var batches = mine.length ? chunksOf(mine, MAX_BATCH) : [[]]; // [] = only ask the server to finish what it holds
    var stopped = null;

    for (var b = 0; b < batches.length && !stopped; b++) {
      var batch = batches[b];
      for (var k = 0; k < batch.length; k++) { // "may have reached the server" - before it is sent
        await store.update("queue", batch[k].client_uuid, function (current) {
          return current ? Object.assign({}, current, { attempts: (current.attempts || 0) + 1 }) : undefined;
        });
      }
      var reply = await postRecords(deviceId, batch, csrf);
      if (reply.status === 400 && !(reply.body && Array.isArray(reply.body.synced_uuids))) {
        // The form token was refused: ask for a fresh one and try this batch once more.
        var again = await callHello();
        if (again.status === 200 && again.body && again.body.ok === true) {
          csrf = again.body.csrf_token;
          reply = await postRecords(deviceId, batch, csrf);
        }
      }
      var body = reply.body;
      if (reply.status === 200 && body && body.ok === true) {
        var tally = await applyAnswer(batch, body);
        total.posted = total.posted.concat(tally.posted);
        total.rejected = total.rejected.concat(tally.rejected);
        total.pending += tally.pending;
        total.attention += tally.attention;
        total.waiting += tally.waiting;
        total.unanswered += tally.unanswered;
        total.sent += tally.sent;
        if (tally.unanswered || tally.waiting) stopped = "unconfirmed";
      } else if (reply.status === 401) {
        state.needSignIn = true;
        say("warn", (body && body.error) || SIGN_IN_TEXT);
        stopped = "signin";
      } else if (reply.status === 403) {
        say("error", (body && (body.error || body.message)) || "This account may not send entries.");
        stopped = "forbidden";
      } else if (reply.status === 503 && body && typeof body.error === "string") {
        say("warn", body.error);
        stopped = "retry";
      } else if (reply.status === 400) {
        say("warn", "The server did not accept the form token. Reload this page, then press Sync Now. Your entries are safe on this device.");
        stopped = "token";
      } else if (reply.status === 413) {
        say("error", "That was too much to send at once. Your entries are safe on this device.");
        stopped = "too_large";
      } else {
        say("warn", "The server gave an unexpected answer (HTTP " + reply.status + "). Your entries are safe on this device; we will try again.");
        stopped = "retry";
      }
    }

    if (!stopped || stopped === "unconfirmed") {
      var summary = summarise(total);
      if (summary.text) say(summary.kind, summary.text);
      else say("", "");
      state.lastSyncAt = iso(nowMs());
      await metaSet("last_sync_at", state.lastSyncAt);
      if (!stopped) { retryIndex = 0; clearRetry(); }
    }
    if (stopped === "retry" || stopped === "unconfirmed") scheduleRetry();
    return { sent: total.sent, stopped: stopped, total: total };
  }

  // One attempt, start to finish.  Never throws: whatever goes wrong becomes a message and a retry.
  async function attempt(opts) {
    state.syncing = true;
    emit();
    try {
      return await runOnce(opts);
    } catch (err) {
      if (err instanceof NetworkError) {
        networkDown = true;
        say("info", OFFLINE_TEXT);
        scheduleRetry();
        return { offline: true };
      }
      say("error", "Something went wrong while sending. Your entries are safe on this device; we will try again.");
      scheduleRetry();
      return { failed: true, error: err };
    }
  }

  async function syncNow(opts) {
    await ready();
    if (syncing) return { skipped: "busy" };
    syncing = true; // claimed in the same breath as the check above: two calls can never both start
    var outcome;
    try {
      var locks = options.locks === undefined ? (env.navigator && env.navigator.locks) : options.locks;
      if (locks && typeof locks.request === "function") { // one tab at a time, when the browser can tell
        outcome = await locks.request("ams-offline-sync", { ifAvailable: true }, function (lock) {
          return lock ? attempt(opts) : { skipped: "another tab is sending" };
        });
      } else {
        outcome = await attempt(opts);
      }
    } finally {
      syncing = false;
      state.syncing = false;
    }
    if (outcome && outcome.skipped) {
      emit();
    } else {
      await refresh();
      tellOtherTabs();
    }
    return outcome;
  }

  // ---------------------------------------------------------------- start ----
  var started = null;
  function start() {
    if (started) return started;
    var on = [];
    function listen(target, name, fn) {
      if (target && target.addEventListener) {
        target.addEventListener(name, fn);
        on.push(function () { target.removeEventListener(name, fn); });
      }
    }
    listen(env, "online", function () { networkDown = false; clearRetry(); retryIndex = 0; emit(); syncSoon("online"); });
    listen(env, "offline", function () { emit(); });
    listen(env.document, "visibilitychange", function () {
      if (isVisible()) refresh().then(function () { syncSoon("visible"); });
    });
    openChannel();
    refresh().then(function () { syncSoon("start"); });
    started = function stop() {
      on.forEach(function (off) { off(); });
      clearRetry();
      if (soonTimer !== null) { timers.clearTimeout(soonTimer); soonTimer = null; }
      if (channel) { try { channel.close(); } catch (err) { /* closing is best effort */ } }
      channel = null;
      started = null;
    };
    return started;
  }

  return {
    ready: ready,
    start: start,
    refresh: refresh,
    getState: snapshot,
    onChange: function (fn) {
      listeners.push(fn);
      return function () { listeners = listeners.filter(function (l) { return l !== fn; }); };
    },
    badgeText: badgeText,
    setUser: setUser,
    getUser: getUser,
    addEntry: addEntry,
    updateEntry: updateEntry,
    removeEntry: removeEntry,
    removeResult: removeResult,
    signedOut: signedOut,
    getEntry: getEntry,
    listEntries: listEntries,
    listResults: listResults,
    clearResults: clearResults,
    syncNow: syncNow,
    QueueError: QueueError,
    limits: { MAX_BATCH: MAX_BATCH, MAX_PAYLOAD_BYTES: MAX_PAYLOAD_BYTES, RESULTS_KEPT: RESULTS_KEPT }
  };
});
