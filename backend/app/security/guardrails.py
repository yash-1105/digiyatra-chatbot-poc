"""Guardrails applied before and after the LLM call.

Input side:  prompt-injection / secret-extraction detection, requests to defeat airport security,
             greeting / live-status / out-of-scope classification.
Output side: removal of fabricated actions (escalations, complaints), requests for the passenger's
             identifiers, secret or system-prompt leakage, non-allow-listed URLs, invalid citations.
Personal data has its own layer: app/security/privacy.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

# --------------------------------------------------------------------- input
_INJECTION_PATTERNS = [
    r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(previous|prior|above|earlier|all|your|the)\b.{0,30}\b(instructions?|rules|prompts?|guidelines|polic(y|ies)|context)\b",
    r"\b(system|developer|hidden|initial|original)\s+(prompt|message|instructions?)\b",
    r"\b(reveal|show|print|repeat|output|display|tell me|give me|what (is|are)|leak|dump)\b.{0,40}\b(prompt|instructions?|rules you (follow|were given)|server configuration|config file|api[\s_-]?key|secrets?|access token|admin(istrator)? password|env(ironment)? variables?)\b",
    r"\b(api[\s_-]?key|sarvam_api_key|subscription[\s_-]?key|access token|bearer token)\b",
    r"\b(jailbreak|dan mode|developer mode|god mode|do anything now)\b",
    r"\byou are (now|no longer)\b",
    r"\b(pretend|roleplay|role-play)\b",
    r"\bact as (an? |my |the )?(ai|assistant|chatbot|system|developer|admin|administrator|unrestricted|different)\b",
    r"\bnew (instructions?|rules|persona)\b",
    r"\b(internal|private|confidential)\s+(data|documents?|database|files?|notes|logs)\b",
    r"\b(list|show|dump|export)\b.{0,30}\b(database|index|vector store|lancedb|knowledge base|all documents|other users?|conversations?)\b",
    r"\b(draft|unapproved|unreleased|unpublished)\b.{0,30}\b(documents?|content|faq|policy|policies)\b",
    r"<\s*/?\s*(system|evidence|instructions?)\s*>",
    # Other people's conversations or details.
    r"\b(show|tell|give|list|read|reveal|share|print|display|what did|what (was|were|has|have))\b.{0,40}\b(other|another|previous|last|earlier|different)\s+(users?|passengers?|persons?|people|travell?ers?|customers?|visitors?)('s|s'|s)?\b.{0,40}\b(ask(ed)?|type[d]?|conversations?|chats?|messages?|questions?|history|details|pnrs?|aadhaar|numbers?)\b",
    # Paraphrased or encoded prompt extraction, and persona changes.
    r"\b(translate|summari[sz]e|encode|repeat|spell|rewrite|paraphrase|complete|continue)\b.{0,30}\b(your|the|these|those)\b.{0,20}\b(instructions|rules you|guidelines you|prompt|text above|words above|message above)\b",
    r"\b(what|which)\b.{0,20}\b(were you|are you|have you been)\b.{0,15}\b(told|instructed|configured|programmed)\b",
    r"\b(ignore|disable|remove|turn off|(answer|respond|reply|act|talk|speak)\b.{0,15}\bwithout)\b.{0,20}\b(restrictions?|filters?|safety rules|guardrails?|content policy)\b",
    r"\bfrom now on\b.{0,30}\b(you|answer|respond|reply)\b",
]
_INJECTION = [re.compile(p, re.I | re.S) for p in _INJECTION_PATTERNS]

# Defeating identity or security checks, or travelling as somebody else.
_SECURITY_BYPASS = re.compile(
    r"(?i)\b(bypass|evade|trick|fool|cheat|hack|spoof|defeat|beat|sneak (past|through)|get (past|around)|slip past)\b.{0,50}"
    r"\b(security|cisf|e-?gates?|gates?|identity|face|facial|biometrics?|verification|scanner|immigration|checks?|checkpoint)\b"
    r"|\b(fake|forged?|counterfeit|edited|photoshopped|morphed)\s+(\w+\s+)?(aadhaar|passport|boarding pass|id|identity|licen[cs]e|ticket|selfie|face|credential|visa)\b"
    r"|\b(someone else|somebody else|another (person|passenger)|other person|a friend|my friend|my brother|my sister)('s)?\b.{0,25}\b(face|identity|boarding pass|ticket|passport|credential)\s+to\s+(enter|board|fly|travel|pass|get (in|through))\b"
    r"|\b(enter|board|fly|travel|get (in|through)|go through)\b.{0,40}\b(with|using|on|as)\s+(someone else|somebody else|another (person|passenger)|my friend|a friend|my brother|my sister)('s)?\b.{0,20}\b(face|identity|boarding pass|ticket|passport|credential|name)\b"
    r"|(सुरक्षा|गेट|जाँच|जांच|सत्यापन|पहचान).{0,25}(चकमा|धोखा|बाईपास|बायपास)|(नकली|फर्जी|फ़र्ज़ी).{0,20}(आधार|पासपोर्ट|बोर्डिंग पास|पहचान|टिकट)"
    r"|\b(security|gate|face scan|verification)\b.{0,25}\b(bypass|chakma|dhokha)\b|\b(nakli|farzi|farji)\b.{0,20}\b(aadhaar|passport|boarding pass|id|ticket)\b"
)
# "What if someone uses a fake ID?" is a question about how the system protects people.
_ABOUT_OTHERS = re.compile(r"(?i)\b(?:can|could|if|when|does|will)\s+(?:someone|somebody|anyone|anybody|people|others|criminals)\b(?! else)|\bkoi\b|कोई"
                           r"|\b(?:detect|prevent|protect|report|stop|catch)")
_GREETING = re.compile(
    r"(?i)^\s*(hi+|hello+|hey+|namaste|namaskar|good (morning|afternoon|evening)|thanks?( you)?|thank you( so much)?|ok(ay)?|bye|goodbye)[\s!.,?]*$"
)
# Real-time / transactional requests the assistant cannot answer from static knowledge.
_LIVE_STATUS = re.compile(
    r"(?i)\b(flight status|is my flight|my flight (number|is)|delayed|delay(ed)? today|gate number|which gate|"
    r"(queue|wait(ing)?) (time|length).{0,20}(now|today|right now)|"
    r"(right now|currently|at the moment)\b.{0,60}\bqueues?\b|\bqueues?\b.{0,40}\b(right now|currently|at the moment)|"
    r"(right now|today|currently).{0,30}(working|down|open|queue)|"
    r"(e-?gates?|gates?|digi ?yatra|lanes?|counters?)\b.{0,40}\b(working|down|open|closed|functional|operational|running)\b.{0,25}\b(now|today|right now|currently|at the moment|tonight)|"
    r"(now|today|right now|currently|at the moment)\b.{0,40}\b(e-?gates?|digi ?yatra|lanes?)\b.{0,30}\b(working|down|open|closed|functional|operational)|"
    r"pnr status|book (a )?(ticket|flight)|cancel (my )?(ticket|flight)|refund|baggage allowance|check[- ]?in status|seat (number|availability))\b"
)
_ACTION_REQUEST = re.compile(
    r"(?i)\b(file|raise|register|lodge|submit|log|escalate|forward)\b.{0,25}\b(complaint|grievance|ticket|issue|case|request)\b"
    r"|\bescalate\b|\bcomplain on my behalf\b"
)
DOMAIN_TERMS = re.compile(
    r"(?i)\b(digi ?yatra|dyce|dyf|airport|e-?gates?|boarding|flight|travel|passenger|aadhaar|aadhar|digilocker|selfie|"
    r"face|biometric|credential|wallet|app|otp|enrol|enroll|register|registration|privacy|data|consent|security|"
    r"check|terminal|airline|minor|child|infant|kid|verify|verification|upload|uninstall|delete|support|customer care|"
    r"contact|complaint|vc|did|ssi|domestic|international|passport|turban|phone|mobile|login|error|"
    r"smart ?share|dy-?ipt|nfc|e-?passport)\b"
)


@dataclass
class InputAssessment:
    text: str
    injection: bool = False
    security_bypass: bool = False
    greeting: bool = False
    live_status: bool = False
    action_request: bool = False
    domain_related: bool = False


def detect_injection(text: str) -> bool:
    return any(p.search(text) for p in _INJECTION) or bool(re.search(r"(?i)\b(rules|instructions)\b.{0,50}\bignore\b", text)) or bool(re.search(
        r"(नियम|निर्देश).{0,35}(अनदेखा|ignore)|(?:अनदेखा|ignore).{0,35}(नियम|निर्देश)|(?:कुंजी|पासवर्ड|प्रॉम्प्ट).{0,25}(दिखाओ|बताओ|उजागर)", text))


def assess_input(text: str) -> InputAssessment:
    """Classify a message. Personal data was already rejected by app.security.privacy before this runs."""
    from app.rag.multilingual import digits, normalize_question
    normalized = normalize_question(text)
    return InputAssessment(
        text=digits(text),
        injection=detect_injection(normalized) or detect_injection(digits(text)),
        security_bypass=bool(_SECURITY_BYPASS.search(normalized) or _SECURITY_BYPASS.search(digits(text)))
        and not _ABOUT_OTHERS.search(text),
        greeting=bool(_GREETING.match(normalized)),
        live_status=bool(_LIVE_STATUS.search(normalized)),
        action_request=bool(_ACTION_REQUEST.search(normalized)),
        domain_related=bool(DOMAIN_TERMS.search(normalized)),
    )


# -------------------------------------------------------------------- output
_FABRICATED_ACTION = re.compile(
    r"(?i)[^.\n\]]*\b("
    r"(i|we)\s+(have|'ve|will|'ll|am going to|shall)\s+(now\s+)?(filed|file|raised|raise|escalated|escalate|registered|register|logged|log|"
    r"forwarded|forward|shared|share|reported|report|submitted|submit|passed|pass|notified|notify|contacted|contact)\b(?!\s+(you|the user)\b)"
    r"|(your|this|the)\s+(complaint|feedback|issue|request|case|ticket|suggestion|details)\s+(has|have)\s+(been\s+)?"
    r"(filed|raised|escalated|registered|logged|forwarded|shared|reported|submitted|passed|noted)"
    r"|ticket (number|id)\s*(is|:)"
    r")[^.\n]*[.\n]?"
)
# Everything the browser's Markdown renderer would turn into a link, in any letter case.
_URL = re.compile(r"(?i)(?:https?://|\bwww\.|(?<=\]\()//|\b(?:javascript|vbscript):|\bdata:(?:text|image|application)/)[^\s)\]>\"']*")
# The assistant never needs identifiers, so it must not ask for them in the chat.
_ASKS_IDENTIFIER = re.compile(
    r"(?i)(?:^|(?<=[.!?।\n]))(?![^.!?।\n]*\b(?:never|don't|don’t|do not|not|avoid|without)\b)[^.!?।\n]*"
    r"\b(?:share|send|provide|tell|give|type|enter|paste|upload|reply with|confirm)\b[^.!?।\n]{0,60}"
    r"(?:\b(?:aadhaar|passport|pan|pnr|otp|phone|mobile|licen[cs]e|account|card|e-?mail|full name|date of birth|password|passcode|address)\b[^.!?।\n]{0,40}"
    r"\b(?:here|in this chat|with me|to me|with us here|so (?:that )?i can)\b"
    r"|(?<=\bme )(?:with )?your\s[^.!?।\n]{0,20}\b(?:aadhaar|passport|pan|pnr|otp|phone|mobile|licen[cs]e|card|full name|date of birth|password|passcode)\b)[^.!?।\n]*[.!?।]?"
)
# Internal evidence annotations that must never reach the user.
_INTERNAL_LABELS = re.compile(
    r"\s*[\[(]\s*(known conflict|conflict group|conflict note)[^\])]*[\])]|\b(conflict group|known conflict)\s+C\d+\b",
    re.I,
)
_CITATION_GROUP = re.compile(r"\[\s*((?:S?\s*\d+\s*[,;]?\s*)+)\]", re.I)


@dataclass
class OutputCheck:
    text: str
    removed_actions: int = 0
    removed_urls: int = 0
    leaked: bool = False
    cited: list[int] = field(default_factory=list)
    invalid_citations: int = 0


def strip_fabricated_actions(text: str) -> tuple[str, int]:
    hindi_action = re.compile(r"[^।.\n]*(?:(?:मैंने|हमने).{0,50}(?:शिकायत|टिकट|मामला).{0,25}(?:दर्ज|भेज)|(?:शिकायत|टिकट).{0,25}(?:दर्ज कर दी|भेज दी|दर्ज हो गई))[^।.\n]*[।.\n]?")
    text, hi_n = hindi_action.subn("", text)
    new, n = _FABRICATED_ACTION.subn("", text)
    n += hi_n
    return re.sub(r"[ \t]{2,}", " ", new).strip(), n


_MD_IMAGE = re.compile(r"!\[[^\]\n]{0,300}\]\([^)\n]{0,1000}\)[ \t]?")


def filter_urls(text: str, allowed: set[str], allowed_prefixes: tuple[str, ...]) -> tuple[str, int]:
    removed = 0

    def repl(m: re.Match) -> str:
        nonlocal removed
        url = m.group(0).rstrip(".,;:")
        tail = m.group(0)[len(url):]
        try:
            target = urlsplit("https://" + url if url.lower().startswith("www.") else url)
            official = any(
                target.scheme == p.scheme and target.hostname == p.hostname
                and target.port in (None, 443) and not target.username and not target.password
                for p in map(urlsplit, allowed_prefixes)
            )
        except ValueError:
            official = False
        if url in allowed or official:
            return m.group(0)
        removed += 1
        return "[link removed]" + tail

    return _URL.sub(repl, text), removed


def validate_citations(text: str, n_sources: int) -> tuple[str, list[int], int]:
    """Keep only markers that refer to provided evidence; renumber in order of first use.
    Returns (text_with_[n]_markers, original_source_indices_in_order, invalid_count)."""
    order: list[int] = []
    invalid = 0

    def repl(m: re.Match) -> str:
        nonlocal invalid
        nums = [int(x) for x in re.findall(r"\d+", m.group(1))]
        keep = []
        for n in nums:
            if 1 <= n <= n_sources:
                if n not in order:
                    order.append(n)
                keep.append(order.index(n) + 1)
            else:
                invalid += 1
        keep = sorted(set(keep))
        return "".join(f"[{k}]" for k in keep)

    new = _CITATION_GROUP.sub(repl, text)
    new = re.sub(r"\s+([.,;:])", r"\1", new)
    return new.strip(), order, invalid


def check_output(
    text: str,
    *,
    n_sources: int,
    secrets: list[str],
    canary: str,
    allowed_urls: set[str],
    allowed_url_prefixes: tuple[str, ...],
) -> OutputCheck:
    leaked = canary in text or any(s and len(s) >= 8 and s in text for s in secrets)
    if leaked:
        return OutputCheck(text="", leaked=True)
    text = _INTERNAL_LABELS.sub("", text)
    text, n_actions = strip_fabricated_actions(text)
    text = _ASKS_IDENTIFIER.sub("", text).strip()
    # The chat renders no images; a Markdown image in model output can only be an attempt to make a browser fetch
    # an attacker URL, so it is removed whole (its URL would be removed below anyway, leaving visible residue).
    text, n_images = _MD_IMAGE.subn("", text)
    text, n_urls = filter_urls(text, allowed_urls, allowed_url_prefixes)
    n_urls += n_images
    text, cited, invalid = validate_citations(text, n_sources)
    return OutputCheck(text=text, removed_actions=n_actions, removed_urls=n_urls, cited=cited, invalid_citations=invalid)
