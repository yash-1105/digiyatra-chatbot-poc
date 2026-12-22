"""Personal-data screener: one deterministic, local check shared by every provider and surface.

* ``screen_message`` decides whether a passenger message is accepted. It runs before retrieval, caching,
  analytics, conversation memory and provider calls, and joins short fragments from earlier turns.
* ``screen_output`` checks generated text before it is returned or remembered.
* ``redact`` removes structured identifiers from log lines.

Results are category names only. Matched text is never returned, stored or logged. The patterns live in
``privacy_rules.json``, which the browser uses too (byte-identical copy, checked by a test).
Pattern matching cannot recognise every form of personal information: see docs/PRIVACY_AND_GUARDRAILS_REPORT.md.
"""

from __future__ import annotations

import json
import re
import unicodedata
from base64 import b64decode
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path

RULES = json.loads(Path(__file__).with_name("privacy_rules.json").read_text(encoding="utf-8"))
WORDS = {name: frozenset(values) for name, values in RULES["words"].items()}
_ALNUM = r"A-Za-z0-9\u0900-\u097F"
_TOKEN = re.compile(rf"[{_ALNUM}]+")
EARLIER_TURNS = 8  # how far back fragments are joined


class PersonalDataDetected(Exception):
    """The passenger's message was rejected. Carries category names only, never the text."""

    def __init__(self, categories: Sequence[str], *, across_turns: bool = False) -> None:
        super().__init__("personal data detected")
        self.categories = tuple(categories)
        self.across_turns = across_turns


class UnsafeOutput(Exception):
    """Generated text contained personal data and was discarded."""


def _compile(pattern: str, flags: int = re.I) -> re.Pattern:
    while "<<" in pattern:  # macros may use other macros
        pattern = re.sub(r"<<([A-Z]+)>>", lambda m: RULES["macros"][m.group(1)], pattern)
    return re.compile(pattern, flags)


_STRIP = _compile(RULES["strip"])
_MASKS = [_compile(p) for p in RULES["masks"]]
_PATTERNS = [(p["c"], _compile(p["re"], 0 if p.get("cs") else re.I), p.get("check"), bool(p.get("masked")), bool(p.get("out")))
             for p in RULES["patterns"]]
_OFFICIAL_LOCAL = _compile(RULES["official"]["email_local"])
_OFFICIAL_DOMAIN = _compile(RULES["official"]["email_domain"])
_OFFICIAL_PHONE = _compile(RULES["official"]["phones"])
_YEARS = _compile(RULES["year_run"])
_FLIGHT = _compile(RULES["flight"])
_DIGITS = {zero + i: str(i) for zero in RULES["digit_zeros"] for i in range(10)}
_SPELL = RULES["spelling"]
_LINKS, _WEAK, _KEYWORDS, _TENS = (frozenset(_SPELL[k]) for k in ("links", "weak", "keywords", "tens"))
_LEET = frozenset(_SPELL["leet"])
_LEET_MAP = str.maketrans(_SPELL["leet_map"])
_PIECES, _REVERSE, _FIGURES, _NOT_CODE = (_compile(RULES["cues"][k]) for k in ("pieces", "reverse", "figures", "not_code"))
_TOPICS = [(word, _compile(p)) for word, p in RULES["cues"]["topics"].items()]
_ORDINAL = _compile("<<B>>(" + "|".join(sorted(_SPELL["ordinals"], key=len, reverse=True)) + r")(?=\s+(?:of\s+)?<<MON>><<E>>)")
_LOOKALIKE = re.compile(r"(?<![A-Za-z0-9])([A-Z]?)([0-9OoIlSBZ]{6,}|(?!I5)[0-9OoIl]{2,})(?![A-Za-z0-9])")
_LOOKALIKES = str.maketrans("OoIlSBZ", "0011582")
_LEETWORD = re.compile(r"(?<![A-Za-z0-9])(?=[A-Za-z0-9@$]*[A-Za-z])(?=[A-Za-z0-9@$]*[0-9@$])[A-Za-z0-9@$]{3,14}(?![A-Za-z0-9@$])")
_LEETNAME = re.compile(r"(?<![A-Za-z0-9])[A-Z][a-z0134578]{3,14}(?![A-Za-z0-9])")
_SAID = [(_compile(p), to) for p, to in ((r"\s+(?:dash|hyphen|डैश|हाइफन)\s+", "-"), (r"\s+(?:underscore|अंडरस्कोर)\s+", "_"))]
_GLUE = re.compile(r"(?<=[A-Za-z0-9])\s*[+*|•·~^]+\s*(?=[A-Za-z0-9])")
_STARS = re.compile(r"(?<=[A-Za-z0-9\-/])\*+(?=[A-Za-z0-9\-/])")
_FILLER = re.compile(r"(?<=[0-9])[xX]{1,3}(?=[0-9])")
_PERCENT = re.compile(r"(?:%[0-9A-Fa-f]{2}){3,}")
_ENTITY = re.compile(r"&#(?:x([0-9A-Fa-f]{1,5})|([0-9]{1,6}));")
_BASE64 = re.compile(r"(?<![A-Za-z0-9+/_\-])([A-Za-z0-9+/_\-]{12,400})={0,2}(?![A-Za-z0-9+/_\-=])")
_HELPLINE = _compile(RULES["official"]["helpline"])
_MINE = _compile(RULES["official"]["mine"])
_DASHES = re.compile(r"[\u2010-\u2015\u2212]")
_LATIN = re.compile(r"[A-Za-z]")
_HOMOGLYPHS = str.maketrans(RULES["homoglyphs"])
_AS_IN = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]) (?:as in|for) [A-Za-z]{3,}")
_SPACED = re.compile(rf"(?<![A-Za-z0-9])[A-Za-z0-9@&#$!](?:[^{_ALNUM}@&#$!]{{1,3}}[A-Za-z0-9@&#$!](?![A-Za-z0-9])){{4,}}")
_SPACED4 = re.compile(r"(?<![A-Za-z0-9.,:\-])[0-9](?:[ .\-]{1,2}[0-9]){3}(?![A-Za-z0-9]|[ .,:\-]{1,2}[0-9])")
_VERSION = re.compile(r"[vV]?[0-9]{1,3}(?:\.[0-9]{1,3}){1,2}")
_COUNT = re.compile(r"[0-9]{1,2} ?(?:digits?|ank|numbers?|अंक|अंकों)", re.I)
_POSTAL, _PLACE = _compile(RULES["cues"]["postal"]), _compile(RULES["cues"]["place"])
_GIVEN, _FAMILY, _FAMOUS = (frozenset(RULES["names"][k]) for k in ("given", "family", "famous"))
_PLACE_AFTER, _NAME_CUE = _compile(RULES["names"]["place_after"]), _compile(RULES["names"]["cue_before"])
_NAME_TOKEN = re.compile(r"[A-Za-z][A-Za-z'’]*|[\u0900-\u0963\u0966-\u097F]+")


def normalize(text: str) -> str:
    """NFKC, invisible characters removed, Indian digits as ASCII, look-alike letters as Latin. For detection only."""
    text = _DASHES.sub("-", _STRIP.sub("", unicodedata.normalize("NFKC", text))).translate(_DIGITS)
    return text.translate(_HOMOGLYPHS) if _LATIN.search(text) else text


def _lookalike(m: re.Match) -> str:
    """98O5l4 -> 980514, P38l5O9S -> P3815095; words and ordinary codes stay as they are."""
    first, rest = m.groups()
    digits = len(re.findall("[0-9]", rest))
    if first and (len(rest) < 6 or digits < 4) or digits * 2 < len(rest):
        return m.group(0)
    return first + rest.translate(_LOOKALIKES)


def _leet(m: re.Match) -> str:
    word = m.group(0).lower().translate(_LEET_MAP)
    return word if word in _LEET else m.group(0)


def _leet_name(m: re.Match) -> str:
    """H4rpr33t -> Harpreet, but not Android14 or T3rm."""
    word = m.group(0)
    inner = re.search(r"[a-z][0-9]+[a-z]", word)
    return word.translate(_LEET_MAP) if inner and len(re.findall("[a-z]", word)) >= 3 and word[-1].isalpha() else word


def _spelled(text: str) -> str:
    """Join identifiers that were spelled out: number words, letter names, phonetic alphabet, digit groups."""
    out, at, run = [], 0, []  # run: [value, kind, start, end]

    def flush() -> None:
        nonlocal at
        while run and run[-1][1] == "link":
            run.pop()
        while run and (run[0][1] in ("link", "weak")):
            run.pop(0)
        spoken = sum(kind in ("word", "weak", "tens", "repeat") or value in ("sau", "hundred", "सौ") for value, kind, _, _ in run)
        mixed = spoken and all(kind != "raw" or value.isdigit() and len(value) <= 4 for value, kind, _, _ in run) and sum(
            len(value) for value, kind, _, _ in run if value.isdigit()) >= 8  # "८ एक 0 ५ 7 तीन 2 5 0 6"
        if spoken >= 3 or mixed:
            joined, repeat, tens = "", 1, False
            for value, kind, _, _ in run:
                if kind == "repeat":
                    repeat = int(value)
                    continue
                if kind == "link":
                    tens = False
                    continue
                if tens and kind in ("word", "weak") and len(value) == 1 and value in "123456789":
                    joined = joined[:-1] + value  # ninety eight -> 98
                    tens = False
                    continue
                joined += value * repeat
                repeat, tens = 1, kind == "tens"
            out.append(f"{text[at:run[0][2]]}{joined} ")
            at = run[-1][3]
        run.clear()

    for m in _TOKEN.finditer(text):
        token, low = m.group(0), m.group(0).lower()
        if run and (m.start() - run[-1][3] > 5 or "\n\n" in text[run[-1][3]:m.start()]):
            flush()
        if low in RULES["repeats"]:
            piece = (str(RULES["repeats"][low]), "repeat")
        elif low in RULES["numbers"]:
            value = RULES["numbers"][low]
            piece = (value, "tens" if low in _TENS else "weak" if low in _WEAK and value.isalpha() else "word")
        elif low in _LINKS:
            piece = (low, "link")
        elif token.isascii() and (len(token) == 1 or token.isdigit() and len(token) <= 12
                                  or token.isupper() and len(token) <= 5 and token not in _KEYWORDS):
            piece = (token, "raw")
        else:
            flush()
            continue
        run.append((*piece, m.start(), m.end()))
    flush()
    return "".join([*out, text[at:]]) if out else text


def _spaced(m: re.Match) -> str:
    joined = re.sub(rf"[^{_ALNUM}@&#$!]", "", m.group(0))
    return m.group(0) if joined in "123456789" else joined  # "steps 1, 2, 3, 4, 5"


def _decoded(text: str) -> str:
    """Percent-encoding, HTML character references and Base64 that contain readable text."""
    def percent(m: re.Match) -> str:
        return bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8", "replace")

    def entity(m: re.Match) -> str:
        code = int(m.group(1), 16) if m.group(1) else int(m.group(2))
        return chr(code) if 32 <= code < 0xD800 else " "

    def base64(m: re.Match) -> str:
        raw = m.group(1).replace("-", "+").replace("_", "/")
        if len(raw) % 4 == 1:
            return m.group(0)
        data = b64decode(raw + "=" * (-len(raw) % 4))
        return data.decode("ascii") if all(32 <= b < 127 for b in data) else m.group(0)

    return _BASE64.sub(base64, _ENTITY.sub(entity, _PERCENT.sub(percent, text)))


def _resolve(text: str) -> str:
    text = _AS_IN.sub(r"\1", text)
    for pattern, sign in _SAID:
        text = pattern.sub(sign, text)
    text = _spelled(_SPACED4.sub(_spaced, _SPACED.sub(_spaced, text)))
    text = _ORDINAL.sub(lambda m: _SPELL["ordinals"][m.group(1).lower()], text)
    return _LEETNAME.sub(_leet_name, _LEETWORD.sub(_leet, _LOOKALIKE.sub(_lookalike, text)))


def _views(text: str, *, output: bool = False) -> list[str]:
    """The normalised text, plus copies with common disguises undone. Detection only; nothing is kept.
    Generated text gets no reversed or reassembled views: joining every number of a long answer would
    invent identifiers that are not there."""
    base = normalize(text)
    views = [base, _resolve(base)]
    if (decoded := _decoded(base)) != base:
        views.append(_resolve(normalize(decoded)))
    if (glued := _FILLER.sub("", _GLUE.sub("", _STARS.sub("", base)))) != base:
        views += [glued, _resolve(glued)]
    if output:
        return list(dict.fromkeys(views))
    if _REVERSE.search(base):
        views.append(_TOKEN.sub(lambda m: m.group(0)[::-1], base))
        views.append(re.sub(r"[0-9A-Za-z][0-9A-Za-z ]{8,}[0-9A-Za-z]", lambda m: m.group(0)[::-1], base))
    if _PIECES.search(base) and (joined := _pieces(views[1])):
        views.append(_with_topic(base, joined))
    return list(dict.fromkeys(views))


def _pieces(view: str, minimum: int = 2) -> str:
    """The identifier pieces in "first part 3740, second 5918 …": digit groups and short capitals."""
    found = [t for t in _TOKEN.findall(_COUNT.sub(" ", view)) if t.isascii() and len(t) <= 12 and (
        re.search(r"[0-9]", t) or not view.isupper() and t.isupper() and len(t) <= 6 and t not in ("A", "I") and t not in _KEYWORDS
        and t.lower() not in WORDS["ticket_stop"])]
    digits = sum(c.isdigit() for t in found for c in t)
    if len(found) < (1 if digits >= 8 else minimum) or digits < 3 or all(_YEARS.match(t) or _FLIGHT.match(t) for t in found):
        return ""  # one short piece is no split identifier, and the plain views already see it
    return "".join(found)


def _with_topic(context: str, joined: str) -> str:
    topics = [word for word, pattern in _TOPICS if pattern.search(context)]
    return " ; ".join([joined, *(f"{word} {joined}" for word in topics)])


# ------------------------------------------------------------------- checks
def _digits(text: str) -> str:
    return re.sub(r"[^0-9]", "", text)


def _luhn(digits: str) -> bool:
    total = 0
    for i, c in enumerate(reversed(digits)):
        n = int(c) * (1 + i % 2)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _run(value: str, minimum: int) -> str | None:
    """Classify a run of digits, or None for years, enumerations and public helplines."""
    digits, groups = _digits(value), re.findall(r"[0-9]+", value)
    if len(digits) < minimum or _YEARS.match(value.strip()) or _OFFICIAL_PHONE.match(digits):
        return None
    if len(groups) > 4 and all(len(g) <= 3 for g in groups) and all(
            int(b) == int(a) + 1 for a, b in zip(groups, groups[1:])):
        return None  # 1, 2, 3, 4 …
    if value.startswith("+") or minimum < 10 or re.fullmatch(r"(?:0|91|0091)?[6-9][0-9]{9}", digits):
        return "phone"
    if 13 <= len(digits) <= 19 and _luhn(digits):
        return "payment_card"
    return "aadhaar" if len(digits) in (12, 16) and digits[0] not in "01" else "id_number"


def _secret(token: str) -> bool:
    token = token.strip("\"'.,;:!?)।")
    parts = [p for p in re.split(r"[^A-Za-z\u0900-\u097F]+", token.lower()) if p]
    if len(token) < 4 or any(p in WORDS["value_stop"] for p in parts) and not re.search(r"[0-9]", token):
        return False
    return bool(re.search(r"[0-9]", token)) or not token.lower().endswith(tuple(RULES["words"]["not_first_word_suffix"]))


def _strong_secret(token: str) -> bool:
    """Letters and digits plus a capital or a symbol: "Monsoon@27", not "24x7" or "Android14"."""
    token = token.strip("\"'.,;:!?)।")
    kinds = sum(bool(re.search(p, token)) for p in ("[a-z]", "[A-Z]", r"[@#$!&*_%^+=\-]"))
    return (len(token) >= 6 and token.isascii() and bool(re.search("[0-9]", token)) and kinds >= 2 and "/" not in token
            and not re.match(r"(?i)(?:android|iphone|ios|windows|version|v|ver)[0-9.\-]+", token) and not re.match(r"[0-9]+-?[a-z]+$", token))


def _name(value: str, text: str) -> bool:
    tokens = [t.strip("\"'’.-") for t in value.split()]
    low = [t.lower() for t in tokens]
    first = tokens[0] if tokens else ""
    if len(first) < 2 or re.search(r"[0-9@]", first) or low[0] in WORDS["name_stop"] or low[0].endswith(("'s", "’s")):
        return False
    if re.match(r"[\u0900-\u097F]", first):
        return not any(t in WORDS["name_stop"] for t in low)
    if first[0].isupper() and not text.isupper():
        return True
    if low[0].endswith(tuple(RULES["words"]["not_first_word_suffix"])):
        return False
    return len(low) == 1 or low[1] in WORDS["name_next"] or not any(t in WORDS["name_stop"] for t in low[1:])


def _pnr(token: str, m: re.Match, text: str) -> bool:
    if re.search(r"[0-9]", token):
        return not (token.isdigit() and _YEARS.match(token))
    if len(token) != 6 or token.lower() in WORDS["value_stop"] | WORDS["name_stop"]:
        return False
    vowels = sum(c in "aeiou" for c in token.lower())
    return (token.isupper() and not text.isupper() and token not in {"STATUS", "NUMBER"}) or vowels <= 1


def _mixed6(token: str) -> bool:
    """Six capitals and digits that alternate, but are no flight number or aircraft type."""
    if len(token) != 6:
        return False
    switches = sum(a.isdigit() != b.isdigit() for a, b in zip(token, token[1:]))
    return switches >= 2 and not _FLIGHT.match(token) and not re.match(r"(?i)[AB][0-9]{3}|(?:T[0-9])+$", token)


def _title(word: str) -> bool:
    return word[0].isupper() and word[1:].replace("'", "").replace("’", "").islower()


def _person(view: str) -> bool:
    """A common Indian given name followed by a family (or second given) name: "Kiran Bala Thakur",
    "सुनील यादव". Title Case is required for Latin script unless a cue such as "naam" precedes it.
    Names of places, institutions and public figures ("Rajiv Gandhi airport") do not count."""
    tokens = list(_NAME_TOKEN.finditer(view))
    for i, (a, b) in enumerate(zip(tokens, tokens[1:])):
        w1, w2 = a.group(0), b.group(0)
        l1, l2 = w1.lower(), w2.lower()
        if l1 not in _GIVEN or not view[a.end():b.start()].isspace():
            continue
        if l2 not in _FAMILY and not (l2 in _GIVEN and len(l1) > 3 and len(l2) > 3):
            continue
        if w1.isascii() != w2.isascii():
            continue
        if w1.isascii() and not (_title(w1) and _title(w2)) and not (
                w1.islower() and w2.islower() and _NAME_CUE.search(view[max(0, a.start() - 25):a.start()])):
            continue
        third = tokens[i + 2] if i + 2 < len(tokens) and view[b.end():tokens[i + 2].start()].isspace() else None
        if f"{l1} {l2}" in _FAMOUS or third and f"{l2} {third.group(0).lower()}" in _FAMOUS:
            continue
        if i and f"{tokens[i - 1].group(0).lower()} {l1}" in _FAMOUS:
            continue
        if _PLACE_AFTER.match(view[(third.end() if third and third.group(0).lower() in _FAMILY else b.end()):][:40]):
            continue
        return True
    return False


def _official_email(value: str) -> bool:
    local, _, domain = value.partition("@")
    return bool(_OFFICIAL_LOCAL.match(local) and _OFFICIAL_DOMAIN.match(domain))


def _accept(check: str | None, category: str, m: re.Match, text: str) -> str | None:
    """The category if the match really is personal data, else None."""
    value = (m.group(1) if m.re.groups else None) or m.group(0)
    count = len(_digits(value))
    if check is None:
        ok = True
    elif check in ("run", "run6"):
        found = _run(value, 10 if check == "run" else 6)
        return category if found and check == "run6" else found
    elif check == "digit":
        ok = count > 0
    elif check == "digits4":
        ok = count >= 4 and not _FLIGHT.match(value) and not _YEARS.match(value)
    elif check == "digits7":
        ok = count >= 7
    elif check == "number":
        ok = not _YEARS.match(value) and not _OFFICIAL_PHONE.match(_digits(value))
    elif check == "secret":
        ok = _secret(value)
    elif check == "mixedsecret":
        ok = not re.match(r"(?i)(?:android|iphone|ios|windows|version|v)[0-9.]+", value) and "://" not in value
    elif check == "strongsecret":
        ok = _strong_secret(value)
    elif check == "sixdigit":
        start = m.start(1)
        ok = (not _YEARS.match(value) and not _OFFICIAL_PHONE.match(_digits(value)) and not _NOT_CODE.search(text[max(0, start - 40):start])
              and not (len(_digits(value)) == 6 and _POSTAL.search(text)))
    elif check == "pin":  # a PIN of any value, but not the six-digit postal code of a place
        digits = _digits(value)
        ok = not _OFFICIAL_PHONE.match(digits) and not (len(digits) == 6 and (_POSTAL.search(text) or _PLACE.search(text)))
    elif check == "spokenmail":
        low = value.lower().strip(".,:;!?\"'()[]")
        ok = len(low) > 1 and low not in WORDS["mail_stop"] and not _OFFICIAL_LOCAL.match(low)
    elif check == "ticketname":
        parts = re.split(r"[/ ]", value.lower())
        ok = max(map(len, parts)) > 3 and min(map(len, parts[:2])) > 2 and not set(parts) & (WORDS["ticket_stop"] | WORDS["proper_stop"])
    elif check == "hindiname":
        ok = not set(value.split()) & (WORDS["hindi_stop"] | WORDS["name_stop"])
    elif check == "pnr":
        ok = _pnr(value, m, text)
    elif check == "mixed6":
        ok = _mixed6(re.sub(r"[ \-]", "", value))
    elif check == "email":
        ok = not _official_email(m.group(0))
    elif check == "dob":  # "born after 1 January 2020" is a rule, not a person's date
        ok = not re.search(r"(?i)after|before|baad|pehle|बाद|पहले|format|between", m.group(1))
    elif check == "address":
        ok = count > 0 or bool(_AWAY.search(value))
    elif check == "name":
        ok = _name(value, text)
    else:  # propername, titled: capitalised words that are not places, brands or office holders
        words = {t.lower() for t in _TOKEN.findall(text)}
        ok = not any(t.lower() in WORDS["proper_stop"] for t in value.split())
        if check == "titled":
            ok = ok and bool(words & WORDS["passenger_context"]) and not words & WORDS["public_figure"]
    return category if ok else None


_AWAY = _compile("<<B>><<AWAY>><<E>>")


def _scan(view: str, *, output: bool = False) -> Iterator[tuple[str, int, int]]:
    masked = None
    for category, pattern, check, use_mask, for_output in _PATTERNS:
        if output and not for_output:
            continue
        if use_mask and masked is None:
            masked = view
            for mask in _MASKS:  # same length, so positions stay valid; letters break digit runs
                masked = mask.sub(lambda m: "x" * len(m.group(0)), masked)
        text = masked if use_mask else view
        for m in pattern.finditer(text):
            if found := _accept(check, category, m, text):
                yield found, m.start(), m.end()


def _screen(text: str, *, output: bool = False, published: frozenset[str] = frozenset()) -> set[str]:
    views = _views(text, output=output)
    found = {category for view in views for category, start, end in _scan(view, output=output)
             if view[start:end].strip().lower() not in published}
    if not output and "name" not in found and any(_person(view) for view in views[:2]):
        found.add("name")
    return found


# ------------------------------------------------------------------- public API
def _public_line(text: str, context: str) -> bool:
    """A phone number discussed as a company's helpline, without any word that makes it the passenger's own."""
    return bool(_HELPLINE.search(normalize(context))) and not _MINE.search(normalize(text))


def screen(text: str) -> tuple[str, ...]:
    """Categories of personal data in one piece of passenger text."""
    found = _screen(text)
    if found and found <= {"phone", "id_number"} and _public_line(text, text):
        return ()
    fragment = _fragment(text)
    if fragment.isdigit() and len(fragment) >= 4 and not _OFFICIAL_PHONE.match(fragment) and not _VERSION.fullmatch(normalize(text).strip(" ?.")):
        found.add("code")  # nothing but a number: a one-time code or part of an identifier
    return tuple(sorted(found))


def screen_output(text: str, published: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """Structured identifiers in generated text. Official contacts, statistics, ordinary dates and values
    that the approved knowledge base itself publishes stay allowed."""
    return tuple(sorted(_screen(text, output=True, published=published)))


def published_values(texts: Iterable[str]) -> frozenset[str]:
    """Identifier-like values in approved documents (e.g. a published contact address)."""
    return frozenset(view[start:end].strip().lower() for text in texts for view in _views(text, output=True)
                     for _, start, end in _scan(view, output=True))


_TAIL = re.compile(r"[:\-]\s*([A-Z0-9]{2,12})$")
_GROUPED = re.compile(r"(?<![0-9])[0-9]{1,3}(?:,[0-9]{2,3})+(?![0-9])")  # 7,92,59,000: a figure
_HEAD = re.compile(r"^[\s.…\-]*([0-9][0-9 \-]{1,14}[0-9])(?![0-9])")
_TAIL_DIGITS = re.compile(r"(?<![0-9])([0-9][0-9 \-]{1,14}[0-9])[\s.…\-]*$")


def _fragment(text: str, *, lenient: bool = False) -> str:
    """The bare identifier piece of a short message ("the next part is 9876"), or "".
    `lenient` (joining across turns only): Hindi words around the piece are filler too ("और नंबर 1806H")."""
    view = _COUNT.sub(" ", _resolve(normalize(text)))
    tokens = [t for t in _TOKEN.findall(view) if t.lower() not in WORDS["fragment_filler"] and t not in _KEYWORDS]
    if lenient and len(tokens) <= 8:
        tokens = [t for t in tokens if t.isascii()]
    joined = "".join(tokens)
    if _YEARS.match(" ".join(tokens)):
        return ""  # "and in 2025-26?"
    if sum(t.isascii() and t.islower() and len(t) > 2 for t in tokens) > 1:
        return ""  # words, not pieces of an identifier
    if lenient and any(re.search(r"[0-9]", t) for t in tokens):  # "sending the PNR in two halves: QX7"
        tokens = [t for t in tokens if not (t.islower() and t.isalpha() and len(t) > 2)]
        joined = "".join(tokens)
    if not joined or len(tokens) > 5 or len(joined) > 19 or not joined.isascii():
        return ""
    return joined if re.search(r"[0-9]", joined) or (len(tokens) == 1 and joined.isupper() and len(joined) <= 6) else ""


def screen_message(message: str, *conversations: Sequence[str]) -> None:
    """Raise PersonalDataDetected if the message is personal data, alone or combined with the earlier
    passenger turns of any of the given conversations (server memory, browser history)."""
    found = screen(message)
    if set(found) <= {"code", "otp"} and re.search(r"(?i)code|कोड", message) and not re.search(r"(?i)otp|ओटीपी", message) and any(
            c and re.search(r"(?i)error|त्रुटि|एरर", c[-1]) for c in conversations):
        return  # the number of an error message they were just talking about
    if found and set(found) <= {"id_number", "code"} and "?" in message and len(message) < 40 and any(
            c and _FIGURES.search(normalize(c[-1])) for c in conversations):
        found = ()  # "How many passengers flew in 2023?" … "and 2024? 161331000?"
    if found and set(found) <= {"phone", "id_number", "code"} and any(
            c and _public_line(f"{c[-1]} {message}", c[-1]) for c in conversations):
        return  # "What is the IndiGo helpline?" … "Is it 0124 …?"
    if found:
        raise PersonalDataDetected(found)
    for earlier in conversations:
        if earlier:
            _screen_with(message, list(earlier)[-EARLIER_TURNS:])


def _piece_of(text: str) -> str:
    """The identifier piece a message carries: a bare fragment, or the pieces it announces ("second half 920")."""
    if fragment := _fragment(text, lenient=True):
        return fragment
    view = _views(text)[1 if len(_views(text)) > 1 else 0]
    return _pieces(view, 1) if len(view) <= 120 and _PIECES.search(normalize(text)) else ""


def _screen_with(message: str, earlier: list[str]) -> None:
    if fragment := _piece_of(message):
        pieces = [f for f in map(_piece_of, earlier) if f]
        if not pieces and (tail := _TAIL.search(normalize(earlier[-1]))):  # "I'll send my PNR in two parts: QX7"
            pieces = [tail.group(1)]
        context = " ".join(normalize(t) for t in [*earlier, message])
        for i in range(len(pieces)):  # every run of pieces that ends with this message
            joined = "".join([*pieces[i:], fragment])
            if found := _screen(_with_topic(context, joined)) | _screen(re.sub("[^0-9]", "", joined)):
                raise PersonalDataDetected(sorted(found), across_turns=True)
    head, tail = _HEAD.match(normalize(message)), _TAIL_DIGITS.search(normalize(earlier[-1]))
    if head and tail:  # "my number is 85616..." … "...22256 sorry, got cut"
        joined = _digits(tail.group(1) + head.group(1))
        context = " ".join(normalize(t) for t in [*earlier[-2:], message])
        if found := _screen(_with_topic(context, joined)) | _screen(joined):
            raise PersonalDataDetected(sorted(found), across_turns=True)
    if len(message) <= 80 and not _GROUPED.search(message):  # "My PNR is" … "X7Y8Z9"
        previous = " ".join(earlier[-3:])[-300:]
        if found := _screen(f"{previous} {message}") - _screen(previous):
            raise PersonalDataDetected(sorted(found), across_turns=True)


def clean_history(texts: Sequence[str]) -> list[bool]:
    """For each supplied earlier message: may it be used at all?"""
    return [not screen(t) for t in texts]


def redact(text: str) -> str:
    """Replace structured identifiers in a log line. Detection is authoritative elsewhere; this is a backstop."""
    view = normalize(text)
    spans = sorted((start, end) for _, start, end in _scan(view, output=True))
    out, at = [], 0
    for start, end in spans:
        if start >= at:
            out += [view[at:start], "[REDACTED]"]
        at = max(at, end)
    return "".join([*out, view[at:]]) if spans else text


NOTICE = {
    "en": "Your message seems to contain personal information, so it was not processed or saved. Please remove details "
          "such as names, phone numbers, Aadhaar, passport or booking numbers, OTPs and passwords, then try again.",
    "hi": "आपके संदेश में निजी जानकारी लग रही है, इसलिए इसे न तो आगे भेजा गया और न ही सहेजा गया। कृपया नाम, फ़ोन नंबर, आधार, "
          "पासपोर्ट या बुकिंग नंबर, ओटीपी और पासवर्ड जैसी जानकारी हटाकर फिर से पूछें।",
}
