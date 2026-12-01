"""Adaptive evidence selection (made-up passages only)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from app.config import Settings
from app.rag import evidence
from app.rag.embeddings import LexicalEmbedder
from app.rag.factory import build_retriever
from app.rag.phrases import video_link_only
from app.rag.retriever import BM25, RetrievedChunk, Retriever
from app.rag.store import KnowledgeIndex
from tests.conftest import FakeSarvam


def chunk(n, text, **more):
    return {"chunk_id": f"c{n}", "record_id": f"r{n}", "source_file": f"doc{n}.md", "doc_title": f"Doc {n}", "section": f"Part {n}",
            "record_type": "section", "question": None, "text": text, "embed_text": text, "approval_status": "approved",
            "category": "general", "content_hash": f"h{n}", "order": n, "urls": [], "conflict_ids": [],
            "verification_status": "not_applicable", "time_sensitive": False, "as_of": None, **more}


ROWS = [chunk(1, "Lanterns must be handed in at the green desk before boarding."),
        chunk(2, "Umbrellas can be kept in the blue locker for one day."),
        chunk(3, "The green desk also gives out lantern tags."),
        chunk(4, "Bicycles are parked behind the old tower."),
        chunk(5, "Kites may be flown on the north lawn after noon."),
        chunk(6, "Drums are stored in the cellar by the porter.")]


def build(tmp_path, rows=ROWS, **kwargs):
    index = KnowledgeIndex(tmp_path / f"i{len(list(tmp_path.iterdir()))}")
    index.build(rows, LexicalEmbedder())
    return Retriever(index, index.load_embedder(), **kwargs)


def ask(r, question, n=6):
    facet = r.plan(question).facets[0]
    return [h.chunk_id for h in r.lower(question, n, facet=facet)]


def hit(cid, tier=3, score=0.5):
    return RetrievedChunk(cid, f"{cid}.md", cid, cid, cid, None, score, 0, 0, 0, False, None, "not_applicable", [], [], "general",
                          {}, tier=tier)


# ------------------------------------------------------------------------------------------ rules
def test_one_clear_question_needs_little_evidence_and_a_broad_one_gets_more(tmp_path):
    r = build(tmp_path)
    narrow = ask(r, "Where are bicycles parked?")
    assert narrow[0] == "c4" and len(narrow) <= 2
    broad = ask(r, "lanterns green desk umbrellas blue locker drums cellar")
    assert {"c1", "c2", "c6"} <= set(broad) and len(broad) > len(narrow)


def test_the_first_passage_changes_only_for_a_clear_or_higher_priority_match():
    a, b = hit("a"), hit("b")
    assert [h.chunk_id for h in evidence.merge([a], [b, a], {"a": 1.0, "b": 2.9}, fixed=False, trial=False)] == ["a", "b"]
    assert [h.chunk_id for h in evidence.merge([a], [b, a], {"a": 1.0, "b": 3.0}, fixed=False, trial=False)] == ["b", "a"]
    assert [h.chunk_id for h in evidence.merge([a], [b, a], {"a": 1.0, "b": 9.0}, fixed=True, trial=False)] == ["a", "b"]
    official, primary = hit("o", tier=2), hit("p", tier=1)
    assert evidence.merge([a], [official], {"a": 1.0, "o": 1.0}, fixed=False, trial=False)[0].chunk_id == "o"
    assert evidence.merge([a], [official], {"a": 1.0, "o": 0.9}, fixed=False, trial=False)[0].chunk_id == "a"
    # The trial document leads over other sources only for a question about the trial.
    assert evidence.merge([a], [primary], {"a": 1.0, "p": 1.5}, fixed=False, trial=False)[0].chunk_id == "a"
    assert evidence.merge([a], [primary], {"a": 1.0, "p": 1.5}, fixed=False, trial=True)[0].chunk_id == "p"


def test_duplicates_keep_their_first_position_and_known_passages_keep_their_score():
    a, b = hit("a", score=0.9), hit("b", score=0.8)
    merged = evidence.merge([a, b], [hit("c", score=0.1), hit("b", score=0.1), hit("a", score=0.1)], {"a": 1, "b": 1, "c": 1},
                            fixed=True, trial=False)
    assert [(h.chunk_id, h.score) for h in merged] == [("a", 0.9), ("c", 0.1), ("b", 0.8)]
    assert evidence.merge([], [b], {}, fixed=False, trial=False) == [b] and evidence.merge([a], [], {}, fixed=False, trial=False) == [a]


def test_excluded_passages_never_come_back(tmp_path):
    question = "lanterns green desk boarding tags"
    for field in ({"current_use": "excluded"}, {"current_use": "historical"}, {"expires_on": "2020-01-01"},
                  {"effective_from": "2999-01-01"}, {"retain_until": "2020-01-01T00:00:00"}):
        rows = [ROWS[0] | field, *ROWS[1:]]
        assert "c1" not in ask(build(tmp_path, rows), question), field


def test_the_limit_always_applies(tmp_path):
    r = build(tmp_path)
    assert len(ask(r, "lanterns umbrellas bicycles kites drums desk locker tower lawn cellar", 3)) <= 3


# ------------------------------------------------------------------------- safety, settings, rollback
def test_simultaneous_requests_never_mix_their_evidence(tmp_path):
    r = build(tmp_path)
    questions = ["Where are bicycles parked?", "Where can kites be flown?", "Where are drums stored?", "Where do umbrellas go?"] * 15
    expected = [ask(r, q) for q in questions]
    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(lambda q: ask(r, q), questions)) == expected
    before = set(vars(r))
    ask(r, "Where are bicycles parked?")
    assert set(vars(r)) == before and not any("bicycles parked" in str(v) for v in vars(r._pool).values() if isinstance(v, str))


def test_selection_never_calls_a_hosted_embedding_service():
    class Hosted:
        dim = 3

        def embed_documents(self, texts):
            raise AssertionError("private text must not leave this server")

        embed_query = embed_documents

    pool = evidence.LexicalPool(ROWS, Hosted(), BM25)
    scores = pool.scores("Where are bicycles parked?", "Where are bicycles parked?")
    assert scores.argmax() == 3


def test_fixed_selection_is_exactly_the_rule_based_result(tmp_path):
    r = build(tmp_path, adaptive=False)
    question = "lanterns green desk umbrellas blue locker"
    facet = r.plan(question).facets[0]
    assert r._pool is None
    assert r.lower(question, 5, facet=facet) == r._lower_by_rules(question, 5, facet=facet)


def test_the_documented_settings_choose_the_selection(tmp_path, monkeypatch):
    monkeypatch.delenv("EVIDENCE_SELECTION", raising=False)
    index = KnowledgeIndex(tmp_path / "index")
    index.build(ROWS, LexicalEmbedder())
    default = Settings(_env_file=None, index_dir=tmp_path / "index")
    assert (default.evidence_selection, default.evidence_max_passages, default.context_top_k) == ("adaptive", 6, 3)
    assert build_retriever(default, index).adaptive
    monkeypatch.setenv("EVIDENCE_SELECTION", "fixed")
    assert not build_retriever(Settings(_env_file=None, index_dir=tmp_path / "index"), index).adaptive
    monkeypatch.setenv("EVIDENCE_SELECTION", "something else")
    with pytest.raises(ValueError):
        Settings(_env_file=None)


@pytest.mark.parametrize("adaptive,most", [(True, 7), (False, 4)])
def test_the_passage_limit_bounds_what_is_sent(app_factory, retriever, monkeypatch, adaptive, most):
    monkeypatch.setattr(retriever, "adaptive", adaptive)
    if not adaptive:
        monkeypatch.setattr(retriever, "_pool", None)
    fake = FakeSarvam()
    with app_factory(fake) as client:
        for n, question in enumerate(("Where is my data stored, shared, deleted and kept safe?", "The app is crashing, freezing and not working")):
            client.post("/api/v1/chat", json={"message": question, "conversation_id": f"limit-{adaptive}-{n}"})
    assert fake.requests
    for request in fake.requests:
        assert request["messages"][-1]["content"].count("\n<<<\n") <= most


def test_no_embedding_model_is_needed():
    import importlib.util
    import sys

    assert not {"onnxruntime", "sentencepiece", "tokenizers", "torch", "fastembed", "transformers"} & set(sys.modules)
    assert importlib.util.find_spec("app.rag.evidence")


# ------------------------------------------------------------- phrases and rules in the release configuration
def test_a_written_phrase_never_replaces_a_passages_own_question(tmp_path):
    rows = [chunk(1, "Use the green desk.", question="Where do lanterns go?", record_type="faq", search_phrases=["lamp return place"]),
            *ROWS[1:]]
    r = build(tmp_path, rows)
    assert r._phrases.scores("Where do lanterns go?")["c1"] > 0.99 and r._phrases.scores("lamp return place")["c1"] > 0.99


def test_a_bare_video_link_is_never_chosen_by_similar_wording(tmp_path):
    assert video_link_only("https://www.youtube.com/watch?v=abc") and video_link_only("1. https://youtu.be/abc")
    assert not video_link_only("Enrol using the mobile app and your phone: https://youtu.be/abc")
    assert not video_link_only("https://example.org/privacy-policy/")
    rows = [*ROWS, chunk(7, "https://www.youtube.com/watch?v=abc", search_phrases=["how do I polish a lantern"])]
    r = build(tmp_path, rows)
    assert "c7" not in r._phrases.keys and "c7" not in ask(r, "how do I polish a lantern")


@pytest.mark.parametrize("question", [
    "How do I change my car tyre?", "Write me a poem about the sea", "Who won the chess final?", "mujhe ek kahani sunao",
    "आज सोने का दाम क्या है?", "Where can I learn to paint?"])
def test_ordinary_wording_never_makes_an_unrelated_question_relevant(app_factory, question):
    fake = FakeSarvam()
    with app_factory(fake) as client:
        body = client.post("/api/v1/chat", json={"message": question, "conversation_id": "unrelated-question"}).json()
    assert body["status"] == "out_of_scope" and not fake.requests
