"""Independent, clause-local checks of the amount, its owner and other possible owners."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from .reading import _NEGATION, _clauses, _contains, _words
from .reading_assistance import _COLORS, AssistanceRequest
from .reading_quantities import Comparison, compare_quantities, starts_with_quantity

if TYPE_CHECKING:
    from .reading_review_risks import Claim


Binding = Literal["measurement", "location", "detail", "unverified", "other"]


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
    r"(?:(?:exactly|precisely) )?"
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
_PLACEMENT = re.compile(r"\b(?:left|leaves?|placed|puts?|set|sets|laid|stored|hid|parked)\b")


def _without_articles(text: str) -> list[str]:
    # Unlike _content, preserve possessives, personal pronouns and auxiliaries.
    return [w for w in text.split() if w not in {"a", "an", "the"}]


def _linked_location(subject: str, predicate: str, source: str, citations: tuple[str, ...]) -> bool:
    """Bind the role or placed object to the subject in the same point's citations."""
    citations = tuple(map(_words, citations))
    if source not in citations or _NEGATION.search(source):
        return False
    lead = _LOCATION.split(predicate, maxsplit=1)[0].strip()
    for quote in citations:
        if quote == source or _NEGATION.search(quote):
            continue
        for sentence in re.split(r"\b(?:and|but|while)\b", quote):
            clause = sentence.strip()
            if not clause.startswith(subject + " "):
                continue
            claim = clause.removeprefix(subject + " ")
            if lead in {"sat", "sits", "sit"}:
                role = re.search(r"\b(?:belongs to|is for) (?:the |a )?(\w+)$", source)
                if role and re.search(rf"\b(?:as|is|was) (?:the |a |our )?{role[1]}$", claim):
                    return True
            action = _PLACEMENT.match(lead)
            if not action or not claim.startswith(action[0] + " "):
                continue
            # Require the same thing and distinguishing qualifier, not any
            # mention of the owner and noun in unrelated parts of the text.
            obj = _without_articles(lead[len(action[0]) :])
            if len(obj) != 1:
                continue
            description = re.match(rf"^(?:the |a |an )?(\w+) {obj[0]}\b", source)
            if description and re.fullmatch(
                rf"{action[0]} (?:the |a |an )?{description[1]} (?:{obj[0]}|one)(?: here| there)?",
                claim,
            ):
                return True
    return False


def _same_location(
    references: list[str],
    prompt: str,
    predicate: str,
    text: str,
    source: str,
    direct: bool,
    subject: str,
    citations: tuple[str, ...],
) -> bool:
    # Only the complement of this subject is evidence. A shared adjective
    # or a location embedded in a second predicate cannot bind a landmark.
    bare_complement = bool(_LOCATION.match(predicate))
    predicate = re.sub(
        r"^(?:(?:is|was|were|are|stood|lay|located|situated|due|directly) )+", "", predicate
    )
    # "To the north of" can start the owner's complement. An embedded
    # direction (e.g. "near a tower to the north of") still belongs elsewhere.
    predicate = re.sub(r"^to the (?=(?:north|south|east|west) of )", "", predicate)
    expected, actual = _LOCATION.search(references[0]), _LOCATION.search(predicate)
    if not expected or not actual or expected[1] != actual[1]:
        return False
    # Only accept a shorter landmark when the same point explicitly lists
    # that complement. An alternative cannot change direction or add an owner.
    landmark = _without_articles(actual[2])
    if not landmark or (
        landmark != _without_articles(expected[2])
        and not any(
            (option := _LOCATION.fullmatch(phrase))
            and option[1] == expected[1]
            and _without_articles(option[2]) == landmark
            for phrase in references[1:]
        )
    ):
        return False
    if direct and not actual.start():
        placement = _PLACEMENT.search(source)
        if not placement:
            return True
        # A bare answer to a location question can inherit the placed object.
        # An explicit predicate (including "Pat was ...") must stand on its own.
        if bare_complement and source[: placement.start()].strip() == subject:
            obj = _LOCATION.split(source[placement.end() :], maxsplit=1)[0]
            detail = " ".join(_without_articles(obj))
            for part in re.split(r"\bwhere\b", prompt)[1:]:
                question = " ".join(_without_articles(part))
                if detail and _contains(question, subject) and _contains(question, detail):
                    return True

    # A placement also names the action and its object. Require the complete
    # source frame, not just any occurrence of the same prepositional phrase.
    def frame(value: str) -> list[str]:
        # Only an auxiliary immediately governing a progressive verb may
        # disappear. Preserve negation, intervening terms and the full frame.
        value = re.sub(r"\b(?:am|is|are|was|were) (?=[a-z]+ing\b)", "", value)
        value = re.sub(r"\b(?:sits?|sat|sitting)\b", "sit", value)
        return _without_articles(value)

    if frame(text) == frame(source) and not _NEGATION.search(source):
        return True
    return direct and _linked_location(subject, predicate, source, citations)


_INVERSE = {
    "higher": {"lower", "less high"},
    "deeper": {"shallower", "less deep"},
    "longer": {"shorter", "less long"},
    "wider": {"narrower", "less wide"},
}


def _comparison_bound(subject: str, text: str, source: str, answer: str) -> bool:
    """Only invert a measured comparison when both endpoints change places."""
    subject = subject.removeprefix("the ")
    if not subject or _NEGATION.search(answer) or _NEGATION.search(source):
        return False
    left, _, basis = source.partition(" than ")
    reverse, _, rhs = text.partition(" than ")
    if rhs.removeprefix("the ") != subject or not basis:
        return False
    name = basis.removeprefix("the ")
    if name.endswith(" one") and " " in subject:
        name = name.removesuffix("one") + subject.split()[-1]
    if not re.match(rf"^(?:the )?{re.escape(subject)} (?:is|was) ", left):
        return False
    # A second bare measure can share the subject of a coordinated sentence.
    main = re.match(rf"^(?:the )?{re.escape(name)} (?:is|was) (.+)$", answer)
    if not main or not (
        answer == text
        or main[1] == text
        or (
            main[1].endswith(" and " + text)
            and starts_with_quantity(text)
            and not re.search(r"\b(?:is|was|are|were)\b", main[1])
        )
    ):
        return False
    return any(
        (left.endswith(" " + forward) and reverse.endswith(" " + back))
        or (left.endswith(" " + back) and reverse.endswith(" " + forward))
        for forward, inverses in _INVERSE.items()
        for back in inverses
    )


def _property_binding(
    subject: str,
    text: str,
    references: list[str],
    prompt: str,
    amount: Comparison,
    source: str,
    citations: tuple[str, ...],
) -> Binding:
    """Distinguish a checked property from a role claim and from an unresolved attachment."""
    reference = references[0]
    if not subject:
        return "other"
    matches = list(re.finditer(rf"\b{re.escape(subject)}\b", text))
    if len(matches) != 1:
        return "other"
    match = matches[0]
    before, after = text[: match.start()].strip(), text[match.end() :].strip()
    direct = before in {"", "the"}
    if amount == "absent" and _LOCATION.search(reference) and _LOCATION.search(text):
        if not _same_location(references, prompt, after, text, source, direct, subject, citations):
            return "unverified"
        return "location"
    if amount != "equivalent" or _AGENCY.search(text):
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


def _direct_detail(request: AssistanceRequest, index: int, claim: Claim, source: str) -> bool:
    """Check a complete, distinctive answer for one explicit topic in a pair."""
    point, other = request.rule.scoring_points[index], request.rule.scoring_points[1 - index]
    subject = _words(point.subject)
    text = claim.owner_text
    if not text.startswith(subject + " ") or _NEGATION.search(text) or _AGENCY.search(text):
        return False
    if not (
        subject.startswith("the ")
        or _contains(source, "the " + subject)
        or (subject.endswith("s") and _contains(source, subject))
        or claim.restored
    ):
        return False

    # A topic can stand for the item being described, even when no actor is
    # requested. Do not accept partial mentions or another item's attribute.
    def detail(value: str) -> list[str]:
        return _without_articles(re.sub(r"^(?:is|are|was|were) ", "", value))

    supplied = detail(claim.fact or "")
    own = [detail(p.removeprefix(subject + " ")) for p in point.phrases]
    competing = [detail(p.removeprefix(_words(other.subject) + " ")) for p in other.phrases]
    if (
        not supplied
        or supplied in competing
        or not any(
            key and key not in competing and _contains(" ".join(supplied), " ".join(key))
            for key in own
        )
    ):
        return False
    return supplied in own or _without_articles(text) == _without_articles(source)


def align_point(
    request: AssistanceRequest,
    index: int,
    claim: Claim,
    source: str,
    citations: tuple[str, ...] = (),
) -> Alignment:
    """Compare only an already attributed clause. Never use a second answer to fill a gap."""
    point = request.rule.scoring_points[index]
    reference = point.evidence_phrases[0]
    subject = _words(point.subject)
    actual, raw = claim.fact or "", claim.owner_text or _words(claim.text)
    # Resolve an attested "the blue one" before interpreting numerical
    # signals. Keep the literal predicate (including fractions and units).
    data = claim.text
    if claim.restored and subject.removeprefix("the ").split()[0] in _COLORS:
        colour = subject.removeprefix("the ").split()[0]
        data = re.sub(
            rf"^\s*(?:the\s+)?{colour}\s+one\b", subject, data, count=1, flags=re.IGNORECASE
        )
    amount = compare_quantities(reference, data)
    wrong_owner = False
    if subject and len(request.rule.scoring_points) == 2 and actual:
        # A converted answer can match only the OTHER point even though its
        # literal phrase never appeared. Equal shared amounts prove no swap.
        other = request.rule.scoring_points[1 - index]
        if amount in {"unknown", "conflict"}:
            opposite = compare_quantities(other.evidence_phrases[0], data)
            distinct = compare_quantities(reference, other.evidence_phrases[0])
            wrong_owner = opposite == "equivalent" and distinct == "conflict"

        # Split only the cited sentence, never borrow a neighbouring fact.
        subjects = [_words(p.subject).removeprefix("the ") for p in request.rule.scoring_points]
        clauses = _clauses(source, subjects)
        local = [c for c in clauses if c.mentions(subjects[index])]
        if len(local) == 1 and not local[0].mentions(subjects[1 - index]):
            source = local[0].original
    source = _words(source)
    binding = _property_binding(
        subject, raw, point.phrases, _words(request.prompt), amount, source, citations
    )
    if (
        amount == "equivalent"
        and binding == "unverified"
        and _comparison_bound(subject, raw, source, _words(request.text))
    ):
        binding = "measurement"
    if (
        binding == "other"
        and claim.owner_text
        and amount == "absent"
        and _direct_detail(request, index, claim, source)
    ):
        binding = "detail"
    if binding == "other" and claim.restored:
        binding = "unverified"
    return Alignment(amount, binding, wrong_owner)
