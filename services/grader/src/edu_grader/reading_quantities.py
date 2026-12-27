"""Conservative comparison of explicit quantities for English reading evidence."""

from __future__ import annotations

import re
from fractions import Fraction
from functools import cache
from threading import Lock

from .reading_amounts import Amount, Amounts, Comparison, QuantityComparison, compare_amounts
from .reading_assistance import _COLORS, _UNITS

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
_DIMENSION_FORMS = (
    ("length", "long"),
    ("width", "wide"),
    ("height", "high", "tall"),
    ("depth", "deep"),
    ("thickness", "thick"),
)
PROPERTY_DIMENSIONS = tuple(frozenset(group) for group in _DIMENSION_FORMS)
_DIMENSION_NAMES = {adj: group[0] for group in _DIMENSION_FORMS for adj in group[1:]}
_DIMENSION = "(?:" + "|".join(_DIMENSION_NAMES) + ")"
_MIXED = re.compile(r"(?<![\w./])(\d+)(?:(?: ([a-z]+))? and | )(\d+/\d+)\b(?= ([a-z]+)|[.,!?;:]|$)")
_MEASURE_PAIR = re.compile(
    rf"(?<![\w./])({_NUMBER.pattern}) *({_UNIT_NAME})"
    rf"( and | |(?: ({_DIMENSION}))?(?: plus | *\+ *)(?:another )?)"
    rf"({_NUMBER.pattern}) *({_UNIT_NAME})"
)
_PROFORM = re.compile(
    rf"\b(?:{'|'.join(sorted(_COLORS))}) one(?=$|[.,!?;:]| (?:that|which|is|was|had|has)\b)"
    rf"|\bthe one(?! in (?:\d|{_WORD}\b))(?= (?:that|who|whom|whose|full of|with|where|which|for|by|at|in|on|"
    r"near|beside|behind|under|above|below|from|he|she|we|they|you|i|is|was|called|named|shaped|colou?red|showing)\b|[.,!?;:]|$)"
    r"|\b(?:this|that|which|the (?:other|same|first|last|next|new|old|smaller|larger)) one"
    r"(?=$|[.,!?;:]| (?:that|which|with|is|was|had|has)\b)"
    r"|\bone(?= (?:up|away|back) (?:from|at|in|to|by|where)\b)"
)


_REGISTRY_LOCK = Lock()


@cache
def _registry():
    from number_parser import parse_number
    from pint import UnitRegistry

    return parse_number, UnitRegistry(non_int_type=Fraction)


def _surface(text: str) -> str:
    return " ".join(text.casefold().split())


def same_statement(left: str, right: str) -> bool:
    """Preserve all words, numeric signs and internal punctuation."""
    return _surface(left).removesuffix(".") == _surface(right).removesuffix(".")


def _prepare(text: str) -> str:
    text = _surface(text)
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
        r"\b(?:and|or|both|respectively|were|are|between)\b"
        r"|\b[a-z]{3,}(?<!s)s (?:measured|weighed|took|lasted)\b",
        prefix,
    ):
        return text
    ending = re.fullmatch(
        rf"(?: (?:({_DIMENSION})|later|earlier|altogether|in total))?[.,;!?]*", suffix
    )
    if not ending:
        return text
    a, first, join, leading, b, second = match.groups()
    # Pint treats width and height alike. Preserve the property for the later
    # question check, and never collapse two explicitly different properties.
    trailing = ending[1]
    if leading:
        if trailing and _DIMENSION_NAMES[leading] != _DIMENSION_NAMES[trailing]:
            raise ValueError("Incompatible measurement properties")
        if not trailing:
            suffix = f" {leading}{suffix}"
    left, right = _UNITS_BY_NAME[first], _UNITS_BY_NAME[second]
    if left == right or {left, right} & {"month", "year"}:
        return text
    item = registry.Quantity(Fraction(b), right)
    if not item.is_compatible_with(left):
        return text
    extra = item.to(left).magnitude
    # A juxtaposition or "and" denotes a smaller remainder. Only explicit
    # addition can reverse unit order or carry a full unit.
    if "plus" not in join and "+" not in join:
        if re.search(r"\beach\b", prefix):
            return text
        if extra >= 1 or registry.Quantity(1, right).to(left).magnitude >= 1:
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
    # Exact modifiers apply only immediately before a known physical unit.
    text = re.sub(rf"\b(\d+|an?) (?:full|whole) (?={_UNIT_NAME})", r"\1 ", text)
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


_MATERIAL = r"(?:the )?([a-z]+(?:[ -][a-z]+)*?)"
_PARTS = re.compile(
    rf"(?<![\w./])(\d+) parts? (?:of )?{_MATERIAL} to (\d+) parts? (?:of )?{_MATERIAL}"
    r"(?=[.,;!?]|$)"
)
_NAMED_SHARE = re.compile(
    rf"(?:^| and |[,;] ){_MATERIAL} "
    r"(?:(?:made up|occupied|took up|formed|comprised|was|accounted for) "
    r"(?:the (?:remaining|other) )?|the (?:remaining|other) )"
    r"(\d+/\d+)(?= of | and |[.,;]|$)"
)


def _count_detail(suffix: str) -> tuple[str, ...] | None:
    """Isolate an explicit counted noun phrase, keeping its modifiers in order."""
    words = []
    clause = re.split(r"[.,;:!?]", suffix, maxsplit=1)[0]
    for word in re.findall(r"[a-z]+", clause):
        if word in {"of", "the"} and not words:
            continue
        if word in {
            "and",
            "plus",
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
    if not words:
        return None
    # Compare only regular head inflections. Keep modifiers intact.
    words[-1] = re.sub(r"(?<=(?:ch|sh))es$|(?<=[xz])es$|(?<=[a-z]{3})(?<!s)s$", "", words[-1])
    return tuple(words)


def requested_count(prompt: str) -> tuple[str, ...] | None:
    """Use the same head normalization for the question and the assertion."""
    question = _prepare(prompt)
    if not question.startswith("how many "):
        return None
    # The auxiliary closes the question's noun phrase. Reject multiple
    # requested items or options instead of inferring the intended head.
    phrase = re.split(
        r"\b(?:do|does|did|can|could|will|would|are|were|is|was|had|have|has)\b",
        question[9:],
        maxsplit=1,
    )[0]
    if question.count("how many ") != 1 or re.search(r"\b(?:and|or)\b", phrase):
        return None
    return _count_detail(phrase)


def _composition(text: str) -> Amounts | None:
    """A mixture is a set of shares whose whole is the sum of the parts."""
    if match := _PARTS.search(text):
        a, first, b, second = match.groups()
        if not int(a) or not int(b) or first == second:
            raise ValueError("Ambiguous composition")
        total = int(a) + int(b)
        return (
            Amount(Fraction(int(a), total), "share", referent=tuple(first.split())),
            Amount(Fraction(int(b), total), "share", referent=tuple(second.split())),
        )
    if len(re.findall(r"\bparts?\b", text)) > 1:
        raise ValueError("Unresolved composition")
    # Parse each share independently from the evidence on this side. Never
    # search for material names supplied by the other side of the comparison.
    shares = [
        Amount(Fraction(value), "share", referent=tuple(name.split()))
        for name, value in _NAMED_SHARE.findall(text)
    ]
    if len(shares) != 2:
        return None
    if shares[0].referent == shares[1].referent or sum(s.value for s in shares) != 1:
        raise ValueError("Ambiguous shares")
    return tuple(shares)


def _share(text: str, first: re.Match[str], second: re.Match[str]) -> Amount | None:
    """A part over an explicit whole, never a duration, event rate or two different sets."""
    between = text[first.end() : second.start()].strip()
    match = re.search(r"\b(out of(?: every)?|in(?: every)?|of every|for every)$", between)
    if not match:
        return None
    part, operator = between[: match.start()].strip(), match[1]
    suffix = text[second.end() :]
    if re.match(rf"[ -]?{_UNIT_NAME}", suffix) or (part and re.match(_UNIT_NAME, part)):
        return None
    # A counted event in a time window is not a rate or a fraction.
    if operator == "in" and part:
        return None
    left, right = _count_detail(part), _count_detail(suffix)
    if part and (not left or not re.fullmatch(r"[a-z]+(?:[ -][a-z]+)*", part)):
        raise ValueError("Unresolved part")
    if left and right and left != right:
        if operator == "for every":
            return None  # ratio of two named counts, not a part of one whole
        raise ValueError("Incompatible sets")
    if not first[0].isdigit() or not second[0].isdigit():
        raise ValueError("Nonintegral part or whole")
    a, b = int(first[0]), int(second[0])
    if b <= 0 or a > b:
        raise ValueError("Invalid share")
    return Amount(Fraction(a, b), "share", referent=left or right or ())


def _observation(match: re.Match[str], prefix: str, suffix: str, registry) -> Amount:
    """Parse only the local complement, bounded by the next amount."""
    value = Fraction(match[0])
    word = re.match(r"[ -]?([a-z]+)\b", suffix)
    label = word[1] if word else ""
    unit = _UNITS_BY_NAME.get(label)
    per = bool(re.search(r"\b(?:every|per|each) $", prefix))
    if per and value <= 0:
        raise ValueError("Invalid denominator")
    if unit and word:
        tail = suffix[word.end() :]
        detail = _count_detail(tail) if tail.startswith(" of ") else ()
        if detail is None:
            raise ValueError("Unresolved measurement referent")
        if unit in {"month", "year"}:
            return Amount(value, "calendar", unit, detail, per)
        # Only whitelisted unit names reach Pint. Never infer fixed lengths
        # for months/years or parse arbitrary student input as a unit expression.
        base = registry.Quantity(value, unit).to_base_units()
        # Pint's display formatter applies locale formatting even to Fraction
        # exponents. Use the structured unit powers to identify volumes exactly.
        magnitude, powers = base.to_tuple()
        key = "*".join(name if power == 1 else f"{name}^{power}" for name, power in sorted(powers))
        return Amount(magnitude, "measure", key, detail, per, tuple(re.findall(r"[a-z]+", tail)))
    if ("/" in match[0] or "." in match[0]) and (
        label in {"of", "to", "in", "for", "on"} or not suffix.strip(" .,;!?")
    ):
        detail = _count_detail(suffix) if label == "of" else ()
        if detail is None:
            raise ValueError("Unresolved share referent")
        return Amount(value, "share", referent=detail, per=per)
    detail = _count_detail(suffix) or ()
    return Amount(
        value, "count", referent=detail, per=per, complement=tuple(re.findall(r"[a-z]+", suffix))
    )


def _amounts(text: str, registry) -> Amounts:
    text = _normalize(text, registry)
    matches = list(_NUMBER.finditer(text))
    for match in matches:
        prefix, suffix = text[: match.start()], text[match.end() :]
        if re.search(r"[\w/.:]$", prefix) or re.match(r"[/\d]|[a-z]+\d", suffix):
            raise ValueError("Malformed number")
    if len(matches) == 2:
        if composition := _composition(text):
            return composition
        if share := _share(text, *matches):
            return (share,)
    return tuple(
        _observation(
            match,
            text[: match.start()],
            text[match.end() : matches[i + 1].start() if i + 1 < len(matches) else None],
            registry,
        )
        for i, match in enumerate(matches)
    )


def inspect_quantities(reference: str, claim: str) -> QuantityComparison:
    """Compare explicit values. Ownership, polarity and relations require separate checks."""
    if max(len(reference), len(claim)) > 600:
        return QuantityComparison("unknown", "length")
    left, right = _prepare(reference), _prepare(claim)
    if not any(
        _SIGNAL.search(s) or _ARTICLE.search(s) or _FRACTION.search(s) for s in (left, right)
    ):
        return QuantityComparison("absent", "no_signal")
    expected: Amounts = ()
    try:
        from pint.errors import PintError

        # Concurrent cold cache misses can create distinct Pint registries.
        # Pin one registry for both sides; Pint units cannot cross registries.
        with _REGISTRY_LOCK:
            _, registry = _registry()
        expected = _amounts(left, registry)
        actual = _amounts(right, registry)
        proof = compare_amounts(expected, actual)
        # Repeated roles have no unique assignment by value alone. Only a
        # literal match preserves all surrounding bindings, including subjects
        # before the first amount. Do not discard words via _prepare here.
        if proof.reason == "ambiguous" and expected == actual and same_statement(reference, claim):
            return QuantityComparison("equivalent", "literal", expected, actual)
        return proof
    except ImportError:
        return QuantityComparison("unknown", "dependency")
    except (PintError, ValueError, ArithmeticError):
        return QuantityComparison("unknown", "unresolved", expected)


def compare_quantities(reference: str, claim: str) -> Comparison:
    return inspect_quantities(reference, claim).result
