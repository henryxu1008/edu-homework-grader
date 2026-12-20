"""Adjudicate v2 warnings only after the semantic reviewer reports support."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING

from .contextual_reading import JointPoint, TextRange
from .reading import _NEGATION, _clauses, _contains, _content, _owned_fact, _words
from .reading_assistance import _ATTRIBUTES, _COLORS, _RELATIONS, AssistanceRequest, Risk, _terms
from .reading_links import _DAY, Links
from .reading_nli import _DENIAL
from .reading_quantities import compare_quantities

if TYPE_CHECKING:
    from .semantic_review import Checks


class UnverifiedClaim(ValueError):
    """A supported verdict lacks an attributable claim and needs a local downgrade."""


@dataclass(frozen=True)
class Claim:
    text: str
    quote: TextRange
    fact: str | None


def claim_for(request: AssistanceRequest, index: int, links: Links) -> Claim:
    """Resolve attribution and quotation together. Never cut normalized text for display."""
    answer = request.text
    full = TextRange(start=0, end=len(answer))
    points = request.rule.scoring_points
    if len(points) == 1:
        return Claim(answer, full, _words(answer))

    subjects = [_words(p.subject) for p in points]
    aliases = {}
    for pair in ({"daybreak", "dawn"}, {"midday", "noon"}):
        # Do not collapse distinct rubric labels or rewrite a person's name.
        labels = pair.intersection(subjects)
        if len(labels) == 1:
            label = next(iter(labels))
            if re.search(
                rf"\b(?:at|by|before|after|until) {label}\b", _words(request.reading_material)
            ):
                aliases[next(iter(pair - labels))] = label

    # A shared generic group suffix can be omitted when each proper name is
    # unique, present in the source and distinct from all linked identities.
    short = [
        re.fullmatch(r"(?:[Tt]he )?([A-Z][a-z]+) (club|team|group|class|school)", p.subject)
        for p in points
    ]
    if all(short) and short[0][2] == short[1][2] and short[0][1] != short[1][1]:
        for label, match in zip(subjects, short, strict=True):
            name = match[1]
            if (
                name.lower() not in links.labels
                and len(re.findall(rf"\b{name}\b", request.reading_material)) == 1
                and _contains(_words(request.reading_material), label.removeprefix("the "))
                and re.search(rf"\b{name}\b(?! {match[2]}\b)", answer)
            ):
                aliases[name.lower()] = label
    colors = [s.removeprefix("the ").removesuffix(" team") for s in subjects]
    uniform = (
        all(s.endswith(" team") for s in subjects)
        and len(set(colors)) == 2
        and set(colors) <= _COLORS
        and set(colors) <= set(_words(request.reading_material).split())
    )

    def normalize(value: str) -> str:
        value = links.normalize(value)
        if uniform:
            for color, label in zip(colors, subjects, strict=True):
                value = re.sub(
                    rf"\b(?:the )?(?:runners|players|athletes|competitors|those) in {color}\b",
                    label,
                    value,
                )
        return " ".join(aliases.get(w, w) for w in value.split())

    clauses = _clauses(answer, subjects, normalize=normalize)
    matches = [c for c in clauses if c.mentions(subjects[index])]
    if len(matches) != 1 or matches[0].mentions(subjects[1 - index]):
        return Claim(answer, full, None)
    original = matches[0].original.rstrip(",")
    if answer.count(original) != 1:
        return Claim(answer, full, None)
    start = answer.index(original)
    fact, error = _owned_fact(points[index], points, clauses)
    # A label alone ("at dawn and noon ...") cannot provide two assertions.
    if not set(_content(fact)) - {"at", "by", "in", "during", "before", "after", "until"}:
        fact = ""
    if not error and len(links.paths) == 2:
        other = links.paths[1 - index]
        own = links.paths[index]
        if (
            other.names
            and other.names != own.names
            and any(f" {alias} " in f" {_words(original)} " for alias in other.names)
        ):
            error = "other_fact"
        if links.relative and len(clauses) != 2:
            error = "ambiguous_date"
    raw = original.partition(":")[2] if matches[0].label else original
    return Claim(
        raw, TextRange(start=start, end=start + len(original)), None if error or not fact else fact
    )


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
    if fresh & anchor:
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
    request: AssistanceRequest, index: int, old: JointPoint, checks: Checks, claim: Claim
) -> list[Risk]:
    """Separate demonstrable conflicts from differences requiring a relevant check."""
    actual = claim.fact
    if not actual or _words(request.text) == _words(request.prompt):
        return _unverified(old)
    point = request.rule.scoring_points[index]
    reference = point.evidence_phrases[0]
    expected = _words(reference)
    prompt = _words(request.prompt)
    span = old.context.source
    source = _words(request.reading_material[span.start : span.end]) if span else ""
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
        or _unverified_target(prompt, expected, actual, point.phrases, source if entailed else "")
        or _reversed(expected, actual)
    ):
        return _unverified(old)
    quantity = compare_quantities(reference, claim.text)
    if quantity == "conflict":
        return list(dict.fromkeys([*old.risks, "quantity"]))
    if ("insufficient" in old.risks or "ownership" in old.risks) and _unsupported_restatement(
        prompt, actual, point.phrases, source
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

    if quantity == "unknown":
        locked.add("quantity")

    def relevant(risk: Risk) -> bool:
        if risk == "quantity" and quantity == "absent":
            if "once" in actual_words | expected_words:
                return checks.relation == "aligned"
            if "one" in actual_words | expected_words:
                return checks.object == "aligned"
        if risk == "role" and quantity == "equivalent" and " parts " in expected:
            return checks.quantity == checks.object == checks.relation == "aligned"
        if risk == "ownership":
            # A spatial or measured property can have a named, non-acting
            # subject. The uniquely owned clause must independently agree.
            if checks.object == "aligned" and _words(claim.text).startswith(subject + " "):
                if (
                    quantity == "equivalent"
                    and checks.quantity == "aligned"
                    and re.search(r"\bas (?:long|wide|high) as\b", expected)
                    and re.search(r"\b(?:length|width|height) of\b", actual)
                ):
                    return True
                directions = {"north", "south", "east", "west"}
                if (
                    checks.relation == "aligned"
                    and expected_words & directions
                    and actual_words & directions == expected_words & directions
                    and re.match(
                        r"^(?:(?:was|is|stood|lay|due|directly) )*(?:north|south|east|west) of \w+",
                        actual,
                    )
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
