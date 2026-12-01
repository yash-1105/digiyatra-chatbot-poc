"""The REAL primary document, read from the private local files. Skipped when they are absent.

Questions, expected passages and route rows are loaded at run time from git-ignored files, so this
module contains none of the document's text.
"""

from __future__ import annotations

import hashlib
import json
import re

import pytest

from app.config import PROJECT_DIR
from app.rag import clock
from app.rag.routes import AIRLINES, AIRPORTS
from app.rag.tiers import analyse
from ingestion.corpus import load_corpus
from tests.conftest import DEPLOY, HAS_RAW, MANIFEST, RAW

AIRPORT_ENTRY = re.compile(r"(?m)^\d+\.\s*\([A-Z]{3}\)")
CASES_FILE = PROJECT_DIR / "knowledge" / "evaluation" / "primary_faq_cases.json"
SOURCE_ID = "intl-trial-faq"
SOURCE_SHA256 = "100dae9d144e8b62fd44dfb91f328356e0c31f55f1de66bc943a7ed0e1f714ab"
LEGACY_SHA256 = "adff17c041920d01952e6ef56be0bfe9c18ddd3d79eb1a4aee3e5145c7b0e5e1"  # the original 119 chunks

pytestmark = pytest.mark.skipif(not (HAS_RAW and CASES_FILE.exists()), reason="private primary document not present")
CASES = json.loads(CASES_FILE.read_text()) if CASES_FILE.exists() else {"faqs": [], "overview": [], "critical": [], "negative": []}


@pytest.fixture(autouse=True)
def trial_day(monkeypatch):
    from datetime import date

    monkeypatch.setattr(clock, "india_today", lambda: date(2026, 12, 1))


def evidence(retriever, question, previous=None):
    plan = retriever.plan(question, [previous] if previous else [], follow_up=bool(previous))
    return plan, retriever.complete(plan, {}, 5)


def ids(hits):
    return {h.extra.get("record_id") for h in hits}


@pytest.mark.parametrize(("question", "previous", "mode"), [
    ("अंतरराष्ट्रीय ट्रायल में ई-गेट पर मुझे क्या करना होगा?", None, "steps"),
    ("What should I do if the e-gate does not recognise my face during the international trial?", None, "failure"),
    ("International trial mein e-gate kaise use karun?", None, "steps"),
    ("ट्रायल में ई-गेट मेरा चेहरा पहचान नहीं रहा, क्या करूँ?", None, "failure"),
    ("What if it fails?", "How do I use an e-gate for the international trial?", "failure"),
    ("E-gate steps?", "Can I use the international trial?", "steps"),
    ("Domestic e-gate kaise use karun?", "Can I use the international trial?", ""),
    ("Who is eligible to use an e-gate in the international trial?", None, ""),
    ("My selfie failed during ePassport registration for the trial. What now?", None, ""),
])
def test_trial_gate_questions_use_only_the_applicable_procedure(retriever, question, previous, mode):
    from app.rag.tiers import record_tags

    plan, hits = evidence(retriever, question, previous)
    assert [f.airport_procedure for f in plan.facets] == [mode]
    procedure = {c["record_id"] for c in retriever.primary.records if "tag:process" in record_tags(c)}
    if mode:
        assert len(hits) == 1 and hits[0].tier == 1 and ids(hits) <= procedure
    elif "Domestic" in question or "selfie" in question:
        assert not (ids(hits) & procedure)


def test_failed_trial_gate_preserves_primary_evidence_on_retry(app_factory, monkeypatch):
    from datetime import date

    from app.services.prompts import INSUFFICIENT
    from tests.conftest import FakeSarvam

    fake = FakeSarvam(lambda _: FakeSarvam.ok(INSUFFICIENT))
    question = "What if the e-gate fails to recognise my face during the international trial?"
    with app_factory(fake) as client:
        data = {"message": question, "locale": "en", "conversation_id": "gate-failure"}
        assert client.post("/api/v1/chat", json=data).json()["status"] == "insufficient_evidence"
        assert len(fake.requests) == 1
        turn = fake.requests[0]["messages"][-1]["content"]
        assert FakeSarvam.evidence_files(fake.requests[0]) == [SOURCE_ID]
        assert "manual-process fallback" in turn
        monkeypatch.setattr(clock, "india_today", lambda: date(2027, 1, 1))
        assert client.post("/api/v1/chat", json=data).json()["status"] == "insufficient_evidence"
        assert len(fake.requests) == 1


def test_trial_gate_grounding_retains_hindi_entry_step_without_inline_marker(retriever):
    from app.security.grounding import ground_answer

    _, hits = evidence(retriever, "अंतरराष्ट्रीय ट्रायल में ई-गेट पर क्या करें?")
    answer = ("अंतरराष्ट्रीय ट्रायल के दौरान टर्मिनल एंट्री पर सक्षम डिजी यात्रा लेन का उपयोग करें। "
              "सुरक्षा और इमिग्रेशन प्रक्रियाओं को पूरा करें [1]।")
    grounded = ground_answer(answer, {1: 0}, [hits[0].text], verified_current=frozenset({0}))
    assert grounded.dropped == 0 and "टर्मिनल एंट्री" in grounded.text


# ------------------------------------------------------------------------------------- integrity
def test_source_hash_classification_and_pending_approval():
    entry = json.loads(MANIFEST.read_text())["files"]
    name = next(n for n, e in entry.items() if e.get("primary", {}).get("source_id") == SOURCE_ID)
    assert hashlib.sha256((RAW / name).read_bytes()).hexdigest() == SOURCE_SHA256 == entry[name]["primary"]["source_sha256"]
    approval = entry[name]["primary"]["approval"]
    # No approval may exist without a named person, and none is claimed while it is pending.
    assert (entry[name]["status"] == "approved") == bool(approval["approved_by"])
    assert entry["FAQ_DY-IPT_Draft_26102026 1.docx"]["status"] == "draft"


def test_corpus_keeps_every_legacy_chunk_byte_for_byte():
    lines = (DEPLOY / "chunks.jsonl").read_text().splitlines(keepends=True)
    legacy = [x for x in lines if "source_tier" not in json.loads(x)]
    assert hashlib.sha256("".join(legacy).encode()).hexdigest() == LEGACY_SHA256
    chunks, meta = load_corpus(DEPLOY)
    assert len(legacy) == 119 and meta["chunks_by_tier"] == {"1": 57, "3": 119}
    assert meta["chunk_count"] == len(chunks) == 176 and meta["document_count"] == 27
    primary = [c for c in chunks if c.get("source_tier") == 1]
    kinds = {k: sum(c["record_type"] == k for c in primary) for k in ("faq", "section", "route_row")}
    assert kinds == {"faq": 37, "section": 5, "route_row": 15}
    assert not any("content.ts" in c["text"] for c in primary)
    assert "FAQ_DY-IPT_Draft_26102026 1.docx" in meta["excluded_documents"]


def test_every_source_heading_answer_and_row_is_preserved():
    raw = next(p for p in RAW.glob("*.md") if hashlib.sha256(p.read_bytes()).hexdigest() == SOURCE_SHA256).read_text()
    chunks = [c for c in load_corpus(DEPLOY)[0] if c.get("source_tier") == 1]
    headings = [x[4:] for x in raw.splitlines() if x.startswith("### ") and x.endswith("?")]
    assert [c["question"] for c in chunks if c["question"]] == headings and len(headings) == 37
    joined = "\n".join(c["text"] for c in chunks)
    for line in raw.splitlines():
        if line.startswith(("|", "- ", "1. ", "2. ")) and "](" not in line:
            assert line in joined
    rows = [c["text"] for c in chunks if c["record_type"] == "route_row"]
    assert all(f"| {row} |" in raw for row in rows) and len(set(rows)) == 15


# -------------------------------------------------------------------------------- all 37 questions
VARIANTS = [(c, v) for c in CASES["faqs"] for v in ("original", "paraphrase", "hi", "hinglish")]


@pytest.mark.parametrize("case,variant", VARIANTS, ids=[f"{c['record'][-3:]}-{v}" for c, v in VARIANTS])
def test_every_faq_is_retrieved_in_every_wording(retriever, case, variant):
    question = retriever.primary.by_record[case["record"]]["question"] if variant == "original" else case[variant]
    _, hits = evidence(retriever, question)
    assert case["record"] in ids(hits) and hits[0].tier == 1
    # Named trial questions need nothing but the primary document.
    if all(f.scope == "trial" for f in analyse(question)):
        assert {h.tier for h in hits} == {1}
        # A covered question gets nothing extra. An uncertain one may get more, up to the limit.
        covered = all(f.status == "covered" for f in retriever.plan(question).facets)
        assert len(hits) <= (2 * len(analyse(question)) + 1 if covered else 5)


FOLLOW_UPS = [c for c in CASES["faqs"] if "follow_up" in c]


@pytest.mark.parametrize("case", FOLLOW_UPS, ids=[c["record"][-3:] for c in FOLLOW_UPS])
def test_follow_up_questions(retriever, case):
    f = case["follow_up"]
    _, hits = evidence(retriever, f["question"], f["previous"])
    assert case["record"] in ids(hits) and hits[0].tier == 1


@pytest.mark.parametrize("case", CASES["overview"], ids=lambda c: c["question"][:40])
def test_overview_guides_and_route_table(retriever, case):
    _, hits = evidence(retriever, case["question"])
    assert ids(hits) & set(case["any"]) and hits[0].tier == 1
    for group in case.get("must", []):
        assert any(x in " ".join(h.text for h in hits) for x in group.split("|"))


@pytest.mark.parametrize("case", CASES["critical"], ids=lambda c: c["question"][:50])
def test_critical_facts_have_their_exact_evidence(retriever, case):
    _, hits = evidence(retriever, case["question"])
    assert hits[0].tier == 1
    text = "\n".join(h.text for h in hits if h.tier == 1)
    for group in case["evidence"]:
        assert any(x in text for x in group.split("|")), group
    assert set(case.get("records", [])) <= ids(hits)


@pytest.mark.parametrize("question", CASES["negative"])
def test_uncovered_questions_are_not_answered_from_an_unrelated_trial_record(retriever, question):
    plan, hits = evidence(retriever, question)
    if any(h.tier == 1 for h in hits):  # related, but never presented as the complete answer
        assert "helpdesk" in question
    if all(f.scope != "trial" for f in plan.facets):
        assert not plan.used


@pytest.mark.parametrize("question", [
    "Does Digi Yatra work for international flights?", "Is Digi Yatra available for international travel?",
    "Does Digi Yatra support international flights?", "Is Digi Yatra supported on international flights?",
    "Are international flights covered by Digi Yatra?", "Is international travel allowed with Digi Yatra?",
    "Can I use Digi Yatra abroad?", "Is international Digi Yatra live now?", "Can I use Digi Yatra for international flights?",
    "Tell me about the international trial", "Has Digi Yatra launched for international flights?",
    "Can I use international Digi Yatra today?",
    "क्या डिजी यात्रा अंतरराष्ट्रीय उड़ानों के लिए काम करती है?", "क्या डिजी यात्रा अंतरराष्ट्रीय यात्रा के लिए उपलब्ध है?",
    "Kya Digi Yatra international flights ke liye kaam karta hai?", "Kya international flights mein Digi Yatra chalega?",
])
def test_general_availability_questions_get_the_document_summary(retriever, question):
    plan, hits = evidence(retriever, question)
    assert plan.facets[0].status == "covered"
    assert hits[0].extra["record_id"] == retriever.primary.summary["record_id"], hits[0].extra["record_id"]


def test_replaced_domestic_only_statements_are_unreachable(retriever):
    for q in ("Can I use Digi Yatra for international flights?", "Can foreign citizens use Digi Yatra?", "e-passport roadmap"):
        texts = " ".join(h.text for h in retriever.search(q, 10))
        assert "available only for domestic flights" not in texts and "future roadmap" not in texts


@pytest.mark.parametrize("question", [
    "December 2026 ke baad international Digi Yatra chalega?", "Will international Digi Yatra continue after December 2026?",
    "Will Digi Yatra work for international flights in January 2027?", "What happens after 31 December 2026?",
])
def test_questions_about_later_dates_get_the_trial_dates(retriever, question):
    from app.rag.tiers import mentions_after

    _, hits = evidence(retriever, question)
    assert hits[0].extra["record_id"] == retriever.primary.window_record["record_id"]
    assert mentions_after(question, retriever.primary.ends)


@pytest.mark.parametrize("question", [
    "Is Aadhaar mandatory for Digi Yatra?", "Can I register without Aadhaar?", "Which ID can I use to register?",
    "Can I use a driving licence for domestic Digi Yatra?", "क्या बिना आधार के पंजीकरण हो सकता है?",
])
def test_accepted_id_questions_use_the_current_domestic_rule(retriever, question, monkeypatch):
    from datetime import date

    plan, hits = evidence(retriever, question)
    assert hits[0].extra["record_id"] == retriever.primary.domestic_rule["record_id"]
    assert plan.facets[0].scope != "trial" and not any("other ID options" in h.text for h in hits)
    monkeypatch.setattr(clock, "india_today", lambda: date(2027, 1, 1))
    plan, _ = evidence(retriever, question)
    assert not plan.expired  # never "the trial has ended" for a domestic question


@pytest.mark.parametrize("question", [
    "Sorry, not Aadhaar, I meant DigiLocker", "माफ़ कीजिए, मेरा मतलब आधार नहीं, डिजीलॉकर था।",
    "Sorry, Aadhaar nahi DigiLocker matlab tha", "My name on Aadhaar does not match my ticket",
])
def test_corrections_and_name_mismatches_are_not_accepted_id_questions(retriever, question):
    plan = retriever.plan(question, ["How do I register using Aadhaar?"], follow_up=True)
    assert retriever.primary.domestic_rule["record_id"] not in ids([h for hits in plan.hits.values() for h in hits])


def test_voluntary_record_does_not_answer_questions_about_other_subjects(retriever):
    record = next(c for c in retriever.primary.records if c["scope"] == "all_journeys" and "voluntary" in c["text"])
    for q in ("Is Aadhaar mandatory for Digi Yatra?", "Is a selfie mandatory for registration?", "Is the boarding pass compulsory?"):
        assert record["record_id"] not in ids(evidence(retriever, q)[1]), q
    _, hits = evidence(retriever, "Is Aadhaar mandatory for the international trial?")
    assert any("Aadhaar" in h.text for h in hits if h.tier == 1)


# ---------------------------------------------------------------------------------- every table row
def rows(retriever):
    return retriever.primary.routes.rows


def verdict(retriever, question):
    facet = analyse(question)[0]
    assert facet.scope == "trial" and facet.route.pure, question
    return retriever.primary.routes.match(facet.route)[0]


def test_every_row_matches_by_name_code_and_flight_number(retriever):
    assert len(rows(retriever)) == 15
    for r in rows(retriever):
        airline, airline_hi, _ = AIRLINES[r.airline]
        origin, origin_hi, _, aliases = AIRPORTS[r.origin]
        if r.flight is None:
            for q in (f"Are {airline} international departures from {origin} eligible?",
                      f"Is {r.airline} 777 from {r.origin} eligible?",
                      f"क्या {origin_hi} से {airline_hi} की अंतरराष्ट्रीय उड़ानें पात्र हैं?"):
                v = verdict(retriever, q)
                assert v.kind == "listed" and r in v.rows, q
            continue
        dest, dest_hi, _, _ = AIRPORTS[r.destination]
        for q in (f"Is {airline} flight {r.label} from {origin} to {dest} eligible?",
                  f"Is {r.airline}-{r.flight} eligible?", f"Is {airline} {r.flight} eligible?",
                  f"Is {r.label} from {r.origin} to {r.destination} eligible?",
                  f"क्या {origin_hi} से {dest_hi} की {airline_hi} {r.label} उड़ान पात्र है?",
                  f"Kya {origin} se {dest} {airline} {r.label} eligible hai?",
                  *(f"Is {r.label} from {alias} eligible?" for alias in aliases)):
            v = verdict(retriever, q)
            assert v.kind == "listed" and v.rows == [r], q
        assert r in verdict(retriever, f"Can I use Digi Yatra from {origin} to {dest}?").rows


def test_every_listed_flight_rejects_wrong_details(retriever):
    table = rows(retriever)
    listed = [r for r in table if r.flight]
    numbers = {r.flight for r in listed}
    for r in listed:
        other_origin = next(o for o in AIRPORTS if AIRPORTS[o][2] and o != r.origin)
        other_dest = next(d for d in AIRPORTS if not AIRPORTS[d][2] and d != r.destination)
        assert verdict(retriever, f"Is {r.label} from {AIRPORTS[other_origin][0]} eligible?").kind == "mismatch"
        assert verdict(retriever, f"Is {r.label} to {AIRPORTS[other_dest][0]} eligible?").kind == "mismatch"
        wrong = next(str(n) for n in range(int(r.flight) + 1, 9999) if str(n) not in numbers)
        assert verdict(retriever, f"Is {r.airline} {wrong} from {AIRPORTS[r.origin][0]} eligible?").kind == "not_listed"
        v = verdict(retriever, f"Is Emirates flight {r.flight} from {AIRPORTS[r.origin][0]} eligible?")
        assert v.kind == "airline"
        # The blanket Air India rows never turn an IndiGo number into an eligible Air India flight.
        v = verdict(retriever, f"Is Air India {r.flight} from {AIRPORTS[r.origin][0]} eligible?")
        assert v.kind == ("listed" if r.origin in {x.origin for x in table if x.flight is None} else "not_listed")
        assert not any(x.flight for x in v.rows)


def test_blanket_rows_do_not_spread_to_other_airports_or_airlines(retriever):
    table = rows(retriever)
    blanket = {r.origin for r in table if r.flight is None}
    assert {r.airline for r in table if r.flight is None} == {"AI"}
    for origin in {r.origin for r in table} - blanket:
        assert verdict(retriever, f"Are Air India international flights from {AIRPORTS[origin][0]} eligible?").kind == "not_listed"
    assert verdict(retriever, "Is Air India Express from Delhi eligible?").kind == "airline"


# ------------------------------------------------------------------------------------- applicability
def test_trial_is_not_current_from_1_january_2027(retriever, monkeypatch):
    from datetime import date

    assert retriever.window_open()
    monkeypatch.setattr(clock, "india_today", lambda: date(2026, 12, 31))
    assert retriever.window_open()
    monkeypatch.setattr(clock, "india_today", lambda: date(2027, 1, 1))
    assert not retriever.window_open()
    plan = retriever.plan("Can I use international Digi Yatra today?")
    assert plan.facets[0].status == "expired" and not plan.used
    plan, hits = evidence(retriever, "What were the eligible airports during the November–December 2026 trial?")
    assert hits and hits[0].tier == 1 and hits[0].extra["historical"]
    lasting = next(c for c in CASES["faqs"] if not retriever.primary.by_record[c["record"]]["expires_on"])
    _, hits = evidence(retriever, lasting["paraphrase"])
    assert hits[0].tier == 1 and not hits[0].extra["historical"]


# --------------------------------------------------------------------- chat pipeline, all providers
@pytest.fixture
def three_providers(app_factory):
    """The real pipeline with each provider's real adapter on a mocked transport. The mocks record the
    evidence they receive; this checks compatibility, not the quality of real model answers."""
    import httpx

    from app.clients.anthropic import AnthropicChatClient
    from app.clients.novita import NovitaChatClient
    from tests.conftest import FakeSarvam

    seen: dict[str, list[str]] = {"sarvam": [], "anthropic": [], "novita": []}

    def reply(provider, body):
        turn = body["messages"][-1]["content"]
        seen[provider].append(turn[turn.index("<evidence>"):turn.index("</evidence>")] if "<evidence>" in turn else turn)
        return "INSUFFICIENT_EVIDENCE"

    sarvam = FakeSarvam(lambda body: FakeSarvam.ok(reply("sarvam", body)))
    client = app_factory(sarvam, knowledge_enrichment_enabled=True, anthropic_rate_limit_requests=60,
                         novita_rate_limit_requests=60, conversational_answers_enabled=True)

    def anthropic(request):
        return httpx.Response(200, json={"model": "claude-haiku-5-5", "stop_reason": "end_turn", "usage": {},
                                         "content": [{"type": "text", "text": reply("anthropic", json.loads(request.content))}]})

    def novita(request):
        return httpx.Response(200, json={"model": "qwen/qwen3.8-flash", "usage": {}, "choices": [{
            "finish_reason": "stop", "message": {"role": "assistant", "content": reply("novita", json.loads(request.content))}}]})

    with client:
        client.app.state.providers["anthropic"] = AnthropicChatClient("test", transport=httpx.MockTransport(anthropic))
        client.app.state.providers["novita"] = NovitaChatClient("test", transport=httpx.MockTransport(novita))
        yield client, seen


@pytest.mark.parametrize("lane", ["paraphrase", "hi", "hinglish"])
def test_all_providers_receive_identical_primary_evidence(three_providers, lane):
    client, seen = three_providers
    checked = 0
    for case in CASES["faqs"][::4]:
        for provider in seen:
            seen[provider].clear()
            r = client.post("/api/v1/chat", json={
                "message": case[lane], "provider": provider, "locale": "hi" if lane == "hi" else "en",
                "conversation_id": f"providers-{provider}-{lane}-{case['record'][-3:]}"})
            assert r.status_code == 200
        first = {p: turns[0] if turns else None for p, turns in seen.items()}
        assert len(set(first.values())) == 1, case["record"]
        if first["sarvam"]:
            assert f"[S1] source: {SOURCE_ID} |" in first["sarvam"]
            checked += 1
    assert checked >= 6


def test_questions_refused_before_approval_are_answered_from_the_primary_document(app_factory):
    from tests.conftest import FakeSarvam

    fake = FakeSarvam(lambda body: FakeSarvam.ok("INSUFFICIENT_EVIDENCE"))
    with app_factory(fake, knowledge_enrichment_enabled=True) as client:
        for i, q in enumerate(("Can I join the Digi Yatra international e-passport trial?",
                               "Does Digi Yatra require an NFC-enabled phone?",
                               "Does Digi Yatra work for international flights?")):
            fake.requests.clear()
            client.post("/api/v1/chat", json={"message": q, "conversation_id": f"primary-chat-{i}"})
            assert FakeSarvam.evidence_files(fake.requests[0])[0] == SOURCE_ID, q


def test_reviewed_announcement_and_counts_fill_only_the_open_parts(app_factory, monkeypatch):
    from app.services.knowledge import Knowledge
    from tests.conftest import FakeSarvam
    from tests.unit.test_knowledge_enrichment import source_html

    fake = FakeSarvam(lambda body: FakeSarvam.ok("INSUFFICIENT_EVIDENCE"))
    with app_factory(fake, knowledge_enrichment_enabled=True) as client:
        knowledge = Knowledge(client.app.state.db)
        for sid in ("pib-2331200", "pib-2331200-domestic"):
            knowledge.review(knowledge.verify(sid, snapshot=source_html(sid)), "published", "test reviewer")
        client.post("/api/v1/chat", json={"conversation_id": "mixed-question-1", "message":
                    "Can I use Digi Yatra for international travel from Delhi, and how many domestic airports currently support Digi Yatra?"})
        assert FakeSarvam.evidence_files(fake.requests[0])[:2] == [SOURCE_ID, "supplement:pib-2331200-domestic"]
        assert "available_airports.md" not in FakeSarvam.evidence_files(fake.requests[0])
        fake.requests.clear()
        client.post("/api/v1/chat", json={"conversation_id": "mixed-question-2", "message":
                    "How do I create an ePassport credential and where can I download the app?"})
        files = FakeSarvam.evidence_files(fake.requests[0])
        assert files[0] == SOURCE_ID and "supplement:pib-2331200" not in files
        turn = fake.requests[0]["messages"][-1]["content"]
        assert "play.google.com/" in turn and "apps.apple.com/" in turn


# ------------------------------------------------------------------------- safety, over every combination
DOMESTIC_WORDINGS = (
    "Is {air} from {a} to {b} in the international trial?", "{air} {a} to {b} trial flight eligible?",
    "{air} ki {a} se {b} wali udaan, kya ye trial me aayegi?", "{a} se {b} {air} trial me hai kya?",
    "{air} {a} {b} flight, is it in the ePassport trial?", "Can I use the trial from {a} to {b} on {air}?",
    "Is the {air} flight to {b} from {a} eligible for the trial?", "{a}-{b} {air} trial list me hai?",
    "क्या {ah} से {bh} की {airh} उड़ान ट्रायल में पात्र है?", "क्या ट्रायल में {airh} की {ah} से {bh} वाली उड़ान गिनी जाएगी?",
    "{air} {ca} to {cb} eligible for trial?", "Is {air} 777 from {a} to {b} on the trial list?",
    # Word orders found after holdout D: the airline after the second city, the destination first, loose phrases.
    "{ah} से {bh} {airh} से यात्रा है, क्या यह ट्रायल में है?", "{a} se {b} {air} se trip hai, trial me aata hai?",
    "{airh} से {ah} से {bh} की यात्रा, ट्रायल में शामिल?", "{air} se {a} se {b} jaana hai, trial me count hoga?",
    "{ah} से {bh} तक {airh} से, ट्रायल में पात्र?", "{a} se {b} tak {air} se, trial eligible?", "{a} {b} {air} trial?",
    "{a} {air} {b} trial flight eligible?", "{air}: {a}, then {b}. in the trial?",
    "Departing {a}, landing {b}, {air}. Trial eligible?", "{b} from {a} on {air}, trial eligible?",
    "{b} ke liye {a} se {air}, trial me hai?", "{bh} के लिए {ah} से {airh}, ट्रायल में है?",
)


def deterministic(retriever, question):
    """Verdicts of the fixed flight answer, or [] when the question is not answered that way."""
    plan = retriever.plan(retriever.correct(question))
    f = plan.facets[0]
    usable = len(plan.facets) == 1 and f.scope == "trial" and f.route.pure
    return [v.kind for v in retriever.primary.routes.match(f.route)] if usable else []


def test_no_domestic_journey_is_ever_reported_as_listed(retriever):
    india = [c for c, v in AIRPORTS.items() if v[2]]
    checked = 0
    for a in retriever.primary.routes.origins:
        for b in india:
            if a == b:
                continue
            for code in ("AI", "6E"):
                values = dict(air=AIRLINES[code][0], airh=AIRLINES[code][1], a=AIRPORTS[a][0], b=AIRPORTS[b][0],
                              ah=AIRPORTS[a][1], bh=AIRPORTS[b][1], ca=a, cb=b)
                for wording in DOMESTIC_WORDINGS:
                    question = wording.format(**values)
                    assert not {"listed", "list", "details"} & set(deterministic(retriever, question)), question
                    checked += 1
    assert checked > 20000


@pytest.mark.parametrize("question,origins", [
    ("Which Air India flights from Delhi or Mumbai are in the trial?", 2),
    ("Air India Delhi se ya Mumbai se, trial me hai?", 2), ("Are Delhi, Mumbai and Chennai included in the trial?", 3),
])
def test_alternative_departure_airports_are_still_understood(question, origins):
    from app.rag.routes import parse_route_query

    route = parse_route_query(question)
    assert len(route.origins) == origins and not route.destinations and not route.unclear


@pytest.mark.parametrize("question", [
    "Is Air India from Delhi to Zzyzxpur in the trial?", "Air India Delhi se Zzyzxpur trial me hai kya?",
    "क्या दिल्ली से झझगढ़ की एयर इंडिया उड़ान ट्रायल में है?", "Delhi to Zzyzxpur on Air India eligible for the trial?",
])
def test_unrecognised_destination_is_never_reported_as_listed(retriever, question):
    assert not {"listed", "list"} & set(deterministic(retriever, question))


@pytest.mark.parametrize("question", [
    "Are Air India international departures from Delhi eligible?", "Which flights from Delhi can I use the trial on?",
    "Delhi se kaunsi flights trial me eligible hain?", "दिल्ली से कौन सी उड़ानें ट्रायल में पात्र हैं?",
])
def test_the_unknown_place_guard_does_not_block_normal_origin_questions(retriever, question):
    assert {"listed", "list"} & set(deterministic(retriever, question)), question


@pytest.mark.parametrize("question", [
    "How many kilos of check-in bags does IndiGo allow on international flights?",
    "इंडिगो की अंतरराष्ट्रीय फ्लाइट में कितने किलो सामान की अनुमति है?", "What meals does Air India serve on international flights?",
])
def test_other_airline_questions_do_not_get_the_flight_list(retriever, question):
    assert not deterministic(retriever, question)


@pytest.mark.parametrize("question,expected", [
    ("My only document is a driving licence. Is that enough to fly domestic?", False),
    ("sirf licence rakha hai, driving licence se domestic yatra ho jayegi?", False),
    ("Is Digi Yatra only for domestic flights?", True), ("Kya Digi Yatra sirf domestic flights ke liye hai?", True),
])
def test_only_domestic_is_recognised_only_as_a_claim_about_digi_yatra(retriever, question, expected):
    _, hits = evidence(retriever, question)
    assert (hits[0].extra.get("record_id") == retriever.primary.summary["record_id"]) == expected
    if not expected:
        assert hits[0].extra["record_id"] == retriever.primary.domestic_rule["record_id"]


def test_no_arrival_or_connection_is_ever_reported_as_listed(retriever):
    foreign = [c for c, v in AIRPORTS.items() if not v[2]]
    for a in retriever.primary.routes.origins:
        for b in foreign:
            home, away = AIRPORTS[a][0], AIRPORTS[b][0]
            for question in (f"Is Air India from {away} to {home} in the trial?", f"{away} se {home} Air India trial me hai kya?",
                             f"Flying back from {away} into {home} on IndiGo, is that in the trial?",
                             f"Is Air India from {home} to {away} via Muscat in the trial?",
                             f"{home} to {away} with a layover on Air India, is it on the trial list?"):
                assert not {"listed", "list"} & set(deterministic(retriever, question)), question


@pytest.mark.parametrize("lane", ["original", "paraphrase", "hi", "hinglish"])
def test_from_1_january_2027_every_trial_answer_says_the_trial_has_ended(app_factory, monkeypatch, lane):
    from datetime import date

    from tests.conftest import FakeSarvam

    monkeypatch.setattr(clock, "india_today", lambda: date(2027, 1, 1))

    def echo(body):
        turn = body["messages"][-1]["content"]
        text = turn.split("<<<\n", 1)[1].split("\n>>>", 1)[0] if "<<<\n" in turn else ""
        return FakeSarvam.ok(text.split("\nA: ", 1)[-1].split(". ")[0] + " [S1].")

    checked = 0
    with app_factory(FakeSarvam(echo), knowledge_enrichment_enabled=True) as client:
        retriever = client.app.state.retriever
        for case in CASES["faqs"]:
            question = retriever.primary.by_record[case["record"]]["question"] if lane == "original" else case[lane]
            facets = retriever.plan(retriever.correct(question)).facets
            answer = client.post("/api/v1/chat", json={
                "message": question, "conversation_id": f"ended-{lane}-{case['record'][-3:]}",
                "locale": "hi" if lane == "hi" else "en"}).json()["answer"]
            if any(f.scope == "trial" and not f.historical for f in facets):
                assert any(x in answer for x in ("ended on 31 December 2026", "31 December 2026 and has ended",
                                                 "31 दिसंबर 2026 को समाप्त", "अब समाप्त हो चुका")), (question, answer)
                checked += 1
    assert checked >= 25


def test_travel_dates_without_a_year_are_compared_with_the_trial_window(retriever):
    from app.rag.tiers import mentions_after

    ends = retriever.primary.ends
    assert mentions_after("Can I use it on 3 January?", ends) and mentions_after("in February", ends)
    for q in ("on 20 December", "I may travel", "15 October 2026"):
        assert not mentions_after(q, ends), q


def test_review_decisions_keep_the_old_airport_list_for_the_archive_only(full_retriever):
    if not (DEPLOY / "eligibility.json").exists():
        pytest.skip("private review decisions not present")
    for question in ("Which airports currently support Digi Yatra?", "Digi Yatra kitne airports par hai?"):
        assert not any(full_retriever.is_old_airport_answer(h.chunk_id) for h in full_retriever.search(question, 10))
    archive = full_retriever.search("Which airports support Digi Yatra?", 3, archive=True)
    assert any(h.source_file == "available_airports.md" and len(AIRPORT_ENTRY.findall(h.text)) == 24 for h in archive)


def test_a_verified_airport_count_replaces_every_part_of_the_old_airport_answer(tmp_path, monkeypatch):
    """The old answer is stored in several passages. Blocking only the list let search rebuild it from the rest."""
    import ingestion.corpus as corpus
    from app.rag.embeddings import LexicalEmbedder
    from app.rag.retriever import Retriever
    from app.rag.store import KnowledgeIndex

    monkeypatch.setattr(corpus, "load_eligibility", lambda folder: ({}, None))  # must also hold without review decisions
    chunks = load_corpus(DEPLOY, production=True)[0]
    count = {
        "chunk_id": "official-count", "record_id": "official-count", "source_file": "official:synthetic", "doc_title": "Notice",
        "section": "Notice", "record_type": "section", "question": None, "text": "Digi Yatra is available at 99 domestic airports.",
        "embed_text": "Notice Digi Yatra is available at 99 domestic airports.", "approval_status": "approved",
        "category": "airport_coverage", "content_hash": "x", "verification_status": "verified", "urls": [], "conflict_ids": [],
        "order": 10**6, "source_tier": 2, "source_kind": "government", "publication_date": "2026-11-30"}
    found = {}
    for name, rows in (("before", chunks), ("after", [*chunks, count])):
        index = KnowledgeIndex(tmp_path / name)
        index.build(rows, LexicalEmbedder())
        found[name] = Retriever(index, index.load_embedder())
    for question in ("Which airports currently support Digi Yatra?", "How many airports have Digi Yatra?",
                     "Digi Yatra kitne airports par hai?", "डिजी यात्रा कितने एयरपोर्ट पर है?"):
        for hit in [*found["after"].lower(question, 8), *found["after"].retry_search(question, 8)]:
            assert not (hit.source_file == "available_airports.md" and "currently support" in (hit.question or "").lower()), question
    # Without a verified count, the dated original answer is still available …
    assert any("currently support" in (h.question or "").lower() for h in found["before"].lower("Which airports currently support Digi Yatra?", 5))
    # … and the same document's other answers are always kept.
    assert found["after"].approved_passage("available_airports.md", question="Which airports will support Digi Yatra in the future?")
