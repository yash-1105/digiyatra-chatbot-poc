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
from functools import lru_cache
from typing import Literal

from app.rag.embeddings import tokenize
from app.rag.multilingual import HINDI_STOP
from app.rag.query import evidence_tokens, normalize_query
from app.rag.routes import RouteQuery, RouteTable, parse_route_query

POLICY_VERSION = "2026-12-02-v5"  # part of the cache key: changing priority rules invalidates cached answers
PHRASE_WEIGHT = 0.6     # search phrases only rank passages that passed every scope, date and approval check
WORDS_CONFIDENT = 0.55  # a word match this good is never reordered by search phrases
PHRASE_MIN = 0.24       # … enough to keep a passage whose words differ from the question's
PHRASE_RELATED = 0.45   # … and may suggest a related record, which never counts as a complete answer by itself
PHRASE_STRONG = 0.36    # a passage this similar, and better by PHRASE_MARGIN, overrules a guessed intent
PHRASE_MARGIN = 0.10
# Without any domain word, only a close phrase match shows that a question is about Digi Yatra at all.
# Unrelated questions reach about 0.46 because of their ordinary wording ("How do I change my …").
PHRASE_ON_TOPIC = 0.50
PHRASE_LEAD = 0.40      # … and leads over a weak word match only with a difference this large
MAX_FACETS = 5  # further parts are reported as unanswered, never silently dropped

RELATED_WEIGHT = 1.6  # matched term weight (about one specific word) a trial record needs to be evidence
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
_SUBJECT = r"(?:the|it|this|that|they|there|i|we|you|he|she|my|our|any|anyone|digi)"
# "has/was/must …" starts a question only when a subject follows: "and has his own passport" does not.
_QUESTION_WORD = (r"(?:how|what|where|which|when|why|who|whom|whose|can|could|is|are|do|does|will|should|"
                  rf"(?:was|were|did|would|must|may|am)(?=\s+{_SUBJECT}\b)|(?:has|had)(?=\s+(?:the|it|this|that|there|any|anyone|digi)\b)|"
                  r"have(?=\s+(?:they|you|there)\b)|kis(?:ka|ki|ke|ko|se|me|mein|par|pe|liye)?(?!\w)|kidhar|kaha|"
                  r"kya|kia|kaise|kese|kahan|kab|kitn[eai]|kaun\w*|kon\w*|कितनी|कहां|किस(?:का|की|के|को|से|में|पर|लिए)?(?![\w\u0900-\u097f])|क्या|कैसे|कहाँ|कहां|कब|कितने|कितना|कौन\w*|किन)")
_JOIN = re.compile(rf"(?<=[?!।])\s+|\s*,\s*(?:and|also|aur|और|तथा)\s+|\s*,\s+(?={_QUESTION_WORD}\s)|\s*(?:[,;]\s*|\s)(?:and|also|aur|और|तथा)\s+(?=(?:(?:currently|also|then|abhi|अभी|फिर|phir)\s+)?{_QUESTION_WORD}(?:\s|$))", re.I)
_ASKS = re.compile(rf"\?|(?<!\w){_QUESTION_WORD}(?!\w)", re.I)
# The travel date (or the question itself) lies after a closed window, or asks about a continuation.
_AFTER = re.compile(r"\bafter (?:the )?(?:(?:trial|pilot|beta)\b|(?:31(?:st)?\s+)?dec\w*|dec\w*\s+31)|\bextend\w*|\bextension\b|\bcontinu\w*|"
                    r"\bnext year\b|\bonce the trial\b|\bpost[- ]trial\b|\bdec\w*(?:\s+\d{4})?\s+(?:ke baad|के बाद|के after)")
_PAST = re.compile(r"\b(?:was|were|did|had)\b|\bduring the\b.{0,45}\btrial\b|\b(?:previous|earlier|past|last year|completed)\b|"
                   r"(?<!\w)(?:था|थी|थे|tha|thi|the|हुआ था)(?=\s*[?.।]|$)")
_MONTH_NAMES = "january|february|march|april|may|june|july|august|september|october|november|december"
# "Is Digi Yatra only for flights inside India?" asks about the international trial.
_ONLY_DOMESTIC = re.compile(r"\b(?:only|just|strictly|solely|limited to|restricted to)\b[^.?!,;।]{0,25}\b(?:domestic|(?:inside|within) india)\b|"
                            r"\b(?:domestic|(?:inside|within) india)\b[^.?!,;।]{0,15}\bonly\b")


def only_domestic_claim(text: str) -> bool:
    return bool(_ONLY_DOMESTIC.search(normalize_query(text))) and not asks_credentials(text)


_PRONOUN = re.compile(r"\b(?:it|this|that|them|its|usse|usi|uska|uske|isse|unka|unko|wo|woh|wahi|isko|ise|ye|yeh|iska|iske|uska)\b|(?<!\w)(?:यह|इसे|इसका|इसको|इसके|उससे|उसी|उसका|ऐसा|इससे)(?!\w)")
_NOW = re.compile(r"\b(?:today|now|right now|current(?:ly)?|tomorrow|still)\b")

# Trial wording (after the shared Hindi/Hinglish normalisation) mapped to one canonical term each.
_NATIONALITY = (r"(?:british|american|us|uk|canadian|australian|german|french|nepali|nepalese|bangladeshi|sri lankan|chinese|"
                r"japanese|korean|russian|european|african|singaporean|emirati|malaysian|thai|non[- ]?indian)")
_PHRASES = [(re.compile(p), r) for p, r in (
    (rf"\b{_NATIONALITY}\s+(?:passports?|citizens?|nationals?|nationality)\b", " foreign epassport "),
    (r"\b(?:passport control|emigration|border (?:officers?|checks?))\b(?:\s+officers?)?", " immigration "),
    (r"\b\d{1,2}[- ]?(?:years?|yrs?|months?|saal|sal|साल)(?:[- ]?old|\s+(?:ka|ki|ke|का|की|के))\b", " minor "),
    (r"\b(?:hard cop(?:y|ies)|(?:actual|paper|real|original)\s+(?=(?:e[- ]?)?passports?))", " physical "),
    (r"\bcarry on\b(?! (?:bags?|baggage|luggage|items?))", " continue "),
    (r"\b(?:runs? out|running out|valid (?:till|until|up to)|good (?:till|until))\b", " expiry "),
    (r"\b(?:have|need|got|forced) to (?:use|take) (?:digi yatra|it|this)\b|\bmust (?:i|we|you) use\b", " mandatory "),
    (r"\b(?:normal|regular|manual|usual|ordinary|general) (?:queues?|lines?|counters?|process(?:es)?|way|route|entry)\b",
     " regular process voluntary "),
    (r"\b(?:chang(?:e|ed|ing) (?:my|our) mind|back out|pull out|take (?:it )?back)\b", " stop "),
    (r"\b(?:start(?:s|ed)? boarding|when boarding|(?:get(?:ting)? on|board(?:ing)?) the (?:plane|flight|aircraft)|final gate)\b",
     " boardinggate "),
    (r"\b(?:security (?:check|line|queue|screening|gate|area)|cisf|frisking)\b", " security presha "),
    (r"\b(?:airline|check[- ]?in) (?:counters?|desks?|staff|people)\b", " airline counter document check "),
    (r"\b(?:back ?packs?|hand ?bags?|no check[- ]?in (?:bags?|baggage|luggage))\b", " cabin baggage "),
    (r"\b(?:chip|gold|golden) (?:symbol|logo|mark)\b", " chip symbol "),
    (r"\b(?:write to|reach out to|get in touch with)\b", " contact "),
    (r"\b(?:e[- ]?)?passports?\b", " epassport "),
    (r"(?:\bwithout|\b(?:do|does) not have|\bdon't have|\bdoesn't have|\bnot having|\bno)\s+(?:an?\s+|any\s+)?(?:valid\s+)?"
     r"(?:chip(?:[- ]enabled)?\s+)?epassport", " without epassport "),
    (r"\bepassport\s+(?:not|nahi)\b", " without epassport "),
    (r"\bnot for boarding\b", " notforboarding "),
    (r"\bpre[- ]?sha\b|\bpesc\b|\bpre[- ]?embarkation\b|\bsecurity hold area\b", " presha "),
    (r"\bdriving licen[cs]es?\b", " drivinglicence "),
    (r"\b(?:verifiable credentials?|vcs?|credentials?)\b", " credential "),
    (r"\bboarding (?:pass|passes|card|cards)\b|\bbp\b", " boardingpass "),
    (r"\bhand (?:baggage|luggage)\b|\bcarry-on\b|\bcarry ?on (?:bags?|baggage|luggage|items?)\b", " cabin baggage "),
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
    "reject": "reject rejected rejection declined refused denied",
    "acknowledgement": "acknowledgement acknowledgment acknowledge acknowledged acknowledges confirmation confirmed",
    "journeytype": "transit transits transfer transfers connecting layover stopover arrival arrivals arriving arrive inbound",
    "baggage": "baggage luggage bag bags",
    "support": "support email mail contact helpdesk complaint feedback",
    "issue": "issue issues problem problems error errors trouble",
    "delete": "delete deleted deletes deletion erase erased purge purged remove removed wipe wiped wipes",
    "store": "store stored storage save saved kept keep retain retained server cloud",
    "share": "share shared sharing send sent",
    "notification": "notification notifications alert alerts popup",
    "timeline": "timeline stages progress",
    "eligible": "eligible eligibility participate participating participation join qualify allowed",
    "create": "create creating make generate add adding setup enrol enroll register registration upload",
    "chip": "chip chips chipped",
    "carry": "carry bring",
    "physical": "physical original printed paper",
    "stop": "stop revoke withdraw withdrawn cancel quit opt undo",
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


_DEVANAGARI = re.compile(r"[\u0900-\u0963\u0971-\u097f]{2,}")
_HINDI_FILLER = HINDI_STOP | frozenset(
    "मैं मुझे मुझको मेरा मेरी मेरे हम हमें हमारा हमारी हमारे आप आपका आपकी तुम वो वह वे ये यह इन उन उसे इसे जो जिस जिसे किसी कोई कुछ "
    "रहा रही रहे हूँ हूं हुआ हुई गया गयी गई गए जाना जाने जाए जाऊँ जाएगा जाएगी जाएंगे पड़ेगा पड़ेगी पड़ता पड़े लेना लेने लूँ दूँ देना देने "
    "आना आने आता आती आएगा आएगी बार बात बताइए बताओ बताएं कृपया अगर मगर लेकिन इसलिए क्योंकि जैसे वैसे ऐसे वाला वाली वाले सब बस ज़रा "
    "थोड़ा बहुत अच्छा ठीक सही मतलब शायद वहीं यहीं यहाँ वहाँ उसमें इसमें उसका इसका उनका अपना अपनी अपने करूँ करना करने करके करनी "
    "कराने बनाई बनाया बना लिए साथ बिना तक बाद पहले फिर अब जब तब तो ही भी न ना हाँ जी सर मैडम नमस्ते हैं हो है था थी थे होगा होगी".split())


def unknown_hindi(text: str) -> set[str]:
    """Hindi content words nothing recognised. They count as unmatched instead of silently disappearing."""
    return {f"hi:{w}" for w in _DEVANAGARI.findall(normalize_query(text)) if w not in _HINDI_FILLER and len(w) >= 3}


def question_terms(text: str) -> set[str]:
    if only_domestic_claim(text) and not parse_route_query(text).specific:
        return set()  # answered by the document's own summary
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
    earlier: str = ""             # the user's previous question; only used to compare with search phrases
    similar: dict[str, float] = field(default_factory=dict, repr=False)  # search-phrase similarity per passage
    historical: bool = False      # asks about the past
    after: bool = False           # asks about the time after a closing date
    airport_procedure: Literal["steps", "failure", ""] = ""
    # Filled by the staged search:
    tiers: list[int] = field(default_factory=list)
    status: str = "open"          # covered | partial | open | expired | superseded


_GATE = re.compile(r"\be[ -]?gates?\b|ई[- ]?gate|\b(?:airport|entry|boarding|terminal) gates?\b")
_FACE = re.compile(r"\b(?:face|facial)\b|चेहर[ाे]|चेहरे")
_FAILURE = re.compile(r"\bfail\w*\b|\b(?:not|doesn.t|didn.t|won.t|cannot|can.t)\s+(?:recogn\w*|scan|match|verify|work)\b|"
                      r"\b(?:identity|recognition|match)\s+not\b|\b(?:nahi|nahin|nhi)\b|नहीं|असफल")
_GATE_STEPS = re.compile(r"\b(?:how|steps?|procedure|process|instructions?|kaise|kya kar\w*)\b|"
                         r"\bwhat (?:should|do|to)\b|क्या (?:कर|हो)|कैसे|प्रक्रिया|\s+steps?\s*\?")


def airport_procedure(facet: Facet) -> Literal["steps", "failure", ""]:
    if facet.scope != "trial":
        return ""
    q = normalize_query(facet.text)
    earlier = normalize_query(facet.earlier)
    if re.search(r"\b(?:domestic|selfie|registration|enrol\w*|otp|nfc|password)\b|सेल्फी|पंजीकरण", q):
        return ""
    if _FAILURE.search(q) and (_GATE.search(q) or (_FACE.search(q) and re.search(r"\b(?:airport|terminal)\b", q))
                               or (_GATE.search(earlier) and (_FACE.search(q) or _PRONOUN.search(q)))):
        return "failure"
    if _GATE.search(q) and _GATE_STEPS.search(q) and not re.search(
            r"\b(?:eligible|participat\w*|which (?:airports?|flights?)|how many)\b|पात्र", q):
        return "steps"
    return ""


@dataclass
class Match:
    chunk: dict
    coverage: float
    score: float
    heading: float                # two-way similarity between the question and the record's heading
    exact: float = 0.0            # full-sentence similarity (every word counts)
    known: float = 0.0            # coverage counting only words the primary document itself uses
    weight: float = 0.0           # absolute weight of the matched terms
    matched: int = 0              # number of distinct matched terms
    missing: frozenset[str] = frozenset()  # subjects the knowledge base knows about that this record does not address
    phrase: float = 0.0           # similarity to the record's search phrases (ranking only, see app.rag.phrases)


def rank_score(m: Match) -> float:
    return m.score + PHRASE_WEIGHT * m.phrase


def place_and_airline_names() -> set[str]:
    from app.rag.routes import AIRLINES, AIRPORTS

    return {n for name, _, _, more in AIRPORTS.values() for n in (name.lower(), *more)} | {
        name.lower() for name, _, _ in AIRLINES.values()} | {name for _, hindi, _, _ in AIRPORTS.values() for name in hindi.split()}


# Ordinary words that must never be "corrected" into a similar domain word (e.g. content -> consent).
EVERYDAY_WORDS = frozenset(
    "about above across after again against almost along already also although always among another answer anyone anything around "
    "because become before behind being below better between beyond brother called cannot carrier change charge cheap choose clear "
    "close coming content could country couple course daughter direct doing double during either enough entire every everyone "
    "everything except explain family father fellow figure final first flying follow friend given going happen happened having "
    "health heard holiday hours house however husband inside instead journey known large later least leave letter little living "
    "longer looking making matter maybe meant middle might minute moment month mother moving myself never night nothing notice "
    "offer office older other others outside parent party pending people person place plane please point print quite rather "
    "ready really reason refund refuse regular related right school second section seems several should simple since single "
    "sister small someone something sometimes sorry sound staff stand start still story strange student taking tell thank their "
    "there these thing things think those though three through ticket today together tomorrow tonight travel trying under "
    "understand unless until using usual various waiting walking wanted weather weekend where whether which while whole whose "
    "within without woman wonder working world worried worry would writing wrong years yesterday yourself".split())


# Travel words that are always worth correcting towards, whatever the indexed documents repeat.
CORE_WORDS = frozenset(
    "flight flights airport airports airline airlines passport passports boarding terminal eligible eligibility international "
    "domestic registration register version notification notifications credential credentials aadhaar digilocker selfie "
    "immigration baggage download upload support address consent privacy children document documents departure "
    "status rejected pending mandatory compulsory security".split())


def asks_credentials(text: str) -> bool:
    """Is the question about WHICH identity documents are accepted? (Not a name mismatch, a linking
    problem, or a correction such as "not Aadhaar, I meant DigiLocker".)"""
    q = normalize_query(text)
    if re.search(r"\b(?:names?|match\w*|mismatch\w*|spelling|link\w*|otp|photo|digilocker|meant|sorry)\b", q):
        return False
    return bool(re.search(r"\b(?:driving licen[cs]e|licen[cs]e|which (?:id|identity|documents?)|other (?:id|identity|documents?)|"
                          r"without aadhaar|aadhaar\b.{0,20}\b(?:mandatory|compulsory|required|necessary)|"
                          r"(?:mandatory|compulsory|required|necessary)\b.{0,20}\baadhaar)\b", q))


def asks_extension(text: str) -> bool:
    """Does the question ask whether the window was, or will be, extended or widened?"""
    return bool(re.search(r"\bguarante\w*|\b(?:carry|go|keep) (?:on|going) (?:past|after|beyond|into)\b|\b(?:past|beyond) (?:the )?(?:end of )?"
                          r"(?:december|the year|31)|\bcontinu\w* (?:past|after|beyond|into)\b|\bextend\w*|\bextension\b|\broll ?out\b|\bwider\b|\bpermanent\w*", normalize_query(text)))


def scope_of(text: str, route: RouteQuery) -> Scope:
    q = normalize_query(text)
    if only_domestic_claim(text) and not route.specific:
        return "trial"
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
    from app.rag import clock

    q = normalize_query(text)
    today = clock.india_today()
    for name in re.findall(rf"\b(?:\d{{1,2}}(?:st|nd|rd|th)?\s+|in |next )({_MONTH_NAMES})\b(?!\s+20\d\d)", q):
        month = [m[:3] for m in _MONTH_NAMES.split("|")].index(name[:3]) + 1
        if f"{today.year + (month < today.month)}-{month:02d}" > until[:7]:  # the next time that month comes round
            return True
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
    return out


def analyse(question: str, previous: list[str] | None = None, follow_up: bool = False) -> list[Facet]:
    """Build the facets of a question. Only the user's own earlier questions provide context."""
    from app.rag.routes import merge_route_query

    previous = previous or []
    last_route = next((r for p in reversed(previous) if (r := parse_route_query(p)).specific), None)
    last_scope = next((s for p in reversed(previous) if (s := scope_of(p, parse_route_query(p))) != "neutral"), "neutral")
    facets = []
    whole = parse_route_query(question)
    # The places and the flight number may be spread over several sentences. A question only about list membership stays in one piece.
    single = whole.pure and bool(whole.flights) and not whole.domestic
    for text in [question] if single else split_facets(question)[:MAX_FACETS]:
        route = parse_route_query(text)
        short = len(text.split()) <= (12 if last_scope == "trial" else 8)
        if (follow_up or short) and last_scope == "trial" and not route.eligibility:
            route = merge_route_query(route, last_route)
        facet = Facet(text, scope_of(text, route), route=route)
        q = normalize_query(text)
        facet.historical = bool(_PAST.search(q)) and not _NOW.search(q)
        pronoun = bool(_PRONOUN.search(q))
        if follow_up and previous and (pronoun or not terms(text)):
            facet.context = previous[-1]
        facet.earlier = previous[-1] if previous and (follow_up or short) else ""
        if facet.scope == "domestic" and pronoun and follow_up and last_scope == "trial" and not route.domestic:
            facet.scope, facet.inherited = "trial", True  # "Can I use it for domestic travel?" about the ePassport
        if facet.scope == "neutral" and (follow_up or short) and last_scope != "neutral":
            facet.scope, facet.inherited = last_scope, True
        facets.append(facet)
    if any(f.scope == "trial" and not f.inherited for f in facets):
        for f in facets:
            if f.scope == "neutral":
                f.scope, f.inherited = "trial", True
    for facet in facets:
        if facet.historical and airport_procedure(facet):
            # A passenger asking what to do "during the trial" is not asking what happened in the past.
            q = re.sub(r"\bduring the (?:international )?trial\b", "", normalize_query(facet.text))
            facet.historical = bool(_PAST.search(q))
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
        self._position = {c["record_id"]: i for i, c in enumerate(self.records)}
        self.domestic_rule = next((c for c in self.records if DOMESTIC_RULE.search(c["text"])), None)
        self.trial_credential_rule = next((c for c in self.records if re.search(
            r"aadhaar[^.]*driving licen[cs]e[^.]*\bnot used\b[^.]*\binternational\b", c["text"], re.I)), None)
        self._vocabulary = set().union(*self._heads, *self._bodies)
        self._idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self._unseen = math.log(1 + n / 2) * 0.75  # names and typos should not decide the match alone

    def _w(self, items: set[str]) -> float:
        # Most headings are about eligibility, so the word itself says little about which one is meant.
        return sum(self._idf.get(t, self._unseen) * (0.4 if t == "eligible" else 1.0) for t in items)

    def rank(self, facet: Facet) -> list[Match]:
        own = question_terms(facet.text)
        if not own and not facet.context:
            return self._general(facet)
        if own and not any(t.startswith("tag:") for t in own):
            own |= unknown_hindi(facet.text)
        context = question_terms(facet.context) - own if facet.context else set()
        if not own and context:
            own, context = context, set()
        if not own:
            return self._general(facet)
        words = set(re.findall(r"\w+", normalize_query(facet.text)))
        understood = self._w(own & self._vocabulary)
        out = []
        for chunk, head, body, full in zip(self.records, self._heads, self._bodies, self._words):
            coverage = (self._w(own & head) + 0.85 * self._w((own & body) - head)) / self._w(own)
            inter = self._w(own & head)
            heading = inter / self._w(own | head)
            precision = inter / self._w(head) if head else 0.0
            # An earlier question only helps to choose between records; it never adds requirements.
            related = self._w(context & (head | body)) / self._w(context) if context else 0.0
            exact = len(words & full) / len(words | full)
            weight = coverage * self._w(own)
            known = weight / understood if understood else 0.0
            out.append(Match(chunk, coverage, 0.55 * coverage + 0.25 * heading + 0.20 * precision + 0.15 * related,
                             heading, exact, known, weight + 0.15 * self._w(context & (head | body)),
                             len(own & (head | body)) + bool(context & (head | body)),
                             missing=frozenset(t for t in own - head - body if t in self._idf)))
        out.sort(key=lambda m: (round(m.score, 6), m.chunk["chunk_id"]), reverse=True)
        return out

    def complement(self, facet: Facet, lead: Match) -> list[Match]:
        """One more record for subjects the lead leaves out ("is Aadhaar mandatory for the trial?")."""
        gap = lead.missing & self._vocabulary
        if not gap:
            return []
        others = [(m, self._position[m.chunk["record_id"]]) for m in self.rank(facet) if m.chunk is not lead.chunk]
        # A heading about the subject is best. Otherwise, use the answer that states it ("stored CENTRALLY?").
        found = ([(self._w(gap & self._heads[i]), m) for m, i in others if gap & self._heads[i]]
                 or [(self._w(gap & self._bodies[i]), m) for m, i in others if gap & self._bodies[i]])
        return [max(found, key=lambda x: (x[0], x[1].score, x[1].chunk["chunk_id"]))[1]] if found else []

    def _general(self, facet: Facet) -> list[Match]:
        """ "What is DY-IPT?" / "Can I use Digi Yatra for international flights?": nothing beyond the topic
        itself is asked, so a near-identical heading answers it, else the document's own summary."""
        asked = terms(facet.text, keep_ignored=True) - {"digi", "yatra"}
        if facet.scope != "trial" or not (asked or only_domestic_claim(facet.text)):
            return []
        out = []
        for chunk, head in zip(self.records, self._full_heads):
            heading = self._w(asked & head) / (self._w(asked | head) or 1.0)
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
# "Other IDs may come later" predates the domestic credentials the primary document lists as supported.
_LEGACY_IDS = re.compile(r"\bother id options\b.{0,60}\bfuture\b", re.I | re.S)
_AADHAAR_ONLY = re.compile(r"\baadhaar is (?:mandatory|compulsory|the only)\b(?![^.]*\b(?:minors?|child))", re.I)
DOMESTIC_RULE = re.compile(r"\bdomestic digi yatra journeys?\b.{0,60}\bcredentials?\b", re.I | re.S)
_AIRPORT_LIST = re.compile(r"(?m)^\d+\.\s*\([A-Z]{3}\)")


# "3 more airports" is an addition, not a total.
_AIRPORT_TOTAL = re.compile(r"\b\d{1,3} (?!(?:\w+ )?(?:more|additional|new|other|further|extra)\b)(?:\w+ ){0,2}airports\b", re.I)
NEW_LIST_SIZE = 10  # a notice naming a few airports is news about them, not a new list


def replaces_airport_list(chunk: dict) -> bool:
    """Does a verified airport-coverage record give a new total, or a new list (with or without a total)?"""
    if chunk["category"] != "airport_coverage":
        return False
    text = chunk["text"]
    codes = set(re.findall(r"\(([A-Z]{3})\)", text))
    entries = len(re.findall(r"(?m)^\s*(?:\d+[.)]|[-*•])\s+\S", text))
    names = len({n for n in _airport_names() if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", text.lower())})
    listed = max((len([x for x in re.split(r",|;|\band\b", part) if x.strip()]) for part in re.findall(r":([^.\n]+)", text)), default=0)
    return bool(_AIRPORT_TOTAL.search(text)) or max(len(codes), entries, names, listed) >= NEW_LIST_SIZE


def legacy_claims(chunk: dict) -> set[str]:
    """Time-bound claim types made by an original-corpus chunk (decided from its own text)."""
    found = set()
    if _LEGACY_INTERNATIONAL.search(chunk["text"]):
        found.add("international_scope")
    if _LEGACY_IDS.search(chunk["text"]) or _AADHAAR_ONLY.search(chunk["text"]):
        found.add("credential_options")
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


@lru_cache(maxsize=1)
def _airport_names() -> frozenset[str]:
    from app.rag.routes import AIRPORTS

    return frozenset(name.lower() for name, _, india, _ in AIRPORTS.values() if india)


@lru_cache(maxsize=1)
def _place_words() -> frozenset[str]:
    return frozenset(w for name in place_and_airline_names() for w in tokenize(name))


_CATALOG_WORDS = frozenset(tokenize(
    "every each documented digi yatra airport airports city cities which what where list lists listed support supports supported supporting available "
    "availability availabl current currently today now latest count total number many all name names domestic india indian "
    "country live enabled operational covered cover included include participating participate use used using can work works "
    "working service facility tell show give please know want need official full complete updated new old older historical "
    "previous compare versus ministry announcement announced november according report reported december 2024 2025 2026 "
    "24 39 terminal terminals kahan konse kaunse kaun saare sabhi abhi right there have has far across start started"))


AIRPORT_COUNT = re.compile(r"\bhow many\b.{0,60}\bairports?\b|\bairports?\b.{0,60}\bhow many\b|"
                    r"\b(?:24|39)\b(?!\s*(?:hours?|hrs?|ghante|घंटे)).{0,40}\bairports?\b|\bairports?\b.{0,60}\b(?:24|39)\b(?!\s*(?:hours?|hrs?|ghante|घंटे))|"
                    r"\b(?:total|count|number of)\b.{0,40}\bairports?\b|\bairports?\b.{0,40}\b(?:total|count)\b|"
                    r"(?:kitn[eai]|कितने|कितनी)\s+(?:\S+\s+){0,2}airports?\b")


def only_about_airport_coverage(question: str) -> bool:
    """May the fixed airport-count reply answer the WHOLE question? Not when it names another subject
    ("is there a smoking room at Goa airport?")."""
    if AIRPORT_COUNT.search(normalize_query(question)):
        return True  # whatever else is said, a count or the old 24-airport list needs the verified figure
    words = [w for w in tokenize(normalize_query(question)) if w not in _CATALOG_WORDS and w not in _place_words()]
    known_filler = {"ke", "ka", "ki", "ko", "me", "mein", "se", "par", "pe", "hai", "hain", "he", "kya", "ho", "raha", "rahi", "chal",
                    "hisab", "wale", "wali", "wala", "aur", "kr", "kar", "batao", "bata", "do", "karta", "karte", "karti", "milega"}
    return not [w for w in words if w not in known_filler]
