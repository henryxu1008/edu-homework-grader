"""Offline pilot for explicit physical differences, with replayable operand spans.

The question slot and the model's value are never used to pick an operand.
Offsets are half-open Unicode indices into one immutable input.
"""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from edu_grader.reading import _DIRECTIONS
from edu_grader.reading_quantities import inspect_quantities
from event_evidence import bind, locate
from relation_math import Fact, compare
from relation_paths import Document, Span

FIXTURES = Path(__file__).parent / "tests/fixtures"
AXES = "db221e63257b396f95db8626efbe3d64bb9593ce11fcdf1513b80a1d63c536b2"


def _directions():
    # Snapshot of WordNet adjective antonyms for the grader's physical
    # dimensions. Keep ambiguous axes until both sides are independently read.
    raw = (FIXTURES / "operand_axes_v1.json").read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != AXES:
        raise ValueError("Unexpected operand lexicon")
    entries = {}
    for word, (_, axis, opposites) in json.loads(raw)["axes"].items():
        entries.setdefault((word, 1), set()).add(axis)
        for other in opposites:
            entries.setdefault((other, -1), set()).add(axis)
    return entries


ADJECTIVES = _directions()


class Difference(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    schema_version: Literal["reading-operands-v1"] = "reading-operands-v1"
    document_sha256: str
    citation: Span
    sentence: Span
    subject: Span
    predicate: Span
    quantity: Span
    operator: Span
    baseline: Span
    direction: Literal[-1, 1]
    axes: tuple[str, ...]
    magnitude: str
    unit: str


def _operator(doc, op):
    token = doc.tokens[op]
    lemma = token["lemma"]
    if token["dep"] == "prep" and doc.literal(doc.span([op])).casefold() == lemma:
        for pair in _DIRECTIONS:
            if lemma in pair:
                return (pair[0],), (1 if lemma == pair[0] else -1), doc.one(op, "pobj")
    if token["dep"] == "acomp":
        for sign in (1, -1):
            axes = ADJECTIVES.get((lemma, sign))
            if axes:
                return tuple(sorted(axes)), sign, doc.prep(op, {"than"})
    return (), 0, None


def extract(doc: Document, quote: str) -> Difference | None:
    """Extract an asserted clause once. Never search other clauses for missing roles."""
    citation = locate(doc.text, quote)
    if not citation:
        return None
    anchors = [
        i
        for i, t in enumerate(doc.tokens)
        if t["dep"] == "nummod" and citation[0] <= t["start"] < t["end"] <= citation[1]
    ]
    if len(anchors) != 1:
        return None
    num = anchors[0]
    ids = doc.sentences[doc.tokens[num]["sent"]]
    if not doc.asserted(ids):
        return None
    unit = doc.tokens[num]["head"]
    amount = doc.span([num, unit])
    phrase = doc.literal(amount)
    if not (
        citation[0] <= amount[0] < amount[1] <= citation[1]
        and bind(doc.text, ("", "", phrase, "", ""))
    ):
        return None
    # Parsers can attach the operator to the quantity or the inverse.
    # Require an actual syntactic edge and the same predication either way.
    if doc.tokens[unit]["dep"] != "npadvmod":
        return None
    head = doc.tokens[unit]["head"]
    if doc.tokens[head]["lemma"] == "be":
        verb, op = head, doc.one(unit, "prep")
    else:
        op, verb = head, doc.tokens[head]["head"]
    if (
        op is None
        or doc.tokens[verb]["lemma"] != "be"
        or doc.tokens[verb]["dep"] != "ROOT"
    ):
        return None
    axes, sign, ref = _operator(doc, op)
    subject = doc.mention(doc.one(verb, "nsubj"))
    baseline = doc.mention(ref)
    if not subject or not baseline or subject == baseline:
        return None
    operator = doc.span([op])
    predicate = doc.span([verb])
    slots = [subject, predicate, amount, operator, baseline]
    if any(x[1] > y[0] for x, y in zip(slots, slots[1:])):
        return None
    # A cropped amount must not suppress negation, a second value, another
    # endpoint, a hedge, or a different event.
    for i in ids:
        t = doc.tokens[i]
        if any(a <= t["start"] and t["end"] <= b for a, b in slots):
            continue
        if t["dep"] == "punct" and i == ids[-1]:
            continue
        if t["dep"] == "det" and t["lemma"] in {"the", "a", "an"}:
            continue
        if t["lemma"] == "than" and t["head"] == op:
            continue
        return None
    check = inspect_quantities(phrase, phrase)
    if check.result != "equivalent" or len(check.actual) != 1:
        return None
    reading = check.actual[0]
    if reading.kind != "measure" or reading.per or reading.value <= 0:
        return None
    if doc.tokens[op]["dep"] == "acomp" and reading.unit != "meter":
        return None
    return Difference(
        document_sha256=sha256(doc.text.encode()).hexdigest(),
        sentence=doc.span(ids),
        citation=citation,
        subject=subject,
        predicate=predicate,
        quantity=amount,
        operator=operator,
        baseline=baseline,
        direction=sign,
        axes=axes,
        magnitude=str(reading.value),
        unit=reading.unit,
    )


def assess(
    owner: str,
    base: str,
    source: Document,
    answer: Document,
    left: Difference | None,
    right: Difference | None,
):
    """Diagnostic only. Require both observed operands to match the requested roles."""
    if (
        not left
        or not right
        or not owner
        or not base
        or owner.casefold() == base.casefold()
    ):
        return "insufficient"
    axes = set(left.axes).intersection(right.axes)
    if len(axes) != 1:
        return "insufficient"
    facts = []
    for doc, evidence in ((source, left), (answer, right)):
        if extract(doc, doc.literal(evidence.citation)) != evidence:
            return "insufficient"
        endpoints = [
            doc.literal(s).casefold() for s in (evidence.subject, evidence.baseline)
        ]
        if set(endpoints) != {owner.casefold(), base.casefold()}:
            return "insufficient"
        if not all(locate(doc.text.casefold(), w) for w in endpoints):
            return "insufficient"
        facts.append(
            Fact(
                kind="delta",
                owner=endpoints[0],
                comparator=endpoints[1],
                predicate=doc.literal(evidence.predicate).casefold(),
                item=next(iter(axes)),
                unit=evidence.unit,
                value=("-" if evidence.direction < 0 else "") + evidence.magnitude,
            )
        )
    return compare(*facts)
