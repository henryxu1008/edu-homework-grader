"""Additional checks for newly generated E4 variants, never for historical papers."""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

from edu_generator.english_variants import reading_point_count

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
_SENTENCE = re.compile(r"[;!?。]|\.(?!\d|\w\.)(?<![ap]\.m\.)")
_ASIDE = re.compile(r",\s*(?:who|whom|whose|which|where|when)\b[^,]+,|\([^()]*\)|—[^—]+—")
_JOIN = re.compile(
    r"[,—–]|\b(?:and|or|nor|while|whilst|whereas|but|yet|although|though|even if|"
    r"before|after|when|whenever|once|until|then|meanwhile|as soon as|"
    r"because|since|as|so|therefore|thus|hence|consequently|however|instead)\b"
)


def _normalized(text: str) -> str:
    return normalize_prompt(text).rstrip(".!?。！？").rstrip()


def _score(value: object) -> bool:
    return type(value) in (int, float) and 0 <= value <= 1


def _unit_maximum(mapping: dict) -> bool:
    value = mapping.get("max_score", 1)
    return _score(value) and value == 1


def _probe(
    grader: GraderClient, rule: dict, answer: str, expected: float, version: str = "2"
) -> str | None:
    try:
        result = grader.grade(
            "E4", rule, {"format": "text-v1", "text": answer}, policy_version=version
        )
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
    """Verify the demonstration and probe the complete reading rule.

    E4@2 treats phrases within a point as alternatives, never as required conjuncts.
    Use one extractive anchor per fact. Other paraphrases remain subject to teacher
    review. E4@3 probes attributed examples, reversals and paraphrases separately.
    """
    version = candidate.get("policy_version")
    prompt = candidate.get("prompt")
    material = candidate.get("reading_material")
    explanation = candidate.get("explanation")
    rule = candidate.get("rule_json")
    if (
        candidate.get("question_type") != "E4"
        or version not in ("2", "3")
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
    if version == "3":
        return _verify_linked_facts(grader_client, rule, answer, prompt, passage, topic)
    error = _probe(grader_client, rule, answer, 1)
    if error or len(probes) == 1:
        return error
    for phrase, score in probes:
        if error := _probe(grader_client, rule, phrase, score):
            return error
    return None


def _contains(text: str, phrase: str) -> bool:
    return bool(re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text))


def _grounded_pairs(passage: str, subjects: list[str], phrases: list[str]) -> bool:
    """Require independent support in the passage even if rubric and example agree."""
    expected = {frozenset(pair) for pair in zip(subjects, phrases, strict=True)}
    terms = "|".join(re.escape(value) for value in subjects + phrases)
    anchors = re.compile(r"(?<!\w)(?:" + terms + r")(?!\w)")
    found = set()
    for sentence in _SENTENCE.split(passage):
        # A nonrestrictive aside may name another person without changing
        # the owner of the outer predicate. Keep every clause carrying an
        # evidence anchor, including any that might contradict the rubric.
        def keep_evidence(match: re.Match[str]) -> str:
            return match[0] if any(_contains(match[0], phrase) for phrase in phrases) else " "

        sentence = _ASIDE.sub(keep_evidence, sentence)
        hits = list(anchors.finditer(sentence))
        words = [hit.group() for hit in hits]
        if not set(subjects).intersection(words) or not set(phrases).intersection(words):
            # Context alone cannot prove either pairing. Never link across sentences.
            continue
        if (
            len(words) == 4
            and re.search(r"\brespectively\b", sentence)
            and set(words[:2]) in (set(subjects), set(phrases))
        ):
            # Two lists joined by "respectively" pair by position.
            pairs = [frozenset((words[0], words[2])), frozenset((words[1], words[3]))]
        else:
            # Split only *between* complete anchors. A conjunction in an evidence
            # phrase, or a time label like "before lunch", is part of the anchor.
            groups = [[words[0]]]
            for left, right in zip(hits, hits[1:]):
                if _JOIN.search(sentence, left.end(), right.start()):
                    groups.append([])
                groups[-1].append(right.group())
            pairs = []
            pending = None
            for group in groups:
                values = frozenset(group)
                if len(values) == 1:
                    # Allow introductory commas ("On Friday, ...") and a
                    # trailing time label. A repeated subject alone is context.
                    if pending is not None and (pending in subjects) != (group[0] in subjects):
                        pairs.append(frozenset((pending, group[0])))
                        pending = None
                    else:
                        pending = group[0]
                else:
                    # Never pair across an intervening independent clause.
                    pending = None
                    pairs.append(values)
        if not expected.issuperset(pairs):
            return False
        found.update(pairs)
    return found == expected


def _verify_linked_facts(
    grader: GraderClient, rule: dict, answer: str, question: str, passage: str, topic: str
) -> str | None:
    """Exercise a complete, bounded rubric, including counterexamples, before adoption."""
    points = rule["scoring_points"]
    count = len(points)
    planned = reading_point_count(topic)
    if count > 2 or (planned and count != planned):
        return _INCOMPLETE
    subjects: list[str] = []
    phrases: list[str] = []
    paraphrases: list[list[str]] = []
    known: set[str] = set()
    for point in points:
        subject = point.get("subject")
        aliases = point.get("alternatives")
        if (
            not isinstance(subject, str)
            or not isinstance(aliases, list)
            or not 1 <= len(aliases) <= 2
            or not all(isinstance(s, str) and 0 < len(s) <= 180 for s in aliases)
            or len(subject) > 60
            or point["score"] != 1 / count
        ):
            return _INCOMPLETE
        subject = _normalized(subject)
        if (count == 2) != bool(subject):
            return _INCOMPLETE
        if subject and (
            not _contains(passage, subject)
            or not _contains(_normalized(answer), subject)
            or any(_contains(other, subject) or _contains(subject, other) for other in subjects)
        ):
            return _INCONSISTENT
        phrase = _normalized(point["evidence_phrases"][0])
        choices = [_normalized(s) for s in aliases]
        for fact in [phrase, *choices]:
            if not fact or fact in known or _contains(_normalized(question), fact):
                return _INCONSISTENT
            known.add(fact)
        subjects.append(subject)
        phrases.append(phrase)
        paraphrases.append(choices)
    if any(_contains(fact, label) for fact in known for label in subjects if label):
        return _INCONSISTENT
    if count == 2 and not _grounded_pairs(passage, subjects, phrases):
        return _INCONSISTENT

    def sentence(index: int, fact: str) -> str:
        label = points[index]["subject"].strip()
        return (f"{label}: " if label else "") + fact + "."

    probes = [(answer, 1.0), (question, 0.0)]
    for i, phrase in enumerate(phrases):
        if count == 2:
            probes.append((sentence(i, phrase), 0.5))
        probes.extend((sentence(i, alias), 1 / count) for alias in paraphrases[i])
    probes.append((" ".join(sentence(i, "not " + fact) for i, fact in enumerate(phrases)), 0.0))
    if count == 2:
        probes.append((sentence(0, phrases[1]) + " " + sentence(1, phrases[0]), 0.0))
    for text, expected in probes:
        if error := _probe(grader, rule, text, expected, "3"):
            return error
    return None
