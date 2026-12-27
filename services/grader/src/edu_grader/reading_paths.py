"""Question-directed retrieval over numbered source lines, independent of the answer."""

from __future__ import annotations

from collections import Counter
from itertools import combinations
import re

from .contextual_reading import TextRange
from .reading import _numbers, _words
from .reading_assistance import AssistanceRequest, _terms


_LINK_BACK = re.compile(
    r"\b(?:this|that|these|those|both|it|its|their|them|they|he|she|his|her|there|then|"
    r"for that reason|as a result|in turn|so did|did so|the same|following|later|earlier)\b"
)
_BACKGROUND = frozenset(
    "who what where when which why how did does were was give state answer each both and or "
    "for with from about into have had than their this that they some other".split()
)
_DETERMINER = re.compile(
    r"\b(?:an?|the|each|every|this|that|these|those|its|his|her|their) (\w+)\b"
)
_PROPER = re.compile(r"\b[A-Z][a-z]+\b")


def _keys(text: str) -> set[str]:
    return {w for w in _terms(_words(text)) if len(w) > 2} - _BACKGROUND


def _entities(raw: str) -> set[str]:
    """Mark noun candidates by form. Never promote a shared verb or number alone."""
    labels = _DETERMINER.findall(_words(raw)) + _PROPER.findall(raw)
    return _keys(" ".join(w for w in labels if w.isalpha() and not _numbers([w.lower()])))


class Passage:
    """One-based source IDs are shared by retrieval, prerequisite checks and quotations."""

    def __init__(self, request: AssistanceRequest, spans: list[TextRange]):
        self.raw = {n: request.reading_material[s.start : s.end] for n, s in enumerate(spans, 1)}
        self.words = {n: _words(s) for n, s in self.raw.items()}
        self.terms = {n: _keys(s) for n, s in self.raw.items()}
        self.entities = {n: _entities(s) for n, s in self.raw.items()}
        self.frequency = Counter(w for terms in self.terms.values() for w in terms)
        self.question = _keys(request.prompt)
        self.targets = _entities(request.prompt)
        subjects = [_keys(p.subject) for p in request.rule.scoring_points]
        self.subjects = subjects
        self.others = [
            set().union(*(s for j, s in enumerate(subjects) if i != j)) - own
            for i, own in enumerate(subjects)
        ]

    def _bridge(self, a: int, b: int) -> set[str]:
        # A distinctive noun links the endpoints in either textual order.
        shared = self.terms[a] & self.terms[b] & (self.entities[a] | self.entities[b])
        return {w for w in shared - self.question if self.frequency[w] == 2}

    def _backlink(self, a: int, b: int) -> bool:
        return abs(a - b) == 1 and bool(_LINK_BACK.search(self.words[max(a, b)]))

    def _missing(self, i: int, required: set[int] | frozenset[int]) -> set[str]:
        known = set().union(*(self.terms[n] for n in required))
        return (self.question | self.subjects[i]) - known - self.others[i]

    def bridge_lines(self, i: int, required: set[int]) -> set[int]:
        """Only require a unique endpoint and an unambiguous, short noun chain."""
        if not 2 <= len(self.raw) <= 8 or len(required) >= 3:
            return set()
        missing = self._missing(i, required)
        targets = missing & (self.subjects[i] or self.targets)
        unique = {w for w in targets if self.frequency[w] == 1}
        endpoints = [n for n in self.raw if self.terms[n] & unique]
        if len(endpoints) != 1:
            return set()
        (end,) = endpoints
        if any(self._bridge(n, end) for n in required):
            return {end}
        if len(required) == 1:
            (start,) = required
            middle = [
                n
                for n in self.raw
                if n not in {start, end} and self._bridge(start, n) and self._bridge(n, end)
            ]
            if len(middle) == 1:
                return {end, *middle}
        return set()

    def unrelated(self, i: int, required: set[int]) -> frozenset[int]:
        # An optional third citation must contribute to this point. Keep all
        # candidates available to the reviewer, but do not endorse padding.
        if len(required) != 2:
            return frozenset()
        relevant = self._missing(i, required) | set().union(*(self.terms[n] for n in required))
        return frozenset(
            n
            for n, terms in self.terms.items()
            if n not in required
            and not terms & relevant
            and not _LINK_BACK.search(self.words[n])
            and not any(self._backlink(n, ref) for ref in required)
        )

    def options(self, i: int, required: frozenset[int], others: set[int]) -> list[str]:
        """Prefer complete connected paths. A topical match alone never excludes a bridge."""
        missing = self._missing(i, required)

        def coverage(words: set[str]) -> float:
            # Sort before summing so hash iteration cannot perturb tied scores.
            return sum(1 / self.frequency[w] for w in sorted(words))

        scores = {}
        for n, words in self.terms.items():
            if n in required:
                continue
            shared = missing & words
            value = coverage(shared)
            if shared & self.subjects[i]:
                value += 1.5
            if words & self.others[i] and not words & self.subjects[i]:
                value -= 1
            if any(self._backlink(n, ref) for ref in required):
                value += 1.1
            if any(self._bridge(n, ref) for ref in required):
                value += 0.65
            if n in others:
                value -= 1.5
            scores[n] = value - 0.95

        choices = {}
        needs_context = len(required) == 1 and any(v > 0 for v in scores.values())
        for size in range(int(needs_context), 4 - len(required)):
            for extra in combinations(scores, size):
                score = sum(scores[n] for n in extra)
                if len(extra) == 2:
                    a, b = extra
                    shared = self.terms[a] & self.terms[b]
                    score -= coverage(shared & missing)
                    if self._backlink(a, b):
                        score += 0.85
                    score += min(1.0, coverage(shared - self.question))
                    # The second hop can be the only connection between a
                    # question-bearing line and an otherwise isolated anchor.
                    if self._bridge(a, b) and any(
                        self._bridge(n, ref) or self._backlink(n, ref)
                        for n in extra
                        for ref in required
                    ):
                        score += 0.85
                    score -= 0.4
                ids = tuple(sorted(required.union(extra)))
                choices[ids] = score
        ranked = sorted(choices, key=lambda ids: (-choices[ids], len(ids), ids))
        return ["+".join(map(str, ids)) for ids in ranked]
