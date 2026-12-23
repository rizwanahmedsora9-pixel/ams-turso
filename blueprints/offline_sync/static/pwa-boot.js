/* Loaded on every ERP page (templates/layout.html) and on the offline pages.
 *
 *   1. tells the queue who is signed in (the layout writes it into data-user-* on this script tag);
 *   2. registers the service worker, so the offline pages open with no signal;
 *   3. shows the small status badge: "Online", "Offline (Queued: N)" or "Syncing...", with a
 *      Sync Now button while anything is waiting;
 *   4. starts the automatic sending (the "online" event, coming back to the tab, opening a page).
 *
 * Needs static/offline-queue.js to be loaded first (window.AMSOffline).
 */
(function () {
  "use strict";
  var engine = window.AMSOffline;
  if (!engine) return; // the queue script did not load: stay out of the way
  if (window.top !== window.self) return; // pages shown inside a frame get no badge of their own

  var script = document.currentScript || document.querySelector("script[data-ams-boot]");
  var data = (script && script.dataset) || {};

  // ---------------------------------------------------- the install button ----
  // Chrome and Edge offer "Install app"; the /offline hub shows a button for it.
  window.addEventListener("beforeinstallprompt", function (event) {
    event.preventDefault();
    window.AMSInstallPrompt = event;
    document.dispatchEvent(new CustomEvent("ams-install-ready"));
  });

  // ---------------------------------------------------------- the badge ----
  var CSS =
    "#ams-sync-badge{position:fixed;right:12px;bottom:12px;z-index:2147483000;display:flex;flex-direction:column;" +
    "align-items:flex-end;gap:6px;max-width:min(92vw,360px);font:13px/1.35 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;pointer-events:none}" +
    "#ams-sync-badge>*{pointer-events:auto}" +
    "#ams-sync-badge .ams-sb-bar{display:flex;align-items:center;gap:8px;background:rgba(17,24,39,.93);color:#fff;" +
    "border-radius:999px;padding:6px 8px 6px 12px;box-shadow:0 2px 10px rgba(0,0,0,.3)}" +
    "#ams-sync-badge .ams-sb-dot{width:9px;height:9px;border-radius:50%;background:#22c55e;flex:none}" +
    "#ams-sync-badge[data-state=offline] .ams-sb-dot{background:#f59e0b}" +
    "#ams-sync-badge[data-state=syncing] .ams-sb-dot{background:#38bdf8;animation:ams-sb-pulse 1s ease-in-out infinite}" +
    "#ams-sync-badge a.ams-sb-label{color:#fff;text-decoration:none;font-weight:600;white-space:nowrap}" +
    "#ams-sync-badge button{font:inherit;cursor:pointer}" +
    "#ams-sync-badge .ams-sb-sync{border:0;border-radius:999px;padding:3px 10px;background:#2563eb;color:#fff;font-weight:600}" +
    "#ams-sync-badge .ams-sb-sync[disabled]{opacity:.55;cursor:default}" +
    "#ams-sync-badge .ams-sb-note{display:flex;gap:8px;align-items:flex-start;background:#fff;color:#111827;border:1px solid #d1d5db;" +
    "border-left:4px solid #6b7280;border-radius:8px;padding:8px 10px;box-shadow:0 2px 10px rgba(0,0,0,.25)}" +
    "#ams-sync-badge .ams-sb-note[data-kind=ok]{border-left-color:#16a34a}" +
    "#ams-sync-badge .ams-sb-note[data-kind=warn]{border-left-color:#f59e0b}" +
    "#ams-sync-badge .ams-sb-note[data-kind=error]{border-left-color:#dc2626}" +
    "#ams-sync-badge .ams-sb-note a{color:#1d4ed8;font-weight:600}" +
    "#ams-sync-badge .ams-sb-close{border:0;background:none;color:#6b7280;font-size:16px;line-height:1;padding:0 2px}" +
    "#ams-sync-badge [hidden]{display:none!important}" + // the hidden flag always wins, whatever the page's own CSS says
    "@keyframes ams-sb-pulse{50%{opacity:.35}}" +
    "@media print{#ams-sync-badge{display:none!important}}";

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function buildBadge() {
    var style = el("style");
    style.id = "ams-sync-badge-style";
    style.textContent = CSS;
    document.head.appendChild(style);

    var box = el("div");
    box.id = "ams-sync-badge";
    box.setAttribute("role", "status");
    box.setAttribute("aria-live", "polite");

    var bar = el("div", "ams-sb-bar");
    var dot = el("span", "ams-sb-dot");
    var label = el("a", "ams-sb-label", "Online");
    label.href = "/offline";
    label.title = "Offline entry: payment promise, waiting entries";
    var button = el("button", "ams-sb-sync", "Sync Now");
    button.type = "button";
    button.hidden = true;
    bar.appendChild(dot);
    bar.appendChild(label);
    bar.appendChild(button);

    var note = el("div", "ams-sb-note");
    note.hidden = true;
    var noteText = el("span", "ams-sb-text");
    var close = el("button", "ams-sb-close", "\u00d7");
    close.type = "button";
    close.setAttribute("aria-label", "Dismiss");
    note.appendChild(noteText);
    note.appendChild(close);

    box.appendChild(note);
    box.appendChild(bar);
    document.body.appendChild(box);

    var dismissed = "";
    var hideTimer = null;

    button.addEventListener("click", function () { engine.syncNow({ reason: "button" }); });
    close.addEventListener("click", function () { dismissed = noteText.dataset.text || ""; note.hidden = true; });

    function paint(s) {
      label.textContent = engine.badgeText(s);
      box.dataset.state = s.syncing ? "syncing" : s.online ? "online" : "offline";
      button.hidden = !(s.queued > 0 || s.pendingAtServer > 0 || s.needSignIn);
      button.disabled = s.syncing;

      var message = s.message;
      var text = message ? message.text : "";
      if (text && text !== dismissed) {
        noteText.textContent = text;
        noteText.dataset.text = text;
        if (s.needSignIn) {
          noteText.appendChild(document.createTextNode(" "));
          var link = el("a", "", "Sign in");
          link.href = "/login";
          noteText.appendChild(link);
        }
        note.dataset.kind = message.kind;
        note.hidden = false;
        if (hideTimer) { clearTimeout(hideTimer); hideTimer = null; }
        if (message.kind === "ok") hideTimer = setTimeout(function () { note.hidden = true; }, 12000);
      } else if (!text) {
        note.hidden = true;
        dismissed = "";
      }
    }
    engine.onChange(paint);
    paint(engine.getState());
  }

  // -------------------------------------------------- the service worker ----
  function registerWorker() {
    if (!("serviceWorker" in navigator)) return;
    window.addEventListener("load", function () {
      navigator.serviceWorker.register("/sw.js", { scope: "/" }).then(function (registration) {
        try { // look for a newer version at most once an hour, so devices that stay open still get updates
          var last = Number(localStorage.getItem("ams_sw_checked") || 0);
          if (Date.now() - last > 3600000) {
            localStorage.setItem("ams_sw_checked", String(Date.now()));
            registration.update();
          }
        } catch (err) { /* storage may be blocked: the browser still checks once a day */ }
      }).catch(function () { /* no service worker: the ERP still works online */ });
    });
  }

  // ---------------------------------------------------------- log out ----
  // Pressing Log out means "nobody is signed in on this device": from then on no one can add
  // entries until a person signs in (online) again.  Entries already waiting are kept.
  document.addEventListener("click", function (event) {
    var link = event.target && event.target.closest ? event.target.closest("a[href]") : null;
    if (link && /\/logout\/?$/.test(link.pathname)) engine.signedOut();
  }, true);
  document.addEventListener("submit", function (event) {
    var form = event.target;
    var action = form && form.getAttribute ? form.getAttribute("action") : "";
    if (action && /\/logout\/?$/.test(new URL(action, location.href).pathname)) engine.signedOut();
  }, true);

  // ------------------------------------------------------------- go ----
  function begin() {
    var remembered = Promise.resolve();
    if (data.userId) {
      remembered = engine.setUser({ id: Number(data.userId), username: data.userName || "", role: data.userRole || "" });
    }
    remembered.catch(function () { /* storage unavailable: the badge still works, nothing can be queued */ })
      .then(function () { engine.start(); });
  }

  buildBadge();
  registerWorker();
  begin();
})();
