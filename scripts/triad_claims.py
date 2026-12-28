"""Offline, one-document observations. Never complete a role from another document.

Coordinates are half-open Unicode offsets. Values are exact, unsigned magnitudes
in the grader's base units. A delta has a separate sign and ordered endpoints.
These observations say nothing about entailment, completeness or uniqueness.
"""

from __future__ import annotations

from dataclasses import dataclass
import json

from capture_multifact_syntax import _validate
from edu_grader.reading_amounts import _rate
from edu_grader.reading_dependencies import Arc, _events
from edu_grader.reading_quantities import _NUMBER, _SPELLED, _UNSAFE, inspect_quantities
from operand_evidence import extract
from path_facts import EvidencePath, _observation
from path_frames import _branch, _tokens
from path_graph import Route, inside
from relation_paths import Document, LOCATIONS, Span
from relation_witness import _DIRECTION, _RATE


@dataclass(frozen=True)
class Claim:
    owner: Span
    predicate: Span
    argument: Span
    anchor: Span
    sentence: Span
    subject: Span
    kind: str
    magnitude: str
    unit: str
    referent: tuple[str, ...] = ()
    recipient: Span | None = None
    owner_marker: Span | None = None
    denominator: Span | None = None
    denominator_unit: str = ""
    denominator_referent: tuple[str, ...] = ()
    baseline: Span | None = None
    operator: Span | None = None
    direction: int = 0
    axes: tuple[str, ...] = ()


def _clauses(doc, ids):
    """Project only contiguous, independently asserted conjuncts of the root.

    Keep the original text and offsets. Only token indices are local to each
    view. No reparsing, propagation of enhanced edges or implicit subject.
    """
    tokens = doc.tokens
    root = next(i for i in ids if tokens[i]["dep"] == "ROOT")
    peers = doc.find(root, {"conj"})
    separators = doc.find(root, {"cc"})
    if len(peers) != len(separators) or any(
        tokens[i]["lemma"] != "and" for i in separators
    ):
        return
    for start, stop, verb in zip(
        [ids[0], *(i + 1 for i in separators)],
        [*separators, ids[-1] + 1],
        [root, *peers],
        strict=True,
    ):
        if stop > start and tokens[stop - 1]["dep"] == "punct":
            if doc.literal(doc.span([stop - 1])) not in {".", ",", "!"}:
                return
            stop -= 1
        if not start <= verb < stop:
            return
        local = []
        for i in range(start, stop):
            t = tokens[i]
            if i == verb:
                local.append(dict(t, dep="ROOT", head=i - start, extra=[]))
            elif start <= t["head"] < stop and t["dep"] != "punct":
                local.append(dict(t, head=t["head"] - start, extra=[]))
            else:
                return
        yield Document(doc.text, local, doc.frames), verb - start


def _event(doc, verb):
    arcs = tuple(
        Arc(
            start=t["start"],
            end=t["end"],
            sentence=t["sent"],
            head=t["head"],
            pos=t["pos"],
            dep=t["dep"],
            lemma=0,
        )
        for t in doc.tokens
    )
    return next((e for e in _events(arcs) if e.predicate == verb), None)


def _plain(doc, verb, number, obj, sentence, *, cited_subject=None):
    event = _event(doc, verb)
    if (
        not event
        or event.actor is None
        or event.negated
        or event.objects != (obj,)
        or event.counts != ((number, obj),)
        or len(event.links) > 1
    ):
        return None
    tokens = doc.tokens
    used = {verb, number, obj}
    actor = event.actor
    if tokens[obj]["dep"] == "nsubjpass":
        agent, aux = doc.one(verb, "agent"), doc.one(verb, "auxpass")
        if (
            agent is None
            or tokens[agent]["lemma"] != "by"
            or aux is None
            or not obj < aux < verb < agent < actor
        ):
            return None
        used.update((agent, aux))
    elif not actor < verb < number or tokens[obj]["dep"] not in {"dobj", "obj", "attr"}:
        return None

    def nominal(i):
        span = doc.mention(i)
        if not span:
            return None
        used.add(i)
        used.update(doc.find(i, {"amod", "compound", "flat"}))
        det = doc.one(i, "det")
        if det is not None and tokens[det]["lemma"] in {"the", "an", "a"}:
            used.add(det)
        return span

    if cited_subject:
        # The terminal is allowed to name a qualified subject only when the
        # upstream route cites its entire constituent, never the bare head.
        if actor != doc.one(verb, "nsubj") or _branch(doc, actor) != cited_subject:
            return None
        group = _tokens(doc, cited_subject)
        if tokens[actor]["pos"] not in {"NOUN", "PROPN", "ADJ"} or any(
            i != actor
            and tokens[i]["dep"]
            not in {"amod", "compound", "prep", "pobj", "det", "flat"}
            or tokens[i]["dep"] == "det"
            and tokens[i]["lemma"] not in {"the", "a", "an"}
            or tokens[i]["dep"] == "prep"
            and doc.one(i, "pobj") is None
            for i in group
        ):
            return None
        used.update(group)
        subject = owner = cited_subject
    else:
        subject = owner = nominal(actor)
    marker = recipient = None
    if not owner:
        return None
    if not cited_subject and doc.find(actor, {"prep"}):
        prep = doc.one(actor, "prep")
        if (
            prep is None
            or tokens[prep]["lemma"] not in LOCATIONS | {"for"}
            or not doc.frames.get(tokens[verb]["lemma"], {}).get("measurement")
            or event.links
        ):
            return None
        owner = nominal(doc.one(prep, "pobj"))
        if not owner:
            return None
        used.add(prep)
        marker = doc.span([prep])

    # Preserve restrictive modifiers and the material in a measurement.
    end = obj
    denominator = None
    modifiers = doc.find(obj, {"amod", "compound"})
    if any(not number < m < obj for m in modifiers):
        return None
    used.update(modifiers)
    if event.links:
        ((prep, target),) = event.links
        if prep is not None:
            used.add(prep)
            if doc.literal(doc.span([prep])).casefold() != tokens[prep]["lemma"]:
                return None
        if prep is None or tokens[prep]["lemma"] == "to":
            recipient = nominal(target)
            if not recipient:
                return None
        elif tokens[prep]["lemma"] == "of" and tokens[prep]["head"] == obj:
            if not nominal(target) or not obj < prep < target:
                return None
            end = target
        elif tokens[prep]["lemma"] == "per":
            # One explicit lexical denominator. Do not drop a qualifier,
            # silently invent a base or promote a rate to a total.
            if not (obj < prep < target and tokens[target]["pos"] == "NOUN"):
                return None
            if doc.children[target]:
                return None
            used.add(target)
            denominator = doc.span([target])
            end = target
        else:
            return None
    # No dropped modifiers, unresolved prepositions, rates or competing roles.
    if used != set(range(len(tokens))) or not number < obj:
        return None
    argument = doc.span([number, end])
    phrase = doc.literal(argument)
    check = inspect_quantities(phrase, phrase)
    if check.result != "equivalent":
        return None
    base = None
    if denominator:
        pair = _rate(check.actual)
        if not pair:
            return None
        observed, base = pair
        if base.kind not in {"count", "measure"} or marker:
            return None
        # A compound noun after a unit may change what is being counted.
        if observed.kind == "measure" and observed.complement != ("every",):
            return None
    elif len(check.actual) == 1:
        observed = check.actual[0]
    else:
        return None
    if (
        observed.kind not in {"count", "measure"}
        or observed.per
        or (observed.kind == "count" and not observed.referent)
        or (marker and observed.kind != "measure")
        or (end != obj and not denominator and not observed.referent)
        or (observed.kind == "measure" and observed.complement and end == obj)
    ):
        return None
    return Claim(
        owner=owner,
        subject=subject,
        predicate=doc.span([verb]),
        argument=argument,
        anchor=doc.span([number]),
        sentence=sentence,
        kind="rate" if base else observed.kind,
        magnitude=str(observed.value / base.value if base else observed.value),
        unit=observed.unit,
        referent=observed.referent,
        recipient=recipient,
        owner_marker=marker,
        denominator=denominator,
        denominator_unit=base.unit if base else "",
        denominator_referent=base.referent if base else (),
    )


def _read(doc, verb, sentence, *, cited_subject=None):
    tokens = doc.tokens
    anchors = [i for i, t in enumerate(tokens) if t["dep"] == "nummod"]
    if len(anchors) != 1 or tokens[verb]["pos"] not in {"VERB", "AUX"}:
        return None
    number = anchors[0]
    obj = tokens[number]["head"]
    anchor = doc.span([number])
    word = doc.literal(anchor).casefold()
    if (
        tokens[number]["pos"] != "NUM"
        or tokens[obj]["pos"] != "NOUN"
        or not (_NUMBER.fullmatch(word) or _SPELLED.fullmatch(word))
        or doc.children[number]
    ):
        return None
    if tokens[obj]["dep"] != "npadvmod":
        return _plain(doc, verb, number, obj, sentence, cited_subject=cited_subject)
    # The frozen extractor locates its quote by text. A repeated amount in a
    # different clause is not a rival within this one. Preserve global offsets.
    start, stop = tokens[0]["start"], tokens[-1]["end"]
    local = Document(" " * start + doc.text[start:stop], tokens, doc.frames)
    diff = extract(local, doc.literal(doc.span([number, obj])))
    if (
        not diff
        or doc.literal(diff.subject).casefold() == doc.literal(diff.baseline).casefold()
    ):
        return None
    return Claim(
        owner=diff.subject,
        subject=diff.subject,
        predicate=diff.predicate,
        argument=diff.quantity,
        anchor=anchor,
        sentence=sentence,
        kind="delta",
        magnitude=diff.magnitude,
        unit=diff.unit,
        baseline=diff.baseline,
        operator=diff.operator,
        direction=diff.direction,
        axes=diff.axes,
    )


def _asserted(doc, ids):
    raw = doc.literal(doc.span(ids)).casefold()
    return (
        doc.asserted(ids)
        and "?" not in raw
        and not _UNSAFE.search(raw)
        and not _DIRECTION.search(raw)
        and all(marker == "per" for marker in _RATE.findall(raw))
    )


def terminal(doc: Document, path: dict) -> Claim | None:
    """Rebind the last event of a separately verified source path only.

    The caller owns verification of the upstream chain. A path is never an
    input to the student extractor. Recompute the observation from the cited
    text, then require independently bound syntax for a rate or difference.
    """
    try:
        evidence = EvidencePath.model_validate_json(json.dumps(path))
    except (ValueError, TypeError):
        return None
    _validate(doc.text, doc.tokens, enhanced=True)
    end = evidence.steps[-1]
    ids = doc.sentences.get(end.line - 1)
    if not ids or end.discarded or end.remaining or not _asserted(doc, ids):
        return None
    sentence = doc.span(ids)
    if not all(inside(s, sentence) for s in (end.predicate, end.source, end.target)):
        return None
    observation = evidence.observation
    route = Route(evidence.steps, evidence.joins, observation.anchor)
    if _observation(doc, route) != observation:
        return None
    for clause, verb in _clauses(doc, ids):
        if clause.span([verb]) != end.predicate:
            continue
        actor = clause.one(verb, "nsubj")
        if actor is None or _branch(clause, actor) != end.source:
            return None
        c = _read(clause, verb, sentence, cited_subject=end.source)
        if (
            not c
            or c.anchor != observation.anchor
            or not inside(c.argument, end.target)
        ):
            return None
        if c.kind == "rate" and c.argument == end.target and c.denominator:
            return c
        if (
            c.kind == "delta"
            and observation.difference
            and inside(c.subject, end.source)
        ):
            return c
    return None


def claims(doc: Document) -> list[Claim]:
    """Return all or none of the local claims in each asserted sentence."""
    if not doc.tokens:
        return []
    _validate(doc.text, doc.tokens, enhanced=True)
    result = []
    for ids in doc.sentences.values():
        sentence = doc.span(ids)
        if not _asserted(doc, ids):
            continue
        parts = [_read(d, verb, sentence) for d, verb in _clauses(doc, ids)]
        root = next(i for i in ids if doc.tokens[i]["dep"] == "ROOT")
        if len(parts) == 1 + len(doc.find(root, {"conj"})) and all(parts):
            result.extend(parts)
    return result
