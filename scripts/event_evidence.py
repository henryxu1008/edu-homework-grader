"""Development-only literal role evidence. No rubric, score or gold label enters binding."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from edu_grader.reading_assignment import assign

Event = tuple[str, str, str, str, str]
Link = tuple[str, str]
Span = tuple[int, int]
FIELDS = ("actor", "action", "amount", "item", "other")


def locate(text: str, value: str) -> Span | None:
    """String output can refer to a span only if its location is unambiguous."""
    if not value or value.strip() != value:
        return None
    matches = list(re.finditer(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text))
    return matches[0].span() if len(matches) == 1 else None


@dataclass(frozen=True)
class Bound:
    roles: Event
    spans: tuple[Span | None, ...]

    def inside(self, quote):
        return quote is not None and all(
            quote[0] <= s[0] < s[1] <= quote[1] for s in self.spans if s is not None
        )


def bind(text: str, roles: Event) -> Bound | None:
    if not roles[2]:
        return None
    spans = tuple(locate(text, value) for value in roles)
    if any(v and s is None for v, s in zip(roles, spans, strict=True)):
        return None
    start, end = spans[2]
    # Token boundaries alone allow a substring of a decimal, signed amount
    # or fraction. Keep the original amount atomic even before comparison.
    if roles[2][0].isdecimal() and re.search(
        r"(?:[+−-]\s*|\d[.,]|\d\s*[/:]\s*|\.)$", text[:start]
    ):
        return None
    if roles[2][-1].isdecimal() and re.match(
        r"(?:[.,]\d|\s*[/:]\s*\d|\s*%)", text[end:]
    ):
        return None
    used = sorted(s for s in spans if s is not None)
    if any(a[1] > b[0] for a, b in zip(used, used[1:])):
        return None
    return Bound(roles, spans)


def unique_links(text, links):
    """Reject conflicting antecedents, forward links and cyclic/transitive guesses."""
    groups = defaultdict(set)
    for mention, head in links:
        groups[mention].add(head)
    accepted = set()
    for mention, heads in groups.items():
        if len(heads) != 1:
            continue
        head = next(iter(heads))
        m = locate(text, mention)
        h = locate(text, head)
        if h and m and h[1] <= m[0] and head not in groups:
            accepted.add((mention, head))
    return accepted


def validate(row):
    """A failed model request remains a missing prediction in the denominator."""
    ok = row.get("status", "ok") == "ok"
    for key, size in (("events", 5), ("links", 2)):
        values = row[key]
        if not isinstance(values, list) or (values and not ok):
            raise ValueError("Inconsistent result status")
        if not all(
            isinstance(v, list)
            and len(v) == size
            and all(isinstance(s, str) for s in v)
            for v in values
        ):
            raise ValueError("Bad extraction shape")
    text = row["text"]
    events = [v for e in row["events"] if (v := bind(text, tuple(e))) is not None]
    return events, unique_links(text, row["links"])


def consensus(text, tokens, first, second):
    """Both models must support the same nominal head with no competing peer.

    A determiner may extend the second mention. A shared head in two
    different phrases does not authorize rewriting one entity as another.
    """
    resolved = set()
    for mention, head in second:
        pos = locate(text, mention)
        noun = locate(text, head)
        full = locate(text, dict(first).get(mention, ""))
        if not pos or not noun or not full or full[1] > pos[0]:
            continue
        if not (full[0] <= noun[0] and noun[1] <= full[1]):
            continue
        index = next(
            (i for i, t in enumerate(tokens) if (t["start"], t["end"]) == noun), None
        )
        if index is None or tokens[index]["pos"] not in {"NOUN", "PROPN"}:
            continue
        if not any(
            (t["start"], t["end"]) == pos and t["pos"] == "PRON" for t in tokens
        ):
            continue
        if any(
            full[0] <= t["start"] < full[1]
            and j != index
            and (t["head"] != index or t["dep"] != "det")
            for j, t in enumerate(tokens)
        ):
            continue
        # Same noun class is deliberately conservative. The models can
        # agree on the same wrong link when two antecedents are plausible.
        if any(
            j != index and t["end"] <= pos[0] and t["pos"] == tokens[index]["pos"]
            for j, t in enumerate(tokens)
        ):
            continue
        resolved.add((mention, head))
    return resolved


def measure(cases, rows, resolver=None):
    """Exact literal frames and separate link metrics, including raw invalid predictions."""
    totals = Counter()
    roles = Counter()
    kinds = defaultdict(Counter)
    for case in cases:
        text = case["text"]
        row = rows[text]
        bound, links = validate(row)
        dropped_links = len(row["links"]) - len(links)
        if resolver is not None:
            links = resolver[text]
            dropped_links = 0
        expected = Counter(map(tuple, case["events"]))
        actual = Counter(o.roles for o in bound)
        hits = sum((expected & actual).values())
        missing = len(row["events"]) - len(bound)
        kind = case["kind"]
        exact = row.get("status", "ok") == "ok" and expected == actual and not missing
        wanted = set(map(tuple, case["links"]))
        kinds[kind].update(
            texts=1, exact=int(exact), hits=hits, expected=expected.total()
        )
        totals.update(
            texts=1,
            exact=int(exact),
            true_events=expected.total(),
            predicted_events=len(row["events"]),
            unbound=missing,
            hit_events=hits,
            nonassertions=int(not expected),
            nonassertion_outputs=int(not expected and bool(row["events"])),
            true_links=len(wanted),
            predicted_links=len(links) + dropped_links,
            unbound_links=dropped_links,
            hit_links=len(wanted & links),
            ambiguous=int(kind == "ambiguous"),
            ambiguous_linked=int(kind == "ambiguous" and bool(links)),
            exact_with_links=int(exact and links == wanted and not dropped_links),
        )
        if wanted:
            correct = dict(wanted & links)
            totals["correct_after_resolution"] += sum(
                n for event, n in (expected & actual).items() if event[0] in correct
            )
        # Pair by non-numeric identity. A correct number alone cannot
        # credit either participant in a swap.
        gold, predicted = list(expected.elements()), list(actual.elements())
        scores = [
            [sum(bool(g[i]) and g[i] == a[i] for i in (0, 1, 3, 4)) for a in predicted]
            for g in gold
        ]
        for g, pair in zip(gold, assign(scores), strict=True):
            a = predicted[pair.index] if pair.index is not None else None
            for i, field in enumerate(FIELDS):
                if g[i]:
                    roles[field + "_expected"] += 1
                    roles[field + "_hit"] += int(a is not None and g[i] == a[i])
    return {
        **totals,
        "roles": dict(roles),
        "by_kind": {k: dict(v) for k, v in kinds.items()},
    }
