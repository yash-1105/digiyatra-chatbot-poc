"""Which credentials are accepted: domestic journeys versus the international trial.

Facts come from the approved primary document; this module only decides WHICH rule a question needs and
rejects sentences that contradict the rules.

Resolution of the earlier conflict (a legacy answer said Aadhaar was mandatory): on 2026-12-01 the project
owner confirmed, after checking with the office and independently online, that Driving Licence is accepted
for domestic Digi Yatra registration and travel. The domestic rule is therefore a lasting rule and does not
end with the international trial. Nothing is assumed about licence formats, issuing rules, app versions or
detailed registration steps, because no available source states them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Literal

from app.rag.multilingual import concepts
from app.rag.query import normalize_query
from app.rag.routes import parse_route_query

# The sentence of the primary document that states the domestic rule.
DOMESTIC_SENTENCE = re.compile(
    r"[^.\n]*\bdomestic digi yatra journeys?\b[^.\n]*\bcredentials?\b[^.\n]*\baadhaar\b[^.\n]*\bdriving licen[cs]e\b[^.\n]*\.", re.I)

Kind = Literal["domestic", "international", "both"]

_AADHAAR = re.compile(r"\baadhaar\b")
_LICENCE = re.compile(r"\b(?:driving|driver'?s?)\s*licen[cs]e\b|\blicen[cs]e\b|\bdl\b")
_EPASSPORT = re.compile(r"\be?-?passports?\b")
_OTHER_ID = re.compile(r"\b(?:pan(?: card)?|voter(?:'?s)?(?: id| card)?|ration card|student id|company id|office id|employee id)\b")
_ANY_ID = re.compile(r"\b(?:which|what|kaunsa|konsa|kaun|any other|other|only)\b.{0,30}\b(?:ids?|identity|credentials?|documents?|proofs?)\b|"
                     r"\b(?:ids?|identity|credentials?|documents?|proofs?)\b.{0,40}\b(?:accept\w*|support\w*|allowed|valid|which|kaunsa|"
                     r"konsa|kaun)\b")
_ID_NUMBER = re.compile(r"\baadhaar (?:card )?numbers?\b")
_INSTEAD = re.compile(r"\binstead\b|\brather than\b|\bjagah\b|\bbadle\b|की जगह|के बदले|के बजाय")
_CHOICE = re.compile(
    r"\b(?:padeg\w*|padta|chalt\w*|chaleg\w*|jayeg\w*|locked out|dusra|dusri)\b|"
    r"(?<!\w)(?:चले(?:गा|गी|गे)|चलता|चलती|पड़ेगा|पड़ेगी|दूसरा|दूसरी|हो (?:जाएगा|जाएगी|जायेगा|जायेगी))(?!\w)|"
    r"\b(?:accept\w*|support\w*|allowed?|valid|enough|eligible|mandatory|compulsory|required?|requires?|necessary|must|needs?|only|"
    r"optional|use[ds]?|using|works?|working|without|instead|replace\w*|substitute|alternative|which|options?|possible|"
    r"register\w*|registration|sign ?up|enrol\w*|travel|fly|go|sakt[aei]|sakte|ho jayega|chalega|chahiye)\b|"
    r"\b(?:don't|do not|doesn't|does not|no|not) (?:have|got|hai|he|h)\b|\bnot\b")
_TRIAL = re.compile(r"\binternational\b|\babroad\b|\boverseas\b|\btrials?\b|\bdy-?ipt\b|\bforeign (?:trip|travel|flight|country|tour)\b")
_DOMESTIC = re.compile(r"\bdomestic\b|\b(?:within|inside) india\b|\bindia ke andar\b")
_MINOR = re.compile(r"\b(?:child(?:ren)?|minors?|kids?|son|daughter|baby|infants?|toddler|dependents?|\d{1,2}[- ]?(?:year|yr|saal))\b")
# "What if they don't have Aadhaar?": the person may be a child, and children have their own rules.
_SOMEONE = re.compile(r"\b(?:they|them|their|he|she|him|his|her|uske|uski|uska|usko|unke|unki|unka|unko)\b|"
                      r"(?<!\w)(?:उसके|उसकी|उसका|उसको|उसे|उनके|उनकी|उनका|उनको|उन्हें)(?!\w)")
# Questions that mention a credential but ask about something else.
_OTHER_TOPIC = re.compile(
    r"\b(?:names?|match\w*|mismatch\w*|spelling|initials?|link\w*|otp|photo|selfie|face|delet\w*|remov\w*|uninstall\w*|stor(?:e|ed|age)|"
    r"saved?|kept|expir\w*|validity|renew\w*|shar(?:e|ed|ing)|safe|secur\w*|privacy|private|data|leak\w*|nfc|chip|scan\w*|mrz|"
    r"steps?|how (?:do|to|can|should) (?:i|we|you)?\s*(?:create|add|make|link|upload|register|enrol)|create|lost|stolen|lose|update|"
    r"change[ds]?|foreigners?|nationals?|citizens?|videos?|download\w*|install\w*|boarding pass|visa|airports?|routes?|numbers?|"
    r"cop(?:y|ies)|send|digilocker|price|costs?|fees?|free|status|error\w*|fail\w*|crash\w*|meant|sorry|neither|nor|contact|"
    r"gates?|immigration|baggage|luggage|when|date|end|extend\w*|minutes?|hours?|long)\b")
_FORMAT = re.compile(r"\b(?:learn(?:er|ing)\w*|expired|photocop\w*|xerox|hard cop\w*|soft cop\w*|digital|smart ?card|paper|laminated|"
                     r"international driving|permit|temporary|old|state|issued|format|physical|original|pdf)\b")


@dataclass(frozen=True)
class CredentialQuestion:
    kind: Kind
    subject: Literal["aadhaar", "licence", "epassport", "other", "any"]
    missing: bool   # "I don't have …" / "without …"
    details: bool   # asks about a licence format that no source describes
    pure: bool      # asks only which credential is accepted


def _missing(q: str, name: str) -> bool:
    return bool(re.search(rf"\b(?:without|no|don't have|do not have|doesn't have|not have|haven't got|never (?:had|got|enrolled for|applied for))\s+(?:an?\s+|any\s+|my\s+|the\s+|"
                          rf"valid\s+|chip[- ]enabled\s+)*(?:{name})|(?:{name})(?:\s+card)?\s+(?:hi\s+)?(?:not|nahi|nhi)\b|"
                          rf"(?:{name})(?:\s+card)?\s+(?:ke\s+|के\s+)?without\b(?!\s+(?:aadhaar|e-?passport|driving))", q))


def classify(text: str, *, trial: bool = False) -> CredentialQuestion | None:
    """Understand a question about accepted credentials, or return None. ``trial`` is the known context."""
    route = parse_route_query(text)
    q = _ID_NUMBER.sub("aadhaar", normalize_query(text))
    aadhaar, licence = bool(_AADHAAR.search(q)), bool(_LICENCE.search(q))
    passport, other = bool(_EPASSPORT.search(q)), bool(_OTHER_ID.search(q))
    if (route.flights or route.airlines or route.specific or route.generic) and not (aadhaar or licence or other):
        return None  # a flight question always goes to the flight check
    # Cities only say what kind of journey it is. A named flight or airline also needs the flight check.
    named_flight = bool(route.flights or route.airlines)
    listing = bool(_ANY_ID.search(q))
    if not (aadhaar or licence or passport or other or listing) or _MINOR.search(q) or _SOMEONE.search(q) or (
            not _CHOICE.search(q)):
        return None
    international = bool(_TRIAL.search(q) or route.foreign_place)
    domestic = bool(_DOMESTIC.search(q) or (route.domestic and not route.foreign_place))
    instead = passport and domestic and bool(_INSTEAD.search(q))  # "a passport instead of Aadhaar or a licence"
    if passport and not (international or domestic or aadhaar or licence):
        if not _missing(q, r"e?-?passports?"):
            return None  # general passport questions belong to the document itself
        international = True
    if passport and international and not (aadhaar or licence or domestic or other) and not _missing(q, r"e?-?passports?"):
        return None  # who may join the trial is answered by the document itself
    if passport and domestic and not (aadhaar or licence):
        kind: Kind = "domestic"
    elif international and domestic:
        kind = "both"
    elif international or (trial and not domestic):
        kind = "international"
    elif domestic:
        kind = "domestic"
    else:
        kind = "both"
    if not (aadhaar or licence or passport or other) and kind == "both" and not re.search(r"\bdigi yatra\b|\bregist|\bapp\b", q):
        return None  # "which documents should I carry?" is not about credentials in the app
    if not (aadhaar or licence or other or passport) and kind == "international":
        return None  # document checks for the trial are answered by the document itself
    subject: Literal["aadhaar", "licence", "epassport", "other", "any"] = (
        "epassport" if instead else "other" if other else "licence" if licence and not (aadhaar and not _missing(q, "aadhaar")) else
        "aadhaar" if aadhaar else "epassport" if passport else "any")
    names = {"aadhaar": "aadhaar", "licence": r"(?:driving )?licen[cs]e", "epassport": r"e?-?passports?"}
    missing = any(_missing(q, n) for n in names.values())
    if licence and aadhaar and _missing(q, "aadhaar") and _missing(q, r"(?:driving )?licen[cs]e"):
        return CredentialQuestion(kind, "any", True, False, False)  # neither credential: not a simple choice
    details = licence and bool(_FORMAT.search(q))
    # "How do I register with Aadhaar?" needs the steps. "How can I travel without Aadhaar?" asks what is accepted.
    steps = bool(re.search(r"\bkaise\b|कैसे|\bhow\b(?! about| many)", q)) and not missing
    return CredentialQuestion(kind, subject, missing, details, not steps and not named_flight and not (
        _OTHER_TOPIC.search(_FORMAT.sub(" ", q) if details else q)))


def follow_up(text: str, previous: str | None, *, trial: bool = False) -> CredentialQuestion | None:
    """Resolve "And for international travel?" against the passenger's own previous credential question."""
    if previous and _MINOR.search(normalize_query(previous)):
        return None  # "What if they don't have Aadhaar?" about a child: children have their own rules
    direct = classify(text, trial=trial)
    if direct is not None or not previous or len(text.split()) > 12:
        return direct
    q, route, before = normalize_query(text), parse_route_query(text), classify(previous)
    international = bool(_TRIAL.search(q) or route.foreign_place)
    domestic = bool(_DOMESTIC.search(q) or (route.domestic and not route.foreign_place))
    if (before is None or not (international or domestic) or _OTHER_TOPIC.search(q) or _SOMEONE.search(q)
            or _MINOR.search(q) or route.flights or route.airlines):
        return None
    # Same credential, other journey. The places named earlier belong to the earlier question.
    return replace(before, kind="both" if international and domestic else "international" if international else "domestic",
                   pure=True)


# --------------------------------------------------------------------------------- answer validation
_NEG = re.compile(r"\b(?:not|no|never|cannot|can't|isn't|aren't|doesn't|don't|won't|unable|only for (?:eligible )?international)\b")
_EXCLUSIVE = re.compile(
    r"\baadhaar\b[^.;]{0,40}\b(?:is|remains|being)?\s*(?:mandatory|compulsory|required|necessary|a must|the only|only (?:supported|accepted|"
    r"option|credential|id))\b|\b(?:only|just)\s+(?:an?\s+)?aadhaar\b|\bonly\b[^.;]{0,30}\b(?:with|through|using|via)\s+aadhaar\b|"
    r"\b(?:must|have to|need to)\s+(?:have|hold)\s+(?:an?\s+)?aadhaar\b|"
    r"\baadhaar\b.{0,12}\bwithout\b[^.;।]{0,60}\bnot\b|"
    r"\b(?:cannot|can't|can not|unable to)\b[^.;]{0,50}\bwithout\s+(?:an?\s+)?aadhaar\b|\blicen[cs]es?\b[^.;]{0,60}\b(?:future|later|soon|planned|"
    r"not (?:yet )?(?:accepted|supported|available|allowed|valid))\b")
_WITHOUT_OK = re.compile(r"\b(?:mandatory|compulsory|required|necessary|only)\s+(?:option\s+|credential\s+)?not\b|\bnot (?:the only|mandatory|compulsory|required|necessary)\b|\bisn't (?:the only|mandatory|compulsory|required|necessary)\b|"
                         r"\bonly (?:one|an?) (?:of|option among)\b")


def violates_policy(sentence: str) -> bool:
    """Would this sentence misstate the credential rules? Used for every provider's answer, after generation."""
    # Not normalize_query(): that adds question hints ("without aadhaar") which an answer never said.
    s = re.sub(r"\s+", " ", re.sub(r"\[\d+\]", "", concepts(sentence).lower().replace("’", "'"))).strip()
    s = re.sub(r"\bepassport(s?)\b", r"e-passport\1", s)
    international, domestic = bool(_TRIAL.search(s)), bool(_DOMESTIC.search(s))
    if _MINOR.search(s) or re.search(r"\b(?:names?|match\w*|photo|copies|copy|numbers?)\b", s):
        return False  # rules for children, name matching and data sharing are separate
    if _EXCLUSIVE.search(s) and not _WITHOUT_OK.search(s) and not (international and not domestic):
        return True
    negative = bool(_NEG.search(s))
    id_credential = bool(_AADHAAR.search(s) or _LICENCE.search(s))
    accepts = bool(re.search(r"\b(?:can|may|use[ds]?|accept\w*|support\w*|valid|allowed|works?|eligible|enough|sufficient)\b", s))
    if id_credential and international and not domestic and accepts and not negative and not _EPASSPORT.search(s):
        return True
    return bool(_EPASSPORT.search(s) and "credential" in s and domestic and not international and accepts and not negative
                and not id_credential)
