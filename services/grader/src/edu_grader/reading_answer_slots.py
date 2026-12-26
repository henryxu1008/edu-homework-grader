"""Check whether the requested detail is present in an already attributed clause."""

import calendar
import re

from .reading import _contains, _words
from .reading_assistance import _terms
from .reading_quantities import compare_quantities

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


def missing_detail(prompt: str, actual: str, phrases: list[str]) -> bool:
    """Never infer the requested detail from a quoted passage alone."""
    words = set(_terms(actual))
    fresh = words - set(_terms(prompt))
    refs = [_words(p) for p in phrases]
    if any(_contains(actual, phrase) for phrase in refs):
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
                "monday tuesday wednesday thursday friday saturday sunday next last before after".split()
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
    if not prompt.startswith(("what ", "which ")) or not re.search(
        r"\b(?:fits?|fitted|filled|fills?|put into|placed in|went into)\b", prompt
    ):
        return False
    leaving = r"\b(?:(?:comes?|came|coming|go|goes|went|moved?|pull(?:ed)?) out of|removed from|taken out)\b"
    return bool(re.search(leaving, actual) and not re.search(leaving, prompt + " " + reference))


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
    days = set("monday tuesday wednesday thursday friday saturday sunday".split())
    asked = set(expected.split()) & {"dawn", "dusk", "noon", "midnight", "sunrise", "sunset"}
    weekday = set(actual.split()) & days
    if len(weekday) != 1 or len(asked) != 1:
        return False
    licensed = {d for phrase in phrases for d in _words(phrase).split() if d in days}
    return licensed == weekday and set(actual.split()) - {"at", "on"} == asked | weekday
