"""Conservative, subject-aware provisional credit for E4@3."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .english_dependencies import EnglishDependencyError, SemanticSimilarity
from .models import Criterion, GradingResult

_Phrase = Annotated[str, Field(min_length=1, max_length=180)]
_SIMILARITY_THRESHOLD = 0.78
_INSERTION_THRESHOLD = 0.86


class _Point(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=40)
    score: float = Field(gt=0, le=1)
    subject: str = Field(max_length=60)
    evidence_phrases: list[_Phrase] = Field(min_length=1, max_length=1)
    alternatives: list[_Phrase] = Field(min_length=1, max_length=2)

    @property
    def phrases(self) -> list[str]:
        return [_words(text) for text in self.evidence_phrases + self.alternatives]


class ReadingRule(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    scoring_points: list[_Point] = Field(min_length=1, max_length=2)
    max_score: float = Field(default=1, ge=1, le=1)

    @model_validator(mode="after")
    def check_points(self) -> Self:
        points = self.scoring_points
        subjects = {_words(point.subject) for point in points}
        if (
            any(p.score != 1 / len(points) for p in points)
            or len({p.id.casefold() for p in points}) != len(points)
            or len(subjects) != len(points)
            or ("" in subjects) != (len(points) == 1)
            or any(len(set(p.alternatives)) != len(p.alternatives) for p in points)
            or any(not phrase for p in points for phrase in p.phrases)
        ):
            raise ValueError("Invalid reading facts or subjects")
        return self


# A phrase must have the same polarity as its own reference, including valid
# negative facts ("without damaging the lens"). Never discard negation as filler.
_NEGATION = re.compile(
    r"\b(?:not|no|none|never|neither|nor|without|cannot|nobody|nothing|nowhere|"
    r"false|wrong|incorrect|hardly|barely|instead|except|denied|failed)\b"
)
_DIRECTIONS = (
    ("above", "below"),
    ("over", "under"),
    ("inside", "outside"),
    ("up", "down"),
    ("left", "right"),
    ("east", "west"),
    ("north", "south"),
    ("before", "after"),
    ("earlier", "later"),
    ("first", "last"),
    ("more", "less"),
    ("higher", "lower"),
    ("increase", "decrease"),
    ("faster", "slower"),
    ("toward", "away"),
)
_FILLER = frozenset(
    [
        "the",
        "a",
        "an",
        "of",
        "its",
        "her",
        "his",
        "their",
        "our",
        "my",
        "your",
        "he",
        "she",
        "they",
        "it",
        "was",
        "were",
        "is",
        "are",
        "had",
        "has",
        "have",
        "did",
        "do",
        "does",
        "that",
        "some",
        "to",
        "s",
    ]
)
_NUMBERS = {
    word: str(index)
    for index, word in enumerate(
        [
            "zero",
            "one",
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
        ]
    )
}
_NUMBERS.update(once="1", twice="2")
_CLAUSE = re.compile(r"[;!?。\n]+|(?<!\d)\.|\.(?!\d)")
_JOIN = re.compile(r",|\b(?:and|while|whereas|but)\b", re.IGNORECASE)


def _words(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    text = re.sub(r"n't\b", " not", text)
    return " ".join(re.findall(r"\d+(?:\.\d+)?|[^\W_]+", text))


def _contains(text: str, phrase: str) -> bool:
    return f" {phrase} " in f" {text} "


@dataclass(frozen=True)
class _Clause:
    text: str
    label: str | None
    original: str

    def mentions(self, subject: str) -> bool:
        if self.label is not None:
            return self.label == subject
        return not subject or _contains(self.text, subject)


def _clause(sentence: str, normalize: Callable[[str], str] = _words) -> _Clause:
    label, marker, fact = sentence.partition(":")
    if marker and _words(label) and not (label[-1:].isdigit() and fact[:1].isdigit()):
        return _Clause(normalize(fact), normalize(label), sentence.strip())
    return _Clause(normalize(sentence), None, sentence.strip())


def _clauses(
    answer: str, subjects: list[str], *, normalize: Callable[[str], str] = _words
) -> list[_Clause]:
    """Keep introductory commas and compound objects within their own fact."""
    clauses = []
    for sentence in _CLAUSE.split(answer):
        clause = (
            _clause(sentence, normalize)
            if len(subjects) == 2
            else _Clause(_words(sentence), None, sentence.strip())
        )
        if not clause.text:
            continue
        if len(subjects) == 2:
            # Prefer a conjunction to the comma after "In the first half,".
            joins = list(_JOIN.finditer(sentence))
            if len(joins) > 24:
                return []
            joins.sort(key=lambda m: (m[0] == ",", m[0].casefold() == "and", -m.start()))
            for join in joins:
                left = _clause(sentence[: join.start()], normalize)
                right = _clause(sentence[join.end() :], normalize)
                if any(left.mentions(s) for s in subjects) and any(
                    right.mentions(s) for s in subjects
                ):
                    clauses.append(left)
                    clause = right
                    break
        clauses.append(clause)
    return clauses


def _numbers(words: list[str]) -> list[str]:
    return [_NUMBERS.get(w, w) for w in words if w[0].isdigit() or w in _NUMBERS]


def _content(text: str) -> list[str]:
    # "telescope's focus" and "focus of the telescope" refer to the same thing.
    expanded = re.sub(r"\b(\w+) s (\w+)\b", r"\2 of \1", text)
    return [word for word in expanded.split() if word not in _FILLER]


def _compatible(answer: str, phrase: str) -> bool:
    actual = answer.split()
    expected = phrase.split()
    if _NEGATION.findall(answer) != _NEGATION.findall(phrase):
        return False
    if _numbers(actual) != _numbers(expected):
        return False
    if any(
        (a in expected and b in actual and b not in expected)
        or (b in expected and a in actual and a not in expected)
        for a, b in _DIRECTIONS
    ):
        return False
    return True


def _match(answer: str, phrase: str, similarity: float) -> str | None:
    """Similarity can relax syntax only when the factual words remain in order."""
    if not _compatible(answer, phrase):
        return None
    if _contains(answer, phrase):
        return "phrase"
    if similarity < _SIMILARITY_THRESHOLD:
        return None
    content = _content(phrase)
    if len(content) < 2:
        return None
    # Only accept an unbroken sequence of content words. This permits changes
    # in articles, possessives, auxiliaries and surrounding sentence structure.
    core = _content(answer)
    if _contains(" ".join(core), " ".join(content)):
        return "supported_paraphrase"
    # At higher confidence allow a short inserted object ("steered the boat
    # into the inlet"). Every fact token must still occur, in the same order.
    if similarity >= _INSERTION_THRESHOLD and len(content) >= 3:
        for i, token in enumerate(core):
            if token == content[0]:
                window = iter(core[i + 1 : i + len(content) + 2])
                if all(word in window for word in content[1:]):
                    return "supported_paraphrase"
    return None


def _owned_fact(
    point: _Point, points: list[_Point], clauses: list[_Clause]
) -> tuple[str, str | None]:
    subject = _words(point.subject)
    owned = [clause for clause in clauses if clause.mentions(subject)]
    if not owned:
        return "", ("missing_subject" if subject else "missing_evidence")
    if len(owned) > 1:
        return "", "ambiguous_clauses"
    clause = owned[0]
    for other in points:
        if other is point:
            continue
        other_subject = _words(other.subject)
        if clause.mentions(other_subject) or (
            len(other_subject) > 1 and _contains(clause.text, other_subject)
        ):
            return "", "ambiguous_subject"
        if any(_contains(clause.text, phrase) for phrase in other.phrases):
            return "", "other_fact"

    fact = clause.text
    if subject and clause.label is None:
        fact = (" " + fact + " ").replace(f" {subject} ", " ", 1).strip()
    if not fact:
        return "", "missing_evidence"
    return fact, None


def _assess_point(
    point: _Point, points: list[_Point], clauses: list[_Clause], similarity: SemanticSimilarity
) -> tuple[str, int | None, float | None]:
    fact, error = _owned_fact(point, points, clauses)
    if error:
        return error, None, None

    phrases = point.phrases
    scores = similarity.score_many(fact, phrases)
    if len(scores) != len(phrases) or not all(-1 <= x <= 1 for x in scores):
        raise EnglishDependencyError("Invalid similarity scores.")
    highest = max(scores)
    for i, (phrase, score) in enumerate(zip(phrases, scores, strict=True)):
        if kind := _match(fact, phrase, score):
            reason = "alternative" if i and kind == "phrase" else kind
            return reason, i, highest
    return "insufficient_evidence", None, highest


def grade_reading(rule: ReadingRule, answer: str, similarity: SemanticSimilarity) -> GradingResult:
    points = rule.scoring_points
    subjects = [_words(p.subject) for p in points]
    clauses = _clauses(answer, subjects) if len(answer) <= 4000 else []
    signals = []
    criteria = []
    for point in points:
        reason, matched, highest = _assess_point(point, points, clauses, similarity)
        passed = matched is not None
        criteria.append(
            Criterion(
                code=point.id,
                score=point.score if passed else 0,
                max_score=point.score,
                passed=passed,
                evidence=reason,
            )
        )
        signals.append(
            {
                "kind": "scoring_point",
                "code": point.id,
                "reason": reason,
                "matched_reference_index": matched,
                "highest_similarity": highest,
                "similarity_threshold": _SIMILARITY_THRESHOLD,
                "insertion_threshold": _INSERTION_THRESHOLD,
            }
        )
    return GradingResult(
        decision="needs_review",
        score=sum(c.score for c in criteria),
        max_score=rule.max_score,
        confidence=0.0,
        criteria=criteria,
        signals=signals,
        requires_review=True,
    )
