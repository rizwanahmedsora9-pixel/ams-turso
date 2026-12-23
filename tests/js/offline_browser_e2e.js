// The whole offline story in a REAL browser (headless Chromium), against the REAL ERP and a fake Turso.
//
//   E2E_BASE=http://127.0.0.1:PORT E2E_CONTROL=http://127.0.0.1:PORT2 E2E_CHROME=/path/to/chrome \
//   E2E_USER=... E2E_PASS=... node tests/js/offline_browser_e2e.js
//
// tests/test_offline_sync_browser.py starts the servers, a front door that can be switched off
// (tests/offline_sync_toggle_proxy.py) and a small control address, then runs this script.  It is
// skipped unless AMS_TEST_CHROME points at a Chrome/Chromium and `puppeteer-core` can be found.
//
// What a person does, and what must happen:
//   sign in -> the offline pages are kept in the browser, the app is installable
//   no signal -> any ERP page shows the offline hub; a payment promise is saved ON THE DEVICE
//   signal back -> it is sent by itself, the device copy disappears, the ERP has exactly one promise
//   the answer is lost on the way -> the entry stays, is sent again, and STILL only one promise exists
//   the sync service is down -> the entry stays and goes through on the next try
//   log out -> nobody can add entries on that device until someone signs in again
"use strict";

const assert = require("assert");
const puppeteer = require("puppeteer-core");

const BASE = process.env.E2E_BASE;
const CONTROL = process.env.E2E_CONTROL;
const USER = process.env.E2E_USER;
const PASS = process.env.E2E_PASS;
const ARGS = JSON.parse(process.env.E2E_CHROME_ARGS || '["--no-sandbox","--disable-gpu"]');
const SHOTS = process.env.E2E_SHOTS || "";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const consoleLines = [];
const pageErrors = [];
let passed = 0;
let current = "(starting)";

async function ctl(path) {
  const response = await fetch(CONTROL + path);
  if (!response.ok) throw new Error("control " + path + " -> HTTP " + response.status);
  return response.json();
}
const serverState = () => ctl("/state");

async function until(check, what, timeout) {
  const end = Date.now() + (timeout || 20000);
  let last;
  for (;;) {
    try {
      last = await check();
      if (last) return last;
    } catch (err) {
      last = err;
    }
    if (Date.now() > end) throw new Error("timed out waiting for: " + what + (last instanceof Error ? " (" + last.message + ")" : ""));
    await sleep(100);
  }
}

async function step(name, fn) {
  current = name;
  await fn();
  passed += 1;
}

const badge = (page) => page.$eval("#ams-sync-badge .ams-sb-label", (el) => el.textContent);
const note = (page) => page.$eval("#ams-sync-badge .ams-sb-note", (el) => (el.hidden ? "" : el.textContent)).catch(() => "");
const waitBadge = (page, text, timeout) => until(async () => (await badge(page)) === text, 'badge "' + text + '"', timeout);
const pakistan = (ms) => new Date(ms + 5 * 3600 * 1000).toISOString().slice(0, 16);

async function readDevice(page) {
  return page.evaluate(
    () =>
      new Promise((resolve, reject) => {
        const open = indexedDB.open("ams-offline");
        open.onerror = () => reject(open.error);
        open.onsuccess = () => {
          const db = open.result;
          const names = [...db.objectStoreNames];
          const out = {};
          let left = names.length;
          const tx = db.transaction(names, "readonly");
          names.forEach((name) => {
            const request = tx.objectStore(name).getAll();
            request.onsuccess = () => {
              out[name] = request.result;
              if (--left === 0) { db.close(); resolve(out); }
            };
          });
        };
      })
  );
}

async function shellCaches(page) {
  return page.evaluate(async () => {
    const out = {};
    for (const name of await caches.keys()) {
      out[name] = (await (await caches.open(name)).keys()).map((request) => new URL(request.url).pathname).sort();
    }
    return out;
  });
}

async function fillPromise(page, values) {
  await page.waitForSelector("#promise-form:not([hidden]) #f-party_name:not([disabled])");
  await page.type("#f-party_name", values.name);
  await page.select("#f-party_type", values.type);
  await page.type("#f-amount", values.amount);
  await page.$eval("#f-due_at", (el, value) => { el.value = value; el.dispatchEvent(new Event("input", { bubbles: true })); }, values.due);
  if (values.note) await page.type("#f-note", values.note);
}

async function savePromise(page, values) {
  await fillPromise(page, values);
  await page.click("#f-save");
  await page.waitForSelector("#form-done:not([hidden])");
}

async function shot(page, name) {
  if (SHOTS) await page.screenshot({ path: SHOTS + "/" + name + ".png" });
}

// Is the element really on the screen?  The HTML "hidden" flag alone proves nothing: a stylesheet
// that says "display: flex" quietly overrides it, and the person sees an empty box.
const visible = (page, selector) =>
  page.$eval(selector, (el) => {
    const style = getComputedStyle(el);
    return style.display !== "none" && style.visibility !== "hidden" && el.getClientRects().length > 0;
  });

// Everything that carries the "hidden" flag must really be hidden.
async function sweep(page, where) {
  const leaks = await page.evaluate(() =>
    [...document.querySelectorAll("[hidden]")]
      .filter((el) => getComputedStyle(el).display !== "none")
      .map((el) => (el.id ? "#" + el.id : el.tagName.toLowerCase() + (el.className ? "." + String(el.className).split(" ")[0] : "")))
  );
  assert.deepStrictEqual(leaks, [], where + ": these carry the hidden flag but are still on the screen");
}

async function main() {
  const browser = await puppeteer.launch({ executablePath: process.env.E2E_CHROME, args: ARGS, headless: "shell" });
  const page = await browser.newPage();
  page.on("pageerror", (err) => pageErrors.push(String(err && err.message ? err.message : err)));
  page.on("console", (msg) => consoleLines.push(msg.type() + ": " + msg.text()));
  const due = pakistan(Date.now() + 3 * 86400000);

  try {
    await step("sign in with the ERP's own login page", async () => {
      await page.goto(BASE + "/login");
      await page.type('input[name="username"]', USER);
      await page.type('input[name="password"]', PASS);
      await Promise.all([page.waitForNavigation(), page.click('button[type="submit"]')]);
      assert.ok(!page.url().includes("/login"), "still on the login page: " + page.url());
    });

    await step("every ERP page now carries the badge, saying Online, and the queue knows who is signed in", async () => {
      await page.goto(BASE + "/");
      await page.waitForSelector("#ams-sync-badge");
      assert.strictEqual(await badge(page), "Online");
      const who = await page.$eval("script[data-ams-boot]", (el) => ({ name: el.dataset.userName, role: el.dataset.userRole }));
      assert.deepStrictEqual(who, { name: USER, role: "admin" });
      await until(async () => (await readDevice(page)).meta.some((m) => m.key === "user"), "the signed-in user remembered on the device");
      assert.strictEqual(await visible(page, "#ams-sync-badge .ams-sb-sync"), false, "no Sync Now button while nothing waits");
      assert.strictEqual(await visible(page, "#ams-sync-badge .ams-sb-note"), false, "no empty message box");
      assert.strictEqual(await page.evaluate(() => window.fetch.__amsCsrfPatched === true), true, "this page carries the ERP layout's own fetch patch");
      await sweep(page, "ERP home");
      await shot(page, "08-erp-home");
    });

    await step("the service worker takes over and keeps exactly the offline shell (13 files), nothing else", async () => {
      await page.evaluate(() => navigator.serviceWorker.ready.then(() => true));
      await until(() => page.evaluate(() => !!navigator.serviceWorker.controller), "the page being controlled by the service worker");
      const kept = await shellCaches(page);
      const names = Object.keys(kept);
      assert.strictEqual(names.length, 1, JSON.stringify(names));
      assert.match(names[0], /^ams-shell-[0-9a-f]{12}$/);
      const build = names[0].slice("ams-shell-".length);
      const urlBuild = await page.$eval("script[data-ams-boot]", (el) => new URL(el.src).searchParams.get("v"));
      assert.strictEqual(urlBuild, build, "the layout's file version and the service worker's build are the same");
      assert.deepStrictEqual(kept[names[0]], [
        "/manifest.json", "/offline", "/offline/outbox", "/offline/promise", "/pwa/icons/apple-touch-icon.png",
        "/pwa/icons/icon-192.png", "/pwa/icons/icon-512.png", "/pwa/icons/icon-maskable-512.png", "/pwa/offline-kinds.js",
        "/pwa/offline-pages.js", "/pwa/offline-queue.js", "/pwa/offline.css", "/pwa/pwa-boot.js"
      ]);
    });

    await step("the browser agrees the app is installable (no installability errors)", async () => {
      const session = await page.target().createCDPSession();
      const result = await session.send("Page.getInstallabilityErrors");
      assert.deepStrictEqual(result.installabilityErrors, []);
      const manifest = await page.evaluate(async () => (await fetch(document.querySelector('link[rel="manifest"]').href)).json());
      assert.strictEqual(manifest.display, "standalone");
      assert.strictEqual(manifest.start_url, "/");
      await session.detach();
    });

    await step("a normal ERP page is never kept: it always comes from the server", async () => {
      const response = await page.goto(BASE + "/clients");
      assert.strictEqual(response.status(), 200);
      const kept = await shellCaches(page);
      assert.strictEqual(Object.values(kept)[0].length, 13, "still only the shell");
      assert.ok(!JSON.stringify(kept).includes("/clients"));
    });

    await step("the main offline page, opened directly, shows no stray controls", async () => {
      await page.goto(BASE + "/offline");
      await page.waitForSelector("body[data-page=hub]");
      assert.strictEqual(await visible(page, "#hub-retry"), false, "Try again belongs to the 'this page needs a connection' case only");
      assert.strictEqual(await visible(page, "#hub-reason"), false);
      assert.strictEqual(await visible(page, "#hub-count"), false, "no '0' bubble");
      assert.strictEqual(await visible(page, "#hub-ios"), false);
      assert.strictEqual(await visible(page, "#ams-sync-badge .ams-sb-note"), false);
      const offered = await page.evaluate(() => !!window.AMSInstallPrompt);
      assert.strictEqual(await visible(page, "#hub-install"), offered, "Install this app shows only when the browser has offered it");
      await sweep(page, "hub");
      await shot(page, "01a-hub-direct");
    });

    // ------------------------------------------------------------------ no signal ----
    await step("NO SIGNAL: the server is gone, and any ERP page shows the offline hub instead of an error", async () => {
      await ctl("/down");
      await page.setOfflineMode(true);
      await page.goto(BASE + "/clients");
      await page.waitForSelector("body[data-page=hub]");
      assert.match(await page.$eval("#hub-reason", (el) => el.textContent), /needs a connection/);
      assert.strictEqual(await visible(page, "#hub-retry"), true);
      assert.strictEqual(await visible(page, "#hub-reason"), true);
      assert.ok(await page.$eval("#hub-ready", (el) => /ready on this device/.test(el.textContent)));
      await sweep(page, "hub shown instead of /clients");
      await shot(page, "01-hub-offline");
    });

    await step("a payment promise is typed and saved ON THE DEVICE; the badge counts it", async () => {
      await page.click('a[href="/offline/promise"]');
      await page.waitForSelector("#promise-form");
      assert.strictEqual(await page.$eval("#form-who", (el) => el.textContent), "Saving as " + USER + ".");
      assert.strictEqual(await visible(page, "#form-done"), false);
      assert.strictEqual(await visible(page, "#form-more"), false);
      assert.strictEqual(await visible(page, "#form-blocked"), false);
      assert.strictEqual(await visible(page, "#e-party_name"), false, "no error text before Save is pressed");
      await sweep(page, "fresh form");
      // a wrong entry is refused with plain words, and nothing is saved
      await page.click("#f-save");
      assert.match(await page.$eval("#e-party_name", (el) => el.textContent), /Type the name/);
      assert.match(await page.$eval("#e-amount", (el) => el.textContent), /Type the amount/);
      assert.match(await page.$eval("#e-due_at", (el) => el.textContent), /Choose the due date/);
      assert.strictEqual(await visible(page, "#e-party_name"), true);
      assert.strictEqual(await visible(page, "#e-note"), false, "only the fields with a problem show text");
      await sweep(page, "form with errors");
      assert.strictEqual((await readDevice(page)).queue.length, 0);
      await shot(page, "02-form-errors");
      await savePromise(page, { name: "Falcon Traders", type: "Supplier", amount: "1,250.50", due, note: "First promise" });
      assert.strictEqual(await badge(page), "Offline (Queued: 1)");
      assert.match(await page.$eval("#form-done", (el) => el.textContent), /Saved on this device/);
      assert.strictEqual(await visible(page, "#promise-form"), false);
      assert.strictEqual(await visible(page, "#form-more"), true);
      await sweep(page, "form saved");
      await shot(page, "03-saved-offline");
    });

    await step("a second promise: Offline (Queued: 2)", async () => {
      await page.click('a[href="/offline/promise"]');
      await page.waitForSelector("#promise-form:not([hidden])");
      await savePromise(page, { name: "Indus Steel", type: "Party", amount: "300", due, note: "" });
      assert.strictEqual(await badge(page), "Offline (Queued: 2)");
    });

    await step("the waiting list shows both, they are in the device's storage, and the server has heard nothing", async () => {
      await page.goto(BASE + "/offline/outbox");
      await page.waitForSelector("#ob-list li");
      assert.strictEqual((await page.$$("#ob-list li")).length, 2);
      assert.strictEqual(await page.$eval("#ob-count", (el) => el.textContent), "2");
      assert.strictEqual(await visible(page, "#ob-count"), true);
      assert.strictEqual(await visible(page, "#ob-empty"), false);
      assert.strictEqual(await visible(page, "#ob-no-results"), true);
      assert.strictEqual(await visible(page, "#ob-clear"), false);
      await sweep(page, "waiting list");
      const device = await readDevice(page);
      assert.strictEqual(device.queue.length, 2);
      device.queue.forEach((entry) => {
        assert.strictEqual(entry.state, "waiting");
        assert.match(entry.client_uuid, /^[0-9a-f-]{36}$/);
        assert.strictEqual(entry.entity_type, "payment_promise");
      });
      const server = await serverState();
      assert.strictEqual(server.inbox.length, 0);
      assert.strictEqual(server.promises.length, 0);
      assert.ok(!server.requests.some((r) => r.startsWith("POST /api/sync")), "nothing was sent while offline");
      await shot(page, "04-outbox-waiting");
    });

    await step("closing and reopening the page keeps the entries (they live in the browser's own storage)", async () => {
      await page.reload();
      await page.waitForSelector("#ob-list li");
      assert.strictEqual((await page.$$("#ob-list li")).length, 2);
    });

    await step("a waiting entry can be changed before it is sent (newer edit wins)", async () => {
      await page.click('#ob-list li:first-child a[href^="/offline/promise?edit="]');
      await page.waitForSelector("#promise-form");
      await until(() => page.$eval("#f-party_name", (el) => el.value === "Falcon Traders"), "the form to load the waiting entry");
      assert.strictEqual(await page.$eval("#f-amount", (el) => el.value), "1250.50");
      await page.$eval("#f-note", (el) => { el.value = ""; });
      await page.type("#f-note", "Changed before sending");
      await page.click("#f-save");
      await page.waitForSelector("#form-done:not([hidden])");
      const device = await readDevice(page);
      assert.strictEqual(device.queue.length, 2, "an edit does not add an entry");
      const edited = device.queue.find((e) => e.payload.party_name === "Falcon Traders");
      assert.strictEqual(edited.payload.note, "Changed before sending");
      assert.ok(edited.updated_at > edited.created_at, "the edit is newer than the first save");
    });

    // ------------------------------------------------------------- signal is back ----
    await step("SIGNAL BACK: it is sent by itself, the badge returns to Online and the device copy is cleaned", async () => {
      await page.goto(BASE + "/offline/outbox");
      await page.waitForSelector("#ob-list li");
      await ctl("/up");
      await page.setOfflineMode(false);
      await until(async () => (await readDevice(page)).queue.length === 0, "the queue to empty by itself", 30000);
      await waitBadge(page, "Online");
      assert.match(await note(page), /Added to the ERP: PP-\d{6}, PP-\d{6}/);
      await shot(page, "05-synced");
    });

    await step("the server has exactly one inbox row and one ERP promise per entry, with the right money and times", async () => {
      const server = await serverState();
      assert.strictEqual(server.inbox.length, 2);
      assert.ok(server.inbox.every((row) => row.status === "posted" && /^PP-\d{6}$/.test(row.posted_ref)));
      assert.strictEqual(server.promises.length, 2);
      const falcon = server.promises.find((p) => p.party_name === "Falcon Traders");
      assert.strictEqual(falcon.amount, "1250.50");
      assert.strictEqual(falcon.note, "Changed before sending");
      assert.strictEqual(falcon.party_type, "Supplier");
      assert.strictEqual(falcon.due_at, due + ":00");
      assert.strictEqual(server.promises.find((p) => p.party_name === "Indus Steel").amount, "300.00");
      assert.ok(server.promises.every((p) => p.created_by === USER && p.created_events === 1));
    });

    await step("clean slate: nothing is left on the device except one short answer line per entry", async () => {
      const device = await readDevice(page);
      assert.strictEqual(device.queue.length, 0);
      assert.strictEqual(device.results.length, 2);
      device.results.forEach((line) => {
        assert.strictEqual(line.status, "posted");
        assert.match(line.ref, /^PP-\d{6}$/);
        assert.strictEqual(line.payload, undefined, "the typed details are not kept once the ERP has them");
      });
      await page.waitForSelector("#ob-empty:not([hidden])");
      assert.strictEqual((await page.$$("#ob-results li")).length, 2);
      assert.strictEqual(await visible(page, "#ob-count"), false, "no '0' bubble once everything is sent");
      assert.strictEqual(await visible(page, "#ob-empty"), true);
      assert.strictEqual(await visible(page, "#ob-no-results"), false);
      assert.strictEqual(await visible(page, "#ob-clear"), true);
      await sweep(page, "waiting list after sending");
    });

    // --------------------------------------------------------------- lost answer ----
    await step("THE ANSWER IS LOST: the server saved the entry, the device never heard back, so the entry stays", async () => {
      await ctl("/down");
      await page.setOfflineMode(true);
      await page.goto(BASE + "/offline/promise");
      await savePromise(page, { name: "Lost Answer Ltd", type: "Supplier", amount: "75.05", due, note: "" });
      assert.strictEqual(await badge(page), "Offline (Queued: 1)");
      await ctl("/up");
      await ctl("/drop-next-answer");
      await page.setOfflineMode(false);
      await until(async () => (await serverState()).dropped.length === 1, "the answer to be thrown away", 30000);
      const server = await serverState();
      assert.strictEqual(server.inbox.length, 3, "the server DID save it");
      assert.strictEqual(server.promises.length, 3);
      await until(async () => (await badge(page)) === "Offline (Queued: 1)", "the device to admit it does not know");
      assert.strictEqual((await readDevice(page)).queue.length, 1, "the device keeps the entry");
    });

    await step("Sync Now sends the SAME entry again; the server recognises it: still one promise, and the device is clean", async () => {
      await page.waitForSelector("#ams-sync-badge .ams-sb-sync:not([hidden])");
      const before = (await readDevice(page)).queue[0].client_uuid;
      await page.click("#ams-sync-badge .ams-sb-sync");
      await until(async () => (await readDevice(page)).queue.length === 0, "the queue to empty");
      await waitBadge(page, "Online");
      const server = await serverState();
      assert.strictEqual(server.inbox.length, 3, "no second inbox row");
      assert.strictEqual(server.promises.length, 3, "no second promise");
      assert.strictEqual(server.inbox.filter((r) => r.client_uuid === before).length, 1);
      assert.strictEqual(server.promises.filter((p) => p.party_name === "Lost Answer Ltd").length, 1);
      assert.strictEqual(server.requests.filter((r) => r === "POST /api/sync").length, 3, "two sends for the first two entries' batch + this one twice = 3");
    });

    // --------------------------------------------------------------- service down ----
    await step("THE SYNC SERVICE IS DOWN for a moment: the entry stays, and goes through on the next try", async () => {
      await ctl("/turso-fail-next");
      await page.goto(BASE + "/offline/promise");
      await savePromise(page, { name: "Second Chance Co", type: "Party", amount: "10", due, note: "" });
      await until(async () => /not reachable right now/.test(await note(page)), "the plain-words message");
      assert.strictEqual((await readDevice(page)).queue.length, 1);
      assert.strictEqual((await serverState()).promises.length, 3);
      await page.waitForSelector("#ams-sync-badge .ams-sb-sync:not([hidden])");
      await page.click("#ams-sync-badge .ams-sb-sync");
      await until(async () => (await readDevice(page)).queue.length === 0, "the queue to empty on the next try");
      const server = await serverState();
      assert.strictEqual(server.inbox.length, 4);
      assert.strictEqual(server.promises.length, 4);
    });

    // --------------------------------------------------- opening a real ERP page ----
    await step("OPENING AN ERP PAGE sends what is waiting (an iPhone cannot send in the background), through the layout's own fetch patch", async () => {
      await ctl("/down"); // unreachable, but the browser never says "offline": no 'online' event will fire afterwards
      await page.goto(BASE + "/offline/promise");
      await savePromise(page, { name: "Opened Page Co", type: "Supplier", amount: "42.42", due, note: "" });
      await waitBadge(page, "Offline (Queued: 1)");
      assert.strictEqual((await serverState()).promises.length, 4);
      await ctl("/up");
      await page.goto(BASE + "/");
      await page.waitForSelector("#ams-sync-badge");
      assert.strictEqual(await page.evaluate(() => window.fetch.__amsCsrfPatched === true), true, "this page carries the ERP layout's own fetch patch");
      await until(async () => (await readDevice(page)).queue.length === 0, "the opened page to send it by itself", 30000);
      await waitBadge(page, "Online");
      const server = await serverState();
      assert.strictEqual(server.promises.length, 5);
      assert.strictEqual(server.promises.filter((p) => p.party_name === "Opened Page Co").length, 1);
      assert.strictEqual(server.inbox.length, 5);
    });

    // -------------------------------------------------------------------- log out ----
    await step("LOG OUT: from then on nobody can add entries on this device until someone signs in again", async () => {
      await page.goto(BASE + "/");
      await page.waitForSelector("#ams-sync-badge");
      await Promise.all([page.waitForNavigation(), page.$eval('form[action$="/logout"]', (form) => form.requestSubmit())]);
      assert.ok(page.url().includes("/login"));
      assert.strictEqual(await page.evaluate(() => localStorage.getItem("ams_signed_out")), "1");
      await ctl("/down");
      await page.setOfflineMode(true);
      await page.goto(BASE + "/offline/promise");
      await page.waitForSelector("#form-blocked:not([hidden])");
      assert.match(await page.$eval("#form-blocked", (el) => el.textContent), /Sign in to the ERP while you are online first/);
      assert.ok(await page.$eval("#f-save", (el) => el.disabled));
      assert.strictEqual(await visible(page, "#form-blocked"), true);
      await sweep(page, "blocked form");
      await shot(page, "06-blocked-after-logout");
    });

    await step("signing in again clears the lock", async () => {
      await ctl("/up");
      await page.setOfflineMode(false);
      await page.goto(BASE + "/login");
      await page.type('input[name="username"]', USER);
      await page.type('input[name="password"]', PASS);
      await Promise.all([page.waitForNavigation(), page.click('button[type="submit"]')]);
      await page.waitForSelector("#ams-sync-badge");
      await until(async () => (await page.evaluate(() => localStorage.getItem("ams_signed_out"))) === null, "the lock to clear");
      await page.goto(BASE + "/offline/promise");
      await page.waitForSelector("#f-party_name:not([disabled])");
    });

    // ----------------------------------------------------------------- iPhone and iPad ----
    await step("an iPhone is told how to install (Add to Home Screen); a computer is not", async () => {
      const small = await browser.newPage();
      await small.emulate(puppeteer.KnownDevices["iPhone 13"]);
      await small.goto(BASE + "/offline");
      await small.waitForSelector("body[data-page=hub]");
      assert.strictEqual(await small.$eval("#hub-ios", (el) => el.hidden), false);
      assert.match(await small.$eval("#hub-ios", (el) => el.textContent), /Add to Home Screen/);
      assert.strictEqual(await visible(small, "#hub-ios"), true);
      assert.strictEqual(await visible(small, "#hub-retry"), false);
      await sweep(small, "hub on an iPhone");
      await shot(small, "07-hub-iphone");
      await small.goto(BASE + "/clients");
      await small.waitForSelector("#ams-sync-badge");
      await sweep(small, "ERP page on an iPhone");
      await shot(small, "09-erp-clients-iphone");
      await small.close();
      await page.goto(BASE + "/offline");
      await page.waitForSelector("body[data-page=hub]");
      assert.strictEqual(await page.$eval("#hub-ios", (el) => el.hidden), true);
    });

    await step("the whole session raised no script errors", async () => {
      assert.deepStrictEqual(pageErrors, []);
      const unexpected = consoleLines.filter((line) => line.startsWith("error:") && !/Failed to load resource|net::ERR|Failed to fetch/.test(line));
      assert.deepStrictEqual(unexpected, []);
    });

    await step("at the end: still no ERP page in the browser's copies, and the server holds exactly 5 promises", async () => {
      const kept = await shellCaches(page);
      assert.strictEqual(Object.keys(kept).length, 1);
      assert.strictEqual(Object.values(kept)[0].length, 13);
      const server = await serverState();
      assert.strictEqual(new Set(server.inbox.map((r) => r.client_uuid)).size, 5);
      assert.strictEqual(server.promises.length, 5);
      assert.ok(server.promises.every((p) => p.created_events === 1), "every promise has exactly one CREATED entry");
    });
  } catch (err) {
    console.log("FAILED at: " + current);
    console.log("  " + String((err && err.stack) || err).split("\n").slice(0, 8).join("\n  "));
    try {
      console.log("  page: " + page.url() + "   badge: " + (await badge(page).catch(() => "(none)")) + "   note: " + (await note(page)));
      console.log("  device: " + JSON.stringify(await readDevice(page).then((d) => ({ queue: d.queue.length, results: d.results.length }))).slice(0, 200));
      console.log("  server: " + JSON.stringify(await serverState()).slice(0, 600));
    } catch (ignored) { /* the diagnosis is best effort */ }
    console.log("  recent browser messages:\n    " + consoleLines.slice(-12).join("\n    "));
    console.log("  script errors: " + JSON.stringify(pageErrors));
    await browser.close();
    process.exit(1);
  }
  await browser.close();
  console.log(passed + "/" + passed + " checks passed");
}

main().catch((err) => { console.log("CRASH: " + ((err && err.stack) || err)); process.exit(1); });
