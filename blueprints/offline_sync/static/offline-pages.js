/* The screens of the offline pages: /offline (hub), /offline/promise (form), /offline/outbox (waiting list).
 *
 * Which screen this is comes from <body data-page="...">.  Everything a person typed is put on the
 * page with textContent (never as HTML), so no entry can ever run as code.
 *
 * Needs offline-queue.js (window.AMSOffline) and offline-kinds.js (window.AMSOfflineKinds).
 */
(function () {
  "use strict";
  var engine = window.AMSOffline;
  var kinds = window.AMSOfflineKinds;
  if (!engine || !kinds) return;

  function $(id) { return document.getElementById(id); }
  function show(node, on) { if (node) node.hidden = !on; }
  function say(node, text) { if (node) { node.textContent = text || ""; node.hidden = !text; } }
  function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }

  function localTime(text) {
    var d = new Date(text);
    if (isNaN(d.getTime())) return String(text || "");
    try { return d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" }); } catch (err) { return d.toLocaleString(); }
  }

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // ------------------------------------------------------------------ hub ----
  function hubPage() {
    var count = $("hub-count");
    engine.onChange(function (s) {
      if (count) { count.textContent = String(s.queued); show(count, s.queued > 0); }
    });
    engine.refresh();

    if (location.pathname !== "/offline") {
      // The service worker showed this page INSTEAD of the one that was asked for.
      say($("hub-reason"), "That page needs a connection, and the server cannot be reached right now. You can still add entries here.");
      var retry = $("hub-retry");
      show(retry, true);
      retry.addEventListener("click", function () { location.reload(); });
    }

    var ready = $("hub-ready");
    if ("serviceWorker" in navigator) {
      say(ready, "Getting the offline pages ready...");
      navigator.serviceWorker.ready.then(function () {
        say(ready, "The offline pages are ready on this device: they open with no connection.");
        var worker = navigator.serviceWorker.controller;
        if (worker) {
          navigator.serviceWorker.addEventListener("message", function (event) {
            if (event.data && event.data.type === "version") say($("hub-version"), "Offline pages version " + event.data.build);
          });
          worker.postMessage({ type: "version" });
        }
      });
    } else {
      say(ready, "This browser cannot open pages without a connection. Entries can still be saved while a page is open.");
    }

    var install = $("hub-install");
    function installReady() {
      if (!window.AMSInstallPrompt) return;
      show(install, true);
    }
    install.addEventListener("click", function () {
      var offer = window.AMSInstallPrompt;
      if (!offer) return;
      offer.prompt();
      offer.userChoice.finally(function () { window.AMSInstallPrompt = null; show(install, false); });
    });
    document.addEventListener("ams-install-ready", installReady);
    installReady();

    var ua = navigator.userAgent || "";
    var ios = /iPad|iPhone|iPod/.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    var installed = navigator.standalone === true || (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches);
    show($("hub-ios"), ios && !installed);
  }

  // ------------------------------------------------------------- the form ----
  function promisePage() {
    var kind = kinds.kinds.payment_promise;
    var form = $("promise-form");
    var fields = ["party_name", "party_type", "amount", "due_at", "note"];
    var params = new URLSearchParams(location.search);
    var editId = params.get("edit");
    var againId = params.get("again");
    var blocked = $("form-blocked");
    var save = $("f-save");

    function setValues(values) {
      fields.forEach(function (name) { if (values[name] !== undefined) $("f-" + name).value = values[name]; });
    }
    function readValues() {
      var values = {};
      fields.forEach(function (name) { values[name] = $("f-" + name).value; });
      return values;
    }
    function clearErrors() { fields.forEach(function (name) { say($("e-" + name), ""); }); }

    function lock(text) {
      say(blocked, text);
      Array.prototype.forEach.call(form.elements, function (control) { control.disabled = true; });
    }

    $("f-due_at").min = kinds.pakistanNow(Date.now());

    engine.ready().then(function () { return engine.getUser(); }).then(function (user) {
      if (user) {
        say($("form-who"), "Saving as " + user.username + ".");
      } else {
        lock("Sign in to the ERP while you are online first. After that you can add entries here without a connection.");
        return null;
      }
      if (user.role !== "admin" && user.role !== "root") {
        lock("Only an admin can add payment promises. Ask an admin to add this one.");
        return null;
      }
      if (editId) {
        return engine.getEntry(editId).then(function (entry) {
          if (!entry || entry.entity_type !== kind.entity_type || entry.owner_id !== user.id) {
            lock("That entry is not on this device any more.");
            return;
          }
          $("form-title").textContent = "Change a waiting payment promise";
          if (entry.state === "attention" && entry.message) say(blocked, entry.message);
          setValues(kind.values(entry.payload));
        });
      }
      if (againId) {
        return engine.listResults().then(function (lines) {
          var line = lines.filter(function (l) { return l.client_uuid === againId; })[0];
          if (line && line.payload) {
            $("form-title").textContent = "Fix this payment promise and send it again";
            say(blocked, line.note ? "The server refused it: " + line.note : "");
            setValues(kind.values(line.payload));
          }
        });
      }
      return null;
    }).catch(function (err) {
      lock((err && err.message) || "This browser cannot keep entries while offline (is it in private mode?).");
    });

    form.addEventListener("submit", function (event) {
      event.preventDefault();
      clearErrors();
      var built = kind.build(readValues(), Date.now());
      if (!built.ok) {
        var first = null;
        fields.forEach(function (name) {
          if (built.errors[name]) {
            say($("e-" + name), built.errors[name]);
            if (!first) first = name;
          }
        });
        if (first) $("f-" + first).focus();
        return;
      }
      save.disabled = true;
      var title = kind.title(built.payload);
      var job = editId
        ? engine.updateEntry(editId, built.payload, { title: title })
        : engine.addEntry(kind.entity_type, built.payload, { title: title });
      job.then(function () {
        if (againId) return engine.removeResult(againId);
        return null;
      }).then(function () {
        show(form, false);
        $("form-title").textContent = "Saved";
        say($("form-done"), engine.getState().online
          ? "Saved on this device and being sent now. You do not need to do anything else."
          : "Saved on this device. It is sent automatically when the connection is back. You do not need to do anything else.");
        show($("form-more"), true);
      }).catch(function (err) {
        save.disabled = false;
        say(blocked, (err && err.message) || "This entry could not be saved.");
      });
    });
  }

  // -------------------------------------------------------- the waiting list ----
  function outboxPage() {
    var list = $("ob-list");
    var results = $("ob-results");

    function entryRow(entry, user) {
      var kind = kinds.kinds[entry.entity_type];
      var row = make("li", "state-" + (entry.state === "attention" ? "attention" : "waiting"));
      row.appendChild(make("div", "title", entry.title || entry.entity_type));
      var meta = "Typed " + localTime(entry.created_at) + ". ";
      if (entry.state === "attention") meta += "Needs fixing: " + (entry.message || "the server could not accept it.");
      else if (entry.message) meta += "Not saved yet: " + entry.message + " We will try again.";
      else meta += "Waiting to be sent.";
      row.appendChild(make("div", "meta", meta));
      var buttons = make("div", "row-actions");
      if (kind) {
        var edit = make("a", "btn", entry.state === "attention" ? "Fix" : "Change");
        edit.href = kind.formUrl + "?edit=" + encodeURIComponent(entry.client_uuid);
        buttons.appendChild(edit);
      }
      var del = make("button", "btn danger", "Delete");
      del.type = "button";
      del.addEventListener("click", function () {
        var question = entry.attempts > 0
          ? "This entry may already have reached the server. Deleting it here does not take it back from the server. Delete it from this device?"
          : "Delete this entry from this device?";
        if (window.confirm(question)) engine.removeEntry(entry.client_uuid);
      });
      buttons.appendChild(del);
      row.appendChild(buttons);
      return row;
    }

    function resultRow(line) {
      var row = make("li", "state-" + line.status);
      row.appendChild(make("div", "title", line.title));
      var text;
      if (line.status === "posted") text = "Added to the ERP as " + (line.ref || "a new record") + ".";
      else if (line.status === "rejected") text = "Refused: " + (line.note || "the ERP did not accept it.");
      else text = "Received by the server. It will be added to the ERP shortly.";
      row.appendChild(make("div", "meta", text + " " + localTime(line.at)));
      if (line.status === "rejected" && line.payload && kinds.kinds[line.entity_type]) {
        var buttons = make("div", "row-actions");
        var again = make("a", "btn", "Fix and send again");
        again.href = kinds.kinds[line.entity_type].formUrl + "?again=" + encodeURIComponent(line.client_uuid);
        buttons.appendChild(again);
        var drop = make("button", "btn", "Remove");
        drop.type = "button";
        drop.addEventListener("click", function () { engine.removeResult(line.client_uuid); });
        buttons.appendChild(drop);
        row.appendChild(buttons);
      }
      return row;
    }

    function render() {
      return Promise.all([engine.listEntries(), engine.listResults(), engine.getUser()]).then(function (all) {
        var entries = all[0], lines = all[1], user = all[2];
        var mine = entries.filter(function (e) { return user && e.owner_id === user.id; });
        var others = entries.length - mine.length;
        list.textContent = "";
        mine.forEach(function (entry) { list.appendChild(entryRow(entry, user)); });
        if (others) {
          var row = make("li", "state-attention");
          row.appendChild(make("div", "title", plural(others, "entry", "entries") + " typed by someone else"));
          row.appendChild(make("div", "meta", "It is sent when that person signs in on this device."));
          list.appendChild(row);
        }
        $("ob-count").textContent = String(entries.length);
        show($("ob-count"), entries.length > 0);
        show($("ob-empty"), entries.length === 0);

        results.textContent = "";
        var visible = lines.filter(function (l) { return !user || l.owner_id === user.id; });
        visible.forEach(function (line) { results.appendChild(resultRow(line)); });
        show($("ob-no-results"), visible.length === 0);
        show($("ob-clear"), visible.some(function (l) { return l.status !== "pending"; }));
      });
    }

    $("ob-sync").addEventListener("click", function () { engine.syncNow({ reason: "button" }); });
    $("ob-clear").addEventListener("click", function () { engine.clearResults(); });
    engine.onChange(function () { render(); });
    engine.ready().then(render).catch(function () {
      say($("ob-empty"), "This browser cannot keep entries while offline (is it in private mode?).");
    });
  }

  var which = document.body && document.body.dataset.page;
  if (which === "hub") hubPage();
  else if (which === "promise") promisePage();
  else if (which === "outbox") outboxPage();
})();
