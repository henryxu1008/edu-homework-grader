"""E4 evidence candidates for offline comparison and optional teacher review only."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Protocol

from .english_dependencies import EnglishDependencyError, SemanticSimilarity
from .models import GradingResult
from .reading import (
    ReadingRule,
    _clauses,
    _compatible,
    _content,
    _match,
    _owned_fact,
    _words,
    grade_reading,
)


class Entailment(Protocol):
    def scores(self, premise: str, hypotheses: list[str]) -> list[float]: ...


MIN_ENTAILMENT = 0.95
MIN_SIMILARITY = 0.50
# Reject questions and speculative language, even when a model finds overlapping facts.
_UNCERTAIN = re.compile(
    r"\b(?:if|whether|maybe|perhaps|possibly|might|either|or|allegedly|suppose|supposedly)\b"
)
_DENIAL = re.compile(r"\b(?:false|untrue|incorrect|wrong|denied|doubt|lie|disagree)\b")


def _cause(fact: str) -> str:
    """A quantity or a negative verb in an effect does not negate its stated cause."""
    before, separator, after = fact.partition(" because ")
    if (
        separator
        and after
        and "because" not in after.split()
        and len(before.split()) >= 3
        and not before.endswith((" not", " never", " only", " just"))
        and not _DENIAL.search(before)
    ):
        return after
    return fact


def _can_infer(fact: str, phrase: str) -> bool:
    if not _compatible(fact, phrase):
        return False
    # Equal bags of content words can reverse the agent and the patient.
    left, right = _content(fact), _content(phrase)
    return left == right or Counter(left) != Counter(right)


def _sentence(subject: str, fact: str) -> str:
    return f"{subject} {fact}".strip().capitalize() + "."


def grade_trial(
    rule: ReadingRule,
    answer: str,
    similarity: SemanticSimilarity,
    model: Entailment | None,
    *,
    baseline: GradingResult | None = None,
) -> GradingResult:
    """Compute a proposed score, never change a stored grade or approve an answer."""
    base = baseline if baseline is not None else grade_reading(rule, answer, similarity)
    result = base.model_copy(deep=True)
    if not result.requires_review or result.decision != "needs_review":
        raise ValueError("Only provisional reading scores can be evaluated")
    if len(answer) > 4000 or "?" in answer or "？" in answer:
        return result
    points = rule.scoring_points
    subjects = [_words(point.subject) for point in points]
    clauses = _clauses(answer, subjects)
    # A conjunction can split a shared subject ("A and B did X") into a
    # name on its own followed by a claim. Do not infer ownership from that.
    if len(points) == 2 and any(c.text in subjects and c.label is None for c in clauses):
        return result
    for point, signal, criterion in zip(points, result.signals, result.criteria, strict=True):
        if signal["reason"] != "insufficient_evidence":
            continue
        original, error = _owned_fact(point, points, clauses)
        if error or _UNCERTAIN.search(original):
            continue
        fact = _cause(original) if len(points) == 1 else original
        scoped = fact != original
        subject = _words(point.subject)
        refs = point.phrases
        if scoped:
            matches = [i for i, phrase in enumerate(refs) if _match(fact, phrase, -1)]
            if matches:
                criterion.evidence = "cause_phrase"
                criterion.passed = True
                criterion.score = point.score
                signal.update(reason=criterion.evidence, matched_reference_index=matches[0])
                continue
        if model is None or signal["highest_similarity"] < MIN_SIMILARITY:
            continue
        eligible = [i for i, phrase in enumerate(refs) if _can_infer(fact, phrase)]
        if not eligible:
            continue
        try:
            scores = model.scores(
                _sentence(subject, fact), [_sentence(subject, refs[i]) for i in eligible]
            )
            if len(scores) != len(eligible) or not all(
                type(value) in (float, int) and math.isfinite(value) and 0 <= value <= 1
                for value in scores
            ):
                raise EnglishDependencyError("Invalid entailment scores")
        except EnglishDependencyError:
            signal["nli_unavailable"] = True
            continue
        best = max(range(len(scores)), key=scores.__getitem__)
        signal.update(entailment=scores[best], entailment_threshold=MIN_ENTAILMENT)
        if scores[best] >= MIN_ENTAILMENT:
            criterion.evidence = "supported_entailment"
            criterion.score = point.score
            criterion.passed = True
            signal.update(reason=criterion.evidence, matched_reference_index=eligible[best])
    result.score = sum(c.score for c in result.criteria)
    return result
