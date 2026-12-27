"""Offline extraction of quantity-bearing coordinated assertions from stored parses."""

from __future__ import annotations

from dataclasses import dataclass

from .reading import _NEGATION
from .reading_multifacts import Fact, compare
from .reading_quantities import _NUMBER, _SPELLED, _UNITS_BY_NAME, _UNSAFE, inspect_quantities


@dataclass(frozen=True)
class Observation:
    # Offsets are in the original answer. Shared tokens retain their own positions.
    span: tuple[int, int]
    quantity: tuple[int, int]
    inherited: tuple[tuple[int, int], ...]
    fact: Fact
    words: tuple[str, ...]
    via_enhanced: bool


@dataclass(frozen=True)
class _Context:
    sentence: int
    predicate: int | None
    actor: int | None
    unit: int | None
    item: int | None
    leading_rate: int | None
    agent_marker: str | None


def _numeric(s: str) -> bool:
    return bool(_NUMBER.fullmatch(s) or _SPELLED.fullmatch(s))


def _cardinal_span(text, tokens, numbers):
    """Keep the full numeric subtree validated by inspect_quantities.

    The syntactic head can be inside a spelled cardinal, far from its unit.
    Two separately governed numerals must never become one measurement.
    """
    first, last = numbers[0], numbers[-1]
    span = tokens[first]["start"], tokens[last]["end"]
    if first == last:
        return first, span
    if not _SPELLED.fullmatch(text[slice(*span)].casefold()):
        return None
    group = range(first, last + 1)
    roots = [i for i in group if tokens[i]["head"] not in group]
    if len(roots) != 1 or roots[0] not in numbers:
        return None
    head = tokens[roots[0]]
    if head["dep"] != "nummod" or head["head"] != last + 1:
        return None
    if not any(tokens[i]["dep"] == "compound" for i in numbers):
        return None
    return roots[0], span


def _parts(tokens, forms):
    """Keep a coordinated list of numerals inside the same cardinal phrase."""
    start = 0
    for i, t in enumerate(tokens):
        if i > start and tokens[start]["sent"] != t["sent"]:
            yield start, i
            start = i
        if t["dep"] == "cc" or forms[i] in {";", ","}:
            if i and i + 1 < len(tokens) and all(_numeric(forms[j]) for j in (i - 1, i + 1)):
                continue
            if i > start:
                yield start, i
            start = i + 1
    if start < len(tokens):
        yield start, len(tokens)


def extract(text: str, tokens: list[dict], *, enhanced: bool) -> list[Observation]:
    """Generate observations independently of rubric, target quantity, answer key or score."""
    forms = [text[t["start"] : t["end"]].casefold() for t in tokens]
    lemmas = [t["lemma"].casefold() for t in tokens]
    # Uncertain scope invalidates shared ellipsis. Never rescue a local number
    # stripped of a negative, range, question or conditional.
    if (
        _NEGATION.search(text.casefold())
        or "?" in text
        or any(
            t["dep"] == "neg"
            or forms[i] in {"if", "unless", "or", "neither", "nor", "perhaps", "maybe"}
            for i, t in enumerate(tokens)
        )
    ):
        return []
    result = []
    previous = None
    for lo, hi in _parts(tokens, forms):
        local = range(lo, hi)
        sent = tokens[lo]["sent"]
        share = previous if previous and previous.sentence == sent else None
        previous = None
        span = (tokens[lo]["start"], tokens[hi - 1]["end"])
        clause = text[slice(*span)]
        if not any(_numeric(forms[i]) for i in local):
            continue
        # The full local phrase must also parse; don't silently drop a second
        # quantity, an approximation, a sign or an unsafe denominator.
        raw = inspect_quantities(clause, clause)
        if raw.result != "equivalent" or _UNSAFE.search(clause.casefold()):
            continue
        numbers = [i for i in local if _numeric(forms[i])]
        cardinal = _cardinal_span(text, tokens, numbers)
        if cardinal is None:
            continue
        n, quantity = cardinal
        last = numbers[-1]
        verbs = [
            i
            for i in local
            if tokens[i]["pos"] == "VERB" and i != n and tokens[i]["dep"] not in {"aux", "auxpass"}
        ]
        if len(verbs) > 1:
            continue
        pred = verbs[0] if verbs else None
        inherited = []
        via_enhanced = False

        def ref(i):
            return (tokens[i]["start"], tokens[i]["end"])

        def inherit(i):
            if i is not None and i not in local:
                inherited.append(ref(i))
            return i

        # An explicit new predicate never inherits the previous predicate.
        if pred is None and share and not any(tokens[i]["pos"] == "AUX" for i in local):
            pred = inherit(share.predicate)
        # In a passive coordination the repeated agent marker may attach
        # to the remnant instead of a second verb. Never reuse the first agent.
        markers = [i for i in local if tokens[i]["dep"] == "agent"]
        agent_marker = lemmas[markers[0]] if len(markers) == 1 else None
        if share and pred not in local and share.agent_marker:
            markers = [
                i for i in local if lemmas[i] == share.agent_marker and tokens[i]["pos"] == "ADP"
            ]
        actors = [
            i
            for i in local
            if tokens[i]["dep"] == "nsubj"
            or (tokens[i]["dep"] == "pobj" and tokens[i]["head"] in markers)
        ]
        if len(actors) > 1:
            continue
        actor = actors[0] if actors else None
        if actor is None and pred is not None:
            # A nominal remnant in a gapped coordination can supply a new
            # subject even when the basic tree attaches it to the numeric head.
            remnants = [
                i
                for i in local
                if i < min(n, pred if pred in local else n)
                and tokens[i]["pos"] in {"NOUN", "PROPN"}
                and tokens[i]["dep"] in {"conj", "compound"}
            ]
            if len(remnants) == 1:
                actor = remnants[-1]
            elif enhanced and not remnants and pred in local:
                linked = [
                    j
                    for j, t in enumerate(tokens)
                    if t["sent"] == sent
                    and any(head == pred and dep == "nsubj" for dep, head in t["extra"])
                ]
                if len(linked) == 1:
                    actor = inherit(linked[0])
                    via_enhanced = True
            if (
                actor is None
                and share
                and pred == share.predicate
                and not share.agent_marker
                and not remnants
            ):
                actor = inherit(share.actor)
        if actor is not None and any(t["dep"] == "nummod" and t["head"] == actor for t in tokens):
            actor = None
        # Keep restrictive nominal modifiers with the head.
        owner = ""
        if actor is not None:
            name = [
                i
                for i, t in enumerate(tokens)
                if i == actor
                or (t["head"] == actor and t["dep"] in {"amod", "compound", "poss", "nummod"})
            ]
            owner = " ".join(forms[i] for i in name)
            for i in name:
                inherit(i)
        # Bind a unit/count noun directly to its numeric modifier. Reuse the
        # original physical units, not a unit from a target or neighbouring answer.
        noun = (
            last + 1
            if last + 1 < hi
            and (tokens[last + 1]["pos"] in {"NOUN", "PROPN"} or forms[last + 1] in _UNITS_BY_NAME)
            else None
        )
        if noun is not None and (
            tokens[noun]["dep"] == "compound"
            or (tokens[n]["dep"] == "nummod" and tokens[n]["head"] != noun)
        ):
            continue
        # Check that isolating the amount does not discard a denominator,
        # an extra observation or the rest of a compound noun. A genuinely
        # bare remnant may still borrow an earlier explicit unit.
        tops = [v for v in raw.expected if not v.per]
        bases = [v for v in raw.expected if v.per]
        if len(tops) != 1 or len(bases) > 1:
            continue
        unit = noun if noun is not None and forms[noun] in _UNITS_BY_NAME else None
        item = noun if unit is None else None
        if unit is not None and unit + 2 < hi and forms[unit + 1] == "of":
            tail = [
                i for i in local if tokens[i]["head"] == unit + 1 and tokens[i]["dep"] == "pobj"
            ]
            if len(tail) != 1:
                continue
            item = tail[0]
            if any(
                tokens[j]["head"] == item
                and tokens[j]["dep"] in {"amod", "compound", "poss", "acl", "relcl"}
                for j in local
            ):
                # A bare lemma would drop a restrictive material qualifier.
                continue
        rate = [
            i + 1
            for i in local
            if i + 1 < hi
            and forms[i] in {"per", "each", "every"}
            and forms[i + 1] in _UNITS_BY_NAME
        ]
        if len(rate) != len(bases) or (bases and bases[0].kind == "count"):
            continue
        per = rate[0] if rate else None
        if (
            share
            and pred is not None
            and share.predicate is not None
            and lemmas[pred] == lemmas[share.predicate]
        ):
            if noun is None and pred == share.predicate:
                unit = inherit(share.unit)
                item = inherit(share.item)
            elif unit is not None and item is None and share.unit is not None:
                item = inherit(share.item)
            if per is None and pred == share.predicate:
                per = inherit(share.leading_rate)
                if per is not None:
                    inherit(per - 1)  # The denominator includes its quantifier.
        amount = text[slice(*quantity)].casefold()
        j = unit if unit is not None else item
        if j is not None:
            amount += " " + forms[j]
        if per is not None:
            amount += " per " + forms[per]
        if noun is not None and tops[0].kind == "count":
            isolated = inspect_quantities(amount, amount)
            if not isolated.expected or isolated.expected[0].referent != tops[0].referent:
                continue
        # Avoid manufacturing a measurement for a word fragment, or losing
        # modifiers of a count (e.g. "seven red boxes" vs "seven blue boxes").
        if noun is None and last + 1 < hi and tokens[last + 1]["pos"] in {"ADJ", "NUM"}:
            continue
        words = tuple(lemmas[i] for i in local)
        fact = Fact(
            owner,
            lemmas[item] if item is not None else "",
            lemmas[pred] if pred is not None else "",
            amount,
        )
        result.append(
            Observation(span, quantity, tuple(sorted(set(inherited))), fact, words, via_enhanced)
        )
        previous = _Context(
            sent,
            pred,
            actor,
            unit,
            item,
            per if per is not None and per < n else None,
            agent_marker,
        )
    return result


def evaluate(
    targets: list[Fact],
    observations: list[Observation],
    aliases: list[tuple[str, ...]],
):
    """Resolve explicit structured targets (including any required event qualifiers)."""
    scores = []
    for t, other_names in zip(targets, aliases, strict=True):
        row = []
        name, item, action = t.identity
        verb, _, scope = action.partition(" ")
        for ob in observations:
            actor, obj, predicate = ob.fact.identity
            match = (
                actor in (name, *other_names)
                and bool(actor)
                and item == obj
                and verb == predicate
                and (not scope or f" {scope} " in " " + " ".join(ob.words) + " ")
            )
            row.append(1.0 if match else None)
        scores.append(row)
    return compare(targets, [o.fact for o in observations], scores)
