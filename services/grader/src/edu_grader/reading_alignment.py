"""Independent, clause-local checks of the amount, its owner and other possible owners."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from .reading import _content, _words
from .reading_assistance import AssistanceRequest
from .reading_quantities import Comparison, compare_quantities, starts_with_quantity

if TYPE_CHECKING:
    from .reading_review_risks import Claim


Binding = Literal["measurement", "location", "unverified", "other"]


@dataclass(frozen=True)
class Alignment:
    quantity: Comparison
    binding: Binding
    wrong_owner: bool


_PROPERTY = (
    r"(?:length|height|distance|weight|mass|width|depth|cost|capacity|speed|rate|price|total)"
)
_MEASUREMENT = re.compile(
    rf"^(?:s {_PROPERTY} )?"
    r"(?:(?:measures?|measured|weighed|weighs?|stood|was|were|is|are|had|has|"
    r"costs?|contains?|contained|takes?|took|lasts?|lasted|held|holds?) )?"
    rf"(?:(?:a |the )?{_PROPERTY} of )?"
)
_AGENCY = re.compile(
    r"\b(?:gave|gives?|given|told|showed|sent|sends?|handed|taught|asked|"
    r"received|bought|sold|lent|borrowed|paid|delivered|passed|offered|took from)\b"
)
_LOCATION = re.compile(
    r"\b(north|south|east|west|above|below|beside|behind|under|between|near) "
    r"(?:of )?(.+)$"
)
_DIMENSIONS = (
    {"length", "long"},
    {"width", "wide"},
    {"height", "high", "tall"},
    {"depth", "deep"},
)
_MEASURED = re.compile(r"\b(?:measures?|measured|weighed|weighs?|weight|mass)\b")


def _same_location(reference: str, predicate: str) -> bool:
    # Only the complement of this subject is evidence. A shared adjective
    # or a location embedded in a second predicate cannot bind a landmark.
    predicate = re.sub(
        r"^(?:(?:is|was|were|are|stood|lay|located|situated|due|directly) )+", "", predicate
    )
    expected, actual = _LOCATION.search(reference), _LOCATION.match(predicate)
    if not expected or not actual or expected[1] != actual[1]:
        return False
    landmark = _content(expected[2])
    return bool(landmark and landmark == _content(actual[2]))


def _property_binding(
    subject: str, text: str, reference: str, prompt: str, amount: Comparison
) -> Binding:
    """Distinguish a checked property from a role claim and from an unresolved attachment."""
    if not subject or _AGENCY.search(text):
        return "other"
    matches = list(re.finditer(rf"\b{re.escape(subject)}\b", text))
    if len(matches) != 1:
        return "other"
    match = matches[0]
    before, after = text[: match.start()].strip(), text[match.end() :].strip()
    direct = before in {"", "the"}
    if amount == "absent" and _LOCATION.search(reference) and _LOCATION.search(text):
        if not direct or not _same_location(reference, after):
            return "unverified"
        return "location"
    if amount != "equivalent":
        return "other"

    requested = set(reference.split()) | set(prompt.split())
    stated = set(before.split()) | set(after.split())
    expected = {i for i, words in enumerate(_DIMENSIONS) if requested & words}
    actual = {i for i, words in enumerate(_DIMENSIONS) if stated & words}
    if expected and actual and expected.isdisjoint(actual):
        return "unverified"
    # "The ribbon box was ..." and "The ribbon was stored in a box that
    # measured ..." describe a different noun even when the value matches.
    named = re.fullmatch(rf"(?:the )?{_PROPERTY} of(?: the)?", before)
    if (direct or named) and starts_with_quantity(_MEASUREMENT.sub("", after, count=1)):
        return "measurement"
    # An event involving a count is not necessarily a property of the actor.
    return "unverified" if actual or _MEASURED.search(text) else "other"


def align_point(request: AssistanceRequest, index: int, claim: Claim) -> Alignment:
    """Compare only an already attributed clause. Never use a second answer to fill a gap."""
    point = request.rule.scoring_points[index]
    reference = point.evidence_phrases[0]
    phrase, subject = _words(reference), _words(point.subject)
    actual, raw = claim.fact or "", _words(claim.text)
    amount = compare_quantities(reference, claim.text)
    wrong_owner = False
    if subject and len(request.rule.scoring_points) == 2 and actual:
        # A converted answer can match only the OTHER point even though its
        # literal phrase never appeared. Equal shared amounts prove no swap.
        other = request.rule.scoring_points[1 - index]
        if amount in {"unknown", "conflict"}:
            opposite = compare_quantities(other.evidence_phrases[0], claim.text)
            distinct = compare_quantities(reference, other.evidence_phrases[0])
            wrong_owner = opposite == "equivalent" and distinct == "conflict"

    binding = _property_binding(subject, raw, phrase, _words(request.prompt), amount)
    return Alignment(amount, binding, wrong_owner)
