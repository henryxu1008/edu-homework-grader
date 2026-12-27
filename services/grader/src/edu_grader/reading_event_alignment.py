"""Independent, read-only comparison of cited count events. No scoring or provider calls."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal

from .contextual_reading import TextRange
from .reading_assistance import AssistanceRequest
from .reading_dependencies import DependencyEvidence, Document, Event
from .reading_quantities import _count_detail, inspect_quantities, requested_count


@dataclass(frozen=True)
class EventDecision:
    state: Literal["supported", "conflict", "insufficient"]
    reason: str
    # Token IDs are local to the three original documents, in that order.
    question: int | None = None
    source: int | None = None
    answer: int | None = None


@dataclass(frozen=True)
class _Role:
    action: int
    actor: int
    object: int
    links: tuple[tuple[int | None, int], ...]


@dataclass(frozen=True)
class _Observation:
    role: _Role
    predicate: int
    quantity: TextRange


def _role(doc: Document, event: Event, obj: int) -> _Role | None:
    """Only assert unambiguous noun roles. Do not resolve personal pronouns by proximity."""
    t = doc.tokens
    if (
        event.negated
        or event.actor is None
        or t[event.actor].pos != "PROPN"
        or t[event.predicate].pos != "VERB"
        or t[obj].pos != "NOUN"
        or t[event.predicate].dep not in {"ROOT", "conj"}
        # An object-specific recipient cannot be copied to a coordinated object.
        or (len(event.objects) > 1 and event.links)
    ):
        return None
    names = {event.actor, *(target for _, target in event.links)}
    if any(t[i].pos != "PROPN" for i in names):
        return None
    if any(a.head in names and a.dep not in {"punct", "case"} for a in t):
        return None
    if any(
        a.head == event.predicate and a.dep in {"advcl", "mark", "prt", "advmod", "xcomp", "ccomp"}
        for a in t
    ):
        return None
    links = tuple(
        (None if p is None else t[p].lemma, t[recipient].lemma) for p, recipient in event.links
    )
    return _Role(t[event.predicate].lemma, t[event.actor].lemma, t[obj].lemma, links)


def _question(request: AssistanceRequest, doc: Document) -> _Role | None:
    # Match the requested count head to this event, even when the parser
    # attached the fronted object to its auxiliary rather than to the verb.
    wanted = requested_count(request.prompt)
    if not wanted or len(wanted) != 1 or len(doc.events) != 1:
        return None
    (event,) = doc.events
    targets = []
    for i, token in enumerate(doc.tokens):
        if (
            token.pos != "NOUN"
            or _count_detail(request.prompt[token.start : token.end].casefold()) != wanted
        ):
            continue
        head = doc.tokens[token.head]
        if token.head == event.predicate or (head.dep == "aux" and head.head == event.predicate):
            targets.append(i)
    if len(targets) != 1:
        return None
    return _role(doc, event, targets[0])


def _observations(doc: Document, raw: str, quotes: Sequence[TextRange]) -> list[_Observation]:
    # A partial quotation must not silently drop qualifications, dependents,
    # or the actor inherited by a coordinated verb. Require a complete sentence.
    t = doc.tokens
    sentences = {}
    for a in t:
        if a.pos != "SPACE":
            sentences.setdefault(a.sentence, [a.start, a.end])[1] = a.end
    # Non-assertions cannot prove or refute an event. Restrict the audit
    # to simple statements. Passive auxiliaries are handled by the arc roles.
    uncertain = {a.sentence for a in t if a.dep in {"aux", "mark", "neg"}}
    covered = {
        n
        for n, (start, end) in sentences.items()
        if n not in uncertain
        and not {"?", "？"}.intersection(raw[start:end])
        and any(span.start <= start and end <= span.end for span in quotes)
    }
    result = []
    for event in doc.events:
        if t[event.predicate].sentence not in covered:
            continue
        counts = Counter(o for _, o in event.counts)
        for number, obj in event.counts:
            if (
                counts[obj] != 1
                or t[number].pos != "NUM"
                or number + 1 != obj
                or any(
                    a.head == number
                    or (a.head == obj and a.dep not in {"nummod", "prep", "conj", "cc", "punct"})
                    for a in t
                )
            ):
                continue
            role = _role(doc, event, obj)
            if role:
                result.append(
                    _Observation(
                        role, event.predicate, TextRange(start=t[number].start, end=t[obj].end)
                    )
                )
    return result


def _dative_alternation(
    request: AssistanceRequest,
    evidence: DependencyEvidence,
    ref: _Observation,
    answer: _Observation,
) -> bool:
    """A bare indirect object can be the same recipient as a verb's to-phrase."""
    if (
        len(ref.role.links) != 1
        or len(answer.role.links) != 1
        or replace(ref.role, links=answer.role.links) != answer.role
    ):
        return False
    ((left, expected),) = ref.role.links
    ((right, stated),) = answer.role.links
    if expected != stated or (left is None) == (right is None):
        return False

    for doc, raw, item in (
        (evidence.source, request.reading_material, ref),
        (evidence.answer, request.text, answer),
    ):
        event = next(e for e in doc.events if e.predicate == item.predicate)
        ((prep, target),) = event.links
        # Neither an object modifier nor a different relation (from, for, ...)
        # can be silently treated as a recipient of this action.
        token = doc.tokens[target if prep is None else prep]
        if token.head != item.predicate or (
            prep is not None and raw[token.start : token.end].casefold() != "to"
        ):
            return False
    return True


def assess_event(
    request: AssistanceRequest,
    evidence: DependencyEvidence,
    index: int,
    *,
    source_quotes: Sequence[TextRange],
    answer_quote: TextRange,
) -> EventDecision:
    """Check each point against its own eligible source and answer slices only."""
    evidence.validate_request(request)
    if (
        not 0 <= index < len(evidence.anchors)
        or any(not 0 <= s.start < s.end <= len(request.reading_material) for s in source_quotes)
        or not 0 <= answer_quote.start < answer_quote.end <= len(request.text)
    ):
        raise ValueError("Invalid dependency evidence selection")
    anchor = evidence.anchors[index]
    # One question with multiple rubric subjects needs separate question
    # scopes before a dependency decision can override any of their risks.
    if len(evidence.anchors) != 1:
        return EventDecision("insufficient", "question_scope")
    target = _question(request, evidence.question)
    if not target:
        return EventDecision("insufficient", "question_roles")
    q = evidence.question.events[0].predicate
    source = _observations(evidence.source, request.reading_material, source_quotes)
    own = [s for s in source if s.quantity == anchor and s.role == target]
    if len(own) != 1 or sum(s.role == target for s in source) != 1:
        return EventDecision("insufficient", "source_binding", q)
    ref = own[0]
    responses = _observations(evidence.answer, request.text, [answer_quote])
    if len(responses) != 1 or len(evidence.answer.events) != 1:
        return EventDecision("insufficient", "answer_binding", q, ref.predicate)
    answer = responses[0]
    positions = (q, ref.predicate, answer.predicate)
    if sum(t.pos == "NUM" for t in evidence.answer.tokens) != 1:
        return EventDecision("insufficient", "extra_observation", *positions)

    # A change of participant alone is not evidence that the student's other
    # assertion is false. A conflict requires a different quantity for that
    # very event in an eligible citation. Never use an uncited distractor.
    matching = [s for s in source if s.role == answer.role]
    alternate = not matching and _dative_alternation(request, evidence, ref, answer)
    if len(matching) != 1 and not alternate:
        return EventDecision("insufficient", "unbound_event", *positions)
    witness = ref if alternate else matching[0]
    result = inspect_quantities(
        request.reading_material[witness.quantity.start : witness.quantity.end],
        request.text[answer.quantity.start : answer.quantity.end],
    )
    if alternate:
        # A change of grammatical form does not independently prove the
        # event. Preserve the prior assessment only for a verified quantity.
        reason = "link_form" if result.result == "equivalent" else "unbound_event"
        return EventDecision("insufficient", reason, *positions)
    if result.result == "conflict":
        return EventDecision(
            "conflict",
            "value" if witness == ref else "other_event",
            q,
            witness.predicate,
            answer.predicate,
        )
    if witness != ref:
        return EventDecision("insufficient", "different_event", *positions)
    if result.result != "equivalent":
        return EventDecision("insufficient", "quantity", *positions)
    return EventDecision("supported", "matched_event", *positions)
