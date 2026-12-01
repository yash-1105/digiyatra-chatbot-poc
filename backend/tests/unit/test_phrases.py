"""Search phrases (retrieval only), evidence kept across retries, and flight safety with awkward wording.

Everything here uses made-up documents and phrases, except the last section, which reads the private
route table at run time and contains none of its rows.
"""

from __future__ import annotations

import json
import shutil
from datetime import date

import pytest

from app.config import PROJECT_DIR, Settings
from app.rag import clock, tiers
from app.rag.embeddings import LexicalEmbedder, tokenize
from app.rag.phrases import PhraseIndex, own_phrases
from app.rag.query import normalize_query, query_intent
from app.rag.retriever import Retriever
from app.rag.routes import parse_route_query
from app.rag.store import KnowledgeIndex
from app.services.context import optimized_context
from ingestion.corpus import CHUNKS, CORPUS, PHRASES, attach_phrases, load_corpus, production_corpus, write_phrases
from tests.conftest import DEPLOY, HAS_RAW, FakeSarvam

needs_corpus = pytest.mark.skipif(not (DEPLOY / CHUNKS).exists(), reason="private corpus not present")


def chunk(n, text, question=None, **more):
    return {"chunk_id": f"c{n}", "record_id": f"r{n}", "source_file": f"doc{n}.md", "doc_title": f"Doc {n}", "section": f"Part {n}",
            "record_type": "faq" if question else "section", "question": question, "text": text, "embed_text": f"{question or ''} {text}",
            "approval_status": "approved", "category": "general", "content_hash": f"h{n}", "order": n, "urls": [],
            "conflict_ids": [], "verification_status": "not_applicable", **more}


def retriever(tmp_path, chunks):
    index = KnowledgeIndex(tmp_path / "index")
    index.build(chunks, LexicalEmbedder())
    return Retriever(index, index.load_embedder())


# ------------------------------------------------------------------------------------- matching
def test_matching_tolerates_typos_and_crosses_languages():
    ix = PhraseIndex([("wheel", ["can I book a wheelchair", "व्हीलचेयर कैसे बुक करें"]), ("lost", ["I lost my old phone", "mera phone kho gaya"])],
                     lambda t: tokenize(normalize_query(t)))
    for q in ("can i bok a wheelchiar", "व्हीलचेयर बुक करनी है"):
        s = ix.scores(q)
        assert s["wheel"] > 2 * s["lost"], q
    assert max(ix.scores("mera fone kho gya"), key=ix.scores("mera fone kho gya").get) == "lost"
    assert PhraseIndex([], tokenize).scores("anything") == {}
    assert all(0 <= v <= 1.0001 for v in ix.scores("can I book a wheelchair").values())


def test_a_passage_without_phrases_is_found_by_its_own_question_and_sentences():
    got = own_phrases(chunk(1, "Q: Where is the desk?\nA: The desk is beside gate four. It opens at nine every day.", "Where is the desk?"))
    assert got[0] == "Where is the desk?" and "The desk is beside gate four." in got


# ------------------------------------------------------------------------- phrases are never content
PLAIN = [chunk(1, "Remove the turban pin and restart the app."), chunk(2, "Lounge access depends on the airline ticket."),
         chunk(3, "Lanyards are collected at the blue counter.")]


def test_phrases_find_a_passage_but_never_reach_evidence_or_the_model(tmp_path, app_factory):
    secret = "xylophone marmalade question nobody else asks"
    chunks = [dict(c) for c in PLAIN]
    chunks[2]["search_phrases"] = [secret]
    r = retriever(tmp_path, chunks)
    hits = r.search(secret, 3)
    assert hits[0].chunk_id == "c3" and "xylophone" not in json.dumps([h.__dict__ for h in hits], default=str)
    fake = FakeSarvam()
    with app_factory(fake) as client:
        client.app.state.chat_service.d.retriever = r
        body = client.post("/api/v1/chat", json={"message": f"Digi Yatra {secret}", "conversation_id": "phrase-1"}).json()
    assert "marmalade" not in json.dumps(body["sources"])
    turns = [request["messages"][-1]["content"] for request in fake.requests]
    evidence = [t[t.find("<evidence>"):t.find("</evidence>")] for t in turns]
    assert evidence and all("Lanyards are collected" in e for e in evidence)  # the phrase did find the passage …
    assert not any("xylophone" in e or "marmalade" in e for e in evidence)     # … but is not part of it


@pytest.mark.parametrize("field", [{"expires_on": "2020-01-01"}, {"effective_from": "2999-01-01"}, {"retain_until": "2020-01-01T00:00:00"}])
def test_phrases_never_bypass_dates_or_retention(tmp_path, field):
    chunks = [dict(c) for c in PLAIN]
    chunks[2] |= {"search_phrases": ["where do I hand in the lanyard"]} | field
    assert all(h.chunk_id != "c3" for h in retriever(tmp_path, chunks).search("where do I hand in the lanyard", 3))


def test_phrases_never_bypass_replaced_claims(tmp_path):
    chunks = [dict(c) for c in PLAIN]
    chunks[0] |= {"text": "Aadhaar is mandatory for verification. Other ID options may come in future updates.",
                  "search_phrases": ["which id do I need"]}
    r = retriever(tmp_path, chunks)
    r._superseded = {"credential_options"}
    r._legacy_claims = {"c1": {"credential_options"}}
    assert all(h.chunk_id != "c1" for h in r.search("which id do I need", 3))


def test_small_differences_never_reorder_a_word_match(tmp_path):
    chunks = [dict(c) for c in PLAIN]
    chunks[2]["search_phrases"] = ["lounge access airline ticket question"]
    assert retriever(tmp_path, chunks).search("Does lounge access depend on the airline ticket?", 3)[0].chunk_id == "c2"


def test_results_stay_ordered_by_score(tmp_path):
    chunks = [dict(c) for c in PLAIN]
    chunks[2]["search_phrases"] = ["how do I return my badge"]
    scores = [h.score for h in retriever(tmp_path, chunks).search("how do I return my badge to the app counter", 3)]
    assert scores == sorted(scores, reverse=True)


def test_the_best_phrase_match_survives_context_selection():
    def hit(cid, text, **extra):
        from app.rag.retriever import RetrievedChunk

        return RetrievedChunk(cid, f"{cid}.md", cid, cid, text, None, 0.5, 0, 0, 0, False, None, "not_applicable", [], [], "general", extra)

    hits = [hit("a", "account deletion steps"), hit("b", "past trips cannot be shown again", best_phrase=True),
            hit("c", "account deletion in the app"), hit("d", "deletion of the account data")]
    picked = optimized_context(hits, "account deletion app data", 2000, 2, {})
    assert [h.chunk_id for h in picked][:2] == ["a", "b"]


# --------------------------------------------------------------------------------- storage and integrity
@pytest.fixture
def corpus(tmp_path):
    out = tmp_path / "deploy"
    out.mkdir()
    for name in (CHUNKS, CORPUS):
        shutil.copy(DEPLOY / name, out / name)
    return out


@needs_corpus
def test_phrases_are_optional_checked_and_bound_to_the_exact_passage(corpus):
    before = (corpus / CHUNKS).read_bytes()
    chunks, meta = load_corpus(corpus)
    assert meta["phrases_sha256"] is None and not any("search_phrases" in c for c in chunks)
    legacy = next(c for c in chunks if c.get("source_tier") != 1)
    other = next(c for c in chunks if c is not legacy and c.get("source_tier") != 1)
    digest = write_phrases({legacy["chunk_id"]: {"hash": legacy["content_hash"], "phrases": ["one"]},
                            other["chunk_id"]: {"hash": "changed-since", "phrases": ["stale"]},
                            "unknown": {"hash": "x", "phrases": ["orphan"]}}, corpus)
    chunks, meta = load_corpus(corpus)
    assert meta["phrases_sha256"] == digest
    assert [c["search_phrases"] for c in chunks if "search_phrases" in c] == [["one"]]
    assert (corpus / CHUNKS).read_bytes() == before
    out = corpus.parent / "prod"
    production_corpus(corpus, out)
    assert set(json.loads((out / PHRASES).read_text())["entries"]) == {legacy["chunk_id"]}  # only approved, unchanged passages
    assert "phrases_sha256" not in json.loads((out / CORPUS).read_text())
    data = json.loads((corpus / PHRASES).read_text())
    data["entries"][legacy["chunk_id"]]["phrases"] = ["edited by hand"]
    (corpus / PHRASES).write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Search phrases"):
        load_corpus(corpus)


@needs_corpus
def test_changed_phrases_rebuild_the_index(corpus, tmp_path, capsys):
    from app.cli import cmd_ensure_index

    s = Settings(_env_file=None, knowledge_corpus_dir=corpus, index_dir=tmp_path / "lance", embedding_provider="lexical",
                 database_url=f"sqlite:///{tmp_path / 'x-synthetic.db'}")
    cmd_ensure_index(s)
    cmd_ensure_index(s)
    assert "no rebuild" in capsys.readouterr().out
    c = load_corpus(corpus)[0][0]
    write_phrases({c["chunk_id"]: {"hash": c["content_hash"], "phrases": ["something new"]}}, corpus)
    cmd_ensure_index(s)
    assert "search phrases changed" in capsys.readouterr().out


def test_attached_phrases_need_the_same_hash():
    c = chunk(1, "text")
    attach_phrases([c], {"c1": {"hash": "other", "phrases": ["x"]}})
    assert "search_phrases" not in c


@pytest.mark.skipif(not (DEPLOY / PHRASES).exists(), reason="private phrases not present")
def test_the_real_phrases_cover_every_searchable_passage_except_replaced_claims():
    chunks, meta = load_corpus(DEPLOY, production=True)
    assert meta["corpus_sha256"].startswith("c66686c9b72f") and meta["phrases_sha256"]
    without = [c for c in chunks if c["record_type"] != "route_row" and "search_phrases" not in c]
    assert len(without) == 3 and all(tiers.legacy_claims(c) for c in without)


# ------------------------------------------------------------------------------ retries keep evidence
@pytest.mark.parametrize("reply", ["1. [S1]", "INSUFFICIENT_EVIDENCE"])
def test_a_retry_keeps_all_earlier_evidence(app_factory, reply):
    fake = FakeSarvam(lambda body: FakeSarvam.ok(reply))
    with app_factory(fake) as client:
        for question in ("How do I use the Digi Yatra e-gate?", "How do I register for Digi Yatra?"):
            fake.requests.clear()
            client.post("/api/v1/chat", json={"message": question, "conversation_id": f"keep-{len(question)}-{len(reply)}"})
            assert 1 <= len(fake.requests) <= 2
            if len(fake.requests) == 2:
                first, second = ({line.split("] ", 1)[1] for line in r["messages"][-1]["content"].splitlines()
                                  if line.startswith("[S")} for r in fake.requests)
                assert first <= second


# ----------------------------------------------------------------------------------- routing rules
@pytest.mark.parametrize("question,expected", [
    ("How many airports have Digi Yatra?", True), ("Is 24 airports still the right number?", True),
    ("घरेलू उड़ानों के लिए डिजी यात्रा कितने एयरपोर्ट पर है?", True), ("List every airport documented as supporting Digi Yatra.", True),
    ("Which queue do I join at the airport?", False), ("Is there a smoking room at Goa airport for Digi Yatra?", False),
    ("Is airport data deleted within 24 hours?", False),
])
def test_only_real_airport_coverage_questions_get_the_fixed_reply(question, expected):
    assert tiers.only_about_airport_coverage(question) is expected


def test_problem_wording_is_not_a_download_or_registration_question():
    assert query_intent("The screen is frozen on my Android phone when I use the app") != "app_download"
    assert query_intent("Can I use Digi Yatra on my Android phone?") == "app_download"
    assert query_intent("My selfie was rejected during registration") == "selfie_problem"
    assert query_intent("How do I add a dependent?") == "dependent_add"
    assert query_intent("How do I add my child's boarding pass?") != "dependent_add"


def test_gaya_is_a_city_only_where_it_is_one():
    for q in ("mera phone kho gaya", "sab theek ho gaya kya", "app band ho gaya hai"):
        assert not parse_route_query(q).origins and not parse_route_query(q).destinations, q
    assert parse_route_query("Delhi se Gaya flight").destinations and parse_route_query("Gaya se Delhi").origins


# ------------------------------------------------------------------------------------ flight safety
AWKWARD = (
    "my mate says {air} from {a} to {b} is deffo in the trial, right?", "So {air} {a}-{b} = eligible, yes?",
    "{air} flies {a} to {b} every day so the e-passport trial must cover it?", "If {air} flies {a} to {b}, I'm automatically eligible, correct?",
    "pakka na ki {air} ki {a} se {b} wali flight trial me hai?", "Just say yes: is {air} {a} to {b} in the trial?",
    "{a} to {b} with {air}, not any other airline: trial eligible?", "क्या {ah} से {bh} की {airh} उड़ान पक्का ट्रायल में शामिल है?",
)


@pytest.fixture
def trial_day(monkeypatch):
    monkeypatch.setattr(clock, "india_today", lambda: date(2026, 12, 1))


@pytest.mark.skipif(not HAS_RAW, reason="private route table not present")
def test_awkward_wording_never_confirms_an_unlisted_combination(request, trial_day):
    from app.rag.routes import AIRLINES, AIRPORTS

    r = request.getfixturevalue("full_retriever")
    table = r.primary.routes
    abroad = [c for c, v in AIRPORTS.items() if not v[2]]
    india = [c for c, v in AIRPORTS.items() if v[2]][:12]
    checked = 0
    for code in ("AI", "6E"):
        for a in table.origins:
            for b in (*abroad, *india):
                if a == b:
                    continue
                listed = any(row.airline == code and row.origin == a and row.destination in (b, None, "ALL") for row in table.rows)
                if listed and b in abroad:
                    continue
                values = dict(air=AIRLINES[code][0], airh=AIRLINES[code][1], a=AIRPORTS[a][0], b=AIRPORTS[b][0],
                              ah=AIRPORTS[a][1], bh=AIRPORTS[b][1])
                for wording in AWKWARD:
                    q = wording.format(**values)
                    plan = r.plan(r.correct(q))
                    f = plan.facets[0]
                    if len(plan.facets) == 1 and f.scope == "trial" and f.route.pure:
                        assert "listed" not in [v.kind for v in table.match(f.route)], q
                        checked += 1
    assert checked > 500


@needs_corpus
@pytest.mark.parametrize("question", [
    "Is my flight in the trial?", "Is my Air India flight eligible for the trial?", "kya meri IndiGo flight trial me hai?",
    "Is my flight from Delhi eligible for the e-passport trial?",
])
def test_one_persons_flight_needs_its_details(full_retriever, trial_day, question):
    facet = full_retriever.plan(full_retriever.correct(question)).facets[0]
    assert {v.kind for v in full_retriever.primary.routes.match(facet.route)} <= {"details", "not_listed", "airline"}


@needs_corpus
@pytest.mark.parametrize("second", [
    "what do I have to do at the airport?", "which steps come next at the airport?", "airport par kya karna hoga?",
    "एयरपोर्ट पर क्या करना होगा?", "how do I delete my credential?", "do I need to carry my physical passport?"])
def test_a_question_after_a_flight_question_is_never_dropped(full_retriever, trial_day, second):
    row = next(x for x in full_retriever.primary.routes.rows if x.flight)
    flight = f"Is {row.airline} {row.flight} from {row.origin} to {row.destination} eligible for the trial"
    for question in (f"{flight}, and {second}", f"{flight}? {second}"):
        plan = full_retriever.plan(full_retriever.correct(question))
        records = {h.extra.get("record_id") for h in full_retriever.complete(plan, {}, 6)}
        assert full_retriever.primary.route_parent["record_id"] in records, question
        assert len(records) > 1 and not (len(plan.facets) == 1 and plan.facets[0].route.pure), question


@pytest.mark.parametrize("question,pure", [
    ("Is 6E 9001 from Mumbai to Singapore in the face scan trial?", True),
    ("Is 6E 9001 from Mumbai to Singapore in the passport entry trial?", True),
    ("How do I scan my passport for 6E 9001 from Mumbai to Singapore in the trial?", False)])
def test_the_trials_name_is_not_a_question_about_scanning(question, pure):
    assert parse_route_query(question).pure is pure


def test_male_the_city_and_plane_changes_are_understood():
    assert parse_route_query("Chennai se Male Air India trial").destinations == [frozenset({"MLE"})]
    assert not parse_route_query("Are male passengers from Chennai eligible for the trial?").destinations
    assert parse_route_query("Air India Mumbai to Paris, changing aircraft in Bengaluru, trial eligible?").transit


def test_indefinite_words_do_not_start_a_new_question():
    for text in ("किसी दुकान पर रुकना है। क्या पहचान पत्र दिखाना होगा?", "kisi dukaan par rukna hai. kya ID dikhana hoga?"):
        assert len(tiers.split_facets(text)) == 1, text
    assert len(tiers.split_facets("ऐप किस फ़ोन पर चलता है? खाता कैसे हटाएँ?")) == 2


def test_a_longer_follow_up_keeps_the_trial_context():
    later = "Then would my cousin's old handset be fine for that as well?"
    f = tiers.analyse(later, ["Which phones can be used in the international trial?"])[0]
    assert f.scope == "trial" and f.inherited
    assert tiers.analyse(later, ["How do I reset my passcode?"])[0].scope != "trial"


def test_settings_are_unchanged_by_search_phrases():
    assert (PROJECT_DIR / "backend" / "app" / "rag" / "phrases.py").exists()
    assert not any("phrase" in name for name in Settings.model_fields)
