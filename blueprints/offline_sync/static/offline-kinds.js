/* The kinds of entry a device can queue, and how a form's text becomes one.
 *
 * One entry here per server handler (blueprints/offline_sync/handlers/).  Each kind says:
 *   build(values, nowMs)  checks what the person typed, with the SAME limits the server enforces,
 *                         and returns {ok:true, payload} or {ok:false, errors:{field: "plain words"}};
 *   title(payload)        one short line for lists;
 *   values(payload)       the form's text again, to edit a waiting entry.
 * Adding a kind of entry later = one handler on the server + one block here + one form page.
 *
 * Pure functions, no page code, so Node can test them.  In a browser: window.AMSOfflineKinds.
 */
(function (root, factory) {
  "use strict";
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.AMSOfflineKinds = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  var PK_OFFSET_MS = 5 * 3600 * 1000; // Pakistan time is UTC+5 all year (no daylight saving)
  var MAX_NAME = 160;
  var MAX_NOTE = 500;
  var PARTY_TYPES = ["Supplier", "Party"];
  var MAX_MINOR = 999999999999999; // Rs 9,999,999,999,999.99: exact in JavaScript, in the handler and in the ERP's own money column

  // ---- text: counted and trimmed EXACTLY the way the server does it ----
  // The server (Python) strips these characters from both ends and counts characters (code points).
  // JavaScript's own trim() differs on a few of them and length counts UTF-16 units, so an emoji would
  // count twice.  If the two disagreed, an entry could be "saved" here and refused there.
  var SERVER_SPACE = "[\\t\\n\\u000b\\u000c\\r\\u001c-\\u001f \\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]";
  var SERVER_TRIM = new RegExp("^" + SERVER_SPACE + "+|" + SERVER_SPACE + "+$", "g");
  function trimLikeServer(value) { return String(value === null || value === undefined ? "" : value).replace(SERVER_TRIM, ""); }
  function countCharacters(text) { return Array.from(text).length; }

  // ---- money: whole paisa, never a decimal fraction of a number ----
  // "1,250.50" -> 125050.  Works on the text, so 0.1 + 0.2 style surprises cannot happen.
  // The whole part may be written plainly (1250), with thousands the international way (1,250 or
  // 1 250), or the South Asian way (1,25,000).  A comma or space anywhere else is REFUSED, never
  // dropped: "1250,50" read as 125050 would be a hundred times too much.
  var WHOLE_PART = /^(?:\d+|\d{1,3}(?:[ ,]\d{3})+|\d{1,2}(?:,\d{2})+,\d{3})$/;

  function parseAmountToMinor(text) {
    var t = String(text === null || text === undefined ? "" : text)
      .replace(/[\u00a0\u2009\u202f]/g, " ") // the spaces some keyboards and locales put between thousands
      .trim();
    if (t === "") return { ok: false, error: "Type the amount." };
    var notNumber = { ok: false, error: "The amount must be a number like 1250 or 1250.50." };
    var dot = t.indexOf(".");
    var whole = dot < 0 ? t : t.slice(0, dot);
    var fraction = dot < 0 ? "" : t.slice(dot + 1);
    if (!/^\d*$/.test(fraction)) return notNumber;
    if (!/^[\d ,]*$/.test(whole) || !/\d/.test(whole + fraction)) return notNumber;
    if (whole !== "" && !WHOLE_PART.test(whole)) {
      return { ok: false, error: "Check the commas and spaces: write thousands like 1,250 and decimals with a dot, like 1,250.50." };
    }
    if (fraction.length > 2) return { ok: false, error: "The amount can have at most 2 decimals." };
    whole = whole.replace(/[ ,]/g, "").replace(/^0+(?=\d)/, "") || "0";
    var minor = Number(whole) * 100 + Number((fraction + "00").slice(0, 2));
    if (!(minor <= MAX_MINOR)) return { ok: false, error: "That amount is too large (the most is 9,999,999,999,999.99)." };
    if (minor < 1) return { ok: false, error: "The amount must be more than zero." };
    return { ok: true, minor: minor };
  }

  function groupThousands(digits) {
    return String(digits).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  }
  // 125050 -> "1,250.50"
  function formatMinor(minor) {
    var whole = Math.floor(minor / 100);
    var fraction = String(minor % 100);
    return groupThousands(whole) + "." + (fraction.length < 2 ? "0" + fraction : fraction);
  }
  // 125050 -> "1250.50" (what goes back into the form's box)
  function plainMinor(minor) {
    var fraction = String(minor % 100);
    return Math.floor(minor / 100) + "." + (fraction.length < 2 ? "0" + fraction : fraction);
  }

  // ---- time: the due time is Pakistan wall-clock time, like the ERP's own form ----
  function pakistanNow(ms) { // "2026-12-22T14:35"
    return new Date(ms + PK_OFFSET_MS).toISOString().slice(0, 16);
  }
  function validWallClock(text) {
    var m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(String(text || ""));
    if (!m) return false;
    var y = +m[1], mo = +m[2], d = +m[3], h = +m[4], mi = +m[5];
    var date = new Date(Date.UTC(y, mo - 1, d, h, mi));
    return date.getUTCFullYear() === y && date.getUTCMonth() === mo - 1 && date.getUTCDate() === d &&
      date.getUTCHours() === h && date.getUTCMinutes() === mi;
  }

  // ---- the payment promise ----
  var paymentPromise = {
    entity_type: "payment_promise",
    label: "Payment promise",
    formUrl: "/offline/promise", // where a waiting entry of this kind is edited
    partyTypes: PARTY_TYPES,

    build: function (values, nowMs) {
      var errors = {};
      var name = trimLikeServer(values.party_name);
      if (!name) errors.party_name = "Type the name of the supplier or party.";
      else if (countCharacters(name) > MAX_NAME) errors.party_name = "The name can be at most " + MAX_NAME + " characters.";

      var type = String(values.party_type || "");
      if (PARTY_TYPES.indexOf(type) < 0) errors.party_type = "Choose Supplier or Party.";

      var amount = parseAmountToMinor(values.amount);
      if (!amount.ok) errors.amount = amount.error;

      var due = String(values.due_at || "");
      if (!due) errors.due_at = "Choose the due date and time.";
      else if (!validWallClock(due)) errors.due_at = "The due date and time could not be read.";
      else if (due <= pakistanNow(nowMs)) errors.due_at = "The due time must be in the future (Pakistan time).";

      var note = trimLikeServer(values.note);
      if (countCharacters(note) > MAX_NOTE) errors.note = "The note can be at most " + MAX_NOTE + " characters.";

      if (Object.keys(errors).length) return { ok: false, errors: errors };
      return {
        ok: true,
        payload: { party_name: name, party_type: type, amount_minor: amount.minor, due_at: due, note: note }
      };
    },

    title: function (payload) {
      var amount = typeof payload.amount_minor === "number" ? "Rs " + formatMinor(payload.amount_minor) : "";
      return [payload.party_name, amount, "due " + String(payload.due_at || "").replace("T", " ")].filter(Boolean).join(" - ");
    },

    values: function (payload) {
      return {
        party_name: payload.party_name || "",
        party_type: payload.party_type || "Supplier",
        amount: typeof payload.amount_minor === "number" ? plainMinor(payload.amount_minor) : "",
        due_at: payload.due_at || "",
        note: payload.note || ""
      };
    }
  };

  var kinds = { payment_promise: paymentPromise };

  return {
    kinds: kinds,
    parseAmountToMinor: parseAmountToMinor,
    formatMinor: formatMinor,
    plainMinor: plainMinor,
    pakistanNow: pakistanNow,
    validWallClock: validWallClock,
    limits: { MAX_NAME: MAX_NAME, MAX_NOTE: MAX_NOTE }
  };
});
