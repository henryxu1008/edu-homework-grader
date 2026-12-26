"""Independent, clause-local checks of the amount, its owner and other possible owners."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING

from .reading import _contains, _words
from .reading_assistance import AssistanceRequest, _terms
from .reading_quantities import Comparison, compare_quantities

if TYPE_CHECKING:
    from .reading_review_risks import Claim
    from .semantic_review import Checks


@dataclass(frozen=True)
class Alignment:
    quantity: Comparison
    property_bound: bool
    wrong_owner: bool


_PROPERTY = re.compile(
    r"\b(?:measures?|measured|weighed|weighs?|stood|was|were|is|are|had|has|"
    r"length|height|distance|weight|mass|width|depth|cost|capacity|speed|rate|"
    r"price|total|contains?|contained|takes?|took|lasts?|lasted|held|holds?)\b"
)
_AGENCY = re.compile(
    r"\b(?:gave|gives?|given|told|showed|sent|sends?|handed|taught|asked|"
    r"received|bought|sold|lent|borrowed|paid|delivered|passed|offered|took from)\b"
)
_SPATIAL = frozenset("north south east west above below beside behind under between near".split())


def _property_binding(
    subject: str, text: str, fact: str, checks: Checks, amount: Comparison
) -> bool:
    """Use the owned subject of a property. An aligned object alone cannot assign an agent."""
    if not subject or checks.object != "aligned" or _AGENCY.search(text):
        return False
    if len(re.findall(rf"\b{re.escape(subject)}\b", text)) != 1 or not _contains(text, subject):
        return False
    before, _, after = text.partition(subject)
    # A clause like "Jan's bag" attributes a property to the bag, not to Jan.
    if after.startswith(" s ") and not _PROPERTY.match(after.lstrip()[2:]):
        return False
    initial = before.strip() in {"", "the", "at", "at the", "in", "in the", "for", "for the"}
    owned = initial or before.rstrip().endswith((" for", " for the", " of", " of the"))
    if not owned:
        return False
    if amount == "equivalent" and checks.quantity == "aligned":
        return bool(_PROPERTY.search(fact) or re.match(r"^\d", fact))
    return checks.relation == "aligned" and bool(_SPATIAL.intersection(fact.split()))


def align_point(request: AssistanceRequest, index: int, claim: Claim, checks: Checks) -> Alignment:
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

    bound = _property_binding(subject, raw, actual, checks, amount)
    if bound and amount != "equivalent":
        # Location descriptions still need both the direction and a landmark.
        locations = _SPATIAL.intersection(phrase.split())
        shared = set(_terms(phrase)) & set(_terms(actual))
        bound = bool(
            locations
            and locations == _SPATIAL.intersection(actual.split())
            and shared - _SPATIAL - {"of", "at", "the", "to", "in"}
        )
    return Alignment(amount, bound, wrong_owner)
