"""Conservative comparison of explicit quantities for English reading evidence."""

from __future__ import annotations

import re
from collections import Counter
from fractions import Fraction
from functools import cache
from threading import Lock
from typing import Literal, NamedTuple

from .reading_assistance import _COLORS, _UNITS

Comparison = Literal["equivalent", "conflict", "unknown", "absent"]

# Bound the vocabulary before parsing. number_parser.parse on the whole sentence
# would turn ordinals and even the time unit "second" into cardinal numbers.
_WORD = (
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion)"
)
_SPELLED = re.compile(rf"\b{_WORD}(?:[ -](?:and )?{_WORD})*\b")
_UNITS_BY_NAME = {
    **_UNITS,
    "h": "hour",
    "s": "second",
    "mi": "mile",
    "ml": "milliliter",
    "millilitres": "milliliter",
    "milliliters": "milliliter",
    "mm": "millimeter",
}
_SINGULAR = set(_UNITS.values()) | {"meter", "liter", "kilometer", "centimeter"}
_ARTICLE = re.compile(r"\ban? (?=(?:" + "|".join(sorted(_SINGULAR)) + r")\b)")
_SIGNAL = re.compile(rf"\d|[¼½¾]|\b(?:{_WORD}|once|twice|half|quarters?|dozen)\b")
_UNSAFE = re.compile(
    r"[+−–—<>≈~%$£€]|-\s*\d|\d[:,]\d|\d\.\d+\.\d|(?<!\d)/|/(?!\d)|(?<!\d)\.\d|"
    r"\d(?: [a-z]+)? (?:to|or|through) \d|"
    r"\b(?:about|almost|around|approximately|roughly|nearly|between|at least|at most|"
    r"more than|less than|fewer than|under|over|up to|minus|negative|plus|point) +\d"
)
_NUMBER = re.compile(r"\d+(?:\.\d+|/\d+)?")
_PERIOD = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}
_PART = {"quarter": "1/4", "half": "1/2"}
_MIXED = re.compile(r"(?<![\w./])(\d+)(?: ([a-z]+))? and (1/2|[13]/4)\b(?= ([a-z]+)|[.,!?;:]|$)")
_PROFORM = re.compile(
    rf"\b(?:{'|'.join(sorted(_COLORS))}) one(?=$|[.,!?;:]| (?:that|which|is|was|had|has)\b)"
    r"|\bthe one(?= that\b)"
)


class _Key(NamedTuple):
    per: bool
    kind: str
    unit: object


_REGISTRY_LOCK = Lock()


@cache
def _registry():
    from number_parser import parse_number
    from pint import UnitRegistry

    return parse_number, UnitRegistry(non_int_type=Fraction)


def _prepare(text: str) -> str:
    text = " ".join(text.casefold().split())
    # A pronoun can stand in for an object without introducing a count.
    text = _PROFORM.sub("it", text)
    # Temporal conjunctions have no numerical content.
    return re.sub(r"\bonce (?=(?:the|he|she|it|we|they|i|you|his|her|their)\b)", "", text)


def _cardinal(match: re.Match[str]) -> str:
    words = match.group()
    parse_number, _ = _registry()
    value = parse_number(words, language="en")
    # The library accepts e.g. "zero hundred" as 100 and "hundred hundred" as 10000.
    if value is None or ("zero" in words and words != "zero") or words.count("hundred") > 1:
        raise ValueError("Uncertain cardinal")
    return str(value)


def _mixed_amount(match: re.Match[str]) -> str:
    whole, before, part, after = match.groups()
    if (before or after) not in _UNITS_BY_NAME:
        return match[0]
    # Keep different amounts separate, e.g. "a mile and half an hour".
    if before and after not in {None, "before", "after", "later", "earlier", "late", "early"}:
        return match[0]
    return str(Fraction(whole) + Fraction(part)) + (f" {before}" if before else "")


def _normalize(text: str) -> str:
    # Resolve fractions first, before grouping cardinals in "six and three quarters".
    text = re.sub(r"\b(?:three|3)[ -]quarters\b", "3/4", text)
    text = re.sub(r"\b(?:(?:a|one|1) )?(quarter|half)\b", lambda m: _PART[m[1]], text)
    text = _SPELLED.sub(_cardinal, text)
    text = text.translate(str.maketrans({"¼": " 1/4", "½": " 1/2", "¾": " 3/4"}))
    text = re.sub(r"(?<=/\d) (?:of )?an? ", " ", text)
    text = re.sub(r"\ba dozen\b", "1 dozen", text)
    text = re.sub(rf"\b({_NUMBER.pattern})[ -]dozen\b", lambda m: str(12 * Fraction(m[1])), text)
    # Keep the denominator separate from durations, e.g. "every hour" vs "in an hour".
    text = re.sub(r"\bonce(?= (?:a |an |each |every |per |\w+ly\b)|[.,!?;]|$)", "1 time", text)
    text = re.sub(r"\btwice\b", "2 times", text)
    text = re.sub(r"\btimes? an? ", "times every 1 ", text)
    text = re.sub(r"\b(?:each|per|every) (?=[a-z])", "every 1 ", text)
    text = re.sub(
        r"\b(?:daily|weekly|monthly|yearly)\b", lambda m: "every 1 " + _PERIOD[m[0]], text
    )
    text = _ARTICLE.sub("1 ", text)
    text = _MIXED.sub(_mixed_amount, text)
    if _UNSAFE.search(text) or re.search(r"\b(?:once|quarters?|dozen|half)\b|\d +\d", text):
        raise ValueError("Unresolved amount")
    return text


def _amounts(text: str, registry) -> dict[_Key, list[Fraction]]:
    text = _normalize(text)
    amounts: dict[_Key, list[Fraction]] = {}
    for match in _NUMBER.finditer(text):
        prefix, suffix = text[: match.start()], text[match.end() :]
        if re.search(r"[\w/.:]$", prefix) or re.match(r"[/\d]|[a-z]+\d", suffix):
            raise ValueError("Malformed number")
        value = Fraction(match.group())
        word = re.match(r"[ -]?([a-z]+)\b", suffix)
        label = word[1] if word else ""
        unit = _UNITS_BY_NAME.get(label)
        if unit and unit not in {"month", "year"}:
            # Only whitelisted unit names reach Pint. Calendar periods have
            # variable durations, so never infer a fixed number of days.
            quantity = registry.Quantity(value, unit).to_base_units()
            kind, key, value = "measure", quantity.units, quantity.magnitude
        elif unit:
            kind, key = "calendar", unit
        elif label in {"time", "times"}:
            kind, key = "count", "times"
        else:
            kind, key = "count", label
        amounts.setdefault(_Key(prefix.endswith("every "), kind, key), []).append(value)
    return amounts


def compare_quantities(reference: str, claim: str) -> Comparison:
    """Compare amounts only. Relations, ownership and polarity are checked separately."""
    if max(len(reference), len(claim)) > 600:
        return "unknown"
    left, right = _prepare(reference), _prepare(claim)
    if not any(_SIGNAL.search(s) or _ARTICLE.search(s) for s in (left, right)):
        return "absent"
    try:
        from pint.errors import PintError

        # Concurrent cold cache misses can create distinct Pint registries.
        # Pin one registry for both sides; Pint units cannot cross registries.
        with _REGISTRY_LOCK:
            _, registry = _registry()
        expected, actual = _amounts(left, registry), _amounts(right, registry)
    except ImportError:
        return "unknown"
    except (PintError, ValueError, ArithmeticError):
        return "unknown"
    if not expected or not actual:
        return "unknown"
    if expected.keys() != actual.keys():
        changed = expected.keys() ^ actual.keys()
        if all(k.kind == "measure" for k in changed) and Counter(
            k.per for k in expected
        ) == Counter(k.per for k in actual):
            return "conflict"
        return "unknown"
    if expected == actual:
        return "equivalent"
    if any(len(values) != len(actual[key]) for key, values in expected.items()):
        return "unknown"
    if any(Counter(values) != Counter(actual[key]) for key, values in expected.items()):
        return "conflict"
    # Reordered measurements of the same dimension may belong to different events.
    return "unknown"
