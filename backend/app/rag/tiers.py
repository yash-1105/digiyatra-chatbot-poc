"""Question analysis and primary-document (tier 1) matching for the three-tier retrieval.

A question is split into at most three parts ("facets"). Each facet is matched on its own, so one
question can draw on different tiers. Everything here is deterministic: no model or network call.

Sufficiency is decided by how much of the facet's own meaning a record covers, never by a tier bonus:
a weak primary match is simply not evidence. Thresholds are calibrated in
``evaluation/priority_retrieval.py`` against positive questions and questions the document does not answer.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Literal

from app.rag.embeddings import tokenize
from app.rag.query import evidence_tokens, normalize_query
from app.rag.routes import RouteQuery, RouteTable, parse_route_query

POLICY_VERSION = "2026-12-01-v1"  # part of the cache key: changing priority rules invalidates cached answers
MAX_FACETS = 3

COVERED = 0.55        # share of the facet's (weighted) terms a record must cover to answer it alone
COVERED_SCORE = 0.45  # … combined with how well the record's own heading fits
RELATED = 0.40        # below this coverage a primary record is not evidence at all
OFFICIAL_COVERED = 0.75  # tier 2 passage that makes the original corpus unnecessary
OFFICIAL_SCORE = 0.35
GENERAL_SCORE = 0.60  # stricter fit for questions that never mention the trial
EXACT = 0.80          # full-sentence match with a heading: counts without naming the trial

Scope = Literal["trial", "domestic", "neutral"]

_TRIAL = re.compile(
    r"\binternational(?!\s+airport\b)|\babroad\b|\boverseas\b|\bforeign\w*|\bpassports?\b|\bepassports?\b|\bdy-?ipt\b|\btrials?\b|"
    r"\bpilot\b|\bimmigration\b|\bborder control\b|\bvisas?\b|\bnfc\b|\bmrz\b|"
    r"\bafter (?:the )?(?:31(?:st)?\s+)?dec\w*|\bafter dec\w* 31|\bdec\w*(?:\s+\d{4})?\s+(?:ke )?(?:baad|के बाद)|"
    r"\bnot for boarding\b|\btemporary boarding pass\b|\bpre-?sha\b|\bpesc\b|\bdocuments? (?:checks?|verification)\b|"
    r"\backnowledg\w+|\bdeletion (?:confirmation|receipt)\b|"
    r"\b(?:which|what|minimum|required|latest|oldest|need\w*)\b.{0,30}\bversion\b|\bversion\b.{0,30}\b(?:required|need\w*|which|minimum)\b|"
    r"\b(?:rejected|pending)\b.{0,40}\b(?:status|boarding (?:pass|card))\b|\bboarding (?:pass|card)\b.{0,40}\b(?:rejected|pending|timeline|status)\b|"
    r"\brejected by airport\b|\bstatus\b.{0,30}\bboarding (?:pass|card)\b|"
    r"\bparticipat\w*\b.{0,25}\b(?:airports?|airlines?|flights?|routes?)\b|\b(?:airports?|airlines?|flights?|routes?)\b.{0,25}\bparticipat\w*|"
    r"\b(?:flights?|routes?)\b.{0,30}\beligible\b|\beligible\b.{0,30}\b(?:flights?|routes?)\b")
# These name the trial's own subject; weaker cues ("foreign", "version") never override an explicit "domestic".
_STRONG = re.compile(r"\binternational(?!\s+airport\b)|\babroad\b|\boverseas\b|\be?-?passports?\b|\bdy-?ipt\b|\btrials?\b|"
                     r"\bimmigration\b|\bvisas?\b|\bnfc\b|\bmrz\b|\bnot for boarding\b")
_DOMESTIC = re.compile(r"\bdomestic\b|\bwithin india\b|\binside india\b")
_QUESTION_WORD = (r"(?:how|what|where|which|when|why|who|can|could|is|are|do|does|will|should|"
                  r"kya|kaise|kahan|kab|kitn[ea]|kaun\w*|क्या|कैसे|कहाँ|कहां|कब|कितने|कितना|कौन\w*|किन)")
_JOIN = re.compile(rf"(?<=[?!।])\s+|\s*(?:[,;]\s*|\s)(?:and|also|aur|और|तथा)\s+(?=(?:(?:currently|also|then|abhi|अभी|फिर|phir)\s+)?{_QUESTION_WORD}(?:\s|$))", re.I)
_ASKS = re.compile(rf"\?|(?<!\w){_QUESTION_WORD}(?!\w)", re.I)
# The travel date (or the question itself) lies after a closed window, or asks about a continuation.
_AFTER = re.compile(r"\bafter (?:the )?(?:(?:trial|pilot|beta)\b|(?:31(?:st)?\s+)?dec\w*|dec\w*\s+31)|\bextend\w*|\bextension\b|\bcontinu\w*|"
                    r"\bnext year\b|\bonce the trial\b|\bpost[- ]trial\b|\bdec\w*(?:\s+\d{4})?\s+(?:ke baad|के बाद|के after)")
_PAST = re.compile(r"\b(?:was|were|did|had)\b|\bduring the\b.{0,45}\btrial\b|\b(?:previous|earlier|past|last year|completed)\b|"
                   r"(?<!\w)(?:था|थी|थे|tha|thi|the|हुआ था)(?=\s*[?.।]|$)")
_PRONOUN = re.compile(r"\b(?:it|this|that|them|its|isko|ise|ye|yeh|iska|iske|uska)\b|(?<!\w)(?:यह|इसे|इसका|इसको|इसके)(?!\w)")
_NOW = re.compile(r"\b(?:today|now|right now|current(?:ly)?|tomorrow|still)\b")

# Trial wording (after the shared Hindi/Hinglish normalisation) mapped to one canonical term each.
_PHRASES = [(re.compile(p), r) for p, r in (
    (r"\b(?:e[- ]?)?passports?\b", " epassport "),
    (r"(?:\bwithout|\b(?:do|does) not have|\bdon't have|\bdoesn't have|\bnot having|\bno)\s+(?:an?\s+|any\s+)?(?:valid\s+)?"
     r"(?:chip(?:[- ]enabled)?\s+)?epassport", " without epassport "),
    (r"\bepassport\s+(?:not|nahi)\b", " without epassport "),
    (r"\bnot for boarding\b", " notforboarding "),
    (r"\bpre[- ]?sha\b|\bpesc\b|\bpre[- ]?embarkation\b|\bsecurity hold area\b", " presha "),
    (r"\bdriving licen[cs]es?\b", " drivinglicence "),
    (r"\b(?:verifiable credentials?|vcs?|credentials?)\b", " credential "),
    (r"\bboarding (?:pass|passes|card|cards)\b|\bbp\b", " boardingpass "),
    (r"\bhand (?:baggage|luggage)\b|\bcarry[- ]?on\b", " cabin baggage "),
    (r"\b(?:check[- ]?in|checked) (?:baggage|luggage|bags?)\b", " baggage "),
    (r"\bproof of deletion\b|\bdeletion (?:confirmation|receipt|message)\b", " deletion acknowledgement "),
    (r"\bboarding gates?\b", " boardinggate "),
    (r"\bopt(?:ing)? out\b", " stop "),
    (r"\b(?:phone|contact|helpline|toll[- ]free) numbers?\b|\bhelp ?line\b", " phonenumber "),
    (r"\bturned? off\b|\bdisabled\b", " not enabled "),
)]
_GROUPS = {
    "minor": "child children minor minors kid kids son daughter baby infant dependent",
    "voluntary": "mandatory compulsory optional voluntary obligatory forced",
    "end": "end ends ended ending finish finishes over until till last",
    "start": "start starts begin begins launch commence",
    "expiry": "expiry expire expires expired validity",
    "foreign": "foreign foreigner foreigners nri oci",
    "reject": "reject rejected rejection declined refused",
    "acknowledgement": "acknowledgement acknowledgment acknowledge acknowledged acknowledges confirmation confirmed",
    "journeytype": "transit transits transfer transfers connecting layover stopover arrival arrivals arriving arrive inbound",
    "baggage": "baggage luggage bag bags",
    "support": "support email mail contact helpdesk complaint feedback",
    "issue": "issue issues problem problems error errors trouble",
    "delete": "delete deleted deletes deletion erase erased purge purged remove removed",
    "store": "store stored storage save saved kept keep retain retained",
    "share": "share shared sharing send sent",
    "notification": "notification notifications alert alerts",
    "timeline": "timeline stages progress",
    "eligible": "eligible eligibility participate participating participation join qualify allowed",
    "create": "create creating make generate add adding setup enrol enroll register registration upload",
    "chip": "chip chips chipped",
    "carry": "carry bring",
    "physical": "physical original printed paper",
    "stop": "stop revoke withdraw cancel quit opt",
    "optout": "optout",
    "check": "check checks checking verification verify",
    "phone": "phone phones mobile smartphone device",
    "available": "available availability",
    "citizen": "citizen citizens national nationals",
    "lane": "lane lanes touchpoint touchpoints",
    "airline": "airline airlines carrier carriers",
    "enable": "enable enabled enabling",
    "consent": "consent permission",
    "meaning": "meaning",
    "different": "different differ differs difference mismatch separate alag",
}
_CANON = {tokenize(w)[0]: name for name, words in _GROUPS.items() for w in words.split() if tokenize(w)}
_CANON |= {w: name for name, words in _GROUPS.items() for w in words.split()}
# Scope words are satisfied by the document itself; filler words carry no meaning to cover.
_IGNORED = frozenset(tokenize(
    "digi yatra digiyatra international trial trials dy ipt passenger passengers india indian travel traveller journey flight "
    "flights app application want need needs required require requires tell please know explain mean means say says saying "
    "use using used get getting show shown showing help like give possible option happen happens thing way "
    "cover covered covers part abroad overseas fly flying well someone somebody hold holding ask asks trip usable turn minimum "
    "replace replaces replacing skip bypass kaunsa kaunsi dikhta karte karne hone hote paas pata chalega time aa ya official exactly follow give offer per "
    "right now visible different2 outbound "
    "system service facility current currently today now going still during through take taken"
)) | {"dyipt", "app", "kya", "hai", "hain", "mein", "main", "ke", "ka", "ki", "ko", "se", "par", "liye", "mera", "meri", "mere",
      "kar", "karna", "karu", "karun", "kare", "sakta", "sakte", "sakti", "hoon", "hun", "ho", "hota", "hoti", "hogi", "hoga", "raha",
      "rahi", "rahe", "aur", "toh", "ye", "yeh", "wo", "jo", "agar", "jab", "baad", "kyun", "kyon", "wale", "wala", "wali", "hi",
      "mujhe", "apna", "apni", "apne", "liya", "gaya", "gayi", "jata", "jaata", "jati", "jaati", "jaye", "batao", "ek"}


# Answer types whose question wording rarely matches the heading. A record is tagged from its own structure.
_DATES_ONLY = set(tokenize("end start date dates period duration last available long next year extend extended extension expiry "
                          "continue continues continued january february march april may june july august september "
                          "october november december")) | {"available", "expiry"}
_WHICH_AIRPORTS = re.compile(r"\b(?:which|list)\b.{0,20}\bairports?\b|\bwhat\b.{0,20}\bairports\b|\bairports?\b.{0,40}\b(?:participat\w*|includ\w*|part of|cover\w*|list|eligible|which)\b|"
                             r"^where can (?:i|we|you)\b.{0,30}\b(?:use|avail)\b")
_AT_AIRPORT = re.compile(r"\b(?:what (?:should|do|to)|steps?|process|procedure)\b.{0,40}\bat (?:the |an )?airport\b")
_CONTACT = re.compile(r"\b(?:emails?|contact|helpdesk|help ?line|customer care)\b|\bsupport (?:team|desk|email|id|address)\b")
_RETENTION = re.compile(r"\b(?:delet\w*|retain\w*|retention|purge\w*|how long|stored?|keep|kept)\b")


def question_tags(text: str) -> set[str]:
    q = normalize_query(text)
    tags = set()
    if _WHICH_AIRPORTS.search(q) and not re.search(
            r"\bairlines?\b|\bflights?\b|\broutes?\b|\b(?:data|information|consent|documents?|gates?|domestic)\b",
            q.replace("international flights", "")):
        tags.add("tag:airports")
    if re.search(r"\b(?:airlines?|flights?|routes?)\b", q) and re.search(r"\b(?:eligib\w*|participat\w*)\b", q) and re.search(
            r"\b(?:which|what|list|all)\b", q):
        tags.add("tag:routes")
    if _CONTACT.search(q):
        tags.add("tag:contact")
    if _AT_AIRPORT.search(q):
        tags.add("tag:process")
    if re.search(r"\bairports?\b", q) and re.search(r"\b(?:data|information|details)\b", q) and _RETENTION.search(q) and not re.search(
            r"\backnowledg|\bconfirm", q):
        tags.add("tag:retention")
    return tags


def record_tags(chunk: dict) -> set[str]:
    text, heading = chunk["text"], normalize_query(chunk["question"] or chunk["section"])
    tags = set()
    if re.search(r"(?mi)^\| *airline *\|", text):
        tags.add("tag:routes")
    if chunk["question"] and "|" not in text and len(set(re.findall(r"\(([A-Z]{3})\)", text))) >= 5:
        tags.add("tag:airports")
    if chunk["question"] and re.search(r"\b[\w.+-]+@[\w.-]+\.\w+", text):
        tags.add("tag:contact")
    if "at the airport" in heading and re.search(r"(?m)^\d+\. ", text):
        tags.add("tag:process")
    if "how long" in heading and re.search(r"\b\d+ hours\b", text):
        tags.add("tag:retention")
    if chunk["question"] and heading.startswith("when ") and chunk.get("expires_on") and chunk["expires_on"][:4] in text:
        tags.add("tag:dates")
    return tags


# "Does Digi Yatra work / support / cover international flights?" asks only whether the service exists.
_AVAILABILITY = set(tokenize("work works working support supports supported available availability accept accepts accepted allow allows "
                             "live launched launch operate operates function functions applicable apply applies valid chalega chalta "
                             "kaam run runs introduced")) | {"available", "support", "eligible", "start"}


def question_terms(text: str) -> set[str]:
    own, tags = terms(text), question_tags(text)
    if not tags and own <= _AVAILABILITY and not re.search(r"\b(?:when|who|which|how)\b", normalize_query(text)):
        return set()  # answered by the document's own summary (see PrimaryKnowledge._general)
    if "tag:contact" not in tags and re.search(r"\b(?:does|do|is|are|will|can)\b.{0,60}\bsupport(?:s|ed)?\b", normalize_query(text)):
        own -= {"support"}
    for code, number in parse_route_query(text).flights:  # a flight code is matched exactly, it is not a topic
        own -= {number, f"{code or ''}{number}".lower(), (code or "").lower()}
    q = normalize_query(text)
    dated = any(t in _DATES_ONLY or t.isdigit() for t in own)
    if dated and all(t in _DATES_ONLY or t in _AVAILABILITY or t.isdigit() for t in own) and (re.search(r"\bwhen\b|\buntil\b|\btill\b|\bdates?\b|\bhow long\b", q) or _AFTER.search(q)
                                       or re.search(r"\b20[2-3]\d\b", q)):
        return {"tag:dates"}
    if "tag:airports" in tags:
        own -= {"airport", "eligible", "list"}
    if "tag:routes" in tags:
        own -= {"airline", "route", "eligible", "list", "number"}
    if "tag:contact" in tags:
        own -= {"support", "help", "address", "id", "team", "desk"}
    if "tag:process" in tags:
        own -= {"airport", "step", "proces", "process", "procedure"}
    if "tag:retention" in tags:
        own -= {"airport", "data", "information", "detail", "delete", "store", "long", "hour", "24", "share", "held", "hold"}
    return own | tags


def terms(text: str, *, keep_ignored: bool = False) -> set[str]:
    q = normalize_query(text)
    for pattern, replacement in _PHRASES:
        q = pattern.sub(replacement, q)
    out = set()
    for word in re.findall(r"[a-z0-9]+(?:\.[0-9]+)*", q):
        if word in _CANON:
            out.add(_CANON[word])
            continue
        for token in tokenize(word):
            if keep_ignored or (token not in _IGNORED and word not in _IGNORED):
                out.add(_CANON.get(token, token))
    return out


@dataclass
class Facet:
    text: str
    scope: Scope
    inherited: bool = False       # scope taken from the conversation or another part of the question
    route: RouteQuery = field(default_factory=RouteQuery)
    context: str = ""             # the user's previous question, for pronoun-only follow-ups
    historical: bool = False      # asks about the past
    after: bool = False           # asks about the time after a closing date
    # Filled by the staged search:
    tiers: list[int] = field(default_factory=list)
    status: str = "open"          # covered | partial | open | expired | superseded


@dataclass
class Match:
    chunk: dict
    coverage: float
    score: float
    heading: float                # two-way similarity between the question and the record's heading
    exact: float = 0.0            # full-sentence similarity (every word counts)


def scope_of(text: str, route: RouteQuery) -> Scope:
    q = normalize_query(text)
    if _DOMESTIC.search(q) and not _STRONG.search(q) and not route.foreign_place and not route.flights:
        return "domestic"
    if _TRIAL.search(q) or route.foreign_place or route.flights or (
            (route.generic or route.airlines) and not _DOMESTIC.search(q) and re.search(r"\b(?:eligib\w*|participat\w*)", q)):
        return "domestic" if route.domestic and not _TRIAL.search(q) else "trial"
    if _DOMESTIC.search(q) or route.domestic:
        return "domestic"
    return "neutral"


def mentions_after(text: str, until: str) -> bool:
    """Does the question concern a date after ``until`` (ISO), or a continuation of the window?"""
    q = normalize_query(text)
    years = [int(y) for y in re.findall(r"\b(20[2-4]\d)\b", q)]
    return bool(_AFTER.search(q)) or any(y > int(until[:4]) for y in years)


def split_facets(question: str) -> list[str]:
    """Split a compound question; statements stay with the question that follows them."""
    parts = [p.strip(" ,;") for p in _JOIN.split(question) if p and p.strip(" ,;")]
    out: list[str] = []
    lead = ""
    for part in parts:
        if not _ASKS.search(part) or not terms(part, keep_ignored=True):
            if out and not lead:
                out[-1] += " " + part
            else:
                lead = f"{lead} {part}".strip()
            continue
        out.append(f"{lead} {part}".strip())
        lead = ""
    if lead:
        out = [*out[:-1], f"{out[-1]} {lead}"] if out else [lead]
    return [*out[:MAX_FACETS - 1], " ".join(out[MAX_FACETS - 1:])] if len(out) > MAX_FACETS else out


def analyse(question: str, previous: list[str] | None = None, follow_up: bool = False) -> list[Facet]:
    """Build the facets of a question. Only the user's own earlier questions provide context."""
    from app.rag.routes import merge_route_query

    previous = previous or []
    last_route = next((r for p in reversed(previous) if (r := parse_route_query(p)).specific), None)
    last_scope = next((s for p in reversed(previous) if (s := scope_of(p, parse_route_query(p))) != "neutral"), "neutral")
    facets = []
    for text in split_facets(question):
        route = parse_route_query(text)
        short = len(text.split()) <= 8
        if (follow_up or short) and last_scope == "trial" and not route.eligibility:
            route = merge_route_query(route, last_route)
        facet = Facet(text, scope_of(text, route), route=route)
        q = normalize_query(text)
        facet.historical = bool(_PAST.search(q)) and not _NOW.search(q)
        pronoun = bool(_PRONOUN.search(q))
        if follow_up and previous and (pronoun or not terms(text)):
            facet.context = previous[-1]
        if facet.scope == "domestic" and pronoun and follow_up and last_scope == "trial" and not route.domestic:
            facet.scope, facet.inherited = "trial", True  # "Can I use it for domestic travel?" about the ePassport
        if facet.scope == "neutral" and (follow_up or short) and last_scope != "neutral":
            facet.scope, facet.inherited = last_scope, True
        facets.append(facet)
    if any(f.scope == "trial" and not f.inherited for f in facets):
        for f in facets:
            if f.scope == "neutral":
                f.scope, f.inherited = "trial", True
    return facets


class PrimaryKnowledge:
    """The in-memory tier 1 records of one index, with their route table."""

    def __init__(self, chunks: list[dict], other_tokens: list[list[str]]) -> None:
        self.records = [c for c in chunks if c["record_type"] != "route_row"]
        routes = [c for c in chunks if c["record_type"] == "route_row"]
        self.routes = RouteTable.from_chunks(routes) if routes else None
        self.by_record = {c["record_id"]: c for c in self.records}
        self.route_parent = self.by_record.get(routes[0]["parent_id"]) if routes else None
        self.published = max(c["publication_date"] for c in chunks)
        windows = [(c["effective_from"], c["expires_on"]) for c in chunks if c.get("expires_on")]
        self.starts, self.ends = windows[0] if windows else (None, None)
        self.superseded_claims = {claim for c in chunks for claim in json.loads(c.get("supersedes") or "[]")}
        self.window_record = next((c for c in self.records if "tag:dates" in record_tags(c)), None)
        self._heads = [terms(c["question"] or c["section"].split(" > ")[-1]) | record_tags(c) for c in self.records]
        self._words = [set(re.findall(r"\w+", normalize_query(c["question"] or c["section"].split(" > ")[-1])))
                       for c in self.records]
        self._full_heads = [terms(c["question"] or c["section"], keep_ignored=True) for c in self.records]
        self.summary = next((c for c in self.records if c["record_type"] == "section"), self.records[0])
        self._bodies = [terms(c["text"], keep_ignored=True) for c in self.records]
        docs = [h | b for h, b in zip(self._heads, self._bodies)] + [{_CANON.get(t, t) for t in d} for d in other_tokens]
        df = Counter(t for d in docs for t in d)
        n = len(docs)
        self._idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self._unseen = math.log(1 + n / 2) * 0.75  # names and typos should not decide the match alone

    def _w(self, items: set[str]) -> float:
        # Most headings are about eligibility, so the word itself says little about which one is meant.
        return sum(self._idf.get(t, self._unseen) * (0.4 if t == "eligible" else 1.0) for t in items)

    def rank(self, facet: Facet) -> list[Match]:
        own = question_terms(facet.text)
        if not own and not facet.context:
            return self._general(facet)
        context = question_terms(facet.context) - own if facet.context else set()
        if not own and context:
            own, context = context, set()
        if not own:
            return self._general(facet)
        words = set(re.findall(r"\w+", normalize_query(facet.text)))
        out = []
        for chunk, head, body, full in zip(self.records, self._heads, self._bodies, self._words):
            coverage = (self._w(own & head) + 0.85 * self._w((own & body) - head)) / self._w(own)
            inter = self._w(own & head)
            heading = inter / self._w(own | head)
            precision = inter / self._w(head) if head else 0.0
            # An earlier question only helps to choose between records; it never adds requirements.
            related = self._w(context & (head | body)) / self._w(context) if context else 0.0
            exact = len(words & full) / len(words | full)
            out.append(Match(chunk, coverage, 0.55 * coverage + 0.25 * heading + 0.20 * precision + 0.15 * related,
                             heading, exact))
        out.sort(key=lambda m: (round(m.score, 6), m.chunk["chunk_id"]), reverse=True)
        return out

    def _general(self, facet: Facet) -> list[Match]:
        """ "What is DY-IPT?" / "Can I use Digi Yatra for international flights?": nothing beyond the topic
        itself is asked, so a near-identical heading answers it, else the document's own summary."""
        asked = terms(facet.text, keep_ignored=True) - {"digi", "yatra"}
        if facet.scope != "trial" or not asked:
            return []
        out = []
        for chunk, head in zip(self.records, self._full_heads):
            heading = self._w(asked & head) / self._w(asked | head)
            if chunk is self.summary:
                out.append(Match(chunk, 1.0, 0.9, 1.0))
            elif re.search(r"^what (?:is|are)\b", normalize_query(facet.text)) and asked <= head:
                out.append(Match(chunk, 1.0, 0.95 + 0.05 * heading, heading))
        out.sort(key=lambda m: (round(m.score, 6), m.chunk["chunk_id"]), reverse=True)
        return out

    def covers(self, facet: Facet, text: str) -> float:
        """How much of the facet another tier's passage covers, on the same scale as ``rank``."""
        own = question_terms(facet.text) or (question_terms(facet.context) if facet.context else set())
        if not own:
            return 1.0 if re.search(r"\binternational\b|\btrials?\b", normalize_query(text)) else 0.0
        have = terms(text, keep_ignored=True) | _passage_tags(text)
        return self._w(own & have) / self._w(own)

    def find(self, *needles: str) -> dict | None:
        """The shortest record whose answer contains every phrase (used only to cite fixed wording)."""
        hits = []
        for c in self.records:
            body = re.sub(r"^Q:.*?\nA:\s*", "", c["text"], flags=re.S).casefold()
            if all(n.casefold() in body for n in needles):
                hits.append(c)
        return min(hits, key=lambda c: len(c["text"]), default=None)


# ----------------------------------------------------------------- claims that newer evidence replaces
_LEGACY_INTERNATIONAL = re.compile(
    r"\bonly for domestic\b|\bdomestic flights? only\b|\be-?passports?\b.{0,80}\broadmap\b|\broadmap\b.{0,80}\be-?passport|"
    r"\bprocessing international passengers\b|\bdoes not (?:support|work on) international\b", re.I | re.S)
_AIRPORT_LIST = re.compile(r"(?m)^\d+\.\s*\([A-Z]{3}\)")


def legacy_claims(chunk: dict) -> set[str]:
    """Time-bound claim types made by an original-corpus chunk (decided from its own text)."""
    found = set()
    if _LEGACY_INTERNATIONAL.search(chunk["text"]):
        found.add("international_scope")
    if _AIRPORT_LIST.search(chunk["text"]) and "currently support" in (chunk.get("question") or "").lower():
        found.add("airport_count")
    return found


_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|"
          r"nov(?:ember)?|dec(?:ember)?)")
_VALUES = {
    "date": re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}\s+\d{{4}}\b", re.I),
    "version": re.compile(r"\b\d+\.\d+(?:\.\d+)+\b"),
    "hours": re.compile(r"\b(\d{1,3})\s*hours?\b", re.I),
}
_LEAD = re.compile(r"^(?:Q:.*?\nA:\s*)?(yes|no)\b", re.I | re.S)


def _passage_tags(text: str) -> set[str]:
    tags = set()
    if _VALUES["date"].search(text) or re.search(r"\bextend\w*|\bextension\b", text, re.I):
        tags.add("tag:dates")
    if re.search(r"\bairports?\b", text, re.I):
        tags.add("tag:airports")
    if re.search(r"[\w.+-]+@[\w-]+\.\w+", text):
        tags.add("tag:contact")
    if _VALUES["hours"].search(text) and re.search(r"delet|purge|retain", text, re.I):
        tags.add("tag:retention")
    if re.search(r"(?m)^\d+\. ", text) and re.search(r"airport", text, re.I):
        tags.add("tag:process")
    if re.search(r"\b(?:flights?|routes?)\b", text, re.I):
        tags.add("tag:routes")
    return tags


def contradicts(newer: str, older: str) -> bool:
    """Deterministic, conservative: same kind of value, but no value in common; or opposite Yes/No leads."""
    for pattern in _VALUES.values():
        a = {re.sub(r"(?<=\d)(?:st|nd|rd|th)", "", str(x)).lower() for x in pattern.findall(newer)}
        b = {re.sub(r"(?<=\d)(?:st|nd|rd|th)", "", str(x)).lower() for x in pattern.findall(older)}
        if a and b and not a <= b:
            return True
    x, y = _LEAD.match(newer), _LEAD.match(older)
    return bool(x and y and x.group(1).lower() != y.group(1).lower())


def coverage_of(facet_text: str, texts: list[str], idf: dict[str, float]) -> float:
    """Weighted share of a facet's terms that the given lower-tier passages cover together."""
    generic = evidence_tokens("digi yatra digiyatra app please tell know want need use using get help")
    want = evidence_tokens(normalize_query(facet_text)) - generic
    if not want:
        return 0.0
    have = set().union(*(evidence_tokens(normalize_query(t)) | set(tokenize(normalize_query(t))) for t in texts)) if texts else set()
    unseen = max(idf.values(), default=1.0)
    weight = {t: idf.get(t, unseen) for t in want}
    return sum(w for t, w in weight.items() if t in have) / sum(weight.values())
