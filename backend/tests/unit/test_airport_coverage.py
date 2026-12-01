"""Newer verified airport information versus the old 24-airport answer (made-up airports and records only).

The original answer is stored in several passages that search puts back together, so a replaced claim must
apply to the whole answer. A newer COUNT never makes the old names current, and no name is ever invented.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date

import pytest

from app.rag import clock
from app.rag.embeddings import LexicalEmbedder
from app.rag.retriever import Retriever
from app.rag.store import KnowledgeIndex
from app.services.knowledge import SOURCES, Knowledge
from tests.conftest import FakeSarvam

OLD = "Which airports currently support Digi Yatra?"
QUESTIONS = [OLD, "How many airports have Digi Yatra?", "List all Digi Yatra airports", "Digi Yatra kitne airports par hai?",
             "Digi Yatra kaunse airports par available hai?", "डिजी यात्रा कितने एयरपोर्ट पर है?", "डिजी यात्रा किन हवाई अड्डों पर उपलब्ध है?"]
NEW_NAMES = ("Agra", "Ranchi", "Surat", "Jammu", "Leh", "Dibrugarh", "Madurai", "Trichy", "Mangaluru", "Hubballi", "Belagavi", "Udaipur")


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(clock, "india_today", lambda: date(2026, 12, 1))


def passage(n, text, question=None, source="available_airports.md", **more):
    return {"chunk_id": f"c{n}", "record_id": f"r{n}", "source_file": source, "doc_title": "Supported airports", "section": "Airports",
            "record_type": "faq" if question else "section", "question": question, "text": f"Q: {question}\nA: {text}" if question else text,
            "embed_text": f"{question or ''} {text}", "approval_status": "approved", "category": "airports", "content_hash": f"h{n}",
            "order": n, "urls": [], "conflict_ids": [], "verification_status": "unverified", "time_sensitive": True,
            "as_of": "2025-01-15", **more}


def legacy():
    return [
        passage(1, "Currently, Digi Yatra is available at the following 24 airports:", OLD),
        passage(2, "1. (VNS) Old Airport One\n2. (PNQ) Old Airport Two\n3. (GOI) Old Airport Three", OLD),
        passage(3, "For more information, visit the old airports page.", OLD),
        passage(4, "Planned airports include Future Airport.", "Which airports will support Digi Yatra in the future?"),
        passage(5, "Open the app and scan the code at the airport gate.", "How do I use the gate at the airport?", source="guide.md"),
    ]


def official(text, n=90, **more):
    return passage(n, text, source="official:synthetic", category="airport_coverage", source_tier=2, source_kind="government",
                   publication_date="2026-11-25", as_of="2026-11-25", verification_status="verified", **more)


COUNT = "Digi Yatra is now available at 77 domestic airports."
LIST = "Digi Yatra is available at: " + ", ".join(NEW_NAMES) + "."


def build(tmp_path, *records):
    index = KnowledgeIndex(tmp_path / f"i{len(list(tmp_path.iterdir()))}")
    index.build([*legacy(), *records], LexicalEmbedder())
    return Retriever(index, index.load_embedder())


def shows_old_answer(hits):
    return any(h.source_file == "available_airports.md" and h.question == OLD for h in hits) or any(
        "Old Airport" in h.text or "24 airports" in h.text for h in hits)


@pytest.mark.parametrize("question", QUESTIONS)
@pytest.mark.parametrize("records", [(COUNT,), (LIST,), (f"{COUNT} {LIST}",)], ids=["count only", "complete list only", "count and list"])
def test_newer_verified_information_replaces_every_part_of_the_old_answer(tmp_path, records, question):
    r = build(tmp_path, *(official(t, 90 + i) for i, t in enumerate(records)))
    hits = [*r.lower(question, 8), *r.retry_search(question, 8), *r.search(question, 8)]
    assert not shows_old_answer(hits)
    if records == (COUNT,):  # a count never brings names with it
        assert not any(name in h.text for h in hits for name in NEW_NAMES)
    assert r.approved_passage("available_airports.md", question="Which airports will support Digi Yatra in the future?")


def test_the_new_information_is_found(tmp_path):
    assert any("77 domestic airports" in h.text for h in build(tmp_path, official(COUNT)).lower("How many airports have Digi Yatra?", 5))
    assert any("Udaipur" in h.text for h in build(tmp_path, official(LIST)).lower("Which airports currently support Digi Yatra?", 5))


@pytest.mark.parametrize("text", [
    "Digi Yatra launched at 3 more airports.", "Digi Yatra launched at 3 new domestic airports.",
    "4 additional airports now offer Digi Yatra.", "Digi Yatra kiosks opened at Agra and Surat.", "Passengers at Ranchi can ask staff for help at the Digi Yatra gate."])
def test_a_notice_about_a_few_airports_is_not_a_new_airport_list(tmp_path, text):
    assert shows_old_answer(build(tmp_path, official(text)).lower(OLD, 5))


def test_without_a_verified_record_the_old_answer_is_only_a_dated_unverified_snapshot(tmp_path):
    hits = build(tmp_path).lower(OLD, 5)
    old = next(h for h in hits if h.question == OLD)
    assert "Old Airport One" in old.text and old.time_sensitive and old.verification_status == "unverified"


@pytest.mark.parametrize("more", [
    {"expires_on": "2026-11-30"}, {"effective_from": "2027-01-01"}, {"retain_until": "2020-01-01T00:00:00"}],
    ids=["expired", "not yet effective", "past its retention deadline"])
def test_a_record_that_does_not_apply_neither_answers_nor_replaces(tmp_path, more):
    hits = build(tmp_path, official(COUNT, **more)).lower(OLD, 8)
    assert not any("77 domestic airports" in h.text for h in hits)
    assert shows_old_answer(hits)  # still only the dated, unverified snapshot


def test_a_withdrawn_record_is_gone_after_the_next_publication(tmp_path):
    r = build(tmp_path, official(COUNT))
    assert not shows_old_answer(r.lower(OLD, 8))
    r.index.build(legacy(), LexicalEmbedder())  # a withdrawn record is not part of the new publication
    r.reload()
    hits = r.lower(OLD, 8)
    assert shows_old_answer(hits) and not any("77" in h.text for h in hits)


def test_the_archive_still_rebuilds_the_complete_old_list(tmp_path):
    hits = build(tmp_path, official(COUNT)).search("Which airports support Digi Yatra?", 3, archive=True)
    old = next(h for h in hits if h.question == OLD)
    assert re.findall(r"Old Airport \w+", old.text) == ["Old Airport One", "Old Airport Two", "Old Airport Three"]


# -------------------------------------------------------------- chat, with the reviewed count in the database
@pytest.fixture
def chat(app_factory, tmp_path):
    def make(*, published=True):
        fake = FakeSarvam()
        client = app_factory(fake, knowledge_enrichment_enabled=True, rate_limit_requests=500)
        client.app.state.chat_service.d.retriever = build(tmp_path)
        if published:
            knowledge = Knowledge(client.app.state.db)
            sid = "pib-2331200-domestic"
            html = "<p>Posted On: 01 NOV 2026</p>" + "".join(f"<p>{' '.join(b)}</p>" for b in SOURCES[sid].checks)
            knowledge.review(knowledge.verify(sid, snapshot=html), "published", "synthetic-reviewer")
        return client, fake
    return make


def send(client, text, locale="en"):
    r = client.post("/api/v1/chat", json={"message": text, "locale": locale, "conversation_id": f"airports-{abs(hash(text))}"})
    assert r.status_code == 200
    return r.json()


@pytest.mark.parametrize("question,locale", [
    ("Which airports support Digi Yatra and is there a smoking room?", "en"),
    ("Is my airport on the Digi Yatra airports list with a prayer room?", "en"),
    ("Digi Yatra wale airports ki list aur wahan smoking room hai kya?", "en"),
    ("डिजी यात्रा वाले हवाई अड्डों की सूची और वहाँ धूम्रपान कक्ष है?", "hi"),
    ("How many airports have Digi Yatra, and how do I use the gate at the airport?", "en")])
def test_mixed_questions_never_use_the_old_list_while_a_reviewed_count_applies(chat, question, locale):
    client, fake = chat()
    body = send(client, question, locale)
    sent = "\n".join(str(r["messages"][-1]["content"]) for r in fake.requests)
    evidence = sent[sent.find("<evidence>"):] if sent else ""
    for text in (body["answer"], evidence, *(s["snippet"] for s in body["sources"])):
        assert "Old Airport" not in text and "following 24 airports" not in text


def test_replacing_the_old_answer_never_makes_an_unrelated_question_relevant(chat):
    """A weak match on the old answer must still be declined, not answered with the new count."""
    client, fake = chat()
    retriever = client.app.state.chat_service.d.retriever
    old = next(h for h in retriever.lower(OLD, 5) if h.question == OLD)
    weak = [replace(old, score=0.2)]
    retriever.lower = lambda *args, **kwargs: weak
    body = send(client, "Where can I buy a nice sandwich nearby?")
    assert body["status"] == "out_of_scope" and not fake.requests and not body["sources"]
    assert "39" not in body["answer"]


def test_the_count_keeps_the_first_place_of_the_old_answer(chat):
    """Two parts of the old answer can both be found. The count takes the FIRST one's place, and appears once."""
    client, fake = chat()
    retriever = client.app.state.chat_service.d.retriever
    found = {h.chunk_id: h for h in retriever.search("airports gate code", 10, archive=True)}
    base = next(iter(found.values()))
    part = [replace(base, chunk_id=i, text=t, question=OLD, score=0.9) for i, t in (("c1", "Old part one."), ("c2", "Old part two."))]
    other = replace(base, chunk_id="c5", text="Open the app and scan the code at the airport gate.", question=None, score=0.8)
    retriever.lower = retriever.complete = lambda *args, **kwargs: [part[0], other, part[1]]  # the final candidates
    send(client, "Digi Yatra airport gate: what do I scan, and is there a smoking room?")
    turn = fake.requests[0]["messages"][-1]["content"]
    evidence = turn[turn.find("<evidence>"):turn.find("</evidence>")]
    assert "Old part" not in evidence and evidence.count("39 domestic airports") == 1
    assert evidence.index("39 domestic airports") < evidence.index("scan the code")


def test_historical_questions_get_the_old_list_labelled_as_old(chat):
    client, _ = chat()
    for question, locale, label in (("Show me the old list of Digi Yatra airports", "en", "older documented list"),
                                    ("डिजी यात्रा हवाई अड्डों की पुरानी सूची", "hi", "पुरानी सूची")):
        answer = send(client, question, locale)["answer"]
        assert label in answer and "Old Airport One" in answer


def test_a_count_reply_never_lists_names(chat):
    client, fake = chat()
    answer = send(client, "How many airports have Digi Yatra?")["answer"]
    assert "39 domestic airports" in answer and "does not name all the airports" in answer
    assert "Old Airport" not in answer and not fake.requests
