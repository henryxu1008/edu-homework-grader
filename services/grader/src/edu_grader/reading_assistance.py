"""Read-only, per-fact evidence. Never a grading policy or an approval."""

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .english_dependencies import EnglishDependencyError, SemanticSimilarity
from .models import GradingResult
from .nli_model import SNAPSHOTS
from .reading import (
    _DIRECTIONS,
    _NEGATION,
    ReadingRule,
    _clauses,
    _contains,
    _content,
    _numbers,
    _owned_fact,
    _words,
)
from .reading_nli import Entailment, _cause, _DENIAL, _UNCERTAIN, grade_trial


class AssistanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["reading-evidence-v2"]
    prompt: str = Field(min_length=1, max_length=10000)
    reading_material: str = Field(min_length=1, max_length=20000)
    rule: ReadingRule
    text: str = Field(min_length=1, max_length=4000)

    @field_validator("text", "prompt", "reading_material")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Blank reading input")
        return value  # Offsets always refer to the original, untrimmed passage.


Risk = Literal[
    "entity",
    "relation",
    "quantity",
    "negation",
    "ownership",
    "uncertain",
    "insufficient",
    "role",
    "source",
    "context",
]


class ReadingPointEvidence(BaseModel):
    code: str
    reason: Literal[
        "phrase",
        "alternative",
        "supported_paraphrase",
        "cause_phrase",
        "supported_entailment",
        "needs_check",
    ]
    risks: list[Risk]


class ReadingEvidence(BaseModel):
    model: str = SNAPSHOTS["deberta"][0]
    requires_review: Literal[True] = True
    points: list[ReadingPointEvidence]


# Compare with the closest *whole* reference. Taking the union of words from
# "audio ahead of picture" and "picture behind audio" licenses both directions.
_RELATIONS = [frozenset(pair) for pair in _DIRECTIONS] + [
    frozenset(group.split())
    for group in (
        "ahead behind",
        "north south east west",
        "earliest latest",
        "increased decreased",
        "rose fell",
        "longer shorter",
        "top bottom",
        "above under",
        "above beneath",
        "above underneath",
        "into out",
        "open closed",
        "clockwise counterclockwise",
        "clockwise anticlockwise",
        "on off",
        "front behind",
        "rise fall",
        "high low",
        "near far",
        "early late",
        "long short",
        "won lost",
        "closer farther",
        "closer further",
        "greater smaller",
        "most least",
    )
]
_COLORS = frozenset(
    "red orange yellow green blue purple pink white black grey gray brown silver gold".split()
)
_ATTRIBUTES = [_COLORS] + [
    frozenset(group.split())
    for group in (
        "monday tuesday wednesday thursday friday saturday sunday",
        "january february march april may june july august september october november december",
        "morning afternoon evening night noon midnight",
    )
]
_UNITS = {
    alias: group[0]
    for group in (
        s.split()
        for s in (
            "second seconds sec secs",
            "minute minutes min mins",
            "hour hours hr hrs",
            "day days",
            "week weeks",
            "month months",
            "year years",
            "metre metres meter meters m",
            "kilometre kilometres kilometer kilometers km",
            "centimetre centimetres centimeter centimeters cm",
            "mile miles",
            "foot feet ft",
            "gram grams g",
            "kilogram kilograms kg",
            "litre litres liter liters l",
        )
    )
    for alias in group
}


def _terms(text: str) -> list[str]:
    # Compare only common, regular inflections here. This normalization must
    # never make a phrase eligible for credit by itself.
    return [re.sub(r"(?<=[a-z]{3})(?:(?<!s)s|ed|ing)$", "", w) for w in _content(text)]


def _replacement(actual: list[str], references: list[list[str]]) -> bool:
    """Flag a close copy with a changed factual slot, even with a high NLI score.

    Require a novel term, and either a missing shared anchor or a one-slot edit. An attested rewrite
    elsewhere in the rubric, or a broadly reworded answer, is not a close copy.
    """
    common = set.intersection(*(set(ref) for ref in references))
    known = set.union(*(set(ref) for ref in references)) | {
        "by",
        "beside",
        "near",
        "under",
        "beneath",
        "underneath",
    }
    missing = common.difference(actual)
    novel = set(actual).difference(known)
    if not novel or any(_contains(" ".join(actual), " ".join(ref)) for ref in references):
        return False
    for expected in references:
        matcher = SequenceMatcher(None, expected, actual, autojunk=False)
        matched = sum(block.size for block in matcher.get_matching_blocks())
        if matched < min(2, len(expected) - 1) or matched * 2 < max(len(expected), len(actual)):
            continue
        for kind, i, j, a, b in matcher.get_opcodes():
            if (
                kind == "replace"
                and (
                    missing.intersection(expected[i:j])
                    or (
                        len(actual) == len(expected)
                        and matched == len(expected) - 1
                        and len(expected) >= 4
                    )
                )
                and novel.intersection(actual[a:b])
            ):
                return True
    return False


def _fact_risks(fact: str, phrases: list[str]) -> list[Risk]:
    actual = _terms(fact)
    refs = [_terms(p) for p in phrases]
    closest = max(
        range(len(refs)),
        key=lambda i: SequenceMatcher(None, refs[i], actual, autojunk=False).ratio(),
    )
    expected = phrases[closest]
    left, right = (set(t.replace("grey", "gray").split()) for t in (fact, expected))
    risks: list[Risk] = []
    if _NEGATION.findall(fact) != _NEGATION.findall(expected) or _DENIAL.search(fact):
        risks.append("negation")
    units = {_UNITS[w] for w in left if w in _UNITS}
    ref_units = {_UNITS[w] for w in right if w in _UNITS}
    if (ref_units and units != ref_units) or all(
        _numbers(fact.split()) != _numbers(p.split()) for p in phrases
    ):
        risks.append("quantity")
    if any(
        group & left and group & right and (group & left) != (group & right) for group in _RELATIONS
    ) or (actual not in refs and any(Counter(actual) == Counter(ref) for ref in refs)):
        risks.append("relation")
    if any(
        group & left and group & right and (group & left) != (group & right)
        for group in _ATTRIBUTES
    ) or (not risks and _replacement(actual, refs)):
        risks.append("entity")
    return risks


def assist_reading(
    rule: ReadingRule, answer: str, similarity: SemanticSimilarity, model: Entailment
) -> ReadingEvidence:
    return review_candidate(rule, answer, grade_trial(rule, answer, similarity, model))


def review_candidate(rule: ReadingRule, answer: str, trial: GradingResult) -> ReadingEvidence:
    """Use the identical candidate in both arms of an offline paired comparison."""
    if not trial.requires_review or trial.decision != "needs_review":
        raise ValueError("Expected a provisional reading candidate")
    points = rule.scoring_points
    subjects = [_words(p.subject) for p in points]
    clauses = _clauses(answer, subjects)
    shared = len(points) == 2 and any(c.text in subjects and c.label is None for c in clauses)
    evidence = []
    for point, signal, criterion in zip(points, trial.signals, trial.criteria, strict=True):
        if signal.get("nli_unavailable"):
            raise EnglishDependencyError("Reading assistance unavailable")
        original, error = _owned_fact(point, points, clauses)
        risks: list[Risk] = []
        if "?" in answer or "？" in answer or _UNCERTAIN.search(original):
            risks.append("uncertain")
        elif shared or error:
            risks.append("ownership" if point.subject else "insufficient")
        else:
            fact = _cause(original) if len(points) == 1 else original
            risks = _fact_risks(fact, point.phrases)
        if not risks and not criterion.passed:
            risks.append("insufficient")
        evidence.append(
            ReadingPointEvidence(
                code=point.id,
                reason="needs_check" if risks else signal["reason"],
                risks=risks,
            )
        )
    # Even an exact match may contradict a time or role in the question.
    # No amount of lexical or semantic similarity authorizes a score.
    return ReadingEvidence(points=evidence)
