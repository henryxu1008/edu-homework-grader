"""Adjudicate v2 warnings only after the semantic reviewer reports support."""

from __future__ import annotations

import re
from collections import Counter
from itertools import pairwise
from typing import TYPE_CHECKING

from .contextual_reading import JointPoint
from .reading import _NEGATION, _contains, _content, _words
from .reading_alignment import align_point
from .reading_answer_slots import (
    calendar_equivalent,
    matches_option,
    missing_detail,
    reversed_movement,
)
from .reading_assistance import _ATTRIBUTES, _RELATIONS, AssistanceRequest, Risk, _terms
from .reading_links import _DAY
from .reading_facts import PointFact
from .reading_nli import _DENIAL

if TYPE_CHECKING:
    from .semantic_review import Checks


class UnverifiedClaim(ValueError):
    """A supported verdict lacks an attributable claim and needs a local downgrade."""


def _polarity_locked(reference: str, claim: str, checks: Checks) -> bool:
    """A substitution excludes an alternative. A prevention denies its consequence."""
    if _DENIAL.search(claim):
        return True
    if checks.relation == "aligned" and checks.object == "aligned":
        # Replacing A with B excludes A. Repeating the nouns in the opposite
        # roles is not an equivalent use of "instead of".
        chosen, marker, excluded = claim.partition(" instead of ")
        replacement = re.search(r"\breplac(?:e|es|ed|ing) (.+?) with (.+)", reference)
        if marker:
            if replacement:
                removed, added = (set(_content(part)) for part in replacement.groups())
            else:
                selected, _, omitted = reference.partition(" instead of ")
                removed, added = set(_content(omitted)), set(_content(selected))
            if not (added - removed) & set(chosen.split()):
                return True
            if (removed - added) & set(chosen.split()) or (added - removed) & set(excluded.split()):
                return True
            # Only remove this connective. Keep other denials in the claim.
            claim = f"{chosen} {excluded}"
            reference = reference.replace(" instead of ", " ", 1)
    if (
        checks.action == checks.relation == "aligned"
        and re.search(r"\b(?:prevent\w*|kept|keeps?|stopped) .+ from \w+ing\b", reference)
        and not _NEGATION.search(reference)
        and re.search(r" so (?:that )?\w+ (?:could|can|would) not \w+", claim)
        and _NEGATION.findall(claim) == ["not"]
    ):
        prevented = set(_content(reference.rpartition(" from ")[2]))
        denied = set(_content(claim.partition(" not ")[2]))
        if prevented & denied:
            return False
    return bool(_NEGATION.search(claim) or _NEGATION.search(reference))


def _negative_detail(prompt: str, source: str, expected: str, answer: str, checks: Checks) -> bool:
    """A short noun anchor can be the object of an explicitly negative question."""
    if (
        checks.action != "aligned"
        or checks.object != "aligned"
        or not prompt.startswith(("which ", "who ", "what "))
        or _NEGATION.search(expected)
        or _DENIAL.search(answer)
        or any(len(_NEGATION.findall(t)) != 1 for t in (prompt, answer, source))
    ):
        return False
    # Require the same negated predicate in all three texts and a direct link
    # to the expected object in the source. Never drop polarity in isolation.
    match = re.search(r"\b(?:no|not) (\w+)\b", prompt)
    if not match:
        return False
    predicate = match[1]
    anchored = f"not {predicate} {expected}"
    if f" {anchored} " not in f" {source} ":
        return False
    if f" {anchored} " in f" {answer} ":
        return True
    frame = prompt[: match.end()].split()[-3:]
    before, marker, _ = (answer + " ").partition(" " + " ".join(frame) + " ")
    detail = set(_content(expected))
    return bool(marker and detail and detail <= set(_content(before)))


def _placeholder(prompt: str, claim: str, phrases: list[str]) -> bool:
    """A generic answer slot cannot be supplied by the passage or the question."""
    fresh = set(_terms(claim)) - set(_terms(prompt))
    if any(_contains(claim, phrase) or fresh.intersection(_terms(phrase)) for phrase in phrases):
        return False
    return bool(
        re.search(
            r"\b(?:something (?:happened|caused|that|made|triggered)|"
            r"(?:a |one |some )?(?:place|position) in relation to|"
            r"(?:a|one|some|another) (?:destination|location|direction|reason|event|person)|"
            r"(?:something|someone|somewhere|another|somebody) (?:on|at|in|for|from|to|behind)\b)",
            claim,
        )
        or not set(_content(claim))
        - {
            "another",
            "other",
            "someone",
            "something",
            "somewhere",
            "somebody",
            "else",
            "on",
            "in",
            "at",
            "from",
            "there",
        }
    )


def _unsupported_restatement(prompt: str, claim: str, phrases: list[str], source: str) -> bool:
    """Keep a prior warning for an echo with no independent detail from the anchor."""
    question = _terms(prompt)
    words = _terms(claim)
    fresh = set(words) - set(question)
    anchor = {w for phrase in [source, *phrases] for w in _terms(phrase)}
    if fresh & anchor or matches_option(claim, phrases):
        return False
    # A completely reworded answer can be valid. Only lock this warning for
    # a repeated sequence of question terms or a claim with no novel content.
    pairs = set(pairwise(question))
    return not fresh or bool(pairs.intersection(pairwise(words)))


def _reversed(reference: str, claim: str) -> bool:
    """A pure permutation, or a direction change with both arguments unchanged."""
    left, right = _content(reference), _content(claim)
    if Counter(left) == Counter(right) and left != right:
        return True
    # Inverting a comparison requires switching its arguments too. A leading
    # subject or introductory phrase cannot hide the unchanged comparator.
    opposites = (
        ({"warmer", "hotter"}, {"cooler", "colder"}),
        ({"faster", "quicker"}, {"slower"}),
        ({"higher"}, {"lower"}),
        ({"more"}, {"less", "fewer"}),
        ({"longer"}, {"shorter"}),
        ({"deeper"}, {"shallower"}),
    )
    if left.count("than") == right.count("than") == 1:
        i, j = left.index("than"), right.index("than")
        if (
            i
            and j
            and left[i + 1 :]
            and left[i + 1 :] == right[j + 1 :]
            and any(
                (left[i - 1] in a and right[j - 1] in b) or (left[i - 1] in b and right[j - 1] in a)
                for a, b in opposites
            )
        ):
            return True
    if len(left) != len(right):
        return False
    changes = [(a, b) for a, b in zip(left, right) if a != b]
    return len(changes) == 1 and frozenset(changes[0]) in _RELATIONS


_DIMENSIONS: dict[Risk, tuple[str, ...]] = {
    "entity": ("object",),
    "relation": ("relation",),
    "quantity": ("quantity",),
    "negation": ("action", "relation"),
    "ownership": ("actor",),
    "role": ("actor",),
    "context": ("relation", "action"),
}


def _unverified(old: JointPoint) -> list[Risk]:
    # Only a verified number conflict can append a new risk to a supported
    # verdict. Missing evidence instead needs an insufficient verdict.
    if not old.risks:
        raise UnverifiedClaim("No verified support for this claim")
    return old.risks


def _unverified_target(
    prompt: str, expected: str, actual: str, phrases: list[str], entailed_source: str
) -> bool:
    # Absolute weekdays cannot be inferred from a bare relative interval.
    if (
        _DAY.search(actual)
        and re.search(r"\bdays? (?:before|after)\b", expected)
        and not re.search(r"\bdays? (?:before|after|earlier|later)\b", actual)
        and not any(_contains(actual, phrase) for phrase in phrases)
    ):
        return True
    # Keep a concrete but uncorroborated destination for review. This is
    # deliberately limited to short named targets, not descriptive clauses.
    if prompt.startswith("where ") and re.fullmatch(r"(?:the |a |an )?\w+(?: \w+)?", expected):
        target = re.search(r"\b(?:to|into|at) (?:the |a |an )?(\w+(?: \w+)?)$", actual)
        if target and not any(
            set(_terms(target[1])).intersection(_terms(phrase)) for phrase in phrases
        ):
            # A missing shared noun alone cannot overturn independent NLI
            # support when the original event and direction are unchanged.
            frame = actual[: target.start()].strip()
            preposition = target[0].split()[0]
            return not frame or entailed_source != f"{frame} {preposition} {expected}"
    return False


def remaining_risks(
    request: AssistanceRequest,
    index: int,
    old: JointPoint,
    checks: Checks,
    fact: PointFact,
    citations: tuple[str, ...],
) -> list[Risk]:
    """Separate demonstrable conflicts from differences requiring a relevant check."""
    claim = fact.claim
    actual = claim.fact
    if not actual or _words(request.text) == _words(request.prompt):
        return _unverified(old)
    point = request.rule.scoring_points[index]
    reference = fact.reference
    expected = _words(reference)
    prompt = _words(request.prompt)
    original_source = fact.source.text
    source = _words(original_source)
    # _owned_fact removes the rubric subject. Use the original clause to
    # detect a direction whose reference point was changed to that subject.
    subject = _words(point.subject)
    direction = re.search(r"\b(north|south|east|west) of\b", expected)
    if (
        subject
        and direction
        and _contains(_words(claim.text), f"{direction[0]} {subject}")
        and _contains(source, subject)
        and not _contains(source, f"{direction[0]} {subject}")
    ):
        return _unverified(old)
    entailed = (
        not old.risks
        and old.reason == "supported_entailment"
        and checks.action == checks.object == checks.relation == "aligned"
    )
    if (
        _placeholder(prompt, actual, point.phrases)
        or reversed_movement(prompt, expected, actual)
        or (len(request.rule.scoring_points) == 1 and missing_detail(prompt, actual, point.phrases))
        or _unverified_target(prompt, expected, actual, point.phrases, source if entailed else "")
        or _reversed(expected, actual)
    ):
        return _unverified(old)
    alignment = align_point(request, fact, citations)
    # Positive reviewer checks cannot supply a missing property attachment.
    if alignment.wrong_owner or alignment.binding == "unverified":
        return _unverified(old)
    quantity = alignment.quantity
    if quantity == "conflict":
        return list(dict.fromkeys([*old.risks, "quantity"]))
    if (
        alignment.binding != "detail"
        and ("insufficient" in old.risks or "ownership" in old.risks)
        and _unsupported_restatement(prompt, actual, point.phrases, source)
    ):
        return old.risks
    locked: set[Risk] = {"source"}
    if _polarity_locked(expected, actual, checks) and not _negative_detail(
        prompt, source, expected, actual, checks
    ):
        if bool(_NEGATION.search(expected)) != bool(_NEGATION.search(actual)) or _DENIAL.search(
            actual
        ):
            return _unverified(old)
        locked.add("negation")
    actual_words, expected_words = set(actual.split()), set(expected.split())
    if any(
        actual_words & group
        and expected_words & group
        and not (actual_words & expected_words & group)
        for group in _ATTRIBUTES
    ):
        return _unverified(old)
    if (
        "?" in request.text
        or "？" in request.text
        or len(_NEGATION.findall(actual)) > 1
        or re.search(r"\b(?:maybe|perhaps|possibly|allegedly|supposedly)\b", actual)
    ):
        return _unverified(old)
    if "role" in old.risks and old.context.source:
        span = old.context.source
        names = set(re.findall(r"\b[A-Z][a-z]+\b", request.reading_material[span.start : span.end]))
        common = {name.lower() for name in names} & actual_words
        if len(common - {"the", "a", "an", "in", "on", "at", "she", "he", "they", "it"}) >= 2:
            locked.add("role")

    calendar_match = (
        "quantity" in old.risks
        and quantity in {"absent", "unknown"}
        and checks.relation == "aligned"
        and calendar_equivalent(expected, actual, point.phrases)
    )
    if quantity == "unknown" and not calendar_match:
        proof = alignment.amounts
        # An incompatible noun, unit or denominator is independent of v2.
        # It cannot be silently dismissed when v2 had only an ownership flag.
        if "quantity" not in old.risks and proof.expected:
            # Treat an unsafe range, an incompatible observation or a changed
            # named referent as new evidence. A failed parse is never an exact
            # match. A functioning semantic review still has to confirm ordinary
            # omissions that do not assert a different amount.
            if proof.reason in {"unresolved", "role", "referent", "unit", "ambiguous"}:
                return _unverified(old)
            if proof.reason in {"cardinality", "rate_structure", "missing"} and (
                checks.quantity != "aligned" or checks.relation != "aligned"
            ):
                return _unverified(old)
        locked.add("quantity")

    def relevant(risk: Risk) -> bool:
        if risk == "quantity" and calendar_match:
            return True
        if risk == "quantity" and quantity == "absent":
            if "once" in actual_words | expected_words:
                return checks.relation == "aligned"
            if "one" in actual_words | expected_words:
                return checks.object == "aligned"
        if risk == "role" and quantity == "equivalent" and " parts " in expected:
            return checks.quantity == checks.object == checks.relation == "aligned"
        if risk == "ownership":
            if alignment.binding == "detail":
                return checks.object == "aligned" and "aligned" in {
                    checks.action,
                    checks.relation,
                    checks.actor,
                }
            if checks.object == "aligned" and (
                (alignment.binding == "measurement" and checks.quantity == "aligned")
                or (alignment.binding == "location" and checks.relation == "aligned")
            ):
                return True
            return checks.actor == "aligned" or (
                _words(request.rule.scoring_points[index].subject)
                in {"dawn", "daybreak", "noon", "midday"}
                and checks.relation == "aligned"
            )
        return risk not in _DIMENSIONS or any(
            getattr(checks, dimension) == "aligned" for dimension in _DIMENSIONS[risk]
        )

    return [risk for risk in old.risks if risk in locked or not relevant(risk)]
