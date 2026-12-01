"""Review decisions about original passages (made-up corpus). Outdated text must never quietly come back."""

from __future__ import annotations

import hashlib
import json

import pytest

from app.cli import cmd_ensure_index
from app.config import Settings
from app.rag.embeddings import LexicalEmbedder
from app.rag.retriever import Retriever
from app.rag.store import KnowledgeIndex
from ingestion.corpus import (
    CHUNKS,
    CORPUS,
    ELIGIBILITY,
    load_corpus,
    production_corpus,
    write_eligibility,
)


def chunk(n, text, **more):
    return {"chunk_id": f"c{n}", "record_id": f"r{n}", "source_file": f"doc{n}.md", "doc_title": f"Doc {n}", "section": f"Part {n}",
            "record_type": "section", "question": None, "text": text, "embed_text": f"Doc {n} > Part {n}\n{text}",
            "approval_status": "approved", "category": "general", "content_hash": f"h{n}", "order": n, "urls": [], "conflict_ids": [],
            "verification_status": "not_applicable", "time_sensitive": False, "as_of": None, **more}


ROWS = [chunk(1, "Lanterns must be handed in at the green desk."),
        chunk(2, "- Lanterns are collected quickly.\n- No lantern is ever checked by staff.\n- Queues are short."),
        chunk(3, "Lanterns will be accepted at the pier next spring."),
        chunk(4, "Primary lantern rule.", source_tier=1, record_type="faq", question="What is the lantern rule?", scope="trial",
              publication_date="2030-01-01")]
GOOD = {"c1": {"hash": "h1", "class": "SUPERSEDED", "action": "exclude"},
        "c2": {"hash": "h2", "class": "CONFLICTING", "action": "trim", "remove": ["- No lantern is ever checked by staff.\n"]},
        "c3": {"hash": "h3", "class": "HISTORICAL_ONLY", "action": "historical"}}


@pytest.fixture
def corpus(tmp_path):
    out = tmp_path / "deploy"
    out.mkdir()
    body = "".join(json.dumps(r) + "\n" for r in ROWS)
    (out / CHUNKS).write_text(body)
    (out / CORPUS).write_text(json.dumps({
        "corpus_sha256": hashlib.sha256(body.encode()).hexdigest(), "chunk_count": 4, "document_count": 4,
        "approval": {"local_test_documents": []}, "documents": [{"source_file": r["source_file"]} for r in ROWS],
        "excluded_documents": [], "chunks_by_tier": {"1": 1, "3": 3}, "conflicts": []}))
    return out


def search(corpus, tmp_path, query="lanterns collected accepted handed desk pier queues", **kwargs):
    index = KnowledgeIndex(tmp_path / f"i{len(list(tmp_path.iterdir()))}")
    index.build([r for r in load_corpus(corpus)[0] if r.get("source_tier") != 1], LexicalEmbedder())
    r = Retriever(index, index.load_embedder())
    return r, {h.chunk_id: h.text for h in r.search(query, 10, **kwargs)}


def test_without_decisions_nothing_changes(corpus, tmp_path):
    chunks, meta = load_corpus(corpus)
    assert meta["eligibility_sha256"] is None and [c["text"] for c in chunks] == [r["text"] for r in ROWS]
    assert set(search(corpus, tmp_path)[1]) == {"c1", "c2", "c3"}


def test_each_decision_changes_only_current_answers_and_never_the_stored_corpus(corpus, tmp_path):
    before = (corpus / CHUNKS).read_bytes()
    digest = write_eligibility(GOOD, corpus)
    assert load_corpus(corpus)[1]["eligibility_sha256"] == digest
    r, current = search(corpus, tmp_path)
    assert set(current) == {"c2"}
    assert current["c2"] == "- Lanterns are collected quickly.\n- Queues are short."  # only the exact claim is withheld
    assert "c1" not in search(corpus, tmp_path, archive=True)[1] and "c3" in search(corpus, tmp_path, archive=True)[1]
    assert r.approved_passage("doc1.md", section="Part 1") is None and r.approved_passage("doc2.md", section="Part 2")
    assert (corpus / CHUNKS).read_bytes() == before


@pytest.mark.parametrize("key,rule", [
    ("c1", {"hash": "changed", "class": "SUPERSEDED", "action": "exclude"}),            # the passage changed
    ("gone", {"hash": "h1", "class": "SUPERSEDED", "action": "exclude"}),               # the passage no longer exists
    ("c4", {"hash": "h4", "class": "SUPERSEDED", "action": "exclude"}),                 # never for the primary document
    ("c1", {"hash": "h1", "class": "SUPERSEDED", "action": "delete"}),                  # unknown action
    ("c2", {"hash": "h2", "class": "CONFLICTING", "action": "trim"}),                   # nothing named
    ("c2", {"hash": "h2", "class": "CONFLICTING", "action": "trim", "remove": ["not in the passage"]}),
    ("c2", {"hash": "h2", "class": "CONFLICTING", "action": "trim", "remove": ["antern"]}),  # not unique
])
def test_a_decision_that_does_not_fit_exactly_stops_loading(corpus, key, rule):
    write_eligibility({key: rule}, corpus)
    with pytest.raises(ValueError, match="[Rr]eview|trim decision"):
        load_corpus(corpus)


def test_a_hand_edited_file_stops_loading(corpus):
    write_eligibility(GOOD, corpus)
    data = json.loads((corpus / ELIGIBILITY).read_text())
    del data["entries"]["c1"]
    (corpus / ELIGIBILITY).write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Eligibility"):
        load_corpus(corpus)


def test_production_copies_keep_the_decisions(corpus, tmp_path):
    digest = write_eligibility(GOOD, corpus)
    production_corpus(corpus, tmp_path / "prod")
    assert load_corpus(tmp_path / "prod", production=True)[1]["eligibility_sha256"] == digest
    assert "eligibility_sha256" not in json.loads((tmp_path / "prod" / CORPUS).read_text())


def test_changed_decisions_rebuild_the_index(corpus, tmp_path, capsys):
    s = Settings(_env_file=None, knowledge_corpus_dir=corpus, index_dir=tmp_path / "lance", embedding_provider="lexical",
                 database_url=f"sqlite:///{tmp_path / 'x-synthetic.db'}")
    cmd_ensure_index(s)
    cmd_ensure_index(s)
    assert "no rebuild" in capsys.readouterr().out
    write_eligibility(GOOD, corpus)
    cmd_ensure_index(s)
    assert "eligibility decisions changed" in capsys.readouterr().out
