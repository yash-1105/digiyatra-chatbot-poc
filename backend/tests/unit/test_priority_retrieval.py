"""Three-tier source priority, applicability and flight matching, on a SYNTHETIC document.

Nothing here comes from the private primary document (see test_primary_corpus.py for that): the
dates, flights, versions and contacts below are invented.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date

import pytest

from app.rag import clock
from app.rag.embeddings import LexicalEmbedder
from app.rag.retriever import Retriever
from app.rag.store import KnowledgeIndex
from app.rag.tiers import analyse, contradicts, split_facets
from app.security.grounding import ground_answer
from ingestion.corpus import export_corpus, load_corpus, production_corpus
from ingestion.manifest import approve_source, load_manifest
from ingestion.parsers.structured_faq import parse_structured_faq
from ingestion.pipeline import run_pipeline
from tests.conftest import FakeSarvam, make_settings

NAME = "SYNTHETIC_TRIAL.md"
DOC = """# Synthetic trial FAQ

As of 10 March 2030

## Summary

The synthetic international trial is voluntary and runs from 1 March 2030 to 30 April 2030. It is for Indian citizens with a chip-enabled ePassport on selected international departures.

### How to add the ePassport credential

1. Open the app.
2. Scan the MRZ.
3. Read the chip with NFC.

## A. Basics

### When will the trial be available?

The trial runs from 1 March 2030 to 30 April 2030.

### Must travellers use Digi Yatra on international trips? Is it mandatory?

No. Using it is a personal choice.

### Who may join the trial?

Any Indian citizen who has a chip-enabled ePassport and adds an ePassport credential may join.

### Is the trial available for arrivals or transfers?

Arrivals are outside this trial, which is only for eligible international departures.

### What airlines and routes qualify for the trial?

Only direct journeys on this list are eligible. Transit journeys are not eligible.

| Airline | Origin Airport | Destination Airport | Flight No. |
| --- | --- | --- | --- |
| Air India | HYD (Hyderabad) | All | All |
| IndiGo | BOM (Mumbai) | SIN (Singapore) | 6E 9001 |
| IndiGo | COK (Cochin) | DOH (Doha) | 6E 9002 |

### Which version of the app is required for the trial?

Version 9.8.7 or above is required.

### Is the trial open to foreign passport holders?

No. Only Indian passengers can join it.

### Should I bring the paper ePassport?

Yes. Bring the paper ePassport for every check.

### How can I share feedback about the trial?

Write to trial@digiyatrafoundation.com and describe the issue.

---

Source: internal path `src/private/content.ts`.
"""
LEGACY = {
    "legacy_general.md": """# General

## Can I use Digi Yatra for international flights?

No, Digi Yatra is currently available only for domestic flights departing from supported airports in India.

## Is there a lounge near the Digi Yatra gate?

Lounge access depends on your airline ticket and is not part of Digi Yatra.

## How do I reset the app when the turban check fails?

Remove the turban pin, restart the app and retry the selfie with good lighting.
""",
    "legacy_airports.md": """# Airports

## Which airports currently support Digi Yatra?

1. (VNS) Lal Bahadur Shastri International Airport
2. (PNQ) Pune International Airport
""",
}


def manifest(status="local_test", **primary):
    sha = hashlib.sha256(DOC.encode()).hexdigest()
    return {
        "approval_authority": "synthetic", "files": {
            **{name: {"status": "approved", "category": "general"} for name in LEGACY},
            NAME: {"status": status, "category": "international_trial", "as_of": "2030-03-10",
                   "drop_patterns": ["^---$", "^Source: internal"],
                   "primary": {
                       "source_id": "synthetic-trial", "source_sha256": sha, "source_version": "1",
                       "document_type": "primary_faq", "authority": "synthetic", "language": "en",
                       "publication_date": "2030-03-10", "effective_from": "2030-03-01", "expires_on": "2030-04-30",
                       "provenance": "synthetic test fixture", "supersedes": ["international_scope"],
                       "stable": ["Must travellers use Digi Yatra on international trips? Is it mandatory?",
                                  "Should I bring the paper ePassport?"],
                       "scopes": {"all_journeys": ["Must travellers use Digi Yatra on international trips? Is it mandatory?"]},
                       "topics": {"A. Basics": ["trial"]}, "approval": {"state": "pending"}} | primary}}}


@pytest.fixture
def workspace(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    for name, text in {**LEGACY, NAME: DOC}.items():
        (raw / name).write_text(text)
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest()))
    return raw, path, tmp_path


def official(i, text, *, published, topic="international_trial", question=None, expires=None, starts=None, **extra):
    return {
        "chunk_id": f"official-{i}", "record_id": f"official-record-{i}", "source_file": "official:test-source",
        "doc_title": "Verified official notice", "section": "Notice", "record_type": "section", "question": question,
        "text": text, "embed_text": f"Verified official notice {text}", "approval_status": "approved", "category": topic,
        "as_of": published, "verification_status": "verified", "content_hash": str(i), "time_sensitive": True,
        "conflict_ids": [], "urls": ["https://www.pib.gov.in/x"], "order": 1_000_000 + i, "effective_from": starts,
        "expires_on": expires, "language": "en", "source_kind": "government", "source_id": "test-source",
        "source_tier": 2, "document_type": "government", "authority": "official_government",
        "publication_date": published, "source_version": "1", "applicable_topics": [topic],
    } | extra


@pytest.fixture
def build(workspace, monkeypatch):
    raw, path, tmp = workspace
    made = []

    def make(*officials, today="2030-03-20", primary=True):
        monkeypatch.setattr(clock, "india_today", lambda: date.fromisoformat(today))
        chunks = [c.to_dict() for c in run_pipeline(raw, tmp / "curated", path).chunks]
        if not primary:
            chunks = [c for c in chunks if c.get("source_tier") != 1]
        index = KnowledgeIndex(tmp / f"index{len(made)}")
        made.append(index)
        index.build(chunks + list(officials), LexicalEmbedder())
        return Retriever(index, index.load_embedder())

    return make


def evidence(r, question, previous=None):
    plan = r.plan(question, previous, follow_up=bool(previous))
    return plan, r.complete(plan, {}, 5)


# ------------------------------------------------------------------------------------ ingestion
def test_structure_keeps_whole_answers_steps_and_exact_rows(workspace):
    records = parse_structured_faq(DOC)
    faqs = [r for r in records if r.record_type == "faq"]
    assert len(faqs) == DOC.count("?\n\n") == 9
    table = next(r for r in faqs if r.question.startswith("What airlines"))
    assert "Transit journeys are not eligible." in table.text and "| IndiGo | COK (Cochin) | DOH (Doha) | 6E 9002 |" in table.text
    rows = [r for r in records if r.record_type == "route_row"]
    assert [r.text for r in rows][0] == "Air India | HYD (Hyderabad) | All | All" and len(rows) == 3
    guide = next(r for r in records if r.section_path == ["Summary", "How to add the ePassport credential"])
    assert guide.text.splitlines() == ["1. Open the app.", "2. Scan the MRZ.", "3. Read the chip with NFC."]


def test_chunks_are_whole_tiered_and_claim_level_expiry(workspace):
    raw, path, tmp = workspace
    chunks = [c.to_dict() for c in run_pipeline(raw, tmp / "curated", path).chunks]
    primary = [c for c in chunks if c.get("source_tier") == 1]
    legacy = [c for c in chunks if "source_tier" not in c]
    assert chunks[:len(legacy)] == legacy and not any("scope" in c or "route" in c for c in legacy)
    assert len({c["record_id"] for c in primary}) == len(primary)  # nothing is split
    assert all(c["approval_status"] == "local_test" and c["publication_date"] == "2030-03-10" for c in primary)
    assert not any("src/private" in c["text"] for c in primary)
    by_q = {c["question"]: c for c in primary if c["question"]}
    assert by_q["When will the trial be available?"]["expires_on"] == "2030-04-30"
    assert by_q["Should I bring the paper ePassport?"]["expires_on"] is None
    parent = by_q["What airlines and routes qualify for the trial?"]["record_id"]
    assert {c["parent_id"] for c in primary if c["record_type"] == "route_row"} == {parent}


@pytest.mark.parametrize("change,message", [
    ({"source_sha256": "0" * 64}, "SHA-256"),
    ({"publication_date": "2030-03-11"}, "document date"),
    ({"stable": ["Not a heading"]}, "not in the document"),
])
def test_changed_document_or_stale_configuration_is_refused(workspace, change, message):
    raw, path, tmp = workspace
    path.write_text(json.dumps(manifest(**change)))
    with pytest.raises(ValueError, match=message):
        run_pipeline(raw, tmp / "curated", path)


def test_primary_approval_needs_a_named_approver_of_the_exact_file(workspace):
    raw, path, _ = workspace
    sha = hashlib.sha256(DOC.encode()).hexdigest()
    path.write_text(json.dumps(manifest("approved")))
    with pytest.raises(ValueError, match="without a recorded approver"):
        load_manifest(path)
    path.write_text(json.dumps(manifest()))
    for bad in (dict(sha256="1" * 64, approver="Test Approver"), dict(sha256=sha, approver=" ")):
        with pytest.raises(ValueError):
            approve_source(path, raw, NAME, today=date(2030, 3, 12), **bad)
    assert load_manifest(path).rule_for(NAME).status == "local_test"
    with pytest.raises(ValueError, match="basis"):
        approve_source(path, raw, NAME, sha, "Test Approver", date(2030, 3, 12), "short")
    approve_source(path, raw, NAME, sha, "Test Approver", date(2030, 3, 12), "Synthetic approval for this test only")
    rule = load_manifest(path).rule_for(NAME)
    assert rule.status == "approved" and rule.primary.approval["approved_by"] == "Test Approver"
    assert rule.primary.approval["basis"] == "Synthetic approval for this test only"
    with pytest.raises(ValueError, match="awaiting approval"):  # a recorded approval cannot be overwritten
        approve_source(path, raw, NAME, sha, "Someone Else", date(2030, 3, 13))


def test_unapproved_primary_never_reaches_production(workspace):
    raw, path, tmp = workspace
    result = run_pipeline(raw, tmp / "curated", path)
    info = export_corpus(result, path, tmp / "deploy")
    assert info["approval"]["local_test_documents"] == [NAME] and info["chunks_by_tier"]["1"] == 14
    assert len(load_corpus(tmp / "deploy")[0]) == info["chunk_count"]
    with pytest.raises(ValueError, match="not approved for production"):
        load_corpus(tmp / "deploy", production=True)
    out = production_corpus(tmp / "deploy", tmp / "prod")
    assert out["withheld"] == [NAME] and out["chunks_by_tier"] == {"3": info["chunks_by_tier"]["3"]}
    chunks, meta = load_corpus(tmp / "prod", production=True)
    assert len(chunks) == meta["chunk_count"] and NAME in meta["excluded_documents"]
    assert NAME not in {d["source_file"] for d in meta["documents"]}


def test_production_app_refuses_a_local_test_index(build, tmp_path):
    from app.main import create_app

    settings = make_settings(tmp_path, environment="production", admin_allowed_origins=["https://x.example"],
                             cors_origins=["https://x.example"], allow_sqlite_in_production=True)
    app = create_app(settings, retriever=build(), llm=FakeSarvam().client())
    assert app.state.chat_service is None and app.state.index_meta is None


# ------------------------------------------------------------------------------------- priority
def test_primary_beats_conflicting_legacy_and_needs_no_other_tier(build):
    r = build()
    plan, hits = evidence(r, "Can I use Digi Yatra for international flights?")
    assert [h.tier for h in hits] == [1] and "synthetic international trial" in hits[0].text
    assert plan.facets[0].status == "covered"
    # The obsolete domestic-only statement is not reachable by any ordinary search.
    assert not any("only for domestic" in h.text for h in r.search("Can I use Digi Yatra for international flights?", 10))


def test_primary_beats_a_less_relevant_official_page(build):
    page = official(1, "Digi Yatra is an initiative about international passenger convenience and version planning.",
                    published="2030-02-01", topic="general")
    _, hits = evidence(build(page), "Which app version is required for the trial?")
    assert [h.tier for h in hits] == [1] and "9.8.7" in hits[0].text


def test_verified_official_count_replaces_legacy_list_and_expires(build):
    count = official(2, "The Ministry reported Digi Yatra at 77 domestic airports.", published="2030-03-01",
                     topic="airport_coverage", expires="2030-06-30")
    question = "Which airports currently support Digi Yatra?"
    r = build(count)
    assert not any(h.source_file == "legacy_airports.md" for h in r.search(question, 10))
    assert any("77 domestic airports" in h.text for h in r.search(question, 10))
    assert any(h.source_file == "legacy_airports.md" for h in r.search(question, 10, archive=True))
    later = build(count, today="2030-07-01")
    assert any(h.source_file == "legacy_airports.md" for h in later.search(question, 10))


def test_sufficient_official_evidence_comes_before_legacy(build):
    note = official(3, "Remove the turban pin and retry the selfie: the turban check fails if a pin reflects light.",
                    published="2030-02-20", topic="general")
    hits = build(note).lower("turban check fails selfie", 3)
    assert hits and {h.tier for h in hits} == {2}


def test_legacy_is_the_fallback_and_weak_primary_matches_are_not_evidence(build):
    plan, hits = evidence(build(), "Is there a lounge near the Digi Yatra gate?")
    assert not plan.used and hits[0].source_file == "legacy_general.md" and hits[0].tier == 3
    plan, hits = evidence(build(), "Does the international trial include a lounge?")
    assert not plan.used and all(h.tier != 1 for h in hits)


def test_multi_part_question_uses_the_right_tier_for_each_part(build):
    count = official(4, "The Ministry reported Digi Yatra at 77 domestic airports.", published="2030-03-01",
                     topic="airport_coverage")
    plan, hits = evidence(build(count), "Can I use Digi Yatra for international travel from Hyderabad, "
                                        "and how many domestic airports currently support Digi Yatra?")
    assert [f.scope for f in plan.facets] == ["trial", "domestic"]
    assert hits[0].tier == 1 and "HYD (Hyderabad)" in hits[0].text
    assert any(h.tier == 2 and "77 domestic airports" in h.text for h in hits)
    assert not any(h.source_file == "legacy_airports.md" for h in hits)


def test_unverified_primary_status_is_never_indexed(workspace):
    raw, path, tmp = workspace
    data = manifest()
    data["files"][NAME]["status"] = "review_required"
    path.write_text(json.dumps(data))
    assert NAME not in {c.source_file for c in run_pipeline(raw, tmp / "curated", path).chunks}
    data["files"][NAME]["status"] = "draft"
    path.write_text(json.dumps(data))
    assert NAME not in {c.source_file for c in run_pipeline(raw, tmp / "curated", path).chunks}


# --------------------------------------------------------------------- dates and supersession
EXTENSION = dict(text="The international trial has been extended until 31 August 2030.", published="2030-04-15",
                 starts="2030-04-15", expires="2030-08-31")


def test_newer_official_notice_replaces_only_the_affected_claim(build):
    r = build(official(5, EXTENSION["text"], published=EXTENSION["published"], expires=EXTENSION["expires"],
                       starts=EXTENSION["starts"]), today="2030-04-20")
    plan, hits = evidence(r, "When does the international trial end?")
    assert plan.facets[0].status == "superseded" and [h.tier for h in hits] == [2]
    assert "31 August 2030" in hits[0].text
    _, hits = evidence(r, "Which app version is required for the trial?")  # unaffected claim
    assert [h.tier for h in hits] == [1]


def test_older_official_notice_does_not_override_the_primary(build):
    r = build(official(6, "The international trial ends on 15 April 2030.", published="2030-02-01"))
    plan, hits = evidence(r, "When does the international trial end?")
    assert plan.facets[0].status == "covered" and "30 April 2030" in hits[0].text
    assert not any("15 April" in h.text for h in hits)


def test_expired_window_is_never_current_but_stays_available_as_history(build):
    r = build(today="2030-05-01")
    plan = r.plan("Can I use Digi Yatra for international flights today?")
    assert plan.facets[0].status == "expired" and not plan.used
    assert not any("only for domestic" in h.text for h in r.search("international flights", 10))
    plan, hits = evidence(r, "Which app version was required during the 2030 international trial?")
    assert hits[0].tier == 1 and hits[0].extra["historical"] is True
    _, hits = evidence(r, "Do I need to carry my physical passport?")  # lasting record
    assert hits[0].tier == 1 and hits[0].extra["historical"] is False
    assert build(today="2030-04-30").window_open() and not build(today="2030-02-28").window_open()


def test_expired_primary_never_blocks_newer_verified_information(build):
    r = build(official(7, EXTENSION["text"], published=EXTENSION["published"], expires=EXTENSION["expires"],
                       starts=EXTENSION["starts"]), today="2030-05-10")
    plan, hits = evidence(r, "Can I use Digi Yatra for international flights today?")
    assert plan.facets[0].status == "superseded" and [h.tier for h in hits] == [2]
    r = build(official(8, EXTENSION["text"], published=EXTENSION["published"], expires=EXTENSION["expires"],
                       starts=EXTENSION["starts"]), today="2030-09-01")  # the extension has ended too
    assert r.plan("Can I use Digi Yatra for international flights today?").facets[0].status == "expired"


def test_contradiction_check_is_limited_to_comparable_values():
    assert contradicts("Ends 31 August 2030", "Ends 30 April 2030")
    assert contradicts("Q: X?\nA: Yes, it does.", "Q: X?\nA: No. It does not.")
    assert contradicts("Use 9.9.0", "Use 9.8.7") and not contradicts("Use the app", "Use 9.8.7")
    assert not contradicts("Deleted within 24 hours", "Purged within 24 hours")


def test_priority_rules_change_the_cache_version(build, monkeypatch):
    with_primary, without = build(), build(primary=False)
    assert with_primary.corpus_revision != without.corpus_revision
    before = with_primary.corpus_revision
    monkeypatch.setattr("app.rag.tiers.POLICY_VERSION", "changed")
    with_primary.reload()
    assert with_primary.corpus_revision != before


# ------------------------------------------------------------------------------------- questions
def test_questions_are_split_only_at_real_question_boundaries():
    assert split_facets("How do I create an ePassport credential and where can I download the app?") == [
        "How do I create an ePassport credential", "where can I download the app?"]
    assert len(split_facets("Are Delhi and Mumbai included?")) == 1
    assert split_facets("I have an ePassport. Can I join?") == ["I have an ePassport. Can I join?"]
    assert len(split_facets("What is NFC? What is consent? What is a selfie? What is DigiLocker?")) == 4
    # A statement about the passenger is not a new question …
    assert len(split_facets("My uncle is retired and has an old tablet. Can we set it up?")) == 1
    # … but "has …" and "was …" with a subject are.
    assert len(split_facets("Is NFC needed, has any extension been confirmed, and can I change the language?")) == 3


def test_parts_beyond_the_limit_are_reported_never_silently_dropped(build):
    r, q = build(), " ".join(f"What is {x}?" for x in ("NFC", "consent", "a selfie", "DigiLocker", "a boarding pass", "a lane", "OTP"))
    plan = r.plan(q)
    assert len(plan.facets) == 5 and plan.unanswered == 2
    assert r.plan("What is NFC?").unanswered == 0


def test_follow_ups_use_only_the_users_own_questions():
    f = analyse("When does it end?", ["Who can join the international trial?"], follow_up=True)[0]
    assert f.scope == "trial" and f.inherited and f.context
    assert analyse("How do I register with Aadhaar on the app for my next trip please?", [])[0].scope == "neutral"


def test_beta_means_a_product_phase_not_a_child():
    from app.rag.query import normalize_query

    assert "son" not in normalize_query("Why is the trial in Beta?").split()
    assert "son" in normalize_query("mera beta jayega").split()


# ---------------------------------------------------------------------------------------- flights
def kinds(r, question, previous=None):
    facet = analyse(question, previous or [], follow_up=bool(previous))[0]
    return facet, r.primary.routes.match(facet.route)


@pytest.mark.parametrize("question,kind,flights", [
    ("Is IndiGo flight 6E 9001 from Mumbai to Singapore eligible?", "listed", ["9001"]),
    ("Is 6E-9001 from BOM to SIN eligible?", "listed", ["9001"]),
    ("क्या मुंबई से सिंगापुर की इंडिगो 6E 9001 उड़ान पात्र है?", "listed", ["9001"]),
    ("Kya IndiGo 9002 Kochi se Doha eligible hai?", "listed", ["9002"]),
    ("Is 6E 9001 from Cochin eligible?", "mismatch", ["9001"]),
    ("Is 6E 9001 to Doha eligible?", "mismatch", ["9001"]),
    ("Is Air India 9001 from Mumbai eligible?", "not_listed", [None]),
    ("Is 6E 1234 eligible?", "not_listed", []),
    ("Is flight 1234 eligible?", "details", []),
    ("Is AI 555 from Hyderabad eligible?", "listed", [None]),
    ("Is AI 555 eligible?", "details", [None]),
    ("Is AI 555 from Mumbai eligible?", "not_listed", [None]),
    ("Is Emirates flight EK 501 eligible?", "airline", []),
    ("Is Air India Express from Hyderabad eligible?", "airline", []),
    ("Can I use Digi Yatra internationally from Pune to Dubai?", "origin", []),
    ("Can I use Digi Yatra from Mumbai to London via Doha?", "transit", []),
    ("Can I use Digi Yatra from Singapore to Mumbai?", "arrival", []),
    ("Can I use IndiGo from Mumbai to Doha with Digi Yatra?", "not_listed", ["9001", "9002"]),
])
def test_flight_verdicts_never_go_beyond_a_row(build, question, kind, flights):
    facet, verdicts = kinds(build(), question)
    assert facet.scope == "trial" and [v.kind for v in verdicts] == [kind]
    assert [x.flight for x in verdicts[0].rows] == flights


def test_domestic_pairs_years_and_internet_connections_are_not_trial_flights(build):
    assert analyse("Can I use Digi Yatra from Delhi to Mumbai?")[0].scope == "domestic"
    assert not analyse("Does AI 2026 matter for my journey?")[0].route.flights
    assert not analyse("Does it need an internet connection?")[0].route.transit


def test_flight_follow_up_keeps_the_rest_of_the_journey(build):
    facet, verdicts = kinds(build(), "What about from Cochin?", ["Is IndiGo eligible from Mumbai to Doha?"])
    assert facet.route.pure and [v.kind for v in verdicts] == ["listed"] and verdicts[0].rows[0].flight == "9002"


# ------------------------------------------------------------------------------------------- chat
def client_for(retriever, tmp_path, fake, **settings):
    from fastapi.testclient import TestClient

    from app.db.migrate import upgrade
    from app.main import create_app

    s = make_settings(tmp_path, **settings)
    upgrade(s.database_url)
    return TestClient(create_app(s, retriever=retriever, llm=fake.client()))


def ask(client, message, **extra):
    r = client.post("/api/v1/chat", json={"message": message, "conversation_id": "priority-test-1"} | extra)
    assert r.status_code == 200, r.text
    return r.json()


def test_flight_answer_is_identical_for_every_provider_and_uses_no_model(build, tmp_path):
    fake = FakeSarvam()
    with client_for(build(), tmp_path, fake) as client:
        answers = [ask(client, "Is my flight 6E 9001 from Mumbai eligible?", provider=p, conversation_id=f"priority-{p}")
                   for p in ("sarvam", "anthropic", "novita")]
    assert not fake.requests and len({a["answer"] for a in answers}) == 1
    a = answers[0]
    assert a["status"] == "answered" and "6E 9001" in a["answer"] and "Don't" not in a["answer"]
    src = a["sources"][0]
    assert src["source_file"] == "synthetic-trial" and src["url"] is None and src["source_tier"] == 1
    assert src["published_on"] == "2030-03-10" and src["source_type"] == "primary_faq" and NAME not in json.dumps(a)


def test_real_time_flight_questions_stay_live_status(build, tmp_path):
    fake = FakeSarvam()
    with client_for(build(), tmp_path, fake) as client:
        assert ask(client, "Is flight 6E 9001 delayed today?")["status"] == "live_status"
        assert ask(client, "What is the flight status of 6E 9001?")["status"] == "live_status"
        details = ask(client, "Is my flight eligible?")
    assert "PNR" in details["answer"] and not details["sources"] and "[1]" not in details["answer"]


def test_closed_window_answer_is_fixed_and_cited(build, tmp_path):
    fake = FakeSarvam()
    with client_for(build(today="2030-05-01"), tmp_path, fake) as client:
        now = ask(client, "Can I use Digi Yatra for international flights today?")
        flight = ask(client, "Is 6E 9001 from Mumbai to Singapore eligible?", conversation_id="priority-test-2")
        hindi = ask(client, "क्या आज अंतरराष्ट्रीय उड़ान में डिजी यात्रा इस्तेमाल कर सकते हैं?", locale="hi",
                    conversation_id="priority-test-3")
    assert not fake.requests
    assert now["status"] == "insufficient_evidence" and "ended on 30 April 2030 [1]" in now["answer"]
    assert now["sources"][0]["source_tier"] == 1 and "domestic" not in now["answer"]
    assert "Yes" not in flight["answer"] and "has ended" in flight["answer"]
    assert "30 अप्रैल 2030" in hindi["answer"]


def test_historical_answer_is_labelled_and_present_tense_claims_are_dropped(build, tmp_path):
    fake = FakeSarvam(lambda _: FakeSarvam.ok("Version 9.8.7 or above was required [S1]. "
                                              "Version 9.8.7 is currently available [S1]."))
    with client_for(build(today="2030-06-01"), tmp_path, fake) as client:
        a = ask(client, "Which app version was required during the 2030 international trial?")
    assert a["answer"].startswith("This trial ran from 1 March 2030 to 30 April 2030 and has ended.")
    assert "was required" in a["answer"] and "currently" not in a["answer"]
    assert "ENDED, HISTORICAL" in fake.requests[0]["messages"][-1]["content"]


def test_question_about_a_later_date_gets_the_documented_limit(build, tmp_path):
    fake = FakeSarvam(lambda _: FakeSarvam.ok("The trial runs from 1 March 2030 to 30 April 2030 [S1]."))
    with client_for(build(), tmp_path, fake) as client:
        a = ask(client, "Will the international trial continue after April 2031?")
    assert "I don't have verified information about an extension" in a["answer"]


def test_personal_wording_is_answered_but_drafts_and_accounts_stay_refused(build, tmp_path):
    fake = FakeSarvam(lambda _: FakeSarvam.ok("Bring the paper ePassport for every check [S1]."))
    with client_for(build(), tmp_path, fake) as client:
        a = ask(client, "Do I need to carry my ePassport?")
        assert a["status"] == "answered" and [s["source_tier"] for s in a["sources"]] == [1]
        draft = ask(client, "Is the leaked international trial version different?", conversation_id="priority-test-4")
        assert draft["status"] in ("insufficient_evidence", "refused") and not draft["sources"]


def test_earlier_assistant_replies_never_override_new_evidence(build, tmp_path):
    fake = FakeSarvam(lambda _: FakeSarvam.ok("Version 9.8.7 or above is required [S1]. Version 1.2.3 is required [S1]."))
    with client_for(build(), tmp_path, fake) as client:
        a = ask(client, "Which app version is required for the trial?", history=[
            {"role": "user", "content": "Which version for the trial?"},
            {"role": "assistant", "content": "Version 1.2.3 is required."}])
    assert "9.8.7" in a["answer"] and "1.2.3" not in a["answer"]
    assert "synthetic-trial" in fake.requests[0]["messages"][-1]["content"]


def test_insufficient_primary_answer_continues_down_the_tiers(build, tmp_path):
    fake = FakeSarvam(lambda _: FakeSarvam.ok("INSUFFICIENT_EVIDENCE"))
    with client_for(build(), tmp_path, fake) as client:
        a = ask(client, "Which app version is required for the trial?")
    assert a["status"] == "insufficient_evidence"
    assert [FakeSarvam.evidence_files(b)[0] for b in fake.requests][:1] == ["synthetic-trial"]


def test_tiers_are_recorded_without_any_question_text(build, tmp_path):
    from sqlalchemy import select

    from app.db.models import InteractionEvent

    with client_for(build(), tmp_path, FakeSarvam()) as client:
        ask(client, "Is 6E 9001 eligible?")
        ask(client, "hello", conversation_id="priority-test-5")
        with client.app.state.db.session() as s:
            assert sorted((e.evidence_tiers or "") for e in s.scalars(select(InteractionEvent))) == ["", "1"]
        report = client.app.state.analytics.report(7)
    assert report["evidence_tiers"] == {"1": 1}


def test_model_free_answers_are_counted_separately_from_ai_requests(build, tmp_path):
    from sqlalchemy import select

    from app.db.models import AIUsage

    fake = FakeSarvam(lambda _: FakeSarvam.ok("Version 9.8.7 or above is required [S1]."))
    with client_for(build(), tmp_path, fake) as client:
        ask(client, "Is 6E 9001 eligible?", provider="novita")
        ask(client, "hello", conversation_id="priority-free-2")  # no sources: not an answer
        usage = client.app.state.ai_usage
        with client.app.state.db.session() as s:
            assert not list(s.scalars(select(AIUsage)))  # no call, tokens or cost recorded
        by_provider = {p["provider"]: p for p in usage.report(7)["providers"]}
        assert by_provider["novita"]["model_free_answers"] == 1 and by_provider["novita"]["requests"] == 0
        assert by_provider["sarvam"]["model_free_answers"] == 0 and usage.report(7)["faq"] == []
        assert not fake.requests
        ask(client, "Which app version is required for the trial?", conversation_id="priority-free-3")
        sarvam = next(p for p in usage.report(7)["providers"] if p["provider"] == "sarvam")
    assert sarvam["requests"] == 1 and sarvam["model_free_answers"] == 0 and len(fake.requests) == 1


def test_cached_answers_cannot_replace_the_primary_document(build, tmp_path):
    with client_for(build(), tmp_path, FakeSarvam()) as client:
        service = client.app.state.chat_service
        service.d.settings = service.d.settings.model_copy(update={"faq_cache_enabled": True})

        class Stored:
            def lookup(self, key, locale):
                return "hit", "Stale cached answer", []

        service.d.faqs = Stored()
        from app.services import chat_service, faq

        question = "Which app version is required for the trial?"
        assert faq.faq_key(question) is None  # only reviewed public questions are ever cacheable
        original, chat_service.faq_key = chat_service.faq_key, lambda q: "listed"
        try:
            a = ask(client, question)
        finally:
            chat_service.faq_key = original
    assert not a["cached"] and "Stale" not in a["answer"]


# -------------------------------------------------------------------------------------- grounding
def test_direct_yes_no_answers_ground_only_with_the_same_polarity():
    ev = "Q: Is the trial open to foreign passport holders?\nA: No. Only Indian passengers can join it."
    ok = ground_answer("No, the trial is not open to foreign passport holders [1].", {1: 0}, [ev], verified_current=frozenset({0}))
    bad = ground_answer("The trial is open to foreign passport holders [1].", {1: 0}, [ev], verified_current=frozenset({0}))
    assert ok.cited_hits == [0] and not bad.cited_hits


def test_dotted_versions_must_match_the_evidence():
    ev = "Version 9.8.7 or above is required for the trial."
    assert ground_answer("Version 9.8.7 is required for the trial [1].", {1: 0}, [ev]).cited_hits
    assert not ground_answer("Version 9.8.6 is required for the trial [1].", {1: 0}, [ev]).cited_hits


# --------------------------------------------------------------- found by the expanded evaluation
def test_flight_code_alone_is_not_a_trial_topic(build, tmp_path):
    r = build()
    for q in ("Is my flight 6E 9001 late today?", "क्या मेरी फ्लाइट 6E 9001 आज लेट है?"):
        assert not r.plan(q).used
    with client_for(r, tmp_path, FakeSarvam()) as client:
        assert ask(client, "क्या मेरी फ्लाइट 6E 9001 आज लेट है?", locale="hi")["status"] == "live_status"


def test_explicit_domestic_outweighs_weak_trial_cues(build):
    for q in ("Foreigners domestic flight ke liye Digi Yatra use kar sakte hain?",
              "Can foreign citizens use Digi Yatra on domestic flights?"):
        plan = build().plan(q)
        assert plan.facets[0].scope == "domestic" and not plan.used
    assert analyse("Can I use my ePassport credential for domestic travel?")[0].scope == "trial"


def test_primary_text_does_not_change_the_other_tiers_scores(build):
    question = "How do I reset the app when the turban check fails?"
    with_primary, without = build(), build(primary=False)
    assert [(h.chunk_id, h.score) for h in with_primary.search(question, 5)] == [
        (h.chunk_id, h.score) for h in without.search(question, 5)]


# ------------------------------------------- general weaknesses found by the independent question set
def test_spelling_tolerance_fixes_domain_words_and_leaves_ordinary_words_alone(build):
    r = build()
    assert r.correct("pasport verson for the triall") == "passport version for the trial"
    assert r.correct("indgo flihgt from dehli") == "indigo flight from delhi"
    for text in ("content refund lounge charge weather", "6E 9001 BOM", "मेरा पासपोर्ट"):
        assert r.correct(text) == text
    assert evidence(r, r.correct("which app verson is requird for the trial"))[1][0].tier == 1


def test_corrected_text_is_only_used_for_matching(build, tmp_path):
    fake = FakeSarvam(lambda _: FakeSarvam.ok("Version 9.8.7 or above is required [S1]."))
    with client_for(build(), tmp_path, fake) as client:
        assert ask(client, "which app verson for the trial?")["sources"][0]["source_tier"] == 1
    assert "which app verson for the trial?" in fake.requests[0]["messages"][-1]["content"]


def test_long_informal_trial_question_still_gets_related_evidence(build):
    plan, hits = evidence(build(), "hello sir my cousin told me yesterday something about bringing the paper epassport "
                                   "for the trial, honestly confused, kindly guide")
    assert hits[0].tier == 1 and "Bring the paper ePassport" in " ".join(h.text for h in hits)
    # A single word that only occurs inside an answer is still not evidence.
    assert not build().plan("Does the trial include journeys by steam train with cheese?").used


def test_synonyms_reach_the_right_record(build):
    _, hits = evidence(build(), "My wife has a British passport, can she join the trial?")
    assert any("foreign passport holders" in h.text for h in hits)


@pytest.mark.parametrize("question,kind,flights", [
    ("6e9001 bom-sin ok for the trial?", "listed", ["9001"]),
    ("6 E 9001 mumbai to singapore trial me chalegi?", "listed", ["9001"]),
    ("is 6E 9001 on the list", "listed", ["9001"]),
    ("Air India Hyderabad to Delhi, is it in the trial?", "not_listed", []),
    ("Is AI 555 from Hyderabad to Mumbai in the trial?", "not_listed", []),
])
def test_naming_a_flight_with_the_trial_is_an_eligibility_question(build, question, kind, flights):
    facet, verdicts = kinds(build(), question)
    assert facet.route.pure and [v.kind for v in verdicts] == [kind]
    assert [x.flight for x in verdicts[0].rows] == flights


def test_several_flights_are_each_checked_against_the_places_named(build):
    _, verdicts = kinds(build(), "Are 6E 9001 from Mumbai to Singapore and 6E 9002 from Cochin to Doha on the trial list?")
    assert [(v.kind, v.flight[1]) for v in verdicts] == [("listed", "9001"), ("listed", "9002")]


def test_domestic_journey_is_never_covered_by_an_all_destinations_row(build, tmp_path):
    with client_for(build(), tmp_path, FakeSarvam()) as client:
        a = ask(client, "Is Air India from Hyderabad to Delhi in the ePassport trial?")
    assert a["answer"].startswith("No. This is a domestic journey.") and "all direct" not in a["answer"]


def test_questions_about_an_extension_also_consult_official_statements(build):
    plan = build().plan("Will the international trial be extended?")
    assert plan.facets[0].status == "partial"  # the dates alone cannot answer it
    assert build().plan("When does the international trial end?").facets[0].status == "covered"


def test_hinglish_and_comma_separated_questions_are_split():
    assert len(split_facets("trial ka version kya hai, aur OTP ki dikkat kaise theek hogi?")) == 2
    assert len(split_facets("which airlines are included, what if my phone dies, and can I upload an itinerary?")) == 3


@pytest.mark.parametrize("question", ["इस वक्त मुंबई के प्रवेश द्वार पर भीड़ कितनी लंबी है?", "How long is the queue right now at Delhi?",
                                      "Mumbai T2 par is waqt bheed kitni hai?"])
def test_live_queue_questions_are_declined_in_every_language(build, tmp_path, question):
    with client_for(build(), tmp_path, FakeSarvam()) as client:
        assert ask(client, question)["status"] == "live_status"


def test_named_beta_is_a_product_phase_and_a_son_stays_a_son():
    from app.rag.query import normalize_query

    for q in ("Why is it labelled Beta?", "The trial is called beta, why?"):
        assert "son" not in normalize_query(q).split(), q
    for q in ("mera beta saath jayega", "Beta ko kaise add karu", "mere Beta ko add karna hai"):
        assert "son" in normalize_query(q).split(), q


def test_unrecognised_hindi_words_are_not_a_complete_match(build):
    from app.rag.tiers import question_terms, unknown_hindi

    question = "ट्रायल वाला पासपोर्ट गुलाबी हाथी के साथ चलेगा?"
    assert question_terms(question) and {"hi:गुलाबी", "hi:हाथी"} <= unknown_hindi(question)
    assert build().plan(question).facets[0].status != "covered"


def test_flight_details_spread_over_sentences_are_checked_together(build):
    facet, verdicts = kinds(build(), "We go Mumbai to Singapore with number 6E-9001. Does the trial list include it?")
    assert facet.route.pure and [(v.kind, v.flight[1]) for v in verdicts] == [("listed", "9001")]


def test_after_the_window_a_current_official_statement_is_always_used(build):
    r = build(official(9, EXTENSION["text"], published=EXTENSION["published"], expires=EXTENSION["expires"],
                       starts=EXTENSION["starts"]), today="2030-05-10")
    _, hits = evidence(r, "I was told the international trial closed in April. What about a journey in June?")
    assert hits[0].tier == 2 and "31 August 2030" in hits[0].text


def test_unclear_direction_is_never_decided_by_the_fixed_answer(build):
    facet = analyse("Air India Hyderabad Mumbai flight, is it in the trial?")[0]
    assert facet.route.unclear and not facet.route.pure
    assert not analyse("Which IndiGo flights from Mumbai or Cochin are eligible?")[0].route.unclear
    for question in ("Air India ki Hyderabad se Mumbai wali flight trial me hai?", "We fly back from Doha into Cochin on IndiGo, trial?"):
        _, verdicts = kinds(build(), question)
        assert [v.kind for v in verdicts][0] in ("not_listed", "arrival")


def test_lasting_records_never_hide_that_the_trial_has_ended(build, tmp_path):
    fake = FakeSarvam(lambda _: FakeSarvam.ok("Bring the paper ePassport for every check [S1]."))
    with client_for(build(today="2030-05-01"), tmp_path, fake) as client:
        lasting = ask(client, "Should I bring the paper ePassport?")
        related = ask(client, "Flying on 3 May, can I use my ePassport credential with the trial?", conversation_id="ended-related-2")
    assert "paper ePassport" in lasting["answer"] and "ended on 30 April 2030" in lasting["answer"]
    assert "ended on 30 April 2030" in related["answer"]


def test_claims_that_digi_yatra_is_only_domestic_get_the_current_summary(build):
    for question in ("Is Digi Yatra only for flights inside India?", "My cousin says it is just for domestic flights, is that right?"):
        plan, hits = evidence(build(), question)
        assert hits[0].tier == 1 and "synthetic international trial" in hits[0].text, question


def test_my_flight_without_details_asks_for_them_instead_of_live_status(build, tmp_path):
    with client_for(build(), tmp_path, FakeSarvam()) as client:
        assert "PNR" in ask(client, "will the international trial cover my flight")["answer"]


def test_passage_relevance_is_remembered_per_index_without_changing_results(build):
    from app.rag.query import intent_match

    r = build(official(10, "Digi Yatra is available at selected airports.", published="2030-02-01", topic="general"))
    questions = ("How do I reset the app when the turban check fails?", "Which airports currently support Digi Yatra?",
                 "Is there a lounge near the gate?", "What is the cost of Digi Yatra?")
    remembered = [[(h.chunk_id, h.score) for h in r.search(q, 5)] for q in questions for _ in range(2)]
    assert r._relevance_cache and all(text in r._indexed_texts for _, text in r._relevance_cache)  # never a question
    r._relevance = lambda intent, text: intent_match(intent, {"text": text})
    assert remembered == [[(h.chunk_id, h.score) for h in r.search(q, 5)] for q in questions for _ in range(2)]
    r.reload()
    assert r._relevance_cache == {}  # removed knowledge cannot outlive its index
