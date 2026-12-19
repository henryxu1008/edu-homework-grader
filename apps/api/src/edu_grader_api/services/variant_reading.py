"""Additional checks for newly generated E4 variants, never for historical papers."""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

from .question_fingerprints import normalize_prompt

if TYPE_CHECKING:
    from .questions import GraderClient


_INCOMPLETE = "variant_reading_incomplete"
_INCONSISTENT = "variant_reading_inconsistent"
_UNVERIFIED = "variant_reading_unverified"
_MAX_POINTS = 6
_COMPARISON = re.compile(
    r"\b(?:compar(?:e|ing|ison|ative)s?|contrasts?|differ(?:s|ed|ent|ence|ences)?|"
    r"changes? over time|what (?:has |had )?changed|before and after|earlier than|later than)\b"
    r"|\bhow\b[^?]*\bchange(?:d)?\b|比较|对比|差异|不同|异同|变化",
)
_SEQUENCE_NAME = re.compile(r"\b(?:before|after)\s+([A-Z][a-z]+)\b")
_PRONOUN = re.compile(r"^(?:he|she|they|it|we|i|you) ")


def _normalized(text: str) -> str:
    return normalize_prompt(text).rstrip(".!?。！？").rstrip()


def _score(value: object) -> bool:
    return type(value) in (int, float) and 0 <= value <= 1


def _unit_maximum(mapping: dict) -> bool:
    value = mapping.get("max_score", 1)
    return _score(value) and value == 1


def _probe(grader: GraderClient, rule: dict, answer: str, expected: float) -> str | None:
    try:
        result = grader.grade("E4", rule, {"format": "text-v1", "text": answer}, policy_version="2")
        evidence = result.evidence
        if (
            result.decision != "needs_review"
            or not _score(result.score)
            or not _unit_maximum(evidence)
            or evidence.get("requires_review", True) is not True
            or any(item.get("type") == "dependency" for item in evidence.get("feedback", []))
        ):
            return _UNVERIFIED
        if not math.isclose(result.score, expected, rel_tol=0, abs_tol=1e-9):
            return _INCONSISTENT
    except Exception:
        # A dependency failure cannot validate an answer. Do not surface its diagnostics.
        return _UNVERIFIED
    return None


def verify_reading(candidate: dict, grader_client: GraderClient) -> str | None:
    """Check one complete example and at most six single-fact answers on the full rule.

    E4@2 treats phrases within a point as alternatives, never as required conjuncts.
    Use one extractive anchor per fact. Other paraphrases remain subject to teacher
    review: embedding similarity alone cannot verify the direction of a comparison.
    """
    prompt = candidate.get("prompt")
    material = candidate.get("reading_material")
    explanation = candidate.get("explanation")
    rule = candidate.get("rule_json")
    if (
        candidate.get("question_type") != "E4"
        or candidate.get("policy_version") != "2"
        or not all(
            isinstance(text, str) and text.strip() for text in (prompt, material, explanation)
        )
        or not isinstance(rule, dict)
        or not _unit_maximum(rule)
    ):
        return _INCOMPLETE
    marker = "Final answer:"
    if explanation.count(marker) != 1:
        return _INCOMPLETE
    answer = explanation.partition(marker)[2].strip()
    points = rule.get("scoring_points")
    if (
        not _normalized(answer)
        or len(answer.splitlines()) != 1
        or not isinstance(points, list)
        or not 1 <= len(points) <= _MAX_POINTS
    ):
        return _INCOMPLETE

    question = _normalized(prompt)
    passage = _normalized(material)
    example = _normalized(answer)
    topic = _normalized(str(candidate.get("knowledge_point") or ""))
    if len(points) < 2 and (_COMPARISON.search(question) or _COMPARISON.search(topic)):
        return _INCOMPLETE
    if passage in question:
        return _INCONSISTENT
    # In a sequence question, the named actor must actually occur in the passage.
    for name in _SEQUENCE_NAME.findall(prompt):
        if not re.search(r"\b" + re.escape(name.casefold()) + r"\b", passage):
            return _INCONSISTENT

    probes: list[tuple[str, float]] = []
    anchors: set[str] = set()
    for point in points:
        if not isinstance(point, dict):
            return _INCOMPLETE
        phrases = point.get("evidence_phrases")
        score = point.get("score")
        if (
            not isinstance(phrases, list)
            or len(phrases) != 1
            or not isinstance(phrases[0], str)
            or not _score(score)
            or score == 0
            or (len(points) > 1 and score == 1)
        ):
            return _INCOMPLETE
        phrase = _normalized(phrases[0])
        if not phrase:
            return _INCOMPLETE
        # The Grader awards substring hits. Reject answers recoverable just by
        # echoing the question, or one fact that would also cover another.
        action = _PRONOUN.sub("", phrase)
        if (
            phrase in question
            or (" " in action and action in question)
            or any(phrase in old or old in phrase for old in anchors)
        ):
            return _INCONSISTENT
        words = re.compile(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)")
        if not words.search(passage) or not words.search(example):
            return _INCONSISTENT
        anchors.add(phrase)
        probes.append((phrases[0], score))

    if not math.isclose(math.fsum(score for _, score in probes), 1, rel_tol=0, abs_tol=1e-9):
        return _INCOMPLETE
    error = _probe(grader_client, rule, answer, 1)
    if error or len(probes) == 1:
        return error
    for phrase, score in probes:
        if error := _probe(grader_client, rule, phrase, score):
            return error
    return None
