"""Offline, one-sided numerical evidence for a single asserted event.

The caller establishes the event, its participants and its citation path. The
only inputs here are its intact clause, the literal quote, and the proposed
relation. A second model output is never a witness for the first.
"""

from __future__ import annotations

import re
import unicodedata
from fractions import Fraction

from edu_grader.reading import _NEGATION
from edu_grader.reading_amounts import Amount, Amounts, _rate
from edu_grader.reading_nli import _DENIAL, _UNCERTAIN
from edu_grader.reading_quantities import (
    PROPERTY_DIMENSIONS,
    _PERIOD,
    _SIGNAL,
    _UNIT_NAME,
    inspect_quantities,
)
from event_evidence import bind, locate
from relation_math import Fact, Quantity, Verdict, compare, quantity

_MODAL = re.compile(
    r"[?？]|(?:n['’]t|['’](?:ll|d))\b|\b(?:can|could|may|must|shall|should|will|would|unless)\b"
)
_DIRECTION = re.compile(r"\b(more|less|fewer)\b")
_RATE = re.compile(rf"\b(?:per|each|every|hourly|annually|{'|'.join(_PERIOD)})\b")
_DIMENSIONS = {
    "meter": "length",
    "meter^3": "volume",
    "kilogram": "mass",
    "second": "time",
}


def _identifier(text: str, quote: str, fact: Fact) -> Verdict:
    # No numerical normalization for labelled codes. Anchoring the entire
    # token also excludes a quoted prefix of a hyphenated or decimal code.
    labels = list(
        re.finditer(r"(?<![\w./-])(?=[\w-]*\d)\w+(?:-\w+)*(?![\w-]|[.,/]\w)", text)
    )
    if len(labels) != 1:
        return "insufficient"
    label = labels[0]
    prefix = text[: label.start()].casefold()
    if not re.search(rf"\b{re.escape(fact.item.casefold())}\s+#?\s*$", prefix):
        return "insufficient"
    if not locate(quote, label[0]):
        return "insufficient"
    return compare(fact, fact.model_copy(update={"value": label[0]}))


def _ratio(text: str, quote: str, fact: Fact) -> Quantity | None:
    # A scalar share doesn't encode the ordered operands of a ratio. Only
    # accept an explicit equation that independently names both in order.
    operands = (re.escape(fact.owner.casefold()), re.escape(fact.comparator.casefold()))
    match = re.fullmatch(
        rf"{operands[0]}\s*:\s*{operands[1]}\s*=\s*((\d+)\s*:\s*(\d+))\s*\.?", text
    )
    if not match or not locate(quote, match[1]) or int(match[3]) == 0:
        return None
    return Fraction(int(match[2]), int(match[3])), ""


def _delta(text: str, quote: str, fact: Fact) -> int:
    # Preserve direction relative to the explicit subject. An operator
    # outside the citation cannot turn a plain count into a comparison.
    owner = locate(text, fact.owner.casefold())
    operator = _DIRECTION.search(text)
    target = re.compile(rf"\bthan\s+{re.escape(fact.comparator.casefold())}[.!]?$")
    comparator = target.search(quote)
    if not (owner and operator and comparator and target.search(text)):
        return 0
    if owner[1] > operator.start():
        return 0
    local = locate(quote, operator[0])
    if not local or local[1] > comparator.start() or len(_DIRECTION.findall(text)) != 1:
        return 0
    # An aside comparing a total is not a delta. Require the operator to
    # modify the number or physical unit directly, with no intervening clause.
    before = quote[: local[0]].rstrip()
    prior = inspect_quantities(before, before)
    if (
        not before
        or not before[-1].isalnum()
        or prior.result != "equivalent"
        or len(prior.expected) != 1
        or prior.expected[0].complement
    ):
        return 0
    return 1 if operator[0] == "more" else -1


def _matches_item(amount: Amount, item: str) -> bool:
    # Preserve modifiers of counted objects and explicit material complements.
    if amount.kind == "measure" and not amount.referent:
        for group in PROPERTY_DIMENSIONS:
            if item.casefold() in group:
                return not any(
                    other != group and other.intersection(amount.complement)
                    for other in PROPERTY_DIMENSIONS
                )
        return True
    return amount.kind in ("count", "measure") and amount.referent == tuple(
        item.casefold().split()
    )


def _observed(amounts: Amounts, fact: Fact) -> Quantity | None:
    if fact.kind == "rate":
        pair = _rate(amounts)
        if pair is None:
            return None
        top, base = pair
        if base.kind == "measure":
            if (
                base.referent
                or _DIMENSIONS.get(base.unit) != fact.denominator.casefold()
            ):
                return None
        elif not _matches_item(base, fact.denominator):
            return None
        if not _matches_item(top, fact.item):
            return None
        units = f"{top.unit or '1'}/{base.unit}" if base.unit else top.unit
        return top.value / base.value, units
    if len(amounts) != 1 or amounts[0].per or not _matches_item(amounts[0], fact.item):
        return None
    return amounts[0].value, amounts[0].unit


def _parse(text: str, quote: str, fact: Fact) -> Quantity | None:
    if fact.kind == "ratio":
        return _ratio(text, quote, fact)
    if not bind(text, ("", "", quote, "", "")) or re.search(r"\b0\d", text):
        return None
    # Preserve mathematical qualifiers that the English parser does not
    # recognize, including Unicode inequalities, signs and currency symbols.
    if any(
        not c.isascii() and unicodedata.category(c) in {"Sm", "Pd", "Sc"} for c in text
    ):
        return None
    sign = 1
    if fact.kind == "delta":
        sign = _delta(text, quote, fact)
        if not sign:
            return None
        text, quote = _DIRECTION.sub("", text), _DIRECTION.sub("", quote)
    elif _DIRECTION.search(text) or re.search(r"\bthan\b", text):
        return None
    # Restrict slash notation to named physical units. Never reinterpret
    # the slash inside a fraction, an identifier or a list of alternatives.
    slash = rf"(?<=[a-z])\s*/\s*(?={_UNIT_NAME})"
    checked = inspect_quantities(
        re.sub(slash, " per ", quote), re.sub(slash, " per ", text)
    )
    if checked.result != "equivalent" or checked.expected != checked.actual:
        return None
    result = _observed(checked.actual, fact)
    return (sign * result[0], result[1]) if result is not None else None


def verify_value(
    text: str, quote: str, fact: Fact, *, measured_subject: str = ""
) -> Verdict:
    """Check a unique literal quantity against its unabridged single-event context.

    Only the caller's parsed, aligned subject may license a distributive
    determiner. The subject excludes the determiner and includes all modifiers.
    """
    if len(text) > 600 or len(quote) > len(text) or not (span := locate(text, quote)):
        return "insufficient"
    folded = text.casefold()
    if any(
        pattern.search(folded) for pattern in (_NEGATION, _DENIAL, _UNCERTAIN, _MODAL)
    ):
        return "insufficient"
    rate_start = 0
    if measured_subject:
        subject = measured_subject.casefold()
        prefix = locate(folded, f"each {subject}")
        if (
            fact.kind != "measure"
            or subject != fact.item.casefold()
            or not prefix
            or prefix[0] != 0
            or _RATE.search(subject)
        ):
            return "insufficient"
        rate_start = prefix[1]
    if fact.kind == "identifier":
        return _identifier(text, quote, fact)
    if fact.kind != "rate" and _RATE.search(folded, rate_start):
        return "insufficient"
    # An extra operand can normalize to the same value (e.g. adding zero).
    # Comparing normalized magnitudes alone would permit a truncated quote.
    if any(
        _SIGNAL.search(part.casefold()) for part in (text[: span[0]], text[span[1] :])
    ):
        return "insufficient"
    claim = quantity(fact)
    if claim is None:
        return "insufficient"
    evidence = _parse(folded, quote.casefold(), fact)
    if evidence is None or evidence[1] != claim[1]:
        return "insufficient"
    return "supported" if evidence[0] == claim[0] else "conflict"
