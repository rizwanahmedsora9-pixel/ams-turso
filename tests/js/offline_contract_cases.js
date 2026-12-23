// Makes the test cases for tests/test_offline_sync_js_contract.py.
//
//   node tests/js/offline_contract_cases.js        (prints JSON; the Python test reads it)
//
// The browser form rules (static/offline-kinds.js) and the server's handler
// (handlers/payment_promise.py) are two copies of the same rules, in two languages.  This script
// runs the browser copy on thousands of inputs, always in the same order (a fixed seed), and the
// Python test then asks the REAL server code about the very same inputs.
//
// Each category varies ONE thing and keeps the rest valid, so a difference points at one rule:
//   money   amounts typed in every style people use, and in styles that must be refused
//   text    names and notes: Urdu, emoji, odd spaces, lengths around the limits
//   due     due times around "now" and in shapes the form must not accept
//   type    Supplier / Party and look-alikes
"use strict";

const kinds = require("../../blueprints/offline_sync/static/offline-kinds.js");
const promise = kinds.kinds.payment_promise;

const NOW_ISO = "2026-12-22T09:30:45.123Z"; // = 14:30:45 in Pakistan; the seconds matter for "the minute that is now"
const NOW = Date.parse(NOW_ISO);

function rng(seed) { // a small fixed-seed generator (mulberry32)
  let a = seed >>> 0;
  return function () {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const r = rng(20261222);
const pick = (list) => list[Math.floor(r() * list.length)];
const between = (lo, hi) => lo + Math.floor(r() * (hi - lo + 1));

const GOOD = () => ({ party_name: "Example Supplier", party_type: "Supplier", amount: "1250.50", due_at: pakistanOffset(60 * 24), note: "Invoice" });

function pakistanOffset(minutes) { // "YYYY-MM-DDTHH:MM" in Pakistan time, `minutes` from now (seconds of "now" ignored on purpose)
  return new Date(NOW + 5 * 3600 * 1000 + minutes * 60000).toISOString().slice(0, 16);
}
function run(values) {
  const built = promise.build(values, NOW);
  return built.ok ? { ok: true, payload: built.payload } : { ok: false, errors: built.errors };
}

// ------------------------------------------------------------------ money ----
function grouped(minor, style) {
  const whole = String(Math.floor(minor / 100));
  const fraction = String(minor % 100).padStart(2, "0");
  let head;
  if (style === "plain") head = whole;
  else if (style === "intl" || style === "spaced") head = whole.replace(/\B(?=(\d{3})+(?!\d))/g, style === "intl" ? "," : " ");
  else { // lakh: last three digits, then pairs
    let rest = whole.slice(0, -3);
    const pairs = [];
    while (rest.length > 2) { pairs.unshift(rest.slice(-2)); rest = rest.slice(0, -2); }
    if (rest) pairs.unshift(rest);
    head = whole.length > 3 ? pairs.concat(whole.slice(-3)).join(",") : whole;
  }
  return head + "." + fraction;
}

function randomMinor() {
  const kind = r();
  if (kind < 0.15) return between(1, 99);
  if (kind < 0.35) return between(1, 100000);
  if (kind < 0.7) return between(1, 100000000);
  if (kind < 0.95) return between(1, 100000000000);
  return between(1, 999999999999999); // up to the largest amount the add-on takes
}

function money() {
  const out = [];
  [1, 5, 10, 99, 100, 101, 12345, 125050, 99999999, 999999999999999, 999999999999998].forEach((m) => {
    ["plain", "intl", "lakh", "spaced"].forEach((style) => out.push({ text: grouped(m, style), intended: m }));
  });
  for (let i = 0; i < 1500; i++) { // valid by construction: the number is known, whatever the style
    const minor = randomMinor();
    let text = grouped(minor, pick(["plain", "intl", "lakh", "spaced"]));
    if (minor % 100 === 0 && r() < 0.4) text = text.replace(/\.00$/, "");
    else if (minor % 10 === 0 && r() < 0.3) text = text.slice(0, -1);
    if (r() < 0.1) text = "  " + text + " ";
    if (r() < 0.05 && !/[ ,]/.test(text)) text = "00" + text; // zero-padding only makes sense on a plain number
    out.push({ text, intended: minor });
  }
  for (let i = 0; i < 1500; i++) { // damaged: whether it is still valid is decided by the Python reference
    const base = grouped(randomMinor(), pick(["plain", "intl", "lakh"]));
    const damage = pick(["decimal-comma", "three-decimals", "letters", "sign", "second-dot", "comma-in-plain", "leading-comma", "trailing-comma", "double-comma", "space-inside", "dot-for-thousands", "exponent", "currency", "empty-fraction-dot", "only-separators"]);
    let text = base;
    if (damage === "decimal-comma") text = base.replace(/\.(\d\d)$/, ",$1");
    else if (damage === "three-decimals") text = base + "7";
    else if (damage === "letters") text = base.slice(0, Math.max(1, base.length >> 1)) + pick(["a", "O", "l", "k", "rs"]) + base.slice(base.length >> 1);
    else if (damage === "sign") text = pick(["-", "+"]) + base;
    else if (damage === "second-dot") text = base + ".5";
    else if (damage === "comma-in-plain") { const plain = base.replace(/,/g, ""); const at = between(1, Math.max(1, plain.length - 1)); text = plain.slice(0, at) + "," + plain.slice(at); }
    else if (damage === "leading-comma") text = "," + base;
    else if (damage === "trailing-comma") text = base.replace(/\.\d\d$/, "") + ",";
    else if (damage === "double-comma") text = base.replace(/(\d)(,|$)/, "$1,,");
    else if (damage === "space-inside") { const at = between(1, Math.max(1, base.length - 1)); text = base.slice(0, at) + " " + base.slice(at); }
    else if (damage === "dot-for-thousands") text = base.replace(/,/g, ".");
    else if (damage === "exponent") text = pick(["1e3", "2E5", "1.5e2", "0x10"]);
    else if (damage === "currency") text = pick(["Rs ", "Rs.", "$", "PKR "]) + base;
    else if (damage === "empty-fraction-dot") text = base.replace(/\.\d\d$/, ".");
    else text = pick([",", ", ,", ".", " . ", ",,", "   "]);
    out.push({ text, intended: null });
  }
  ["10000000000000", "10000000000000.00", "10,000,000,000,000.00", "90071992547409.91", "99999999999999999", "", " ", "0", "0.00", ".00", "00.0", "abc", "\u0661\u0662\u0663", "\u06f1\u06f2\u06f3", "1\t250", "1\n250"].forEach((text) => out.push({ text, intended: null }));
  return out.map((c) => {
    const values = GOOD();
    values.amount = c.text;
    return { amount_text: c.text, intended: c.intended, js: run(values) };
  });
}

// ------------------------------------------------------------------- text ----
const LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 .,-&'()/";
const URDU = Array.from("احمدٹریڈرزکمپنیاسٹیلبھائیگودامچوہدری ٹھیکیدار");
const ODD_SPACES = ["\t", "\n", "\r", "\u000b", "\u000c", "\u00a0", "\u1680", "\u2000", "\u2003", "\u200a", "\u2028", "\u2029", "\u202f", "\u205f", "\u3000", "\u0085", "\u001c", "\u001d", "\u001e", "\u001f", "\ufeff", "\u200b", "\u200d", "\u180e"];
const ASTRAL = ["\u{1F600}", "\u{1F4B0}", "\u{1D49C}", "\u{20BB7}"];
const COMBINING = ["\u0301", "\u064e", "\u0651"];

function randomText(length) {
  const parts = [];
  const mode = pick(["ascii", "ascii", "urdu", "mixed", "spaces", "astral", "combining"]);
  for (let i = 0; i < length; i++) {
    let ch;
    if (mode === "ascii") ch = LETTERS[between(0, LETTERS.length - 1)];
    else if (mode === "urdu") ch = r() < 0.9 ? pick(URDU) : " ";
    else if (mode === "mixed") ch = r() < 0.5 ? LETTERS[between(0, LETTERS.length - 1)] : pick(URDU);
    else if (mode === "spaces") ch = r() < 0.5 ? pick(ODD_SPACES) : LETTERS[between(0, LETTERS.length - 1)];
    else if (mode === "astral") ch = r() < 0.5 ? pick(ASTRAL) : LETTERS[between(0, LETTERS.length - 1)];
    else ch = r() < 0.7 ? LETTERS[between(0, LETTERS.length - 1)] : pick(COMBINING);
    parts.push(ch);
  }
  // edges: odd spaces around the text, which the rules must strip in exactly the same way
  if (r() < 0.35) parts.unshift(pick(ODD_SPACES.concat([" ", " ", " "])));
  if (r() < 0.35) parts.push(pick(ODD_SPACES.concat([" ", " ", " "])));
  return parts.join("");
}

function length(limit) {
  return pick([0, 1, 2, limit - 2, limit - 1, limit, limit + 1, limit + 2, between(0, limit + 40), between(1, limit), 3 * limit]);
}

function texts() {
  const out = [];
  for (let i = 0; i < 700; i++) {
    const values = GOOD();
    const field = i % 2 ? "party_name" : "note";
    values[field] = randomText(length(field === "party_name" ? 160 : 500));
    out.push({ field, values, js: run(values) });
  }
  ["\ufeff", "\u001c", "\u0085", "\u200b", " ", "\t", "a", "\u{1F600}".repeat(160), "\u{1F600}".repeat(161), "x".repeat(160), "x".repeat(161), "  " + "x".repeat(160) + "  ", "\u3000" + "y".repeat(160)].forEach((text) => {
    ["party_name", "note"].forEach((field) => {
      const values = GOOD();
      values[field] = field === "note" && text.length > 160 ? text.repeat(3) : text;
      out.push({ field, values, js: run(values) });
    });
  });
  return out;
}

// -------------------------------------------------------------------- due ----
function dues() {
  const out = [];
  const shapes = [];
  for (let i = 0; i < 400; i++) shapes.push(pakistanOffset(between(-3000, 6000)));
  for (let m = -3; m <= 3; m++) shapes.push(pakistanOffset(m)); // the minutes around "now"
  ["2026-12-22T14:30", "2026-12-22T14:31", "2026-12-22T14:29", "2026-12-31T23:59", "2027-01-01T00:00", "2028-02-29T10:00", "2027-02-29T10:00", "2026-02-30T10:00", "2026-13-01T10:00", "2026-12-23T24:00", "2026-12-23T23:60", "2026-12-23T10:00:30", "2026-12-23 10:30", "2026-12-23", "2026-12-23T10:30Z", "2026-12-23T10:30+05:00", "9999-12-31T23:59", "0000-01-01T00:00", "0099-12-31T23:59", "garbage", "", "12/23/2026 10:30", "２０２６-12-23T10:30"].forEach((s) => shapes.push(s));
  shapes.forEach((due) => {
    const values = GOOD();
    values.due_at = due;
    out.push({ due_at: due, js: run(values) });
  });
  return out;
}

// ------------------------------------------------------------------- type ----
function types() {
  return ["Supplier", "Party", "supplier", "PARTY", "Client", "", " Supplier", "Supplier ", "Supplier\n", "Customer", "Party\u00a0", "Supp\u200blier", "\u0633\u067e\u0644\u0627\u0626\u0631"].map((type) => {
    const values = GOOD();
    values.party_type = type;
    return { party_type: type, js: run(values) };
  });
}

process.stdout.write(JSON.stringify({ now: NOW_ISO, money: money(), text: texts(), due: dues(), type: types() }));
