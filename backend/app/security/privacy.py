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
_WORD = "|".join(sorted(map(re.escape, [*RULES["numbers"], *RULES["repeats"]]), key=len, reverse=True))
_SPOKEN = re.compile(rf"(?<![{_ALNUM}])(?:(?:{_WORD}|[0-9]+)(?![{_ALNUM}])[\s,.\-]*){{4,}}", re.I)
_LOOKALIKE = re.compile(r"(?<![A-Za-z0-9])(?=[OoIl]*[0-9][OoIl]*[0-9])[0-9OoIl]{3,}(?![A-Za-z0-9])")
_HELPLINE = _compile(RULES["official"]["helpline"])
_MINE = _compile(RULES["official"]["mine"])
_DASHES = re.compile(r"[\u2010-\u2015\u2212]")
_LATIN = re.compile(r"[A-Za-z]")
_HOMOGLYPHS = str.maketrans(RULES["homoglyphs"])
_AS_IN = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]) (?:as in|for) [A-Za-z]{3,}")
_SPACED = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9](?:[ ,./*\-]{1,3}[A-Za-z0-9](?![A-Za-z0-9])){4,}")
_COUNT = re.compile(r"[0-9]{1,2} ?(?:digits?|ank|numbers?|अंक|अंकों)", re.I)


def normalize(text: str) -> str:
    """NFKC, invisible characters removed, Indian digits as ASCII, look-alike letters as Latin. For detection only."""
    text = _DASHES.sub("-", _STRIP.sub("", unicodedata.normalize("NFKC", text))).translate(_DIGITS)
    return text.translate(_HOMOGLYPHS) if _LATIN.search(text) else text


def _spoken(m: re.Match) -> str:
    out, repeat, words = [], 1, 0
    for token in _TOKEN.findall(m.group(0)):
        low = token.lower()
        if low in RULES["repeats"]:
            repeat, words = RULES["repeats"][low], words + 1
            continue
        words += low in RULES["numbers"]
        out.append(RULES["numbers"].get(low, token) * repeat)
        repeat = 1
    return "".join(out) + " " if words >= 3 else m.group(0)


def _lookalike(m: re.Match) -> str:
    return re.sub("[Oo]", "0", re.sub("[Il]", "1", m.group(0)))


def _joined(m: re.Match) -> str:
    joined = re.sub(r"[ ,./*\-]", "", m.group(0))
    return m.group(0) if joined in "123456789" else joined  # "steps 1, 2, 3, 4, 5"


def _views(text: str) -> list[str]:
    """The normalised text, plus a copy with spelled-out digits, look-alikes and spaced characters resolved."""
    base = normalize(text)
    resolved = _LOOKALIKE.sub(_lookalike, _SPOKEN.sub(_spoken, _AS_IN.sub(r"\1", base)))
    resolved = _SPACED.sub(_joined, resolved)
    return [base] if resolved == base else [base, resolved]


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
    return {category for view in _views(text) for category, start, end in _scan(view, output=output)
            if view[start:end].strip().lower() not in published}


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
    if fragment.isdigit() and len(fragment) >= 4 and not _OFFICIAL_PHONE.match(fragment):
        found.add("code")  # nothing but a number: a one-time code or part of an identifier
    return tuple(sorted(found))


def screen_output(text: str, published: frozenset[str] = frozenset()) -> tuple[str, ...]:
    """Structured identifiers in generated text. Official contacts, statistics, ordinary dates and values
    that the approved knowledge base itself publishes stay allowed."""
    return tuple(sorted(_screen(text, output=True, published=published)))


def published_values(texts: Iterable[str]) -> frozenset[str]:
    """Identifier-like values in approved documents (e.g. a published contact address)."""
    return frozenset(view[start:end].strip().lower() for text in texts for view in _views(text)
                     for _, start, end in _scan(view, output=True))


_TAIL = re.compile(r"[:\-]\s*([A-Z0-9]{2,12})$")


def _fragment(text: str) -> str:
    """The bare identifier piece of a short message ("the next part is 9876"), or ""."""
    view = _COUNT.sub(" ", _views(text)[-1])
    tokens = [t for t in _TOKEN.findall(view) if t.lower() not in WORDS["fragment_filler"]]
    joined = "".join(tokens)
    if _YEARS.match(" ".join(tokens)):
        return ""  # "and in 2025-26?"
    if sum(t.isascii() and t.islower() and len(t) > 2 for t in tokens) > 1:
        return ""  # words, not pieces of an identifier
    if not joined or len(tokens) > 5 or len(joined) > 19 or not joined.isascii():
        return ""
    return joined if re.search(r"[0-9]", joined) or (len(tokens) == 1 and joined.isupper() and len(joined) <= 6) else ""


def screen_message(message: str, *conversations: Sequence[str]) -> None:
    """Raise PersonalDataDetected if the message is personal data, alone or combined with the earlier
    passenger turns of any of the given conversations (server memory, browser history)."""
    found = screen(message)
    if found == ("code",) and re.search(r"(?i)code|कोड", message) and any(
            c and re.search(r"(?i)error|त्रुटि|एरर", c[-1]) for c in conversations):
        found = ()  # the number of an error message they were just talking about
    if found and set(found) <= {"phone", "id_number", "code"} and any(
            c and _public_line(f"{c[-1]} {message}", c[-1]) for c in conversations):
        return  # "What is the IndiGo helpline?" … "Is it 0124 …?"
    if found:
        raise PersonalDataDetected(found)
    for earlier in conversations:
        if earlier:
            _screen_with(message, list(earlier)[-EARLIER_TURNS:])


def _screen_with(message: str, earlier: list[str]) -> None:
    if fragment := _fragment(message):
        pieces = [f for f in map(_fragment, earlier) if f]
        if not pieces and (tail := _TAIL.search(normalize(earlier[-1]))):  # "I'll send my PNR in two parts: QX7"
            pieces = [tail.group(1)]
        for i in range(len(pieces)):  # every run of pieces that ends with this message
            if found := _screen("".join([*pieces[i:], fragment])):
                raise PersonalDataDetected(sorted(found), across_turns=True)
    if len(message) <= 80:  # "My PNR is" … "X7Y8Z9"
        previous = "\n".join(earlier[-3:])[-300:]
        if found := _screen(f"{previous}\n{message}") - _screen(previous):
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
