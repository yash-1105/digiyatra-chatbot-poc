"""Search phrases: how passengers might ask for a passage (offline-written, retrieval only).

Phrases help to FIND a passage. They are never evidence, never sent to a provider and never shown. A
phrase list belongs to one exact passage (its content hash) and is ignored if the passage changes.

Matching combines two local, deterministic views of the question:
  * concept words (the shared English/Hindi/Hinglish vocabulary), so the languages can match each other;
  * character n-grams of the original script, which tolerate typos, spelling variants and inflection.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

import numpy as np

from app.rag.multilingual import digits

CHAR_WEIGHT = 0.45
_WORD = re.compile(r"[a-z0-9]+|[ऀ-ॣॱ-ॿ]+")
# The service name appears everywhere and says nothing about the passage.
_NAME = re.compile(r"\bdigi\s*yatra\b|\bdigiyatra\b|डिजी\s*यात्रा|डिजि\s*यात्रा|डिजीयात्रा")
MAX_SENTENCES = 6


def _chars(text: str) -> Counter:
    out: Counter = Counter()
    for word in _WORD.findall(_NAME.sub(" ", digits(text).lower())):
        padded = f" {word} "
        for n in (3, 4):
            out.update(padded[i:i + n] for i in range(len(padded) - n + 1))
    return out


class _Space:
    """One TF-IDF cosine space with an inverted index."""

    def __init__(self, documents: list[Counter]) -> None:
        df: Counter = Counter(f for d in documents for f in d)
        n = len(documents)
        self.idf = {f: math.log(1 + n / c) for f, c in df.items()}
        postings: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for i, d in enumerate(documents):
            weights = {f: (1 + math.log(c)) * self.idf[f] for f, c in d.items()}
            norm = math.sqrt(sum(w * w for w in weights.values())) or 1.0
            for f, w in weights.items():
                postings[f].append((i, w / norm))
        self.postings = {f: (np.array([i for i, _ in p], dtype=np.int32), np.array([w for _, w in p], dtype=np.float32))
                         for f, p in postings.items()}
        self.size, self.unseen = n, math.log(1 + n)

    def scores(self, query: Counter, *, unseen: float) -> np.ndarray:
        out = np.zeros(self.size, dtype=np.float32)
        weights = {f: (1 + math.log(c)) * self.idf.get(f, self.unseen * unseen) for f, c in query.items()}
        norm = math.sqrt(sum(w * w for w in weights.values()))
        if not norm:
            return out
        for f, w in weights.items():
            if f in self.postings:
                rows, values = self.postings[f]
                out[rows] += values * (w / norm)
        return out


class PhraseIndex:
    """``entries``: (passage key, phrases). ``words`` maps text to its concept words."""

    def __init__(self, entries: list[tuple[str, list[str]]], words) -> None:
        self._words = words
        self.keys = [key for key, _ in entries]
        flat = [(i, phrase) for i, (_, phrases) in enumerate(entries) for phrase in dict.fromkeys(phrases) if phrase.strip()]
        self._owner = np.array([i for i, _ in flat], dtype=np.int32)
        self._char = _Space([_chars(p) for _, p in flat])
        self._word = _Space([Counter(words(p)) for _, p in flat])
        self.phrase_count = len(flat)

    def scores(self, text: str) -> dict[str, float]:
        """Best phrase similarity (0..1) for every passage."""
        if not self.phrase_count:
            return {}
        combined = (CHAR_WEIGHT * self._char.scores(_chars(text), unseen=0.35)
                    + (1 - CHAR_WEIGHT) * self._word.scores(Counter(self._words(text)), unseen=0.5))
        best = np.zeros(len(self.keys), dtype=np.float32)
        np.maximum.at(best, self._owner, combined)
        return {key: float(v) for key, v in zip(self.keys, best)}


def video_link_only(text: str) -> bool:
    """A passage that is nothing but a video link states no fact. Videos are suggested by their verified title
    instead, so similar wording must never turn such a link into evidence."""
    return "youtu" in text and len(re.sub(r"https?://\S+|[\W\d_]+", " ", text).split()) < 3


def own_phrases(chunk: dict) -> list[str]:
    """What a passage without written phrases can be found by: its question, heading and own sentences."""
    body = re.sub(r"^Q:.*?\nA:\s*", "", chunk["text"], flags=re.S)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?।])\s+|\n+", body) if len(s.split()) >= 4]
    return [x for x in (chunk.get("question"), chunk["section"].split(" > ")[-1]) if x] + sentences[:MAX_SENTENCES]
