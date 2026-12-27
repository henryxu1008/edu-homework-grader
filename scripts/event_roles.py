"""A strict, offline witness for literal quantity events in the original parse.

No argument may be borrowed from a different predicate. Omitted arguments,
comparative operators, nested clauses and untyped obliques stay unresolved.
Pronoun resolution is a separate step after this surface check.
"""

from __future__ import annotations

from collections import defaultdict

from capture_multifact_syntax import _validate

from edu_grader.reading import _NEGATION
from edu_grader.reading_dependencies import Arc, _events
from edu_grader.reading_quantities import _NUMBER, _SPELLED, _UNSAFE


def _projections(text, tokens):
    _validate(text, tokens, enhanced=True)
    lemmas = {}
    arcs = tuple(
        Arc(
            start=t["start"],
            end=t["end"],
            sentence=t["sent"],
            head=t["head"],
            dep=t["dep"],
            pos=t["pos"],
            lemma=lemmas.setdefault(t["lemma"].casefold(), len(lemmas)),
        )
        for t in tokens
    )
    words = [text[t.start : t.end] for t in arcs]
    children = defaultdict(list)
    sentences = defaultdict(list)
    for i, arc in enumerate(arcs):
        sentences[arc.sentence].append(i)
        if arc.head != i:
            children[arc.head].append(i)

    def simple(i):
        return arcs[i].pos in {"NOUN", "PROPN", "PRON"} and all(
            arcs[j].dep in {"det", "punct"} for j in children[i]
        )

    def positive(indices):
        raw = text[arcs[indices[0]].start : arcs[indices[-1]].end].casefold()
        return not (
            {"?", "？"}.intersection(raw)
            or _NEGATION.search(raw)
            or _UNSAFE.search(raw)
            or any(
                arcs[i].dep in {"aux", "neg", "mark", "cc:preconj"}
                or (arcs[i].dep == "cc" and words[i].casefold() != "and")
                for i in indices
            )
        )

    def partner(event, obj):
        # A dropped or unresolved object of a preposition must not turn a
        # qualified fact into a plain count. Check coverage before projection.
        attached = {
            j
            for i in (event.predicate, *event.objects)
            for j in children[i]
            if arcs[j].dep in {"prep", "dative", "iobj", "obl"}
        }
        if attached != {p if p is not None else target for p, target in event.links}:
            return None
        if not event.links:
            return ""
        if len(event.links) != 1 or len(event.objects) != 1:
            return None
        ((prep, target),) = event.links
        if not simple(target):
            return None
        if prep is not None:
            # The fifth slot can name a recipient or rate base. A reverse
            # direction or different relation cannot corroborate either.
            if words[prep].casefold() not in {"to", "per"} or arcs[prep].head not in {
                event.predicate,
                obj,
            }:
                return None
        return words[target]

    def amount(number, obj):
        # A single numeric modifier may have several tokens. Preserve the
        # whole subtree, and require it to end immediately before the noun.
        ids = [number]
        for n in ids:
            ids.extend(children[n])
        if arcs[number].pos != "NUM" or sorted(ids) != list(range(min(ids), obj)):
            return None
        raw = text[arcs[min(ids)].start : arcs[obj - 1].end]
        if any(arcs[j].dep in {"cc", "conj"} for j in ids):
            return None
        if _NUMBER.fullmatch(raw) or _SPELLED.fullmatch(raw.casefold()):
            return raw
        return None

    safe = {s for s, ids in sentences.items() if positive(ids)}
    for event in _events(arcs):
        p, a = event.predicate, event.actor
        if (
            a is None
            or not simple(a)
            or event.negated
            or arcs[p].sentence not in safe
            or arcs[p].pos != "VERB"
            or arcs[p].dep not in {"ROOT", "conj"}
            or any(
                arcs[j].dep in {"xcomp", "ccomp", "prt", "npadvmod", "advcl", "advmod"}
                or (
                    arcs[j].dep == "auxpass"
                    and any(j < o for o in event.objects if arcs[o].dep == "nsubjpass")
                )
                for j in children[p]
            )
        ):
            continue
        for number, obj in event.counts:
            if arcs[obj].pos != "NOUN" or any(
                j != number and arcs[j].dep not in {"prep", "conj", "cc", "punct"}
                for j in children[obj]
            ):
                continue
            other = partner(event, obj)
            count = amount(number, obj)
            if other is not None and count:
                yield words[a], words[p], count, words[obj], other


def corroborate(
    text: str, tokens: list[dict], roles: tuple[str, str, str, str, str]
) -> bool:
    """Require one complete, literal dependency event, including any counterpart."""
    return sum(event == tuple(roles) for event in _projections(text, tokens)) == 1
