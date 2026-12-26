"""Check whether the requested detail is present in an already attributed clause."""

import calendar
import re

from .reading import _contains, _words
from .reading_assistance import _terms
from .reading_quantities import compare_quantities

_DAYS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}

# Generic descriptions identify the field, but do not fill it. Exclude them
# only for a question actually requesting that field. An explicitly accepted
# rubric phrase (e.g. "another place") takes precedence over a generic pattern.
_EMPTY = (
    (
        "place",
        r"where\b",
        r"(?:somewhere(?: else)?|(?:the )?(?:start|end|beginning) of (?:the |his |her |their )?\w+)$",
    ),
    (
        "time",
        r"(?:when|(?:on |at )?(?:which|what) (?:date|day|time|month))\b",
        r"(?:on a date|(?:on |at |around )?the (?:day|time|date) (?:of|when|he|she|they|it|we) .+)$",
    ),
    (
        "price",
        r"how much\b",
        r"(?:the )?(?:price|amount|cost|sum)(?: (?:shown|written|on|in) .+)?$",
    ),
    ("identity", r"(?:which|who)\b", r"^(?:it was |they were )?(?:one|some) of the \w+(?: .*)?$"),
    ("object", r"what\b", r"(?:an? (?:effect|object|thing|item)|some \w+)$"),
)
_SLOTS = tuple((kind, re.compile(q), re.compile(a)) for kind, q, a in _EMPTY)


def _has_amount(text: str) -> bool:
    return compare_quantities(text, text) != "absent" or bool(
        re.search(r"\b(?:pair|couple)\b", text)
    )


def matches_option(actual: str, phrases: list[str]) -> bool:
    """A complete option can reuse question words. Preserve order and modifiers."""

    def option(text: str) -> str:
        return re.sub(r"^(?:the|an?) ", "", _words(text))

    chosen = option(actual)
    return bool(chosen) and any(chosen == option(phrase) for phrase in phrases)


def missing_detail(prompt: str, actual: str, phrases: list[str]) -> bool:
    """Never infer the requested detail from a quoted passage alone."""
    words = set(_terms(actual))
    fresh = words - set(_terms(prompt))
    refs = [_words(p) for p in phrases]
    if matches_option(actual, refs) or any(_contains(actual, phrase) for phrase in refs):
        return False
    if not fresh:
        return " or " not in prompt and len(words) > 1
    if any(fresh.intersection(_terms(phrase)) for phrase in refs):
        return False
    for kind, question, empty in _SLOTS:
        if not question.match(prompt) or not (match := empty.search(actual)):
            continue
        slot = match[0]
        if match.start() and actual[match.start() - 1] != " ":
            continue
        if kind == "place" and " of " in slot:
            # At the end of a *named* street supplies a destination.
            return slot.split()[-1] in prompt.split()
        if kind == "time":
            # A named date, clock time or relative detail may itself be the answer.
            if len(fresh - {"around", "day", "date", "time", "month", "of", "on", "at"}) > 1:
                continue
            return not _has_amount(slot) and not set(slot.split()).intersection(
                _DAYS | {"next", "last", "before", "after"}
            )
        if kind == "price":
            return any(_has_amount(ref) for ref in refs) and not _has_amount(actual)
        if kind == "identity":
            return fresh <= {"one", "some"}
        if slot.startswith("some "):
            return slot.split()[-1] in prompt.split()
        if (
            slot.startswith(("an ", "a "))
            and len(fresh - {"on", "effect", "object", "item", "thing"}) > 1
        ):
            continue
        return True
    return False


def reversed_movement(prompt: str, reference: str, actual: str) -> bool:
    """An identity-only answer is fine. A stated removal is not an insertion."""
    entering = re.compile(r"\b(?:fits?|fitted|filled|fills?|put into|placed in|went into)\b")
    target = entering.search(prompt)
    if not prompt.startswith(("what ", "which ")) or not target:
        return False
    leaving = re.compile(
        r"\b(?:(?:comes?|came|coming|go|goes|went|moved?|pull(?:ed)?) out of"
        r"|removed from|taken out(?: of)?)\b"
    )
    if leaving.search(prompt) or leaving.search(reference):
        return False

    def complement(text: str) -> list[str]:
        # Stop at the next event. "Pulled out of her pocket fitted the lock"
        # names two different objects even with the punctuation removed.
        phrase = entering.split(text, maxsplit=1)[0]
        return _terms(
            re.split(r"\b(?:and|but|then|when|before|after|while)\b", phrase, maxsplit=1)[0]
        )

    destination = complement(prompt[target.end() :])
    for event in leaving.finditer(actual):
        origin = complement(actual[event.end() :])
        if not destination or not origin or destination[-1] in origin:
            return True
    return False


def calendar_equivalent(expected: str, actual: str, phrases: list[str]) -> bool:
    """An ordinal month is a calendar label. Require one unambiguous month."""
    if match := re.fullmatch(
        r"(?:(?:it |that )?(?:was |happened ))?(?:in |during )?(?:the )?([a-z]+) month(?: of the year)?",
        actual,
    ):
        try:
            from number_parser import parse_ordinal
        except ImportError:
            return False
        index = parse_ordinal(match[1])
        return bool(index and 1 <= index <= 12 and calendar.month_name[index].lower() == expected)
    if not re.search(r"\bday of\b", expected):
        return False
    days = _DAYS
    asked = set(expected.split()) & {"dawn", "dusk", "noon", "midnight", "sunrise", "sunset"}
    weekday = set(actual.split()) & days
    if len(weekday) != 1 or len(asked) != 1:
        return False
    licensed = {d for phrase in phrases for d in _words(phrase).split() if d in days}
    return licensed == weekday and set(actual.split()) - {"at", "on"} == asked | weekday
