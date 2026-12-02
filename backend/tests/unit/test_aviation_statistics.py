"""Aviation statistics stay period-specific, approval-gated and provider-independent."""

from datetime import date
from decimal import Decimal
from time import perf_counter

import pytest
from fastapi.testclient import TestClient

from app.cli import cmd_ensure_index
from app.db.migrate import upgrade
from app.db.models import OfficialRecord
from app.db.session import Database
from app.main import create_app
from app.rag.store import KnowledgeIndex
from app.services import aviation as answers
from app.services.numbers import indian_group, quantity, requested_scale
from app.sync import job
from app.sync.aviation import (
    DOMESTIC,
    INTERNATIONAL,
    exact_value,
    extract_html,
    financial_year,
    observation,
    parse_economic_survey,
)
from app.sync.publish import active_publication, build_index, publication_records
from app.sync.review import build_groups
from app.sync.sources import SOURCES, interval_days
from ingestion.corpus import load_corpus
from tests.conftest import FakeSarvam, make_settings
from tests.unit.test_official_sync import Site

PERFORMANCE = """
<main><h2>Expanding Airports and Connectivity</h2>
<p>India’s airport network increased from 74 airports in 2014 to 164 in 2025.</p>
<h2>Supporting Passenger and Cargo Movement</h2>
<p>Scheduled domestic airlines carried 165.5 million passengers in financial year 2024–25, compared with
153.7 million in 2023–24, representing growth of 7.7%. International routes served by scheduled Indian and
foreign carriers carried 74.14 million passengers in 2024–25, compared with 66.8 million in the preceding
financial year.</p></main>
"""
SPEC = SOURCES["moca-performance"]


@pytest.mark.parametrize(("raw", "unit", "expected"), [
    ("1.4", "lakh", "140000"), ("2.4", "crore", "24000000"), ("74.14", "million", "74140000"),
    ("1.01", "billion", "1010000000"), ("4,86,264", "number", "486264"), ("55.70", "percent", "55.70"),
])
def test_exact_unit_conversion(raw, unit, expected):
    assert exact_value(raw, unit) == Decimal(expected)
    with pytest.raises(ValueError):
        exact_value("1,2,3", unit)


def test_economic_table_rejects_missing_columns_and_excludes_undated_provisional_cutoff():
    sample = """Table 1.29: Growth of Civil Aviation
2013-14 2014-15(P)
1. Total fleet strength (number) 395.0 409.0
3. Number of passengers
carried (lakh)
764.4 874.1
Total at Indian airports 1689.2 1901.3
Scheduled Indian Operators
P: Provisional"""
    spec = SOURCES["economic-survey-aviation"]
    rows = parse_economic_survey(spec, [sample])
    assert len(rows) == 3 and {r.extra["observation"]["period_end"] for r in rows} == {"2014-03-31"}
    assert parse_economic_survey(spec, [sample.replace("1689.2 1901.3", "1689.2")]) == []


@pytest.mark.parametrize(("question", "metric", "scope", "kind"), [
    ("How many domestic air passengers travelled in India in FY 2024–25?", "passengers_carried", "domestic", "fy"),
    ("India mein international flyers kitne hain?", "passengers_carried", "international", None),
    ("भारत में हर साल कितने घरेलू हवाई यात्री सफर करते हैं?", "passengers_carried", "domestic", "fy"),
    ("January 2025 monthly domestic passenger traffic in India", "airport_throughput", "domestic", "month"),
    ("Digi Yatra ko kitne passengers use kar chuke hain?", "dy_journeys", None, None),
    ("Digi Yatra ko kitne log use kar chuke hain?", "dy_users", None, None),
    ("How many operational airports are there in India?", "operational_airports", None, None),
    ("How has Indian aviation grown over the past five years?", "airport_throughput", None, "fy"),
])
def test_intent_routing(question, metric, scope, kind):
    query = answers.parse(question)
    assert (query.metric, query.scope, query.period_type) == (metric, scope, kind)


@pytest.mark.parametrize("question", [
    "Will my IndiGo flight 6E 1291 be eligible for the international Digi Yatra trial?",
    "Can I use Aadhaar for domestic Digi Yatra registration?", "How do I download Digi Yatra?",
    "How do I use the e-gate when face authentication fails?", "How many international passengers today?",
    "Who scored in the cricket match?", "Which Delhi airport terminal supports Digi Yatra?",
    "How many domestic passengers flew in the United States in FY 2024–25?",
])
def test_passenger_and_unrelated_questions_stay_on_original_route(question):
    assert answers.parse(question) is None


def test_statistics_review_revision_release_and_provider_shared_route(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(answers, "india_today", lambda: date(2026, 12, 2))
    settings = make_settings(tmp_path, official_knowledge_serving_enabled=True, knowledge_auto_publish_enabled=False)
    upgrade(settings.database_url)
    db = Database(settings.database_url)

    def collect(content):
        fetcher = Site({SPEC.url: content}).fetcher(settings)
        try:
            run = job.SyncJob(settings, db, fetcher=fetcher)
            assert run.run(force=[SPEC.source_id]) == 0
            return run
        finally:
            fetcher.close()

    assert collect(PERFORMANCE).stats.new_records == 6
    assert collect(PERFORMANCE).stats.new_records == 0
    assert set(interval_days(s.cadence, settings) for s in SOURCES.values()) == {7, 14}
    groups = build_groups(db, settings.knowledge_corpus_dir)
    assert sum(len(g["record_ids"]) for g in groups if g["relevance"]["label"] == "structured statistic") == 6
    assert active_publication(db) is None
    parent = answers.parse("How many domestic passengers travelled in India in FY 2024–25?")
    assert answers.answer(db, parent, "", "en") is None
    with db.session() as session:
        rows = session.query(OfficialRecord).all()
    for row in rows:
        job.review_record(db, row.id, "verified", "Synthetic Reviewer")
    assert answers.answer(db, parent, "", "en") is None  # verified without publication
    assert job.SyncJob(settings, db).run(publish_only=True) == 0
    pub = active_publication(db)
    loaded, meta = load_corpus(settings.knowledge_corpus_dir)
    index = build_index(settings, tmp_path / "stats", loaded, meta, publication_records(db, pub), pub)
    assert index.meta()["chunk_count"] == len(loaded) and pub.record_count == 6

    assert cmd_ensure_index(settings) == 0
    startup_index = KnowledgeIndex(settings.index_dir, settings.index_table)
    assert startup_index.meta()["chunk_count"] == len(loaded)
    assert startup_index.meta()["publication_id"] == pub.id
    assert cmd_ensure_index(settings) == 0
    assert "(no rebuild)" in capsys.readouterr().out

    price = FakeSarvam()
    application = create_app(settings, llm=price.client())

    def ask(client, message, provider="sarvam", locale="en"):
        response = client.post("/api/v1/chat", json={"message": message, "conversation_id": "aviation-test",
                                                    "provider": provider, "locale": locale})
        assert response.status_code == 200
        return response.json()

    with TestClient(application) as client:
        elapsed = []
        for provider in ("sarvam", "anthropic", "novita"):
            start = perf_counter()
            resp = ask(client, "How many domestic passengers travelled in India in FY 2024–25?", provider)
            elapsed.append((perf_counter() - start) * 1000)
            assert resp["status"] == "answered" and resp["provider"] == provider and resp["model"] is None
            assert "16.55 crore" in resp["answer"]
            assert resp["sources"][0]["url"] == SPEC.url
        resp = ask(client, "How many international passengers travelled from India in a year?")
        assert "**7.414 crore international passengers**" in resp["answer"]
        assert "FY 2024–25" in resp["answer"] and "both directions" in resp["answer"]
        assert resp["sources"][0]["url"] == SPEC.url and resp["model"] is None
        resp = ask(client, "How many international passengers travelled from India in a year? Give it in millions.")
        assert "74.14 million" in resp["answer"]
        resp = ask(client, "How many domestic passengers travelled in India in FY 2024–25?")
        resp = ask(client, "What about international passengers?")
        assert "7.414 crore" in resp["answer"]
        resp = ask(client, "And the previous year?")
        assert "6.68 crore" in resp["answer"]
        resp = ask(client, "How much did that increase?")
        assert "6.68 crore" in resp["answer"] and "+10.99%" in resp["answer"]
        resp = ask(client, "भारत में वित्तीय वर्ष २०२४–२५ में घरेलू यात्री कितने थे?", locale="hi")
        assert "16.55 करोड़" in resp["answer"]
        resp = ask(client, "How much did international passenger traffic grow in India in FY 2024–25?")
        assert "6.68 crore" in resp["answer"] and "+10.99%" in resp["answer"]
        resp = ask(client, "How many domestic passengers travelled in India in calendar year 2024?")
        assert resp["status"] == "insufficient_evidence"
        resp = ask(client, "How many domestic passengers travelled in India in FY 2025–26?")
        assert "Closest available period" in resp["answer"]
        assert "16.55 crore" in resp["answer"]
    assert not price.requests
    print("Isolated HTTP deterministic response latencies in milliseconds:", [round(t, 1) for t in elapsed])

    assert collect(PERFORMANCE.replace("165.5", "165.6")).stats.updated_records == 1
    text, _ = answers.answer(db, parent, "", "en")
    assert "16.55 crore" in text
    with db.session() as session:
        revised = session.query(OfficialRecord).filter_by(status="pending_review").one()
    job.review_record(db, revised.id, "verified", "Synthetic Reviewer")
    assert answers.answer(db, parent, "", "en")[0].find("16.55") == -1  # superseded row withheld
    assert job.SyncJob(settings, db).run(publish_only=True) == 0
    assert "16.56 crore" in answers.answer(db, parent, "", "en")[0]


def test_comparison_scopes_are_distinct():
    a = observation(SPEC, "passengers_carried", "165.5", "million", financial_year(2024), scope="domestic",
                    series="carrier", definition=DOMESTIC, table="sample", period_type="fy")
    b = observation(SPEC, "passengers_carried", "74.14", "million", financial_year(2024), scope="international",
                    series="carrier", definition=INTERNATIONAL, table="sample", period_type="fy")
    assert a.record_key != b.record_key and a.content_hash != b.content_hash
    assert len(extract_html(SPEC, PERFORMANCE.encode())) == 6


@pytest.mark.parametrize(("amount", "expected"), [
    ("100000", "1 lakh"), ("1000000", "10 lakh"), ("10000000", "1 crore"),
    ("74140000", "7.414 crore"), ("165500000", "16.55 crore"),
    ("1000000000", "100 crore"), ("-7340000", "-73.4 lakh"), ("2345", "2,345"),
])
def test_display_quantity(amount, expected):
    value = Decimal(amount)
    assert quantity(value) == expected
    number, _, unit = expected.partition(" ")
    scale = {"lakh": 100_000, "crore": 10_000_000}.get(unit, 1)
    assert Decimal(number.replace(",", "")) * scale == value


def test_numeric_unit_preferences_and_qualifiers():
    assert indian_group(Decimal("30874472")) == "3,08,74,472"
    assert quantity(Decimal("30874472"), exact=True) == "3,08,74,472"
    assert quantity(Decimal("74140000"), scale=requested_scale("Show it in millions.")) == "74.14 million"
    assert quantity(Decimal("74140000"), hi=True) == "7.414 करोड़"
    data = {"value": "110000000", "reported_unit": "million", "qualifier": "more than"}
    assert answers._shown(data) == "more than 11 crore"
    assert answers._shown(data, True) == "11 करोड़ से अधिक"
    assert answers._shown({**data, "qualifier": "approximately"}) == "approximately 11 crore"
    assert answers._shown({**data, "qualifier": "at least"}) == "at least 11 crore"
    assert answers._shown({"value": "55.70", "reported_unit": "percent", "qualifier": ""}) == "55.7%"
