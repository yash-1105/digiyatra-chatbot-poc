/**
 * Personal-data screener for the browser: the same rules and steps as backend/app/security/privacy.py.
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

type Hit = [category: string, start: number, end: number];

const MACROS = rules.macros as Record<string, string>;
const NUMBERS = rules.numbers as Record<string, string>;
const REPEATS = rules.repeats as Record<string, number>;
const SPELL = rules.spelling as unknown as {
  links: string[]; weak: string[]; keywords: string[]; tens: string[]; leet: string[];
  leet_map: Record<string, string>; ordinals: Record<string, string>;
};
const CUES = rules.cues as unknown as {
  pieces: string; reverse: string; figures: string; not_code: string; postal: string; place: string; topics: Record<string, string>;
};
const NAMES = rules.names as unknown as { given: string[]; family: string[]; famous: string[]; place_after: string; cue_before: string };
const WORDS = Object.fromEntries(Object.entries(rules.words).map(([k, v]) => [k, new Set<string>(v)]));
const SUFFIXES = rules.words.not_first_word_suffix;
const HOMOGLYPHS = rules.homoglyphs as Record<string, string>;
const ALNUM = "A-Za-z0-9\\u0900-\\u097F";
const EARLIER_TURNS = 8;
const LINKS = new Set(SPELL.links);
const WEAK = new Set(SPELL.weak);
const KEYWORDS = new Set(SPELL.keywords);
const TENS = new Set(SPELL.tens);
const LEET = new Set(SPELL.leet);
const GIVEN = new Set(NAMES.given);
const FAMILY = new Set(NAMES.family);
const FAMOUS = new Set(NAMES.famous);

function expand(pattern: string): string {
  let p = pattern;
  while (p.includes("<<")) p = p.replace(/<<([A-Z]+)>>/g, (_, name: string) => MACROS[name] ?? "");
  return p;
}

function compile(pattern: string, flags = "giu"): RegExp {
  return new RegExp(expand(pattern), flags);
}

function build() {
  const ordinals = Object.keys(SPELL.ordinals).sort((a, b) => b.length - a.length).join("|");
  return {
    strip: compile(rules.strip, "giu"),
    masks: rules.masks.map((m) => compile(m)),
    patterns: (rules.patterns as Rule[]).map(
      (p): Compiled => ({
        category: p.c, re: compile(p.re, `${p.check === "sixdigit" ? "d" : ""}${p.cs ? "gu" : "giu"}`), check: p.check, masked: !!p.masked, output: !!p.out,
      }),
    ),
    officialLocal: compile(rules.official.email_local, "iu"),
    officialDomain: compile(rules.official.email_domain, "iu"),
    helpline: compile(rules.official.helpline, "iu"),
    mine: compile(rules.official.mine, "iu"),
    officialPhone: compile(rules.official.phones, "iu"),
    years: compile(rules.year_run, "iu"),
    flight: compile(rules.flight, "iu"),
    away: compile("<<B>><<AWAY>><<E>>", "iu"),
    pieces: compile(CUES.pieces, "iu"),
    reverse: compile(CUES.reverse, "iu"),
    figures: compile(CUES.figures, "iu"),
    notCode: compile(CUES.not_code, "iu"),
    postal: compile(CUES.postal, "iu"),
    place: compile(CUES.place, "iu"),
    topics: Object.entries(CUES.topics).map(([word, p]) => [word, compile(p, "iu")] as const),
    ordinal: compile(`<<B>>(${ordinals})(?=\\s+(?:of\\s+)?<<MON>><<E>>)`, "giu"),
    said: [
      [compile("\\s+(?:dash|hyphen|डैश|हाइफन)\\s+"), "-"],
      [compile("\\s+(?:underscore|अंडरस्कोर)\\s+"), "_"],
    ] as const,
    placeAfter: compile(NAMES.place_after, "iu"),
    nameCue: compile(NAMES.cue_before, "iu"),
    token: new RegExp(`[${ALNUM}]+`, "gu"),
    spaced: new RegExp(`(?<![A-Za-z0-9])[A-Za-z0-9@&#$!](?:[^${ALNUM}@&#$!]{1,3}[A-Za-z0-9@&#$!](?![A-Za-z0-9])){4,}`, "gu"),
  };
}

const LOOKALIKE = /(?<![A-Za-z0-9])([A-Z]?)([0-9OoIlSBZ]{6,}|(?!I5)[0-9OoIl]{2,})(?![A-Za-z0-9])/gu;
const LEETWORD = /(?<![A-Za-z0-9])(?=[A-Za-z0-9@$]*[A-Za-z])(?=[A-Za-z0-9@$]*[0-9@$])[A-Za-z0-9@$]{3,14}(?![A-Za-z0-9@$])/gu;
const LEETNAME = /(?<![A-Za-z0-9])[A-Z][a-z0134578]{3,14}(?![A-Za-z0-9])/gu;
const GLUE = /(?<=[A-Za-z0-9])\s*[+*|•·~^]+\s*(?=[A-Za-z0-9])/gu;
const STARS = /(?<=[A-Za-z0-9\-/])\*+(?=[A-Za-z0-9\-/])/gu;
const FILLER = /(?<=[0-9])[xX]{1,3}(?=[0-9])/gu;
const PERCENT = /(?:%[0-9A-Fa-f]{2}){3,}/gu;
const ENTITY = /&#(?:x([0-9A-Fa-f]{1,5})|([0-9]{1,6}));/gu;
const BASE64 = /(?<![A-Za-z0-9+/_\-])([A-Za-z0-9+/_\-]{12,400})={0,2}(?![A-Za-z0-9+/_\-=])/gu;
const DASHES = /[\u2010-\u2015\u2212]/gu;
const AS_IN = /(?<![A-Za-z0-9])([A-Za-z]) (?:as in|for) [A-Za-z]{3,}/gu;
const SPACED4 = /(?<![A-Za-z0-9.,:\-])[0-9](?:[ .\-]{1,2}[0-9]){3}(?![A-Za-z0-9]|[ .,:\-]{1,2}[0-9])/gu;
const VERSION = /^[vV]?[0-9]{1,3}(?:\.[0-9]{1,3}){1,2}$/u;
const COUNT = /[0-9]{1,2} ?(?:digits?|ank|numbers?|अंक|अंकों)/giu;
const NAME_TOKEN = /[A-Za-z][A-Za-z'’]*|[\u0900-\u0963\u0966-\u097F]+/gu;
const TAIL = /[:\-]\s*([A-Z0-9]{2,12})$/u;
const GROUPED = /(?<![0-9])[0-9]{1,3}(?:,[0-9]{2,3})+(?![0-9])/u;
const HEAD = /^[\s.…\-]*([0-9][0-9 \-]{1,14}[0-9])(?![0-9])/u;
const TAIL_DIGITS = /(?<![0-9])([0-9][0-9 \-]{1,14}[0-9])[\s.…\-]*$/u;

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

// ------------------------------------------------------------- Python str helpers
const digitsOf = (s: string) => s.replace(/[^0-9]/g, "");
const isUpper = (s: string) => /\p{L}/u.test(s) && s === s.toUpperCase() && s !== s.toLowerCase();
const isLower = (s: string) => /\p{L}/u.test(s) && s === s.toLowerCase() && s !== s.toUpperCase();
const isAscii = (s: string) => /^[\x00-\x7F]*$/.test(s);
const isDigits = (s: string) => /^[0-9]+$/.test(s);
const isSpace = (s: string) => s.length > 0 && /^\s+$/u.test(s);
const has = (set: string, word: string) => WORDS[set]?.has(word) ?? false;
const STICKY = new WeakMap<RegExp, RegExp>();
/** Python's re.match: anchored at the start. */
const at0 = (re: RegExp, s: string) => {
  let sticky = STICKY.get(re);
  if (!sticky) {
    sticky = new RegExp(re.source, re.flags.replace(/[gyd]/g, "") + "y");
    STICKY.set(re, sticky);
  }
  sticky.lastIndex = 0;
  return sticky.test(s);
};
const search = (re: RegExp, s: string) => {
  re.lastIndex = 0;
  const ok = re.test(s);
  re.lastIndex = 0;
  return ok;
};
const translate = (s: string, map: Record<string, string>) => Array.from(s, (ch) => (Object.hasOwn(map, ch) ? map[ch] : ch)).join("");
const LOOKALIKES: Record<string, string> = { O: "0", o: "0", I: "1", l: "1", S: "5", B: "8", Z: "2" };

function normalize(e: Engine, text: string): string {
  const plain = text.normalize("NFKC").replace(e.strip, "").replace(DASHES, "-");
  const digits = Array.from(plain, (ch) => {
    const code = ch.codePointAt(0) ?? 0;
    const zero = rules.digit_zeros.find((z) => code >= z && code < z + 10);
    return zero !== undefined ? String(code - zero) : ch;
  }).join("");
  return /[A-Za-z]/.test(digits) ? translate(digits, HOMOGLYPHS) : digits;
}

// ------------------------------------------------------------- disguises
function lookalike(match: string, first: string, rest: string): string {
  const digits = (rest.match(/[0-9]/g) ?? []).length;
  if ((first && (rest.length < 6 || digits < 4)) || digits * 2 < rest.length) return match;
  return first + translate(rest, LOOKALIKES);
}

function leet(word: string): string {
  const low = translate(word.toLowerCase(), SPELL.leet_map);
  return LEET.has(low) ? low : word;
}

function leetName(word: string): string {
  const inner = /[a-z][0-9]+[a-z]/.test(word);
  return inner && (word.match(/[a-z]/g) ?? []).length >= 3 && /[A-Za-z]$/.test(word) ? translate(word, SPELL.leet_map) : word;
}

type Piece = [value: string, kind: string, start: number, end: number];

function spelled(text: string): string {
  const out: string[] = [];
  let at = 0;
  let run: Piece[] = [];
  const flush = () => {
    while (run.at(-1)?.[1] === "link") run.pop();
    while (run[0]?.[1] === "link" || run[0]?.[1] === "weak") run.shift();
    const first = run[0];
    const final = run.at(-1);
    const spoken = run.filter(([v, k]) => ["word", "weak", "tens", "repeat"].includes(k) || ["sau", "hundred", "सौ"].includes(v)).length;
    const mixed = spoken > 0 && run.every(([v, k]) => k !== "raw" || (isDigits(v) && v.length <= 4))
      && run.reduce((n, [v]) => n + (isDigits(v) ? v.length : 0), 0) >= 8;
    if (first && final && (spoken >= 3 || mixed)) {
      let joined = "";
      let repeat = 1;
      let tens = false;
      for (const [value, kind] of run) {
        if (kind === "repeat") {
          repeat = Number(value);
          continue;
        }
        if (kind === "link") {
          tens = false;
          continue;
        }
        if (tens && (kind === "word" || kind === "weak") && value.length === 1 && "123456789".includes(value)) {
          joined = joined.slice(0, -1) + value;
          tens = false;
          continue;
        }
        joined += value.repeat(repeat);
        repeat = 1;
        tens = kind === "tens";
      }
      out.push(`${text.slice(at, first[2])}${joined} `);
      at = final[3];
    }
    run = [];
  };
  for (const m of text.matchAll(new RegExp(`[${ALNUM}]+`, "gu"))) {
    const token = m[0];
    const low = token.toLowerCase();
    const start = m.index ?? 0;
    const end = start + token.length;
    const previous = run.at(-1);
    if (previous && (start - previous[3] > 5 || text.slice(previous[3], start).includes("\n\n"))) flush();
    let piece: [string, string];
    if (Object.hasOwn(REPEATS, low)) piece = [String(REPEATS[low]), "repeat"];
    else if (Object.hasOwn(NUMBERS, low)) {
      const value = NUMBERS[low] ?? "";
      piece = [value, TENS.has(low) ? "tens" : WEAK.has(low) && /^[A-Za-z]+$/.test(value) ? "weak" : "word"];
    } else if (LINKS.has(low)) piece = [low, "link"];
    else if (isAscii(token) && (token.length === 1 || (isDigits(token) && token.length <= 12) || (isUpper(token) && token.length <= 5 && !KEYWORDS.has(token)))) {
      piece = [token, "raw"];
    } else {
      flush();
      continue;
    }
    run.push([piece[0], piece[1], start, end]);
  }
  flush();
  return out.length ? [...out, text.slice(at)].join("") : text;
}

function spaced(run: string): string {
  const joined = run.replace(new RegExp(`[^${ALNUM}@&#$!]`, "gu"), "");
  return "123456789".includes(joined) ? run : joined;
}

function decoded(text: string): string {
  const percent = (s: string) => {
    const bytes = new Uint8Array((s.match(/[0-9A-Fa-f]{2}/g) ?? []).map((h) => parseInt(h, 16)));
    return new TextDecoder("utf-8").decode(bytes);
  };
  const entity = (_: string, hex?: string, dec?: string) => {
    const code = hex ? parseInt(hex, 16) : Number(dec);
    return code >= 32 && code < 0xd800 ? String.fromCodePoint(code) : " ";
  };
  const base64 = (whole: string, body: string) => {
    const raw = body.replace(/-/g, "+").replace(/_/g, "/");
    if (raw.length % 4 === 1) return whole;
    try {
      const data = atob(raw + "=".repeat((4 - (raw.length % 4)) % 4));
      return Array.from(data).every((c) => c.charCodeAt(0) >= 32 && c.charCodeAt(0) < 127) ? data : whole;
    } catch {
      return whole;
    }
  };
  return text.replace(PERCENT, percent).replace(ENTITY, entity).replace(BASE64, base64);
}

function resolve(e: Engine, input: string): string {
  let text = input.replace(AS_IN, "$1");
  for (const [pattern, sign] of e.said) text = text.replace(pattern, sign);
  text = spelled(text.replace(e.spaced, spaced).replace(SPACED4, spaced));
  text = text.replace(e.ordinal, (_, word: string) => SPELL.ordinals[word.toLowerCase()] ?? word);
  return text
    .replace(LOOKALIKE, lookalike)
    .replace(LEETWORD, leet)
    .replace(LEETNAME, leetName);
}

function unique(values: string[]): string[] {
  return [...new Set(values)];
}

function views(e: Engine, text: string, output = false): string[] {
  const base = normalize(e, text);
  const out = [base, resolve(e, base)];
  const dec = decoded(base);
  if (dec !== base) out.push(resolve(e, normalize(e, dec)));
  const glued = base.replace(STARS, "").replace(GLUE, "").replace(FILLER, "");
  if (glued !== base) out.push(glued, resolve(e, glued));
  if (output) return unique(out);
  if (search(e.reverse, base)) {
    out.push(base.replace(e.token, (t) => Array.from(t).reverse().join("")));
    out.push(base.replace(/[0-9A-Za-z][0-9A-Za-z ]{8,}[0-9A-Za-z]/g, (t) => Array.from(t).reverse().join("")));
  }
  if (search(e.pieces, base)) {
    const joined = pieces(e, out[1] ?? base);
    if (joined) out.push(withTopic(e, base, joined));
  }
  return unique(out);
}

function pieces(e: Engine, view: string, minimum = 2): string {
  const upperView = isUpper(view);
  const found = (view.replace(COUNT, " ").match(e.token) ?? []).filter((t) => isAscii(t) && t.length <= 12 && (
    /[0-9]/.test(t) || (!upperView && isUpper(t) && t.length <= 6 && t !== "A" && t !== "I" && !KEYWORDS.has(t) && !has("ticket_stop", t.toLowerCase()))));
  const digits = found.reduce((n, t) => n + (t.match(/[0-9]/g) ?? []).length, 0);
  if (found.length < (digits >= 8 ? 1 : minimum) || digits < 3 || found.every((t) => at0(e.years, t) || at0(e.flight, t))) return "";
  return found.join("");
}

function withTopic(e: Engine, context: string, joined: string): string {
  const topics = e.topics.filter(([, p]) => search(p, context)).map(([word]) => word);
  return [joined, ...topics.map((word) => `${word} ${joined}`)].join(" ; ");
}

// ------------------------------------------------------------- checks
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
  if (digits.length < minimum || at0(e.years, value.trim()) || at0(e.officialPhone, digits)) return null;
  if (groups.length > 4 && groups.every((g) => g.length <= 3) && groups.every((g, i) => i === 0 || Number(g) === Number(groups[i - 1]) + 1)) return null;
  if (value.startsWith("+") || minimum < 10 || /^(?:0|91|0091)?[6-9][0-9]{9}$/.test(digits)) return "phone";
  if (digits.length >= 13 && digits.length <= 19 && luhn(digits)) return "payment_card";
  return (digits.length === 12 || digits.length === 16) && !/^[01]/.test(digits) ? "aadhaar" : "id_number";
}

const stripEdges = (s: string) => s.replace(/^["'.,;:!?)।]+|["'.,;:!?)।]+$/gu, "");

function isSecret(raw: string): boolean {
  const token = stripEdges(raw);
  const parts = token.toLowerCase().split(/[^A-Za-z\u0900-\u097F]+/u).filter(Boolean);
  const digit = /[0-9]/.test(token);
  if (token.length < 4 || (!digit && parts.some((p) => has("value_stop", p)))) return false;
  return digit || !SUFFIXES.some((s) => token.toLowerCase().endsWith(s));
}

function isStrongSecret(raw: string): boolean {
  const token = stripEdges(raw);
  const kinds = [/[a-z]/, /[A-Z]/, /[@#$!&*_%^+=\-]/].filter((p) => p.test(token)).length;
  return token.length >= 6 && isAscii(token) && /[0-9]/.test(token) && kinds >= 2 && !token.includes("/")
    && !/^(?:android|iphone|ios|windows|version|v|ver)[0-9.\-]+/i.test(token) && !/^[0-9]+-?[a-z]+$/.test(token);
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
  if (/[0-9]/.test(token)) return !(isDigits(token) && at0(e.years, token));
  const low = token.toLowerCase();
  if (token.length !== 6 || has("value_stop", low) || has("name_stop", low)) return false;
  return (isUpper(token) && !isUpper(text) && token !== "STATUS" && token !== "NUMBER") || (low.match(/[aeiou]/g) ?? []).length <= 1;
}

function isMixed6(e: Engine, token: string): boolean {
  if (token.length !== 6) return false;
  let switches = 0;
  for (let i = 1; i < token.length; i += 1) if (/[0-9]/.test(token.charAt(i)) !== /[0-9]/.test(token.charAt(i - 1))) switches += 1;
  return switches >= 2 && !at0(e.flight, token) && !/^(?:[AB][0-9]{3}|(?:T[0-9])+$)/i.test(token);
}

const title = (w: string) => isUpper(w.charAt(0)) && isLower(w.slice(1).replace(/['’]/g, ""));

/** A common Indian given name followed by a family (or second given) name, as in privacy._person. */
function isPerson(e: Engine, view: string): boolean {
  const tokens = [...view.matchAll(NAME_TOKEN)].map((m) => ({ text: m[0], start: m.index ?? 0, end: (m.index ?? 0) + m[0].length }));
  for (let i = 0; i + 1 < tokens.length; i += 1) {
    const a = tokens[i];
    const b = tokens[i + 1];
    if (!a || !b) break;
    const l1 = a.text.toLowerCase();
    const l2 = b.text.toLowerCase();
    if (!GIVEN.has(l1) || !isSpace(view.slice(a.end, b.start))) continue;
    if (!FAMILY.has(l2) && !(GIVEN.has(l2) && l1.length > 3 && l2.length > 3)) continue;
    if (isAscii(a.text) !== isAscii(b.text)) continue;
    if (isAscii(a.text) && !(title(a.text) && title(b.text))
      && !(isLower(a.text) && isLower(b.text) && search(e.nameCue, view.slice(Math.max(0, a.start - 25), a.start)))) continue;
    const next = tokens[i + 2];
    const third = next && isSpace(view.slice(b.end, next.start)) ? next : undefined;
    if (FAMOUS.has(`${l1} ${l2}`) || (third && FAMOUS.has(`${l2} ${third.text.toLowerCase()}`))) continue;
    const before = tokens[i - 1];
    if (before && FAMOUS.has(`${before.text.toLowerCase()} ${l1}`)) continue;
    const from = third && FAMILY.has(third.text.toLowerCase()) ? third.end : b.end;
    if (at0(e.placeAfter, view.slice(from).slice(0, 40))) continue;
    return true;
  }
  return false;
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
      return classifyRun(e, value, 6) ? rule.category : null;
    case "digit":
      ok = count > 0;
      break;
    case "digits4":
      ok = count >= 4 && !at0(e.flight, value) && !at0(e.years, value);
      break;
    case "digits7":
      ok = count >= 7;
      break;
    case "number":
      ok = !at0(e.years, value) && !at0(e.officialPhone, digitsOf(value));
      break;
    case "secret":
      ok = isSecret(value);
      break;
    case "mixedsecret":
      ok = !/^(?:android|iphone|ios|windows|version|v)[0-9.]+/i.test(value) && !value.includes("://");
      break;
    case "strongsecret":
      ok = isStrongSecret(value);
      break;
    case "sixdigit": {
      const start = (m as RegExpMatchArray & { indices?: [number, number][] }).indices?.[1]?.[0] ?? m.index ?? 0;
      ok = !at0(e.years, value) && !at0(e.officialPhone, digitsOf(value)) && !search(e.notCode, text.slice(Math.max(0, start - 40), start))
        && !(digitsOf(value).length === 6 && search(e.postal, text));
      break;
    }
    case "pin": {
      const digits = digitsOf(value);
      ok = !at0(e.officialPhone, digits) && !(digits.length === 6 && (search(e.postal, text) || search(e.place, text)));
      break;
    }
    case "spokenmail": {
      const low = value.toLowerCase().replace(/^[.,:;!?"'()[\]]+|[.,:;!?"'()[\]]+$/g, "");
      ok = low.length > 1 && !has("mail_stop", low) && !at0(e.officialLocal, low);
      break;
    }
    case "ticketname": {
      const parts = value.toLowerCase().split(/[/ ]/);
      ok = Math.max(...parts.map((p) => p.length)) > 3 && Math.min(...parts.slice(0, 2).map((p) => p.length)) > 2
        && !parts.some((p) => has("ticket_stop", p) || has("proper_stop", p));
      break;
    }
    case "hindiname":
      ok = !value.split(/\s+/).filter(Boolean).some((t) => has("hindi_stop", t) || has("name_stop", t));
      break;
    case "pnr":
      ok = isPnr(e, value, text);
      break;
    case "mixed6":
      ok = isMixed6(e, value.replace(/[ \-]/g, ""));
      break;
    case "email": {
      const at = m[0].indexOf("@");
      ok = !(at >= 0 && at0(e.officialLocal, m[0].slice(0, at)) && at0(e.officialDomain, m[0].slice(at + 1)));
      break;
    }
    case "dob":
      ok = !/after|before|baad|pehle|बाद|पहले|format|between/iu.test(m[1] ?? "");
      break;
    case "address":
      ok = count > 0 || search(e.away, value);
      break;
    case "name":
      ok = isName(value, text);
      break;
    default: {
      const words = new Set((text.match(e.token) ?? []).map((t) => t.toLowerCase()));
      ok = !value.split(/\s+/).filter(Boolean).some((t) => has("proper_stop", t.toLowerCase()));
      if (rule.check === "titled") {
        ok = ok && [...words].some((w) => has("passenger_context", w)) && ![...words].some((w) => has("public_figure", w));
      }
    }
  }
  return ok ? rule.category : null;
}

function scanView(e: Engine, view: string, output: boolean): Hit[] {
  const hits: Hit[] = [];
  let masked: string | null = null;
  for (const rule of e.patterns) {
    if (output && !rule.output) continue;
    if (rule.masked && masked === null) masked = e.masks.reduce((t, mask) => t.replace(mask, (s) => "x".repeat(s.length)), view);
    const target = rule.masked ? (masked as string) : view;
    for (const m of target.matchAll(rule.re)) {
      const category = accept(e, rule, m, target);
      if (category) hits.push([category, m.index ?? 0, (m.index ?? 0) + m[0].length]);
    }
  }
  return hits;
}

function scan(e: Engine, text: string, output = false): Set<string> {
  const all = views(e, text, output);
  const found = new Set<string>();
  for (const view of all) for (const [category] of scanView(e, view, output)) found.add(category);
  if (!output && !found.has("name") && all.slice(0, 2).some((view) => isPerson(e, view))) found.add("name");
  return found;
}

function fragment(e: Engine, text: string, lenient = false): string {
  const view = resolve(e, normalize(e, text)).replace(COUNT, " ");
  let tokens = (view.match(e.token) ?? []).filter((t) => !has("fragment_filler", t.toLowerCase()) && !KEYWORDS.has(t));
  if (lenient && tokens.length <= 8) tokens = tokens.filter(isAscii);
  let joined = tokens.join("");
  if (at0(e.years, tokens.join(" "))) return "";
  if (tokens.filter((t) => isAscii(t) && isLower(t) && t.length > 2).length > 1) return "";
  if (lenient && tokens.some((t) => /[0-9]/.test(t))) {
    tokens = tokens.filter((t) => !(isLower(t) && /^[A-Za-z]+$/.test(t) && t.length > 2));
    joined = tokens.join("");
  }
  if (!joined || tokens.length > 5 || joined.length > 19 || !isAscii(joined)) return "";
  return /[0-9]/.test(joined) || (tokens.length === 1 && isUpper(joined) && joined.length <= 6) ? joined : "";
}

/** A phone number discussed as a company's helpline, with no word that makes it the passenger's own. */
function publicLine(e: Engine, text: string, context: string): boolean {
  return search(e.helpline, normalize(e, context)) && !search(e.mine, normalize(e, text));
}

function screenOne(e: Engine, text: string): string[] {
  const found = scan(e, text);
  if (found.size > 0 && [...found].every((c) => c === "phone" || c === "id_number") && publicLine(e, text, text)) return [];
  const piece = fragment(e, text);
  if (isDigits(piece) && piece.length >= 4 && !at0(e.officialPhone, piece) && !VERSION.test(normalize(e, text).replace(/^[ ?.]+|[ ?.]+$/g, ""))) {
    found.add("code");
  }
  return [...found].sort();
}

function pieceOf(e: Engine, text: string): string {
  const piece = fragment(e, text, true);
  if (piece) return piece;
  const all = views(e, text);
  const view = all[all.length > 1 ? 1 : 0] ?? "";
  return Array.from(view).length <= 120 && search(e.pieces, normalize(e, text)) ? pieces(e, view, 1) : "";
}

function screenWith(e: Engine, message: string, earlier: readonly string[]): string[] {
  const piece = pieceOf(e, message);
  if (piece) {
    const found = earlier.map((t) => pieceOf(e, t)).filter(Boolean);
    const tail = TAIL.exec(normalize(e, earlier.at(-1) ?? ""));
    if (found.length === 0 && tail?.[1]) found.push(tail[1]);
    const context = [...earlier, message].map((t) => normalize(e, t)).join(" ");
    for (let i = 0; i < found.length; i += 1) {
      const joined = [...found.slice(i), piece].join("");
      const hits = new Set([...scan(e, withTopic(e, context, joined)), ...scan(e, joined.replace(/[^0-9]/g, ""))]);
      if (hits.size > 0) return [...hits].sort();
    }
  }
  const head = HEAD.exec(normalize(e, message));
  const tailDigits = TAIL_DIGITS.exec(normalize(e, earlier.at(-1) ?? ""));
  if (head && tailDigits) {
    const joined = digitsOf(`${tailDigits[1] ?? ""}${head[1] ?? ""}`);
    const context = [...earlier.slice(-2), message].map((t) => normalize(e, t)).join(" ");
    const hits = new Set([...scan(e, withTopic(e, context, joined)), ...scan(e, joined)]);
    if (hits.size > 0) return [...hits].sort();
  }
  if (Array.from(message).length <= 80 && !GROUPED.test(message)) {
    const previous = Array.from(earlier.slice(-3).join(" ")).slice(-300).join("");
    const known = scan(e, previous);
    const added = [...scan(e, `${previous} ${message}`)].filter((c) => !known.has(c));
    if (added.length > 0) return added.sort();
  }
  return [];
}

/** Categories of personal data in one passenger text; empty when it is clean. */
export function screen(text: string): string[] {
  const e = getEngine();
  return e ? screenOne(e, text) : [];
}

/** Could this message be one piece of an identifier that is spread over several messages? */
export function isFragment(text: string): boolean {
  const e = getEngine();
  return !!e && (pieceOf(e, text) !== "" || TAIL.test(normalize(e, text)));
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
  let found = screenOne(e, message);
  if (found.every((c) => c === "code" || c === "otp") && /code|कोड/iu.test(message) && !/otp|ओटीपी/iu.test(message)
    && last !== undefined && /error|त्रुटि|एरर/iu.test(last)) {
    return []; // the number of an error message they were just talking about
  }
  if (found.length > 0 && found.every((c) => c === "id_number" || c === "code") && message.includes("?") && Array.from(message).length < 40
    && last !== undefined && search(e.figures, normalize(e, last))) {
    found = [];
  }
  if (found.length > 0 && found.every((c) => c === "phone" || c === "id_number" || c === "code")
    && last !== undefined && publicLine(e, `${last} ${message}`, last)) {
    return [];
  }
  if (found.length > 0) return found;
  return recent.length ? screenWith(e, message, recent) : [];
}
