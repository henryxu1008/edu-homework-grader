"""Offline role audit using existing evidence only. Not imported by the live reviewer."""

from __future__ import annotations

import re
from dataclasses import replace

from .contextual_reading import JointEvidence
from .reading import _NEGATION, _contains, _words
from .reading_alignment import _AGENCY, Alignment, align_point
from .reading_assistance import AssistanceRequest, _terms
from .reading_dependencies import DependencyEvidence
from .reading_event_alignment import EventDecision, assess_event
from .reading_facts import PointFact, SourceFact, prepare_facts
from .reading_quantities import (
    _NUMBER,
    _UNITS_BY_NAME,
    _normalize,
    _prepare,
    requested_count,
)
from .reading_review_risks import UnverifiedClaim, remaining_risks
from .semantic_review import Findings, ReviewedEvidence, ReviewedPoint, reconcile


def _canonical(raw: str) -> str:
    """Use the existing parser and its range/sign checks before token alignment."""
    return _normalize(_prepare(raw))


# A label is an opaque token. Keep its exact range and leading zeros and
# never match the numeric prefix of a decimal or alphanumeric identifier.
_LABEL = re.compile(r"\b([a-z]+) (?:number )?([0-9]{1,8})(?=\s|[.,?!](?:\s|$)|$)")


def _identifier(
    text: str, prompt: str, source: str, quotes: tuple[str, ...]
) -> tuple[str, str] | None:
    """Require a shared label, independent of the quantity and position in the event.

    An ordinal position is not evidence of an identifier. The second arrival
    need not have serial number 2. A repeated predicate followed by a quantity
    does not turn it into a label either. Require an explicit label marker.
    """
    heads = {
        h
        for raw in (text, prompt, *quotes)
        for h in re.findall(r"\b([a-z]+) number [0-9]", raw)
        if h not in _UNITS_BY_NAME
    }
    if not heads:
        return None

    def labels(raw: str):
        return [m for m in _LABEL.finditer(raw) if m[1] in heads]

    stated = labels(text)
    asked = labels(prompt)
    attested = [m for line in quotes for m in labels(line)]
    if (
        len(stated) != 1
        or len(asked) != 1
        or len(attested) != 1
        or asked[0].groups() != attested[0].groups()
        or stated[0][1] != asked[0][1]
    ):
        return text, "insufficient/identifier"
    label = stated[0]
    if label[2] != asked[0][2]:
        return text, "conflict/identifier"

    # Check the whole cited event and the local entity modifier, not just
    # the digit. Do not substitute an agent, attribute, action or recipient.
    def event(raw: str, match: re.Match[str]) -> str:
        return (raw[: match.start()] + match[1] + raw[match.end() :]).rstrip(".!?")

    def modifier(m: re.Match[str]):
        return m.string[: m.start()].split()[-1:]

    if (
        attested[0].string != source
        or modifier(asked[0]) != modifier(attested[0])
        or event(source, attested[0]) != event(text, label)
    ):
        return text, "insufficient/event"
    return event(text, label), "verified/identifier"


def _subject_matches(source: SourceFact, subject: list[str]) -> bool:
    """Bind modifiers to the source's grammatical subject, never the whole line."""
    actor = _words(source.actor)
    if actor not in {"each", "every"}:
        parts = actor.split()
        return bool(parts) and parts[0] in {"each", "every"} and parts[1:] == subject
    # A distributive pronoun can point back to the immediately preceding
    # counted noun phrase. Only accept a single, fully matched phrase.
    before, comma, after = source.text.rpartition(",")
    if not comma or not _words(after).startswith(actor + " " + _words(source.action) + " "):
        return False
    before = _canonical(before)
    values = list(_NUMBER.finditer(before))
    if len(values) != 1 or not values[0][0].isdigit() or int(values[0][0]) < 2:
        return False
    phrase = before[values[0].end() :].strip()
    direct = " ".join(subject)
    # Compare complete noun phrases, including the complement of the head.
    head_last = " ".join([subject[-1], "of", *subject[:-1]])
    return bool(_terms(phrase)) and (
        _terms(phrase) == _terms(direct)
        or (len(subject) > 1 and " of " in phrase and _terms(phrase) == _terms(head_last))
    )


def _unit_subject(fact: PointFact, text: str, prompt: str) -> str | None:
    """Identify a single counted subject of a measured event, not a rate or a second result."""
    source = fact.source
    nums = list(_NUMBER.finditer(text))
    if (
        len(nums) != 2
        or nums[0].start() != 0
        or nums[0][0] != "1"
        or not source.actor
        or not source.action
        or not source.object
        or _words(source.object) != _words(fact.amount_reference)
    ):
        return None
    prefix = text[nums[0].end() : nums[1].start()].strip()
    if not re.fullmatch(r"[a-z]+(?: [a-z]+)+", prefix):
        return None
    *subject, predicate = prefix.split()
    head = subject[-1]
    if (
        head in _UNITS_BY_NAME
        or prompt.split().count(head) != 1
        or not any(_contains(prompt, f"1 {name}") for name in (head, " ".join(subject)))
        or _terms(predicate) != _terms(_words(source.action))
        or not _terms(predicate)
        or _NEGATION.search(text)
    ):
        return None
    if not _subject_matches(source, subject):
        return None
    # Compare only the source's governed quantity. A second predicate or
    # participant cannot be dropped after the number has been validated.
    if not _words(source.text).endswith(
        _words(source.actor + " " + source.action + " " + source.object)
    ):
        return None
    # A leftover predicate or object would be an unverified new assertion.
    tail = text[nums[1].start() :].rstrip(".!?")
    if not re.fullmatch(r"[0-9]+(?:[./][0-9]+)? [a-z]+", tail):
        return None
    return text[nums[0].end() :].strip()


def _project(
    request: AssistanceRequest, fact: PointFact, evidence: tuple[str, ...], proof: Alignment
) -> tuple[PointFact, str] | None:
    """Project one explicitly grounded entity marker out of the measurement channel only."""
    values = proof.amounts
    if (
        fact.owner
        or values.reason != "cardinality"
        or len(values.expected) != 1
        or len(values.actual) != 2
        or any(v.per for v in values.expected + values.actual)
        or values.expected[0].kind not in {"count", "measure"}
        or fact.source.text not in evidence
        or any(_NEGATION.search(_words(t)) for t in (fact.claim.text, fact.source.text))
    ):
        return None
    try:
        text = _canonical(fact.claim.text)
        prompt = _canonical(request.prompt)
        quoted = tuple(_canonical(line) for line in evidence)
        identifier = _identifier(text, prompt, _canonical(fact.source.text), quoted)
        unit = _unit_subject(fact, text, prompt) if values.expected[0].kind == "measure" else None
    except (ImportError, ArithmeticError, ValueError):
        return None
    if identifier is not None:
        text, reason = identifier
        if not reason.startswith("verified/"):
            return fact, reason
    elif unit:
        text, reason = unit, "verified/subject"
    else:
        return None
    # Keep the original answer quote, normalized proposition and owner.
    # Only the independent numeric parser sees this adjusted quantity view.
    return replace(fact, claim=replace(fact.claim, text=text)), reason


def _role_gap(request: AssistanceRequest, fact: PointFact, proof: Alignment) -> str | None:
    """Equivalent values do not establish the counted population or the same event."""
    if len(proof.amounts.expected) != 1 or len(proof.amounts.actual) != 1:
        return None
    left, right = proof.amounts.expected[0], proof.amounts.actual[0]
    if (
        left.kind == right.kind == "count"
        and left.referent
        and right.referent
        and proof.amounts.reason != "rubric_object"
        and len(right.referent) > len(left.referent)
        and right.referent != requested_count(request.prompt)
        and not _contains(
            " ".join(_terms(_words(request.prompt))),
            " ".join(right.referent[: -len(left.referent)]),
        )
    ):
        return "insufficient/population"
    # A near-copy with one changed actor, transaction or recipient needs
    # evidence. Do not equate two events based solely on their amount.
    source, claim = fact.source.text, fact.claim.text
    try:
        original = _words(_canonical(source)).split()
        stated = _words(_canonical(claim)).split()
    except (ImportError, ArithmeticError, ValueError):
        return None

    # A change of transaction is comparable only for the same explicit actor.
    # Perspective changes (e.g. a cost vs what the buyer received) remain
    # outside this audit unless we have a subject on both sides.
    def transaction(words: list[str]) -> tuple[str, str]:
        event = " ".join(words)
        action = _AGENCY.search(event)
        if not action:
            return "", ""
        return event[: action.start()].strip(), action[0]

    actor, action = transaction(original)
    stated_actor, stated_action = transaction(stated)
    if actor and actor == stated_actor and action != stated_action:
        return "insufficient/event"
    if len(stated) == len(original) and len(stated) >= 3:
        changes = [(s, t) for s, t in zip(original, stated, strict=True) if s != t]
        if len(changes) == 1:
            before, after = changes[0]
            if after not in _words(request.prompt).split() and (
                _AGENCY.fullmatch(before)
                or _AGENCY.fullmatch(after)
                or any(w[:1].isupper() and _words(w) == after for w in claim.split())
            ):
                return "insufficient/event"
    return None


def _hold(point: ReviewedPoint, reason: str) -> str:
    # The model checks are immutable. Only an actual model conflict permits
    # semantic.status=contradicted in the Core contract. Record independent
    # conflicts in the development trace rather than inventing a model check.
    point.semantic.status = "insufficient"
    point.reason = "needs_check"
    flags = [*point.semantic.previous_risks, *point.risks, "insufficient"]
    point.risks = list(dict.fromkeys(flags))
    return reason


def _audit(
    request: AssistanceRequest, baseline: JointEvidence, fact: PointFact, point: ReviewedPoint
) -> str:
    semantic = point.semantic
    if semantic.status != "supported":
        return "unchanged/" + semantic.status
    if not fact.claim.fact:
        return _hold(point, "insufficient/claim")
    quotes = tuple(request.reading_material[s.start : s.end] for s in semantic.source_quotes)
    alignment = align_point(request, fact, quotes)
    if alignment.wrong_owner:
        return _hold(point, "conflict/owner")
    if alignment.quantity == "absent":
        return "unchanged/non_numeric"

    projected = _project(request, fact, quotes, alignment)
    if projected:
        adjusted, reason = projected
        if not reason.startswith("verified/"):
            return _hold(point, reason)
        alignment = align_point(request, adjusted, quotes)
        if alignment.quantity == "equivalent":
            if gap := _role_gap(request, fact, alignment):
                return _hold(point, gap)
            # The model must independently bind the action and its object.
            # A role projection never overrides another warning or missing citation.
            checks = semantic.checks
            if (
                set(point.risks) <= {"quantity"}
                and set(semantic.previous_risks) <= {"quantity"}
                and (reason != "verified/identifier" or checks.actor == "aligned")
                and checks.quantity
                == checks.object
                == checks.action
                == checks.relation
                == "aligned"
            ):
                i = fact.number - 1
                try:
                    risks = remaining_risks(
                        request, i, baseline.points[i], checks, adjusted, quotes
                    )
                except UnverifiedClaim:
                    return _hold(point, "insufficient/guard")
                if not risks:
                    point.risks = []
                    point.reason = "semantic_support"
                    return reason
            return _hold(point, "insufficient/guard")

    if alignment.quantity == "conflict":
        return _hold(point, "conflict/" + alignment.amounts.reason)
    if alignment.binding == "unverified":
        return _hold(point, "insufficient/owner")
    if alignment.quantity == "unknown":
        amounts = alignment.amounts
        # Only scope new abstentions to additional independent counts.
        # Rates, shares and compound measures need a separate proof system.
        extra = (
            amounts.reason == "cardinality"
            and len(amounts.expected) == 1 < len(amounts.actual)
            and not any(v.per for v in amounts.actual + amounts.expected)
            and amounts.expected[0].kind in {v.kind for v in amounts.actual}
            and any(v.kind == "count" for v in amounts.actual)
        )
        if point.risks or extra or amounts.reason == "dependency":
            return _hold(point, "insufficient/" + amounts.reason)
        return "unchanged/out_of_scope"
    if gap := _role_gap(request, fact, alignment):
        return _hold(point, gap)
    return "unchanged/equivalent"


def review_roles(
    request: AssistanceRequest, baseline: JointEvidence, findings: Findings
) -> tuple[ReviewedEvidence, list[str]]:
    """Run only on cached findings. The production reconciliation path stays untouched."""
    result = reconcile(request, baseline, findings)
    plan = prepare_facts(request, baseline)
    reasons = [
        _audit(request, baseline, fact, point)
        for fact, point in zip(plan.points, result.points, strict=True)
    ]
    return result, reasons


def review_with_events(
    request: AssistanceRequest,
    baseline: JointEvidence,
    findings: Findings,
    dependencies: DependencyEvidence | None = None,
) -> tuple[ReviewedEvidence, list[str], tuple[EventDecision, ...] | None]:
    """Offline comparison with optional, previously validated dependency evidence.

    Absence means legacy replay. Never manufacture syntax from the text of an
    archived response. A supplied but invalid record must raise before review.
    """
    if dependencies is not None:
        dependencies.validate_request(request)
    result, reasons = review_roles(request, baseline, findings)
    if dependencies is None:
        return result, reasons, None

    audit = []
    for index, point in enumerate(result.points):
        quote = point.semantic.answer_quote
        decision = (
            assess_event(
                request,
                dependencies,
                index,
                source_quotes=point.semantic.source_quotes,
                answer_quote=quote,
            )
            if quote is not None
            else EventDecision("insufficient", "answer_quote")
        )
        audit.append(decision)
        # Keep the underlying model's checks and citations intact. An independent
        # conflict can put support on hold, but an incomplete parse alone cannot
        # override a prior decision. Neither case grants credit.
        if point.semantic.status == "supported" and (
            decision.state == "conflict" or decision.reason in {"unbound_event", "different_event"}
        ):
            reasons[index] = _hold(point, f"{decision.state}/{decision.reason}")
    return result, reasons, tuple(audit)
