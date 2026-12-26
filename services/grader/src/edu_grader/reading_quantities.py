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
    "kilo": "kilogram",
    "kilos": "kilogram",
}
_SINGULAR = set(_UNITS.values()) | {"meter", "liter", "kilometer", "centimeter", "kilo"}
for _symbol, _unit in (
    ("ml", "milliliter"),
    ("cl", "centiliter"),
    ("dl", "deciliter"),
    ("mm", "millimeter"),
):
    _UNITS_BY_NAME[_symbol] = _unit
    for _name in (_unit, _unit[:-2] + "re"):
        _SINGULAR.add(_name)
        _UNITS_BY_NAME[_name] = _UNITS_BY_NAME[_name + "s"] = _unit
_UNIT_NAME = "(?:" + "|".join(sorted(_UNITS_BY_NAME)) + r")\b"
_ARTICLE = re.compile(r"\ban? (?=(?:" + "|".join(sorted(_SINGULAR)) + r")\b)")
_DENOMINATORS = [
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
    "eleventh",
    "twelfth",
]
_FRACTION = re.compile(
    rf"\b(a|{_WORD}|\d+)[ -]({'|'.join(_DENOMINATORS)})(s?)\b"
    rf"(?= (?:of|as|and)\b| {_UNIT_NAME}|[.,;!?]|$)"
)
_PERCENT = re.compile(r"(?<![\w./])(\d+(?:\.\d+)?) *(?:%(?!\w)|percent\b)")
_SIGNAL = re.compile(rf"\d|[¼½¾]|\b(?:{_WORD}|once|twice|half|quarters?|dozen)\b")
_UNSAFE = re.compile(
    r"[+−–—<>≈~%$£€]|-\s*\d|\d[:,]\d|\d\.\d+\.\d|(?<!\d)/|/(?!\d)|(?<!\d)\.\d|"
    r"\d(?: [a-z]+)? (?:to|or|through) \d|"
    r"\b(?:about|almost|around|approximately|roughly|nearly|between|at least|at most|"
    r"more than|less than|fewer than|under|over|up to|minus|negative|plus|point) +\d"
)
_NUMBER = re.compile(r"\d+(?:\.\d+|/\d+)?")
_RATE_MARKER = re.compile(r"\b(?:every|per|each) (?=\d)")
_PERIOD = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}
_PART = {"quarter": "1/4", "half": "1/2"}
_MIXED = re.compile(r"(?<![\w./])(\d+)(?:(?: ([a-z]+))? and | )(\d+/\d+)\b(?= ([a-z]+)|[.,!?;:]|$)")
_MEASURE_PAIR = re.compile(
    rf"(?<![\w./])({_NUMBER.pattern}) *({_UNIT_NAME})"
    rf"( and | plus | *\+ *| )({_NUMBER.pattern}) *({_UNIT_NAME})"
)
_PROFORM = re.compile(
    rf"\b(?:{'|'.join(sorted(_COLORS))}) one(?=$|[.,!?;:]| (?:that|which|is|was|had|has)\b)"
    rf"|\bthe one(?! in (?:\d|{_WORD}\b))(?= (?:that|who|whom|whose|full of|with|where|which|for|by|at|in|on|"
    r"near|beside|behind|under|above|below|from|he|she|we|they|you|i|is|was|called|named|shaped|colou?red|showing)\b|[.,!?;:]|$)"
    r"|\b(?:this|that|which|the (?:other|same|first|last|next|new|old|smaller|larger)) one"
    r"(?=$|[.,!?;:]| (?:that|which|with|is|was|had|has)\b)"
    r"|\bone(?= (?:up|away|back) (?:from|at|in|to|by|where)\b)"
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
    text = re.sub(r"\b(?:at once|once more)\b", "", text)
    # Temporal conjunctions have no numerical content.
    return re.sub(r"\bonce (?=(?:the|he|she|it|we|they|i|you|his|her|their)\b)", "", text)


def starts_with_quantity(text: str) -> bool:
    """Check the local position of an amount already verified by compare_quantities."""
    text = _prepare(text)
    return bool(
        _SIGNAL.match(text)
        or _ARTICLE.match(text)
        or _FRACTION.match(text)
        or re.match(r"a (?:half|quarter|dozen)\b", text)
    )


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
    if (before or after) and (before or after) not in _UNITS_BY_NAME:
        return match[0]
    # Keep different amounts separate, e.g. "a mile and half an hour".
    if before and after not in {
        None,
        "before",
        "after",
        "later",
        "earlier",
        "late",
        "early",
        "long",
        "wide",
        "high",
        "deep",
    }:
        return match[0]
    if not 0 < Fraction(part) < 1:
        raise ValueError("Uncertain mixed fraction")
    return str(Fraction(whole) + Fraction(part)) + (f" {before}" if before else "")


def _fraction(match: re.Match[str]) -> str:
    numerator, name, plural = match.groups()
    denominator = _DENOMINATORS.index(name) + 3
    parse_number, _ = _registry()
    value = 1 if numerator == "a" else parse_number(numerator, language="en")
    if not value or not 0 < value < denominator or bool(plural) != (value != 1):
        raise ValueError("Uncertain fraction")
    return str(Fraction(value, denominator))


def _percentage(match: re.Match[str]) -> str:
    # Preserve ratio notation even for 100%, which is not a count of one item.
    ratio = Fraction(match[1]) / 100
    return f"{ratio.numerator}/{ratio.denominator}"


def _joined_measure(text: str, registry) -> str:
    """Combine adjacent components of one measure, never a list of observations or a rate."""
    if len(_NUMBER.findall(text)) != 2 or _RATE_MARKER.search(text):
        return text
    match = _MEASURE_PAIR.search(text)
    if not match:
        return text
    prefix, suffix = text[: match.start()], text[match.end() :]
    if re.search(
        r"\b(?:and|or|both|each|respectively|were|are|between)\b"
        r"|\b[a-z]{3,}(?<!s)s (?:measured|weighed|took|lasted)\b",
        prefix,
    ):
        return text
    if not re.fullmatch(
        r"(?: (?:long|wide|high|deep|tall|thick|later|earlier|altogether|in total))?[.,;!?]*",
        suffix,
    ):
        return text
    a, first, join, b, second = match.groups()
    left, right = _UNITS_BY_NAME[first], _UNITS_BY_NAME[second]
    if left == right or {left, right} & {"month", "year"}:
        return text
    item = registry.Quantity(Fraction(b), right)
    if not item.is_compatible_with(left):
        return text
    extra = item.to(left).magnitude
    # A juxtaposition or "and" denotes a smaller remainder. Only explicit
    # addition can reverse unit order or carry a full unit.
    if join.strip() not in {"+", "plus"} and (
        extra >= 1 or registry.Quantity(1, right).to(left).magnitude >= 1
    ):
        return text
    return f"{prefix}{Fraction(a) + extra} {first}{suffix}"


def _normalize(text: str, registry=None) -> str:
    # Resolve fractions first, before grouping cardinals in "six and three quarters".
    text = re.sub(rf"\b({_WORD}|\d+)-and-a-(half|quarter)\b-?", r"\1 and a \2 ", text)
    text = re.sub(r"\ba (?=(?:hundred|thousand|million|billion)\b)", "one ", text)
    text = _FRACTION.sub(_fraction, text)
    text = re.sub(r"\b(?:three|3)[ -]quarters\b", "3/4", text)
    text = re.sub(r"\b(?:(?:a|one|1) )?(quarter|half)\b", lambda m: _PART[m[1]], text)
    text = _SPELLED.sub(_cardinal, text)
    text = " ".join(text.translate(str.maketrans({"¼": " 1/4", "½": " 1/2", "¾": " 3/4"})).split())
    text = re.sub(r"\bper cent\b", "percent", text)
    text = re.sub(r"(/\d+) (?:of )?an? ", r"\1 ", text)
    for adjective, dimension in (("long", "length"), ("wide", "width"), ("high", "height")):
        text = re.sub(
            rf"(\d+/\d+) (?:as {adjective} as|of the {dimension} of) ",
            rf"\1 {dimension} of ",
            text,
        )
    text = re.sub(r"\ba dozen\b", "1 dozen", text)
    text = re.sub(rf"\b({_NUMBER.pattern})[ -]dozen\b", lambda m: str(12 * Fraction(m[1])), text)
    # Keep the denominator separate from durations, e.g. "every hour" vs "in an hour".
    text = re.sub(r"\bonce(?= (?:a |an |each |every |per |\w+ly\b)|[.,!?;]|$)", "1 time", text)
    text = re.sub(r"\btwice\b", "2 times", text)
    text = re.sub(r"\btimes? an? ", "times every 1 ", text)

    # A distributive subject or recipient before a quantity ("each child
    # received ...") is not a denominator like "each minute". Do not
    # create an extra numeric observation in front of the actual amount.
    def denominator(m: re.Match[str]) -> str:
        if m[1] == "each" and m[2] not in _UNITS_BY_NAME and not _NUMBER.search(text[: m.start()]):
            return m[0]
        return "every 1 "

    text = re.sub(r"\b(each|per|every) (?=([a-z]+)\b)", denominator, text)
    text = re.sub(
        r"\b(?:daily|weekly|monthly|yearly)\b", lambda m: "every 1 " + _PERIOD[m[0]], text
    )
    # An article marks one unit, or the denominator of a rate. Resolve
    # this before folding a duration into a mixed fraction.
    text = re.sub(
        r"\b(\d+(?:\.\d+|/\d+)?) ([a-z]+) (?:a|an) (second|minute|hour|day|week)\b",
        r"\1 \2 every 1 \3",
        text,
    )
    text = _ARTICLE.sub("1 ", text)
    # A counted object can include modifiers ("a paper crane per minute").
    # Resolve cardinals first so an earlier article cannot absorb the numerator.
    text = re.sub(r"\ban? ([a-z]+(?: [a-z]+)*) (?=(?:per|each|every) \d)", r"1 \1 ", text)
    text = _MIXED.sub(_mixed_amount, text)
    # A percentage following a quantity is a separate observation, not the
    # fractional part of a mixed number ("1 kg and 50 percent").
    text = _PERCENT.sub(_percentage, text)
    # Scale only an explicit measurement. Never transfer a proportion to a
    # nearby count or to a second amount that belongs to another object.
    text = re.sub(
        rf"(?<![\w./])(\d+/\d+) of (\d+(?:\.\d+)?) *(?={_UNIT_NAME})",
        lambda m: f"{Fraction(m[1]) * Fraction(m[2])} ",
        text,
    )
    text = re.sub(rf"(/\d+) of (?:an? )?(?={_UNIT_NAME})", r"\1 ", text)
    if registry is not None:
        text = _joined_measure(text, registry)
    if _UNSAFE.search(text) or re.search(r"\b(?:once|quarters?|dozen|half)\b|\d +\d", text):
        raise ValueError("Unresolved amount")
    return text


_PARTS = re.compile(r"(?<![\w./])(\d+) parts? (?:of )?([a-z]+) to (\d+) parts? (?:of )?([a-z]+)\b")


def _parts(text: str) -> dict[str, Fraction] | None:
    match = _PARTS.search(text)
    if not match or len(_NUMBER.findall(text)) != 2:
        return None
    a, first, b, second = match.groups()
    total = int(a) + int(b)
    if first == second or not int(a) or not int(b):
        raise ValueError("Ambiguous composition")
    return {first: Fraction(int(a), total), second: Fraction(int(b), total)}


def _composition(left: str, right: str) -> Comparison | None:
    """Keep each share attached to its material, regardless of clause order."""
    if not re.search(r"\bparts?\b", left) and not re.search(r"\bparts?\b", right):
        return None
    left, right = _normalize(left), _normalize(right)
    a, b = _parts(left), _parts(right)
    if a and b:
        if a.keys() != b.keys():
            return "unknown"
        return "equivalent" if a == b else "conflict"
    expected = a or b
    if not expected:
        return (
            "unknown" if any(len(re.findall(r"\bparts?\b", s)) > 1 for s in (left, right)) else None
        )
    text = right if a else left
    if len(_NUMBER.findall(text)) != 2:
        return "unknown"
    shares = {}
    for name in expected:
        if text.split().count(name) != 1:
            return "unknown"
        match = re.search(
            rf"(?:\b{name} (?:made up|occupied|took up|formed|comprised|was|accounted for) "
            rf"(?:the (?:remaining|other) )?|and {name} the (?:remaining|other) )"
            rf"({_NUMBER.pattern})( percent)?(?= of | and |[.,;]|$)",
            text,
        )
        if not match:
            return "unknown"
        shares[name] = Fraction(match[1]) / (100 if match[2] else 1)
    if sum(shares.values()) != 1:
        return "unknown"
    return "equivalent" if shares == expected else "conflict"


def _rate_object(suffix: str) -> str:
    """Keep the whole numerator, including modifiers, outside Pint's unit vocabulary."""
    noun = _RATE_MARKER.split(suffix, maxsplit=1)[0].strip(" .,!?;:")
    if not re.fullmatch(r"[a-z]+(?:[ -][a-z]+)*", noun):
        raise ValueError("Unresolved count per period")
    return re.sub(r"(?<=[a-z]{3})(?<!s)s$", "", noun)


def _amounts(text: str, registry) -> dict[_Key, list[Fraction]]:
    text = _normalize(text, registry)
    amounts: dict[_Key, list[Fraction]] = {}
    matches = list(_NUMBER.finditer(text))
    for match in matches:
        prefix, suffix = text[: match.start()], text[match.end() :]
        if re.search(r"[\w/.:]$", prefix) or re.match(r"[/\d]|[a-z]+\d", suffix):
            raise ValueError("Malformed number")
        value = Fraction(match.group())
        word = re.match(r"[ -]?([a-z]+)\b", suffix)
        label = word[1] if word else ""
        unit = _UNITS_BY_NAME.get(label)
        per = bool(re.search(r"\b(?:every|per|each) $", prefix))
        if unit and unit not in {"month", "year"}:
            # Only whitelisted unit names reach Pint. Calendar periods have
            # variable durations, so never infer a fixed number of days.
            quantity = registry.Quantity(value, unit).to_base_units()
            kind, key, value = "measure", quantity.units, quantity.magnitude
        elif unit:
            kind, key = "calendar", unit
        elif (
            len(matches) == 1
            and ("/" in match[0] or "." in match[0])
            and (label in {"of", "to", "in", "for", "on"} or not suffix.strip(" .,;!?"))
        ):
            kind, key = "share", _count_detail(suffix) if label == "of" else None
            if label == "of" and not key:
                raise ValueError("Unresolved share referent")
        elif not per and _RATE_MARKER.search(text):
            kind, key = "count", _rate_object(suffix)
        elif label in {"time", "times"}:
            kind, key = "count", "times"
        elif len(matches) == 1 and (detail := _count_detail(suffix)):
            kind, key = "count", detail
        else:
            kind, key = "count", label
        amounts.setdefault(_Key(per, kind, key), []).append(value)
    return amounts


def _rate(amounts: dict[_Key, list[Fraction]], registry) -> tuple[_Key, _Key, Fraction] | None:
    """Compare rates only if each side has one numerator and one explicit denominator."""
    if len(amounts) != 2 or any(len(values) != 1 for values in amounts.values()):
        return None
    top, bottom = sorted(amounts, key=lambda k: k.per)
    if top.per or not bottom.per or bottom.kind != "measure" or amounts[bottom][0] <= 0:
        return None
    # A count is meaningful only for the same counted object per time.
    # Do not silently identify distance/time with a count, or rates with totals.
    if top.kind != "measure" and (top.kind != "count" or bottom.unit != registry.second):
        return None
    return top, bottom, amounts[top][0] / amounts[bottom][0]


def _count_detail(suffix: str) -> tuple[str, ...] | None:
    """Isolate an explicit counted noun phrase, keeping its modifiers in order."""
    words = []
    clause = re.split(r"[.,;:!?]", suffix, maxsplit=1)[0]
    for word in re.findall(r"[a-z]+", clause):
        if word in {"of", "the"} and not words:
            continue
        if word in {
            "and",
            "or",
            "but",
            "per",
            "every",
            "at",
            "on",
            "in",
            "to",
            "from",
            "for",
            "was",
            "were",
            "went",
            "had",
            "has",
            "have",
            "are",
            "is",
            "by",
            "with",
            "than",
        }:
            break
        if word in _UNITS_BY_NAME:
            return None
        words.append(word)
    # At a clause boundary, a regular past predicate after a plural head
    # ("blue eggs remained") is outside the counted phrase. Never trim a
    # pre-nominal modifier ("painted eggs") or assume the first noun is the head.
    if (
        len(words) >= 2
        and re.fullmatch(r"[a-z]+(?<!s)s", words[-2])
        and re.fullmatch(r"[a-z]{3,}ed", words[-1])
    ):
        words.pop()
    if not words or any(
        w in {"percent", "more", "fewer", "less", "before", "after"} for w in words
    ):
        return None
    return tuple(words)


def _same_counted_object(
    left: dict[_Key, list[Fraction]], right: dict[_Key, list[Fraction]]
) -> Comparison:
    """Permit 'bread rolls' for 'rolls', never 'red rolls' for 'blue rolls'."""
    if len(left) != 1 or len(right) != 1:
        return "unknown"
    a, b = next(iter(left)), next(iter(right))
    if not isinstance(a.unit, tuple) or not isinstance(b.unit, tuple):
        return "unknown"
    shorter, longer = sorted((a.unit, b.unit), key=len)
    if longer[-len(shorter) :] != shorter:
        return "unknown"
    return "equivalent" if left[a] == right[b] else "conflict"


def compare_quantities(reference: str, claim: str) -> Comparison:
    """Compare amounts only. Relations, ownership and polarity are checked separately."""
    if max(len(reference), len(claim)) > 600:
        return "unknown"
    left, right = _prepare(reference), _prepare(claim)
    if not any(
        _SIGNAL.search(s) or _ARTICLE.search(s) or _FRACTION.search(s) for s in (left, right)
    ):
        return "absent"
    try:
        from pint.errors import PintError

        # Concurrent cold cache misses can create distinct Pint registries.
        # Pin one registry for both sides; Pint units cannot cross registries.
        with _REGISTRY_LOCK:
            _, registry = _registry()
        composition = _composition(left, right)
        if composition:
            return composition
        expected, actual = _amounts(left, registry), _amounts(right, registry)
        # A short answer can omit the referent of a share. If both sides
        # name it, require the same noun phrase before comparing the values.
        if len(expected) == len(actual) == 1:
            x, y = next(iter(expected)), next(iter(actual))
            if x.kind == y.kind == "share" and x.per == y.per:
                if x.unit and y.unit and x.unit != y.unit:
                    return "unknown"
                return "equivalent" if expected[x] == actual[y] else "conflict"
        a, b = _rate(expected, registry), _rate(actual, registry)
        if a and b and a[:2] == b[:2]:
            return "equivalent" if a == b else "conflict"
        if (
            expected
            and actual
            and expected.keys() != actual.keys()
            and all(key.kind == "count" and not key.per for key in expected.keys() | actual.keys())
        ):
            return _same_counted_object(expected, actual)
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
