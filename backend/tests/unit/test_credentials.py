"""Accepted credentials: domestic journeys (Aadhaar or Driving Licence) versus the international trial
(an Indian ePassport credential only), in three languages and for all three providers.

The domestic rule was confirmed by the project owner on 2026-12-01 (see ``app.rag.credentials``).
"""

from __future__ import annotations

import json
import re
from datetime import date

import httpx
import pytest

from app.clients.anthropic import AnthropicChatClient
from app.clients.novita import NovitaChatClient
from app.rag import clock
from app.rag.credentials import classify, follow_up, violates_policy
from tests.conftest import HAS_RAW, FakeSarvam

PROVIDERS = ("sarvam", "anthropic", "novita")
# The twelve questions of the policy confirmation: expected rule(s), then English, Hindi and Hinglish wording.
QUESTIONS = [
    ("both", "Is Aadhaar mandatory for Digi Yatra?", "क्या डिजी यात्रा के लिए आधार अनिवार्य है?",
     "Digi Yatra ke liye Aadhaar mandatory hai kya?"),
    ("both", "Can I register without Aadhaar?", "क्या मैं आधार के बिना पंजीकरण कर सकता हूँ?",
     "Kya main bina Aadhaar ke register kar sakta hoon?"),
    ("both", "Can I use my Driving Licence for Digi Yatra?", "क्या मैं डिजी यात्रा के लिए ड्राइविंग लाइसेंस इस्तेमाल कर सकता हूँ?",
     "Kya main Digi Yatra ke liye driving licence use kar sakta hoon?"),
    ("domestic", "Which credentials are accepted for domestic travel?", "घरेलू यात्रा के लिए कौन से क्रेडेंशियल मान्य हैं?",
     "Domestic travel ke liye kaunse credentials accept hote hain?"),
    ("international", "Can I use my Driving Licence for international travel?",
     "क्या मैं अंतरराष्ट्रीय यात्रा के लिए ड्राइविंग लाइसेंस इस्तेमाल कर सकता हूँ?",
     "Kya international travel ke liye driving licence use kar sakte hain?"),
    ("international", "Can I use Aadhaar for the international passenger trial?",
     "क्या मैं अंतरराष्ट्रीय ट्रायल के लिए आधार इस्तेमाल कर सकता हूँ?",
     "International passenger trial ke liye Aadhaar use kar sakte hain kya?"),
    ("epassport_domestic", "Can I use my ePassport credential for domestic travel?",
     "क्या मैं घरेलू यात्रा के लिए ई-पासपोर्ट क्रेडेंशियल इस्तेमाल कर सकता हूँ?",
     "Kya ePassport credential domestic travel ke liye use kar sakte hain?"),
    ("no_epassport", "What if I don't have an ePassport?", "अगर मेरे पास ई-पासपोर्ट नहीं है तो क्या होगा?",
     "Agar mere paas ePassport nahi hai to kya hoga?"),
    ("both", "I don't have Aadhaar. Can I use Digi Yatra?", "मेरे पास आधार नहीं है, क्या मैं डिजी यात्रा इस्तेमाल कर सकता हूँ?",
     "Mere paas Aadhaar nahi hai, kya main Digi Yatra use kar sakta hoon?"),
    ("both", "Can I register for Digi Yatra with a driving licence?", "क्या ड्राइविंग लाइसेंस से डिजी यात्रा में पंजीकरण हो सकता है?",
     "Driving licence se Digi Yatra registration ho sakta hai?"),
    ("international", "Can we use Digi Yatra with a driving licence on an international flight?",
     "क्या ड्राइविंग लाइसेंस से अंतरराष्ट्रीय उड़ान के लिए डिजी यात्रा इस्तेमाल कर सकते हैं?",
     "Kya driving licence se international flight ke liye Digi Yatra use kar sakte hain?"),
    ("both", "Can Digi Yatra be used without Aadhaar?", "क्या आधार के बिना डिजी यात्रा का उपयोग कर सकते हैं?",
     "Kya Aadhaar ke bina Digi Yatra ka use kar sakte hain?"),
]
CASES = [(kind, lang, q) for kind, *texts in QUESTIONS for lang, q in zip(("en", "hi", "hinglish"), texts, strict=True)]
OUTDATED = re.compile(r"aadhaar is (?:mandatory|required|the only)|future updates?|only aadhaar|आधार अनिवार्य है|केवल आधार", re.I)

needs_corpus = pytest.mark.skipif(not HAS_RAW, reason="private primary document not present")


@pytest.fixture(autouse=True)
def trial_day(monkeypatch):
    monkeypatch.setattr(clock, "india_today", lambda: date(2026, 12, 1))


@pytest.fixture
def providers(app_factory):
    """All three real adapters, each answering with ``reply``; records every model call."""
    def build(reply="INSUFFICIENT_EVIDENCE"):
        calls: list[str] = []

        def openai(name, model):
            def handler(request):
                calls.append(name)
                return httpx.Response(200, json={"id": "x", "object": "chat.completion", "model": model, "usage": {}, "choices": [
                    {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": reply}}]})
            return httpx.MockTransport(handler)

        def anthropic(request):
            calls.append("anthropic")
            return httpx.Response(200, json={"model": "claude-haiku-5-5", "stop_reason": "end_turn", "usage": {},
                                             "content": [{"type": "text", "text": reply}]})

        fake = FakeSarvam(lambda body: calls.append("sarvam") or FakeSarvam.ok(reply))
        client = app_factory(fake, rate_limit_requests=1000)
        client.app.state.providers["anthropic"] = AnthropicChatClient("x", transport=httpx.MockTransport(anthropic))
        client.app.state.providers["novita"] = NovitaChatClient("x", transport=openai("novita", "qwen/qwen3.8-flash"))
        for name in ("anthropic_rate_limiter", "novita_rate_limiter"):
            setattr(client.app.state, name, client.app.state.rate_limiter)
        return client, calls
    return build


def ask(client, question, provider, lang="en", cid=None):
    r = client.post("/api/v1/chat", json={"message": question, "provider": provider, "locale": "hi" if lang == "hi" else "en",
                                          "conversation_id": cid or f"cred-{abs(hash((question, provider)))}"})
    assert r.status_code == 200, r.text
    return r.json()


def states_domestic(text):
    return bool(re.search(r"domestic journeys: Aadhaar and Driving Licence|घरेलू यात्रा के लिए समर्थित क्रेडेंशियल: आधार और ड्राइविंग लाइसेंस", text))


def states_trial_rule(text):
    return bool(re.search(r"Aadhaar and Driving Licence credentials (?:can't replace it|were not used)|"
                          r"आधार (?:या|और) ड्राइविंग लाइसेंस क्रेडेंशियल (?:इसकी जगह नहीं ले सकते|इस्तेमाल नहीं होते थे)", text))


# ------------------------------------------------------------------------- the twelve policy questions
@needs_corpus
@pytest.mark.parametrize("provider", PROVIDERS)
@pytest.mark.parametrize(("kind", "lang", "question"), CASES, ids=[f"{i // 3 + 1}-{c[1]}" for i, c in enumerate(CASES)])
def test_policy_questions_for_every_language_and_provider(providers, kind, lang, question, provider):
    client, calls = providers("Aadhaar is mandatory. [S1]")  # a wrong model answer must never matter
    body = ask(client, question, provider, lang)
    text = body["answer"]
    assert body["status"] == "answered" and body["provider"] == provider and not calls
    assert not OUTDATED.search(text)
    assert {s["source_file"] for s in body["sources"]} == {"intl-trial-faq"}
    assert all(f"[{i}]" in text for i in range(1, len(body["sources"]) + 1))
    assert states_domestic(text) == (kind in ("both", "domestic", "epassport_domestic"))
    assert states_trial_rule(text) == (kind in ("both", "international", "no_epassport"))
    if kind in ("both", "international", "no_epassport"):  # all other conditions still apply
        assert re.search(r"chip-enabled Indian ePassport|चिप वाला भारतीय ई-पासपोर्ट", text)
        assert re.search(r"31 December 2026|31 दिसंबर 2026", text)
        assert re.search(r"physical passport|भौतिक पासपोर्ट", text)
        assert re.search(r"passenger, airline, route and airport|यात्री, एयरलाइन, रूट और हवाई अड्डे", text)
        assert re.search(r"airline, security and immigration|एयरलाइन, सुरक्षा व इमिग्रेशन", text)
    if kind == "epassport_domestic":
        assert re.search(r"^No\. During the trial|^नहीं। ट्रायल", text)


@needs_corpus
@pytest.mark.parametrize(("kind", "lang", "question"), CASES, ids=[f"{i // 3 + 1}-{c[1]}" for i, c in enumerate(CASES)])
def test_after_the_trial_the_domestic_rule_stays_and_the_trial_is_never_current(providers, monkeypatch, kind, lang, question):
    monkeypatch.setattr(clock, "india_today", lambda: date(2027, 1, 1))
    client, _ = providers()
    text = ask(client, question, "sarvam", lang)["answer"]
    assert states_domestic(text) == (kind in ("both", "domestic", "epassport_domestic"))
    if kind != "domestic":
        assert re.search(r"trial ended|समाप्त", text)
    assert not re.search(r"The trial runs|trial needs|ज़रूरी है \[|तक है।", text)


@needs_corpus
@pytest.mark.parametrize("question", [
    "Will a learner's licence work for domestic Digi Yatra?", "Can I use an expired driving licence for Digi Yatra?",
    "Kya digital driving licence domestic me chalega?"])
def test_licence_formats_are_never_invented(providers, question):
    text = ask(providers()[0], question, "novita")["answer"]
    assert states_domestic(text) and "don't have verified information about which types or formats" in text
    assert not re.search(r"^Yes|Yes, Driving", text)


@needs_corpus
def test_other_ids_are_not_confirmed(providers):
    text = ask(providers()[0], "Can I use my PAN card for Digi Yatra?", "anthropic")["answer"]
    assert "don't have verified information that this ID is accepted" in text and states_domestic(text)


# ------------------------------------------------------------------------ follow-ups and children
@needs_corpus
def test_follow_ups_keep_the_credential_and_change_only_the_journey(providers):
    client, _ = providers()
    first = ask(client, "Can I use my driving licence for Digi Yatra?", "sarvam", cid="cred-follow-1")["answer"]
    assert states_domestic(first)
    second = ask(client, "And for international travel?", "sarvam", cid="cred-follow-1")["answer"]
    assert second.startswith("No, not for the international trial") and not states_domestic(second)


@needs_corpus
def test_questions_about_children_never_get_the_adult_rule(providers):
    client, calls = providers()
    ask(client, "How do I add my child to my account?", "sarvam", cid="cred-child-1")
    before = len(calls)
    text = ask(client, "What if they don't have Aadhaar?", "sarvam", cid="cred-child-1")["answer"]
    assert not states_domestic(text) and len(calls) > before
    for q in ("Does my child need Aadhaar?", "क्या मेरे बच्चे के लिए आधार ज़रूरी है?", "mere 4 saal ke bete ke liye licence chalega?"):
        assert classify(q) is None
    assert follow_up("What if they don't have Aadhaar?", "How do I add my child?") is None


@needs_corpus
def test_multi_part_question_covers_both_rules_separately(providers):
    client, calls = providers()
    text = ask(client, "Can I register with my driving licence for domestic flights, and what do I need for the international trial "
                       "if I only have Aadhaar?", "sarvam")["answer"]
    if not calls:
        assert states_domestic(text) and states_trial_rule(text)


# -------------------------------------------------------------------- evidence and legacy claims
@needs_corpus
def test_outdated_claims_are_unreachable_and_the_rest_of_their_documents_is_kept(retriever):
    for q in ("Is Aadhaar mandatory for registration?", "Can I register without an Aadhaar card?", "Will other IDs be supported later?",
              "आधार के बिना पंजीकरण", "kya licence future me aayega"):
        for hit in [*retriever.search(q, 10), *retriever.retry_search(q, 10)]:
            assert not re.search(r"Aadhaar is mandatory for verification|include other ID options", hit.text)
    files = {h.source_file for q in ("How do I register with Aadhaar?", "My name on Aadhaar does not match my boarding pass",
                                     "How do I add my child?") for h in retriever.search(q, 6)}
    assert "support_02_registration_profile.md" in files  # only the outdated claim is replaced


@needs_corpus
def test_the_lasting_domestic_rule_is_verbatim_and_separate_from_the_trial_record(retriever, monkeypatch):
    rule = retriever.domestic_credentials()
    parent = retriever.primary.domestic_rule
    assert rule.text in parent["text"] and rule.text != parent["text"]
    assert rule.extra["expires_on"] is None and parent["expires_on"] == "2026-12-31"
    assert retriever.lookup(rule.chunk_id)["chunk_id"] == parent["chunk_id"]
    monkeypatch.setattr(clock, "india_today", lambda: date(2027, 6, 1))
    assert retriever.domestic_credentials().text == rule.text


# -------------------------------------------------------------------------- answer validation
@pytest.mark.parametrize(("sentence", "wrong"), [
    ("Aadhaar is mandatory for registration.", True), ("You can only register with Aadhaar.", True),
    ("You cannot use Digi Yatra without Aadhaar.", True), ("Driving licences will be supported in future updates.", True),
    ("You can use your driving licence for the international trial.", True),
    ("Your ePassport credential can be used on domestic flights.", True), ("आधार अनिवार्य है।", True),
    ("अंतरराष्ट्रीय ट्रायल के लिए ड्राइविंग लाइसेंस मान्य है।", True),
    ("Aadhaar and Driving Licence are supported for domestic journeys.", False),
    ("Aadhaar is not mandatory because Driving Licence is also accepted.", False), ("आधार अनिवार्य नहीं है।", False),
    ("Aadhaar credentials cannot be used for the international trial.", False),
    ("Aadhaar verification is also required for minors.", False), ("The name must exactly match your Aadhaar.", False),
    ("Link Aadhaar through DigiLocker or register directly with Aadhaar.", False),
    ("For domestic journeys use Aadhaar; the international trial needs an ePassport credential.", False),
])
def test_wrong_credential_statements_are_recognised(sentence, wrong):
    assert violates_policy(sentence) is wrong


@needs_corpus
@pytest.mark.parametrize("provider", PROVIDERS)
def test_wrong_model_statements_are_removed_for_every_provider(providers, provider):
    client, calls = providers("Aadhaar is mandatory for registration. [S1]")
    body = ask(client, "How do I register using Aadhaar?", provider)
    assert set(calls) == {provider}
    assert not OUTDATED.search(body["answer"])


def test_flight_and_procedure_questions_are_left_to_their_own_rules():
    for q in ("Is 6E 9001 from Mumbai to Singapore on the list?", "Which airlines are eligible with an ePassport?",
              "How do I create my ePassport VC?", "Where is my ePassport credential stored?", "My passport NFC is not working",
              "Do I need to carry my physical passport?", "Are tourists with a foreign passport allowed in?"):
        assert classify(q) is None, q
    for q in ("How do I register with Aadhaar?", "Aadhaar se register kaise kare?", "My name on Aadhaar does not match my ticket",
              "Sorry, not Aadhaar, I meant DigiLocker", "Why is Aadhaar OTP not coming during registration?"):
        found = classify(q)
        assert found is None or not found.pure, q


@pytest.mark.parametrize("question,kind,subject", [
    ("On a Patna to Raipur trip, which is allowed: Aadhaar, or something else too?", "domestic", "aadhaar"),
    ("Raipur jaate waqt Patna se licence chalega kya?", "domestic", "licence"),
    ("क्या सूरत से जयपुर के लिए लाइसेंस चलेगा?", "domestic", "licence"),
    ("Can I use Aadhaar from Delhi to Singapore in the trial?", "international", "aadhaar"),
    ("Can I show a passport instead of Aadhaar on a flight from Surat to Jaipur?", "domestic", "epassport"),
    ("I have never applied for Aadhaar. Is Digi Yatra possible on domestic trips?", "domestic", "aadhaar"),
    ("आधार जरुरी है क्या?", "both", "aadhaar")])
def test_cities_show_the_kind_of_journey(question, kind, subject):
    found = classify(question)
    assert found and (found.kind, found.subject, found.pure) == (kind, subject, True)


def test_a_named_flight_or_airline_never_gets_only_a_credential_reply():
    for q in ("Is IndiGo 6E 9001 from Mumbai to Singapore eligible if I use Aadhaar?", "Can I use a driving licence on Air India to Dubai?"):
        found = classify(q)
        assert found is None or not found.pure, q
    assert follow_up("And on IndiGo to Dubai?", "Can I use Aadhaar?") is None


@pytest.mark.parametrize("earlier,later,kind,subject", [
    ("Can I use Aadhaar for the trial to Singapore?", "And from Surat to Jaipur?", "domestic", "aadhaar"),
    ("Kya trial me licence chalega?", "aur Surat se Jaipur jaana ho to?", "domestic", "licence"),
    ("क्या सूरत से जयपुर के लिए लाइसेंस चलेगा?", "और दिल्ली से सिंगापुर जाना हो तो?", "international", "licence")])
def test_follow_ups_keep_the_credential_for_a_new_journey(earlier, later, kind, subject):
    found = follow_up(later, earlier)
    assert found and (found.kind, found.subject) == (kind, subject)
    assert follow_up("What if she flies from Surat to Jaipur?", earlier) is None  # may be a child


@needs_corpus
def test_every_statement_without_an_epassport_is_cited(providers):
    body = ask(providers()[0], "What if I don't have an ePassport?", "sarvam")
    first = body["answer"].split("\n\n")[0]
    assert "regular process" in first and re.search(r"\[\d\]", first)


def test_cases_are_complete():
    assert len(QUESTIONS) == 12 and len(CASES) == 36 and json.dumps(QUESTIONS)
