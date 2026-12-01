"""Bounded spelling tolerance for retrieval (no model, no dictionary download, nothing stored).

Only words the knowledge base has never seen are considered, and only a single closest domain word may
replace them. The corrected text is used for matching; it is never shown, logged or sent to a provider.
"""

from __future__ import annotations

import re
from collections import defaultdict

_WORD = re.compile(r"[a-z]+|[ऀ-ॣॱ-ॿ]+", re.I)


def _allowed(length: int, name: bool) -> int:
    if length >= 9:
        return 2
    return 1 if length >= (5 if name else 6) else 0


def distance(a: str, b: str, limit: int) -> int:
    """Edit distance with adjacent swaps ("flihgt"), stopping early above ``limit``."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before: list[int] = []
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            cost = min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, before[j - 2] + 1)
            new.append(cost)
        if min(new) > limit:
            return limit + 1
        before, row = row, new
    return row[-1]


class Spelling:
    def __init__(self, domain: set[str], names: set[str], known: set[str]) -> None:
        self.names = {n for n in names if len(n) >= 5}
        self.known = domain | names | known
        self._by_first: dict[str, list[str]] = defaultdict(list)
        for word in sorted(domain | self.names):
            if len(word) >= 5:
                self._by_first[word[0]].append(word)

    def _fix(self, match: re.Match) -> str:
        word = match.group().lower()
        if len(word) < 5 or word in self.known or (word.endswith("s") and word[:-1] in self.known):
            return match.group()
        best: list[tuple[int, str]] = []
        for candidate in self._by_first.get(word[0], ()):
            limit = _allowed(min(len(word), len(candidate)), candidate in self.names)
            if limit and (d := distance(word, candidate, limit)) <= limit:
                best.append((d, candidate))
        best.sort()
        # An unclear correction is worse than none.
        return best[0][1] if best and (len(best) == 1 or best[1][0] > best[0][0]) else match.group()

    def correct(self, text: str) -> str:
        return _WORD.sub(self._fix, text)
