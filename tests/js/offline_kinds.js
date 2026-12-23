// Checks for the offline form rules (blueprints/offline_sync/static/offline-kinds.js).
//
//   node tests/js/offline_kinds.js
//
// tests/test_offline_sync_pwa.py runs this script (skipped when node is missing).
//
// The important property: money is carried as WHOLE PAISA, worked out from the typed TEXT, so
// "1,250.50" is exactly 125050 and never 125049.99999999999.  The server (handlers/payment_promise.py)
// accepts 1 .. 2**53-1 paisa; this file must never produce anything outside that, and never refuse
// something the server would take.
"use strict";

const assert = require("assert");
const kinds = require("../../blueprints/offline_sync/static/offline-kinds.js");

let passed = 0;
const failures = [];
function check(name, fn) {
  try {
    fn();
    passed += 1;
  } catch (err) {
    failures.push(name + "\n      " + String((err && err.stack) || err).split("\n").slice(0, 5).join("\n      "));
  }
}

const NOW = Date.parse("2026-12-22T09:30:00.000Z"); // = 14:30 in Pakistan (UTC+5)

// 12345678901 paisa -> "12,34,56,789.01": the last three digits, then pairs (how Pakistan writes it)
function lakhStyle(minor) {
  const whole = String(Math.floor(minor / 100));
  const fraction = String(minor % 100).padStart(2, "0");
  const last3 = whole.slice(-3);
  let rest = whole.slice(0, -3);
  const pairs = [];
  while (rest.length > 2) { pairs.unshift(rest.slice(-2)); rest = rest.slice(0, -2); }
  if (rest) pairs.unshift(rest);
  return pairs.concat(last3).join(",") + "." + fraction;
}
const promise = kinds.kinds.payment_promise;
const good = { party_name: "Example Supplier", party_type: "Supplier", amount: "1,250.50", due_at: "2026-12-23T10:30", note: "Invoice" };

// ------------------------------------------------------------------ money ----
check("typed amounts become whole paisa, exactly", () => {
  const table = {
    "1250": 125000, "1,250.50": 125050, "1 250.5": 125050, "0.1": 10, "0.01": 1, ".5": 50, "5.": 500,
    "00012.30": 1230, "100": 10000, "99999.99": 9999999, "0.29": 29, "1.15": 115, "4.35": 435, "8.2": 820,
    // thousands written the international way, the South Asian (lakh) way, with spaces, or not at all
    "1,000": 100000, "123,456": 12345600, "1,234,567.89": 123456789, "1,25,000": 12500000, "1,23,456": 12345600,
    "12,50,000.50": 125000050, "12,34,56,789": 12345678900, "1 000": 100000, "1 234 567.5": 123456750,
    "  1250  ": 125000, "1\u00a0250.50": 125050, "1\u202f250.50": 125050
  };
  Object.keys(table).forEach((text) => {
    const r = kinds.parseAmountToMinor(text);
    assert.ok(r.ok, text + " should be accepted");
    assert.strictEqual(r.minor, table[text], text);
  });
});

check("a comma or space that is not a thousands separator is REFUSED, never silently dropped (a decimal comma must not become x100)", () => {
  // "1250,50" typed by someone used to a decimal comma would otherwise be read as Rs 125,050.00
  ["1250,50", "1,2500", "12,5", "1,,250", ",250", "250,", "1,25", "12 50", "1 2 5 0", "1,250,50", "1.250,50", "1,25,00,0", "1, 250", "1 ,250", "0,5", "12,34", "1,23,4567", "1,2,3"].forEach((text) => {
    const r = kinds.parseAmountToMinor(text);
    assert.strictEqual(r.ok, false, JSON.stringify(text) + " must be refused, was read as " + r.minor);
    assert.match(r.error, /Check the commas|must be a number|at most 2 decimals/, JSON.stringify(text));
  });
  assert.match(kinds.parseAmountToMinor("1250,50").error, /Check the commas and spaces: write thousands like 1,250 and decimals with a dot, like 1,250.50/);
});

check("amounts that cannot be money are refused with plain words", () => {
  ["", "   ", "abc", "1e3", "-5", "+5", "1.2.3", "0", "0.00", ".", ",", "1.234", "12,50,00.123", "NaN", "Infinity", "\u0661\u0662\u0663"].forEach((text) => {
    const r = kinds.parseAmountToMinor(text);
    assert.strictEqual(r.ok, false, JSON.stringify(text) + " should be refused");
    assert.ok(typeof r.error === "string" && r.error.length > 5);
  });
  assert.match(kinds.parseAmountToMinor("").error, /Type the amount/);
  assert.match(kinds.parseAmountToMinor("1.234").error, /at most 2 decimals/);
  assert.match(kinds.parseAmountToMinor("0").error, /more than zero/);
});

check("the largest amount that stays exact everywhere (10**15 - 1 paisa = Rs 9,999,999,999,999.99) is accepted, one paisa more is refused", () => {
  const top = kinds.parseAmountToMinor("9999999999999.99");
  assert.ok(top.ok);
  assert.strictEqual(top.minor, 999999999999999);
  assert.strictEqual(kinds.parseAmountToMinor("10,000,000,000,000").ok, false);
  assert.strictEqual(kinds.parseAmountToMinor("10000000000000.00").ok, false);
  assert.strictEqual(kinds.parseAmountToMinor("90071992547409.91").ok, false, "exact in JavaScript, but the ERP's own money column would lose a paisa");
  assert.strictEqual(kinds.parseAmountToMinor("99999999999999999").ok, false);
  assert.match(kinds.parseAmountToMinor("10000000000000").error, /too large/);
});

check("typing an amount, showing it, and typing it again gives the same number (10,000 random amounts)", () => {
  let seed = 123456789;
  const next = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed; };
  for (let i = 0; i < 10000; i++) {
    const minor = (next() % 1000000) * 100 + (next() % 100) + (i % 7 === 0 ? 1 : 0);
    if (minor < 1) continue;
    const typed = kinds.plainMinor(minor);
    const parsed = kinds.parseAmountToMinor(typed);
    assert.ok(parsed.ok && parsed.minor === minor, typed + " -> " + JSON.stringify(parsed));
    const pretty = kinds.formatMinor(minor);
    assert.strictEqual(kinds.parseAmountToMinor(pretty).minor, minor, pretty);
    const lakh = lakhStyle(minor);
    assert.strictEqual(kinds.parseAmountToMinor(lakh).minor, minor, lakh);
    const spaced = pretty.replace(/,/g, " ");
    assert.strictEqual(kinds.parseAmountToMinor(spaced).minor, minor, spaced);
  }
});

check("amounts are shown with thousands commas and two decimals", () => {
  assert.strictEqual(kinds.formatMinor(125050), "1,250.50");
  assert.strictEqual(kinds.formatMinor(1), "0.01");
  assert.strictEqual(kinds.formatMinor(100), "1.00");
  assert.strictEqual(kinds.formatMinor(123456789), "1,234,567.89");
  assert.strictEqual(kinds.plainMinor(125050), "1250.50");
  assert.strictEqual(kinds.plainMinor(5), "0.05");
});

// ------------------------------------------------------------------- time ----
check("Pakistan time is UTC+5, and a due time is judged against it", () => {
  assert.strictEqual(kinds.pakistanNow(NOW), "2026-12-22T14:30");
  assert.strictEqual(kinds.pakistanNow(Date.parse("2026-12-31T20:00:00Z")), "2027-01-01T01:00");
  assert.ok(promise.build(Object.assign({}, good, { due_at: "2026-12-22T14:31" }), NOW).ok);
  assert.strictEqual(promise.build(Object.assign({}, good, { due_at: "2026-12-22T14:30" }), NOW).ok, false, "the minute that is now is already late");
  assert.strictEqual(promise.build(Object.assign({}, good, { due_at: "2026-12-22T09:45" }), NOW).ok, false, "9:45 is past in Pakistan time even though it is future in UTC");
  assert.match(promise.build(Object.assign({}, good, { due_at: "2026-12-22T09:45" }), NOW).errors.due_at, /in the future/);
});

check("impossible dates are caught", () => {
  ["2026-02-30T10:00", "2026-13-01T10:00", "2026-12-23T25:00", "2026-12-23T10:61", "garbage", "2026-12-23"].forEach((text) => {
    const r = promise.build(Object.assign({}, good, { due_at: text }), NOW);
    assert.strictEqual(r.ok, false, text);
    assert.ok(r.errors.due_at, text);
  });
  assert.ok(kinds.validWallClock("2028-02-29T10:00"));
  assert.strictEqual(kinds.validWallClock("2027-02-29T10:00"), false);
});

// ------------------------------------------------------- the payment promise ----
check("a good form becomes exactly the payload the server's handler reads", () => {
  const r = promise.build(good, NOW);
  assert.ok(r.ok);
  assert.deepStrictEqual(r.payload, {
    party_name: "Example Supplier", party_type: "Supplier", amount_minor: 125050, due_at: "2026-12-23T10:30", note: "Invoice"
  });
  assert.strictEqual(typeof r.payload.amount_minor, "number");
});

check("the same limits as the server: name 1-160, note up to 500, type Supplier or Party", () => {
  const withName = (name) => promise.build(Object.assign({}, good, { party_name: name }), NOW);
  assert.ok(withName("x".repeat(160)).ok);
  assert.strictEqual(withName("x".repeat(161)).ok, false);
  assert.strictEqual(withName("   ").ok, false);
  assert.strictEqual(withName("  Trim Me  ").payload.party_name, "Trim Me");
  const withNote = (note) => promise.build(Object.assign({}, good, { note }), NOW);
  assert.ok(withNote("n".repeat(500)).ok);
  assert.strictEqual(withNote("n".repeat(501)).ok, false);
  assert.strictEqual(withNote("").payload.note, "");
  assert.ok(promise.build(Object.assign({}, good, { party_type: "Party" }), NOW).ok);
  assert.strictEqual(promise.build(Object.assign({}, good, { party_type: "Client" }), NOW).ok, false);
  assert.strictEqual(promise.build(Object.assign({}, good, { party_type: "" }), NOW).ok, false);
});

check("every problem is reported at once, against the field that has it", () => {
  const r = promise.build({ party_name: "", party_type: "", amount: "x", due_at: "", note: "n".repeat(600) }, NOW);
  assert.strictEqual(r.ok, false);
  assert.deepStrictEqual(Object.keys(r.errors).sort(), ["amount", "due_at", "note", "party_name", "party_type"]);
});

check("a missing form field never crashes the checks", () => {
  const r = promise.build({}, NOW);
  assert.strictEqual(r.ok, false);
  assert.ok(r.errors.party_name && r.errors.amount && r.errors.due_at);
});

check("a waiting entry can be shown on a list and loaded back into the form", () => {
  const payload = promise.build(good, NOW).payload;
  assert.strictEqual(promise.title(payload), "Example Supplier - Rs 1,250.50 - due 2026-12-23 10:30");
  assert.deepStrictEqual(promise.values(payload), {
    party_name: "Example Supplier", party_type: "Supplier", amount: "1250.50", due_at: "2026-12-23T10:30", note: "Invoice"
  });
  assert.ok(promise.build(promise.values(payload), NOW).ok, "what the form shows again can be saved again");
  assert.deepStrictEqual(promise.build(promise.values(payload), NOW).payload, payload);
});

check("every kind has what the pages need: a type, a label, a form address and the three functions", () => {
  Object.keys(kinds.kinds).forEach((name) => {
    const kind = kinds.kinds[name];
    assert.strictEqual(kind.entity_type, name);
    assert.ok(kind.label && /^\//.test(kind.formUrl));
    ["build", "title", "values"].forEach((fn) => assert.strictEqual(typeof kind[fn], "function", name + "." + fn));
  });
  assert.deepStrictEqual(Object.keys(kinds.kinds), ["payment_promise"]);
});

const total = passed + failures.length;
if (failures.length) {
  console.log("FAILED " + failures.length + " of " + total + " checks:\n");
  failures.forEach((f, i) => console.log("  " + (i + 1) + ") " + f + "\n"));
  process.exit(1);
}
console.log(passed + "/" + total + " checks passed");
