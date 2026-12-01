"""Adaptive evidence selection: which eligible passages are sent with a question, and when to stop.

It runs AFTER the deterministic rules (approval, dates, replaced claims, credentials, flights, fixed replies) and
only chooses among passages they allow. It uses words and search phrases only: there is no embedding model, no
extra model call and no state that outlives a request.

  1. The first passage found by the existing rules stays first, unless another one is clearly better, or comes
     from a higher-priority tier and matches at least as well.
  2. A further passage is added only if it matches nearly as well as the best one, or covers enough of what the
     question asks and the chosen passages don't.
  3. A part that the primary document covers is complete. The primary document is added only where its own
     rules found it related, so a question that it doesn't answer never gets one of its records by similarity.
  4. The passage limit and the existing token budgets always apply.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

import numpy as np

from app.rag import tiers
from app.rag.embeddings import Embedder, LexicalEmbedder, tokenize
from app.rag.query import normalize_query

if TYPE_CHECKING:
    from app.rag.retriever import RetrievedChunk

LEAD_MARGIN = 2.0      # how much better (in standard scores) a passage must be to replace the first one
TIER_MARGIN = 0.5      # near-equal candidates: the higher-priority tier goes first
CLOSE = 1.5            # "nearly as good as the best passage" (in standard scores)
GAIN = 0.2             # share of the question's weight that a further passage must add
METADATA = 0.8         # weight of the journey type (trial or domestic), which is never a similarity
PROTECTED_LIMIT = 3    # evidence chosen by a precise rule is never widened
PER_PART = 5           # candidates per question part


class LexicalPool:
    """Word scores over every searchable passage, with the same formula for all tiers. Built once per index."""

    def __init__(self, rows: list[dict], embedder: Embedder, bm25_class: type) -> None:
        self.rows = rows
        self.ids = [c["chunk_id"] for c in rows]
        tokens = [tokenize(normalize_query(c["embed_text"])) for c in rows]
        self.words = {i: frozenset(t) for i, t in zip(self.ids, tokens, strict=True)}
        self._sets = [self.words[i] for i in self.ids]
        self.bm25 = bm25_class(tokens)
        texts = [c["embed_text"] for c in rows]
        if not isinstance(embedder, LexicalEmbedder):  # never call a hosted embedding service from here
            embedder = LexicalEmbedder()
            embedder.fit(texts)
        self._embedder = embedder
        self._vectors = np.asarray(embedder.embed_documents(texts), dtype=np.float32)

    def scores(self, text: str, expanded: str) -> np.ndarray:
        asked = tokenize(normalize_query(text))
        core = set(asked) - {"digi", "yatra"}
        bm = np.asarray(self.bm25.scores(list(dict.fromkeys(tokenize(expanded)))))
        top = self.bm25.max_score(asked) * 0.6
        keyword = np.minimum(1.0, bm / top) if top > 0 else np.zeros(len(self.rows))
        coverage = np.array([len(core & s) / len(core) if core else 0.0 for s in self._sets])
        vector = self._vectors @ np.asarray(self._embedder.embed_query(expanded), dtype=np.float32)
        return 0.45 * vector + 0.55 * (0.5 * keyword + 0.5 * coverage)


def standard(x: np.ndarray) -> np.ndarray:
    return (x - x.mean()) / (x.std() or 1.0)


def journey_fit(c: dict, facet: tiers.Facet, route_parent: dict | None) -> float:
    """Known metadata only: which kind of journey the question part and the passage are about."""
    primary, scope, out = c.get("source_tier") == 1, c.get("scope"), 0.0
    if facet.scope == "trial":
        out = 1.0 if primary else (-0.5 if c.get("category") in ("registration", "eligibility") else 0.0)
    elif facet.scope == "domestic":
        out = 0.5 if scope == "domestic" else (-1.0 if primary and scope == "trial" else 0.0)
    if primary and c is route_parent and facet.route.specific and facet.route.eligibility:
        out += 3.0  # exact flight matching put it here, not similarity
    return out


def merge(current: list[RetrievedChunk], found: list[RetrievedChunk], scores: dict[str, float], *, fixed: bool,
          trial: bool) -> list[RetrievedChunk]:
    """Combine the existing evidence with the ranked candidates. ``fixed``: the first passage must stay first."""
    # A passage that was already found keeps its own score, because the retry rule compares those scores.
    own = {h.chunk_id: h for h in current}
    found = [replace(own[h.chunk_id], extra=own[h.chunk_id].extra | {"best_phrase": True}) if h.chunk_id in own else h
             for h in found]
    if not current or not found:
        return current or found
    better = False
    if not fixed and found[0].chunk_id != current[0].chunk_id and current[0].chunk_id in scores:
        gap = scores[found[0].chunk_id] - scores[current[0].chunk_id]
        priority = found[0].tier < current[0].tier and (found[0].tier == 2 or trial)
        better = gap >= (0.0 if priority else LEAD_MARGIN)
    ordered = [*found[:1], *current[:1], *found[1:], *current[1:]] if better else [*current[:1], *found, *current[1:]]
    out, seen = [], set()
    for h in ordered:  # the first position counts
        if h.chunk_id not in seen:
            seen.add(h.chunk_id)
            out.append(h)
    return out


def enough(text: str, hits: list[RetrievedChunk], scores: dict[str, float], pool: LexicalPool,
           keep: frozenset[str] = frozenset()) -> list[RetrievedChunk]:
    """Keep the first passage, then only those that compete with the best one or add missing coverage.
    ``keep``: passages chosen by the primary document's own rules, which are never removed."""
    if len(hits) < 2:
        return hits
    idf = pool.bm25.idf
    # Words that no passage uses can't be covered, so they never ask for more evidence.
    asked = {w for w in tokenize(normalize_query(text)) if w in idf} - {"digi", "yatra"}
    total = sum(idf[w] for w in asked) or 1.0
    missing = asked - pool.words.get(hits[0].chunk_id, frozenset())
    best = max(scores.get(h.chunk_id, -99.0) for h in hits)
    chosen = hits[:1]
    for h in hits[1:]:
        new = missing & pool.words.get(h.chunk_id, frozenset())
        if h.chunk_id in keep or scores.get(h.chunk_id, -99.0) >= best - CLOSE or sum(idf[w] for w in new) / total >= GAIN:
            chosen.append(h)
            missing -= new
    return chosen
