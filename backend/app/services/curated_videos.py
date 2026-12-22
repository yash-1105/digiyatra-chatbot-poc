"""Manually reviewed public instructional links. Review and disable obsolete entries here."""
import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.rag.query import normalize_query, query_intent
from app.security.guardrails import assess_input

VERIFIED_ON = "2026-12-02"


@dataclass(frozen=True)
class Video:
    id: str
    url: str
    label: str
    hindi_label: str
    intents: tuple[str, ...] = ()
    phrases: tuple[str, ...] = ()  # English, Hindi and Hinglish
    scope: str = "domestic"
    credential: str | None = None
    verified_on: str = VERIFIED_ON
    enabled: bool = True


# Specific topics precede general app setup. Labels are editorial, never imported video titles.
VIDEOS = (
    Video("dependents", "https://www.youtube.com/watch?v=j2lw7LljME0", "Add a child or dependent", "बच्चे या आश्रित को जोड़ें",
          ("dependent_add",), ("add a minor", "बच्चे को जोड़ें", "baccha add")),
    Video("credential-delete", "https://www.youtube.com/watch?v=apjRDn3pkZ4", "Remove an identity credential", "पहचान क्रेडेंशियल हटाएँ",
          phrases=("delete credential", "remove identity", "पहचान कैसे हटाएँ", "credential kaise delete")),
    Video("smart-share", "https://www.youtube.com/watch?v=jdb1Ph-QH9g", "Share a boarding pass with Smart Share", "स्मार्ट शेयर से बोर्डिंग पास साझा करें",
          ("boarding_upload",), ("smart share", "add boarding pass", "बोर्डिंग पास कैसे जोड़ें", "boarding pass kaise add")),
    Video("selfie", "https://www.youtube.com/watch?v=ffb4ZnbMdt4", "Tips for taking your app selfie", "ऐप में सेल्फी लेने के सुझाव",
          ("selfie_problem",), ("selfie tips", "सेल्फी कैसे लें", "selfie kaise le")),
    Video("privacy", "https://www.youtube.com/watch?v=Wlc6iqgwQDU", "Digi Yatra data privacy overview", "डिजी यात्रा में डेटा गोपनीयता",
          phrases=("data safety", "privacy", "डेटा गोपनीयता", "data kaise safe"), scope="general"),
    Video("aadhaar", "https://www.youtube.com/watch?v=y6xTGrpfAGs", "Set up Digi Yatra with Aadhaar", "आधार से डिजी यात्रा पंजीकरण",
          phrases=("aadhaar enrolment", "आधार से पंजीकरण", "aadhaar se registration"), credential="aadhaar"),
    Video("digilocker", "https://www.youtube.com/watch?v=7z7iLNSkFg4", "Set up Digi Yatra with DigiLocker", "डिजीलॉकर से डिजी यात्रा पंजीकरण",
          phrases=("digilocker enrolment", "डिजीलॉकर से पंजीकरण", "digilocker se registration"), credential="digilocker"),
    Video("registration", "https://www.youtube.com/watch?v=-nlJBCwg0nM", "Get started with the Digi Yatra app", "डिजी यात्रा ऐप इस्तेमाल करना शुरू करें",
          ("app_download", "registration"), ("get started", "general registration", "use the digi yatra app",
                                               "पंजीकरण कैसे करें", "registration kaise karu", "app kaise use")),
)

# No domestic tutorial for a trial, a gate incident, an unsupported credential or account closure.
_EXCLUDED = re.compile(
    r"\b(?:international|foreign|overseas|abroad|transit|trial|dy-?ipt|e[ -]?passport|immigration|nfc|driving licen[cs]e|"
    r"e[ -]?gate|(?:boarding|entry|airport) gate|otp problem|live status)\b|ई[- ]?gate|ई-गेट|ड्राइविंग लाइसेंस"
)
_DELETE = re.compile(r"\b(?:delete|remove|erase|close)\b")
_CREDENTIAL = re.compile(r"\b(?:credential\w*|identity)\b")
_CONTEXTUAL = re.compile(
    r"(?:(?:can|could|would) you )?(?:please )?(?:show|send|share)(?: me)? (?:a |the |an )?(?:video|tutorial)"
    r"(?: (?:for|about|on) (?:that|this|it))?|(?:is there )?(?:a |the )?video(?: for (?:that|this|it))?|"
    r"(?:क्या )?(?:इसका |इसके लिए )?(?:वीडियो|विडियो)(?: है| show| दिखाओ)?|"
    r"(?:iska |iske liye )?video (?:dikhao|dikha do|show)|(?:is there |क्या )?(?:any|koi|कोई) (?:video|वीडियो)(?: hai| है)?(?: kya)?"
)
_SEARCH_TERMS = {v.id: tuple(normalize_query(p) for p in v.phrases) for v in VIDEOS}


def contextual_request(question: str) -> bool:
    return bool(_CONTEXTUAL.fullmatch(normalize_query(question).strip(" ?।.!")))


def recommend(question: str, earlier: Sequence[str] = ()) -> Video | None:
    """`earlier`: the passenger's own previous questions, newest first. "Can you show me a video?" names no
    subject, so the newest one with a tutorial decides. A question without one (e.g. "What if I don't have
    Aadhaar?") is skipped, but an unrelated or excluded topic ends the search: an older subject would be wrong."""
    if not earlier or not contextual_request(question):
        return _match(normalize_query(question))
    for prior in earlier:
        q = normalize_query(prior)
        if not assess_input(prior).domain_related or _EXCLUDED.search(q):
            return None
        if video := _match(q):
            return video
    return None


def _match(q: str) -> Video | None:
    if _EXCLUDED.search(q) or (_DELETE.search(q) and re.search(r"\b(?:account|profile)\b|खाता", q)):
        return None
    intent = query_intent(q)
    onboarding = intent in {"registration", "app_download"} or bool(re.search(r"enrol|register|registration|tutorial|video|वीडियो", q))
    for video in VIDEOS:
        if not video.enabled:
            continue
        if video.credential:
            if onboarding and re.search(rf"\b{video.credential}\b", q) and not re.search(
                    r"\b(?:without|instead|only|mandatory|required|do not|no|nahi|nahin)\b|नहीं", q):
                return video
        elif (intent in video.intents or any(p in q for p in _SEARCH_TERMS[video.id])
              or (video.id == "credential-delete" and _DELETE.search(q) and _CREDENTIAL.search(q))):
            return video
    return None
