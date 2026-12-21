/**
 * Personal-data screener for the browser: the same rules as backend/app/security/privacy.py.
 *
 * It stops a message before it leaves the device and keeps identifiers out of local history. The
 * backend check stays authoritative. rules.json is a byte-identical copy of the backend's rules, and
 * scripts/privacy-parity.mjs checks that both implementations decide alike.
 * Results are category names only; the matched text is never returned or logged.
 */
import rules from "./rules.json";

interface Rule {
  c: string;
  re: string;
  check?: string;
  cs?: number;
  masked?: number;
  out?: number;
}

interface Compiled {
  category: string;
  re: RegExp;
  check?: string;
  masked: boolean;
  output: boolean;
}

const MACROS = rules.macros as Record<string, string>;
const NUMBERS = rules.numbers as Record<string, string>;
const REPEATS = rules.repeats as Record<string, number>;
const WORDS = Object.fromEntries(Object.entries(rules.words).map(([k, v]) => [k, new Set<string>(v)]));
const SUFFIXES = rules.words.not_first_word_suffix;
const HOMOGLYPHS = rules.homoglyphs as Record<string, string>;
const ALNUM = "A-Za-z0-9\\u0900-\\u097F";
const EARLIER_TURNS = 8;
const TAIL = /[:\-]\s*([A-Z0-9]{2,12})$/u;

function compile(pattern: string, flags = "giu"): RegExp {
  let p = pattern;
  while (p.includes("<<")) p = p.replace(/<<([A-Z]+)>>/g, (_, name: string) => MACROS[name] ?? "");
  return new RegExp(p, flags);
}

const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");

function build() {
  const word = [...Object.keys(NUMBERS), ...Object.keys(REPEATS)].sort((a, b) => b.length - a.length).map(escape).join("|");
  return {
    strip: compile(rules.strip, "gu"),
    masks: rules.masks.map((m) => compile(m)),
    patterns: (rules.patterns as Rule[]).map(
      (p): Compiled => ({ category: p.c, re: compile(p.re, p.cs ? "gu" : "giu"), check: p.check, masked: !!p.masked, output: !!p.out }),
    ),
    officialLocal: compile(rules.official.email_local, "iu"),
    officialDomain: compile(rules.official.email_domain, "iu"),
    helpline: compile(rules.official.helpline, "iu"),
    mine: compile(rules.official.mine, "iu"),
    officialPhone: compile(rules.official.phones, "u"),
    years: compile(rules.year_run, "u"),
    flight: compile(rules.flight, "iu"),
    away: compile("<<B>><<AWAY>><<E>>", "iu"),
    token: new RegExp(`[${ALNUM}]+`, "gu"),
    spoken: new RegExp(`(?<![${ALNUM}])(?:(?:${word}|[0-9]+)(?![${ALNUM}])[\\s,.\\-]*){4,}`, "giu"),
    lookalike: /(?<![A-Za-z0-9])(?=[OoIl]*[0-9][OoIl]*[0-9])[0-9OoIl]{3,}(?![A-Za-z0-9])/gu,
    asIn: /(?<![A-Za-z0-9])([A-Za-z]) (?:as in|for) [A-Za-z]{3,}/gu,
    spaced: /(?<![A-Za-z0-9])[A-Za-z0-9](?:[ ,./*\-]{1,3}[A-Za-z0-9](?![A-Za-z0-9])){4,}/gu,
  };
}

let engine: ReturnType<typeof build> | null | undefined;

/** Compiled on first use. Null in a browser without lookbehind support: the backend then decides alone. */
function getEngine() {
  if (engine === undefined) {
    try {
      engine = build();
    } catch {
      engine = null;
    }
  }
  return engine;
}
type Engine = NonNullable<ReturnType<typeof getEngine>>;

const digitsOf = (s: string) => s.replace(/[^0-9]/g, "");
const isUpper = (s: string) => s !== s.toLowerCase() && s === s.toUpperCase();
const has = (set: string, word: string) => WORDS[set]?.has(word) ?? false;

function normalize(e: Engine, text: string): string {
  const plain = text.normalize("NFKC").replace(e.strip, "").replace(/[\u2010-\u2015\u2212]/gu, "-");
  const latin = /[A-Za-z]/.test(plain);
  return Array.from(plain, (ch) => {
    const code = ch.codePointAt(0) ?? 0;
    const zero = rules.digit_zeros.find((z) => code >= z && code < z + 10);
    if (zero !== undefined) return String(code - zero);
    return latin && Object.hasOwn(HOMOGLYPHS, ch) ? HOMOGLYPHS[ch] : ch;
  }).join("");
}

function views(e: Engine, text: string): string[] {
  const base = normalize(e, text);
  const resolved = base
    .replace(e.asIn, "$1")
    .replace(e.spoken, (run) => {
      let out = "";
      let repeat = 1;
      let words = 0;
      for (const token of run.match(e.token) ?? []) {
        const low = token.toLowerCase();
        if (Object.hasOwn(REPEATS, low)) {
          repeat = REPEATS[low] ?? 1;
          words += 1;
          continue;
        }
        const digit = Object.hasOwn(NUMBERS, low) ? NUMBERS[low] : undefined;
        if (digit !== undefined) words += 1;
        out += (digit ?? token).repeat(repeat);
        repeat = 1;
      }
      return words >= 3 ? `${out} ` : run;
    })
    .replace(e.lookalike, (t) => t.replace(/[Oo]/g, "0").replace(/[Il]/g, "1"))
    .replace(e.spaced, (run) => {
      const token = run.replace(/[ ,./*\-]/g, "");
      return "123456789".includes(token) ? run : token;
    });
  return resolved === base ? [base] : [base, resolved];
}

function luhn(digits: string): boolean {
  let total = 0;
  for (let i = 0; i < digits.length; i += 1) {
    const n = Number(digits[digits.length - 1 - i]) * (1 + (i % 2));
    total += n > 9 ? n - 9 : n;
  }
  return total % 10 === 0;
}

function classifyRun(e: Engine, value: string, minimum: number): string | null {
  const digits = digitsOf(value);
  const groups = value.match(/[0-9]+/g) ?? [];
  if (digits.length < minimum || e.years.test(value.trim()) || e.officialPhone.test(digits)) return null;
  if (groups.length > 4 && groups.every((g, i) => g.length <= 3 && (i === 0 || Number(g) === Number(groups[i - 1]) + 1))) return null;
  if (value.startsWith("+") || minimum < 10 || /^(?:0|91|0091)?[6-9][0-9]{9}$/.test(digits)) return "phone";
  if (digits.length >= 13 && digits.length <= 19 && luhn(digits)) return "payment_card";
  return (digits.length === 12 || digits.length === 16) && !/^[01]/.test(digits) ? "aadhaar" : "id_number";
}

function isSecret(raw: string): boolean {
  const token = raw.replace(/^["'.,;:!?)।]+|["'.,;:!?)।]+$/gu, "");
  const parts = token.toLowerCase().split(/[^A-Za-z\u0900-\u097F]+/u).filter(Boolean);
  const digit = /[0-9]/.test(token);
  if (token.length < 4 || (!digit && parts.some((p) => has("value_stop", p)))) return false;
  return digit || !SUFFIXES.some((s) => token.toLowerCase().endsWith(s));
}

function isName(value: string, text: string): boolean {
  const tokens = value.split(/\s+/).filter(Boolean).map((t) => t.replace(/^["'’.\-]+|["'’.\-]+$/gu, ""));
  const low = tokens.map((t) => t.toLowerCase());
  const first = tokens[0] ?? "";
  const start = low[0] ?? "";
  if (first.length < 2 || /[0-9@]/.test(first) || has("name_stop", start) || /['’]s$/u.test(start)) return false;
  if (/^[\u0900-\u097F]/u.test(first)) return !low.some((t) => has("name_stop", t));
  if (isUpper(first.charAt(0)) && !isUpper(text)) return true;
  if (SUFFIXES.some((s) => start.endsWith(s))) return false;
  return low.length === 1 || has("name_next", low[1] ?? "") || !low.slice(1).some((t) => has("name_stop", t));
}

function isPnr(e: Engine, token: string, text: string): boolean {
  if (/[0-9]/.test(token)) return !(/^[0-9]+$/.test(token) && e.years.test(token));
  const low = token.toLowerCase();
  if (token.length !== 6 || has("value_stop", low) || has("name_stop", low)) return false;
  return (isUpper(token) && !isUpper(text) && token !== "STATUS" && token !== "NUMBER") || (low.match(/[aeiou]/g) ?? []).length <= 1;
}

function isMixed6(e: Engine, token: string): boolean {
  if (token.length !== 6) return false;
  let switches = 0;
  for (let i = 1; i < token.length; i += 1) if (/[0-9]/.test(token.charAt(i)) !== /[0-9]/.test(token.charAt(i - 1))) switches += 1;
  return switches >= 2 && !e.flight.test(token) && !/^(?:[AB][0-9]{3}|(?:T[0-9])+$)/i.test(token);
}

function accept(e: Engine, rule: Compiled, m: RegExpMatchArray, text: string): string | null {
  const value = m[1] || m[0];
  const count = digitsOf(value).length;
  let ok = true;
  switch (rule.check) {
    case undefined:
      break;
    case "run":
      return classifyRun(e, value, 10);
    case "run6":
      ok = classifyRun(e, value, 6) !== null;
      break;
    case "digit":
      ok = count > 0;
      break;
    case "digits4":
      ok = count >= 4 && !e.flight.test(value) && !e.years.test(value);
      break;
    case "digits7":
      ok = count >= 7;
      break;
    case "number":
      ok = !e.years.test(value) && !e.officialPhone.test(digitsOf(value));
      break;
    case "secret":
      ok = isSecret(value);
      break;
    case "mixedsecret":
      ok = !/^(?:android|iphone|ios|windows|version|v)[0-9.]+/i.test(value) && !value.includes("://");
      break;
    case "pnr":
      ok = isPnr(e, value, text);
      break;
    case "mixed6":
      ok = isMixed6(e, value.replace(/[ \-]/g, ""));
      break;
    case "email": {
      const at = m[0].indexOf("@");
      ok = !(at > 0 && e.officialLocal.test(m[0].slice(0, at)) && e.officialDomain.test(m[0].slice(at + 1)));
      break;
    }
    case "dob":
      ok = !/after|before|baad|pehle|बाद|पहले|format|between/iu.test(m[1] ?? "");
      break;
    case "address":
      ok = count > 0 || e.away.test(value);
      break;
    case "name":
      ok = isName(value, text);
      break;
    default: {
      ok = !value.split(/\s+/).some((t) => has("proper_stop", t.toLowerCase()));
      if (rule.check === "titled") {
        const words = (text.match(e.token) ?? []).map((t) => t.toLowerCase());
        ok = ok && words.some((w) => has("passenger_context", w)) && !words.some((w) => has("public_figure", w));
      }
    }
  }
  return ok ? rule.category : null;
}

function scan(e: Engine, text: string, output = false): Set<string> {
  const found = new Set<string>();
  for (const view of views(e, text)) {
    const masked = e.masks.reduce((t, mask) => t.replace(mask, (s) => "x".repeat(s.length)), view);
    for (const rule of e.patterns) {
      if (output && !rule.output) continue;
      const target = rule.masked ? masked : view;
      for (const m of target.matchAll(rule.re)) {
        const category = accept(e, rule, m, target);
        if (category) found.add(category);
      }
    }
  }
  return found;
}

function fragment(e: Engine, text: string): string {
  const view = (views(e, text).at(-1) ?? "").replace(/[0-9]{1,2} ?(?:digits?|ank|numbers?|अंक|अंकों)/giu, " ");
  const tokens = (view.match(e.token) ?? []).filter((t) => !has("fragment_filler", t.toLowerCase()));
  const joined = tokens.join("");
  if (e.years.test(tokens.join(" "))) return "";
  if (tokens.filter((t) => /^[\x00-\x7F]{3,}$/.test(t) && t === t.toLowerCase() && t !== t.toUpperCase()).length > 1) return "";
  if (!joined || tokens.length > 5 || joined.length > 19 || !/^[\x00-\x7F]*$/.test(joined)) return "";
  return /[0-9]/.test(joined) || (tokens.length === 1 && isUpper(joined) && joined.length <= 6) ? joined : "";
}

/** A phone number discussed as a company's helpline, with no word that makes it the passenger's own. */
function publicLine(e: Engine, text: string, context: string): boolean {
  return e.helpline.test(normalize(e, context)) && !e.mine.test(normalize(e, text));
}

function screenOne(e: Engine, text: string): string[] {
  const found = scan(e, text);
  if (found.size > 0 && [...found].every((c) => c === "phone" || c === "id_number") && publicLine(e, text, text)) return [];
  const piece = fragment(e, text);
  if (/^[0-9]{4,}$/.test(piece) && !e.officialPhone.test(piece)) found.add("code");
  return [...found].sort();
}

/** Categories of personal data in one passenger text; empty when it is clean. */
export function screen(text: string): string[] {
  const e = getEngine();
  return e ? screenOne(e, text) : [];
}

/** Could this message be one piece of an identifier that is spread over several messages? */
export function isFragment(text: string): boolean {
  const e = getEngine();
  return !!e && (fragment(e, text) !== "" || TAIL.test(normalize(e, text)));
}

/** Stricter shapes for assistant text: official contacts, statistics and ordinary dates are fine. */
export function screenOutput(text: string): string[] {
  const e = getEngine();
  return e ? [...scan(e, text, true)].sort() : [];
}

/** Like the backend's screen_message: the message alone, then combined with earlier passenger turns. */
export function screenMessage(message: string, earlier: readonly string[] = []): string[] {
  const e = getEngine();
  if (!e) return [];
  const recent = earlier.slice(-EARLIER_TURNS);
  const last = recent.at(-1);
  const found = screenOne(e, message);
  const aboutError = /code|कोड/iu.test(message) && !!last && /error|त्रुटि|एरर/iu.test(last);
  if (found.length > 0 && !(found.length === 1 && found[0] === "code" && aboutError)) {
    const phoneLike = found.every((c) => c === "phone" || c === "id_number" || c === "code");
    return phoneLike && last !== undefined && publicLine(e, `${last} ${message}`, last) ? [] : found;
  }
  if (last === undefined) return [];
  const piece = fragment(e, message);
  if (piece) {
    const pieces = recent.map((t) => fragment(e, t)).filter(Boolean);
    const tail = TAIL.exec(normalize(e, last));
    if (pieces.length === 0 && tail?.[1]) pieces.push(tail[1]);
    for (let i = 0; i < pieces.length; i += 1) {
      const joined = scan(e, [...pieces.slice(i), piece].join(""));
      if (joined.size > 0) return [...joined].sort();
    }
  }
  if (Array.from(message).length <= 80) {
    const previous = Array.from(recent.slice(-3).join("\n")).slice(-300).join("");
    const known = scan(e, previous);
    const added = [...scan(e, `${previous}\n${message}`)].filter((c) => !known.has(c));
    if (added.length > 0) return added.sort();
  }
  return [];
}
