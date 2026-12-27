"""Offline citation paths for a single owner and a literal quantity anchor.

Only noun identities in the supplied citations may connect clauses. A path is
necessary evidence for attribution, never a verdict on the answer or its value.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .reading import _NEGATION

_NOUN = {"NOUN", "PROPN"}
_MODIFIER = {"compound", "amod", "flat", "name"}
_SUBJECT = {"nsubj", "nsubjpass", "nsubj:pass"}


def _name(value: str) -> str:
    return " ".join(value.casefold().split()).removeprefix("the ")


@dataclass
class _Clause:
    line: int
    text: str
    tokens: list[dict]
    span: range

    def children(self, head, deps):
        return [
            i for i in self.span if self.tokens[i]["head"] == head and self.tokens[i]["dep"] in deps
        ]

    def phrase(self, head, *, literal=False):
        words = []
        for i in sorted([head, *self.children(head, _MODIFIER)]):
            t = self.tokens[i]
            if t["lemma"].casefold() == "only":
                continue
            word = self.text[t["start"] : t["end"]] if literal else t["lemma"]
            words.append(word.casefold())
        return " ".join(words)

    def nouns(self):
        return [
            i
            for i in self.span
            if self.tokens[i]["pos"] in _NOUN and self.tokens[i]["dep"] not in _MODIFIER
        ]

    def names(self):
        return {self.phrase(i, literal=literal) for i in self.nouns() for literal in (True, False)}

    def identity(self, head: int) -> str:
        # A restrictive clause is part of the identity. Shared generic heads
        # cannot connect a different assignment or location.
        modifiers = self.children(head, {"acl", "relcl"})
        if self.children(head, {"poss", "prep", "nummod"}):
            return ""
        if not modifiers:
            return self.phrase(head)
        if len(modifiers) != 1 or not any(
            self.tokens[i]["lemma"].casefold() == "only"
            for i in self.children(head, {"amod", "advmod"})
        ):
            return ""
        places = [
            i
            for prep in self.children(modifiers[0], {"prep"})
            for i in self.children(prep, {"pobj"})
            if self.tokens[i]["pos"] in _NOUN
        ]
        return f"{self.phrase(places[0])} {self.phrase(head)}" if len(places) == 1 else ""

    def definitions(self):
        for i in self.nouns():
            t = self.tokens[i]
            h = t["head"]
            if h not in self.span or self.children(h, {"conj"}):
                continue
            if t["dep"] == "appos" and self.tokens[h]["pos"] in _NOUN:
                yield self.phrase(h), self.identity(i)
            elif t["dep"] == "attr" and self.tokens[h]["lemma"].casefold() == "be":
                subjects = self.children(h, _SUBJECT)
                definite = any(
                    self.tokens[d]["lemma"].casefold() == "the" for d in self.children(i, {"det"})
                )
                if (
                    len(subjects) == 1
                    and not self.children(subjects[0], {"conj"})
                    and (definite or t["pos"] == "PROPN")
                ):
                    yield self.phrase(subjects[0]), self.identity(i)

    def labels(self):
        # Retain differentiating modifiers. A measured noun and its number
        # cannot establish the identity of the actor or its container.
        for i in self.nouns():
            if self.children(i, {"nummod", "poss", "acl", "relcl", "prep"}):
                continue
            # Keep complements in a restrictive clause attached to its head.
            # The same place can describe unrelated roles or activities.
            prep = self.tokens[i]["head"]
            verb = self.tokens[prep]["head"]
            relation = (
                self.tokens[prep]["lemma"].casefold() if self.tokens[i]["dep"] == "pobj" else ""
            )
            if self.tokens[i]["dep"] == "pobj" and self.tokens[verb]["dep"] in {"acl", "relcl"}:
                head = self.tokens[verb]["head"]
                if all(j in self.span for j in (prep, verb, head)):
                    yield (
                        (
                            self.phrase(head),
                            self.tokens[verb]["lemma"].casefold(),
                            self.phrase(i),
                        ),
                        relation,
                    )
            else:
                yield self.phrase(i), relation


def _clauses(citations, syntax):
    for line, text in enumerate(citations):
        tokens = syntax[text]
        start = 0
        for i, t in enumerate(tokens):
            # Keep coordinated subjects together when a single predicate
            # follows both. Otherwise split even an elliptical second event.
            if t["dep"] in {"cc", "mark"} and any(
                w["pos"] in {"VERB", "AUX"} for w in tokens[start:i]
            ):
                yield _Clause(line, text, tokens, range(start, i))
                start = i + 1
        if start < len(tokens):
            yield _Clause(line, text, tokens, range(start, len(tokens)))


def _positive(c: _Clause) -> bool:
    raw = c.text[c.tokens[c.span.start]["start"] : c.tokens[c.span.stop - 1]["end"]]
    if sum(c.tokens[i]["dep"] in _SUBJECT for i in c.span) > 1:
        return False
    return not _NEGATION.search(raw.casefold()) and all(
        c.tokens[i]["dep"] != "neg"
        and not (c.tokens[i]["dep"] in _SUBJECT and c.children(i, {"conj"}))
        for i in c.span
    )


def aliases(
    owner: str,
    citations: tuple[str, ...],
    syntax: dict[str, list[dict]],
    *,
    rivals: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """Only explicit, unique nominal definitions can rename an owner."""
    if not owner.strip() or not _single_sentences(citations, syntax):
        return ()
    names = defaultdict(set)
    for c in _clauses(citations, syntax):
        if _positive(c):
            for person, role in c.definitions():
                if person and role and person != role:
                    names[role].add(person)
    key = _name(owner)
    others = {_name(r) for r in rivals} - {key}
    return tuple(
        sorted(role for role, people in names.items() if people == {key} and role not in others)
    )


def _has_anchor(c: _Clause, reference: str) -> bool:
    # Literal spans keep decimals, signs and units intact.
    starts = {c.tokens[i]["start"] for i in c.span}
    ends = {c.tokens[i]["end"] for i in c.span}
    return any(
        start + len(reference) in ends
        and c.text[start : start + len(reference)].casefold() == reference.casefold()
        for start in starts
    )


def _single_sentences(citations, syntax):
    return all(len({t["sent"] for t in syntax.get(text, ())}) == 1 for text in citations)


def _contrast_edges(graph, clauses, targets):
    """Recover distinguishing modifiers only with an explicit parallel contrast."""
    lines = defaultdict(list)
    occurrences = defaultdict(list)
    for i in graph:
        c = clauses[i]
        lines[c.line].append(i)
        for j in c.span:
            t = c.tokens[j]
            if t["pos"] in _NOUN | {"ADJ"}:
                occurrences[t["lemma"].casefold()].append((i, j))

    for pair in lines.values():
        if len(pair) != 2:
            continue
        # Only a unique modifier on the same head in each clause establishes
        # a contrast. The bare head cannot distinguish the two candidates.
        qualified = defaultdict(list)
        for i in pair:
            c = clauses[i]
            for j in c.nouns():
                mods = c.children(j, _MODIFIER)
                if len(mods) == 1 and not c.children(j, {"nummod"}):
                    head = c.tokens[j]["lemma"].casefold()
                    qualified[head].append((i, c.tokens[mods[0]]["lemma"].casefold()))
        for terms in qualified.values():
            if len(terms) != 2 or terms[0][0] == terms[1][0] or terms[0][1] == terms[1][1]:
                continue
            links = []
            for i, word in terms:
                matches = [(k, j) for k, j in occurrences[word] if k not in pair]
                if len(occurrences[word]) != 2 or len(matches) != 1:
                    continue
                ((k, j),) = matches
                c = clauses[k]
                t = c.tokens[j]
                if (
                    k in targets
                    and t["dep"] in _SUBJECT
                    and c.phrase(j) == word
                    and any(
                        c.tokens[d]["lemma"].casefold() == "the" for d in c.children(j, {"det"})
                    )
                ):
                    # A raised modifier functions as the independent subject.
                    graph.add_edge(i, k)
                # Distinguishing colours alone cannot join unrelated objects.
                # Each side must independently qualify a compatible noun.
                if t["dep"] not in _MODIFIER or t["head"] not in c.span:
                    continue
                shared = c.tokens[t["head"]]
                if shared["pos"] in _NOUN and shared["lemma"].casefold() in {
                    clauses[i].tokens[n]["lemma"].casefold() for n in clauses[i].nouns()
                }:
                    links.append((i, k))
            if len(links) != 2:
                continue
            (_, x), (_, y) = links
            if x != y and clauses[x].line == clauses[y].line:
                graph.add_edges_from(links)


def grounded(
    owner: str,
    reference: str,
    citations: tuple[str, ...],
    syntax: dict[str, list[dict]],
    *,
    rivals: tuple[str, ...] = (),
) -> tuple[int, ...]:
    """Return only an unambiguous owner-to-anchor chain of zero-based citation indices."""
    import networkx as nx

    key = _name(owner)
    if (
        not key
        or not reference.strip()
        or not citations
        or not _single_sentences(citations, syntax)
    ):
        return ()
    competitors = {_name(r) for r in rivals} - {key}
    clauses = list(_clauses(citations, syntax))
    starts, targets, others = set(), set(), set()
    labels = defaultdict(list)
    graph = nx.Graph()
    for i, c in enumerate(clauses):
        if not _positive(c):
            continue
        graph.add_node(i)
        names = c.names()
        if key in names:
            starts.add(i)
        if competitors & names:
            others.add(i)
        if _has_anchor(c, reference):
            targets.add(i)
        for label, relation in c.labels():
            labels[label].append((i, relation))
    # A bridge must distinguish exactly two scopes on separate lines.
    # Sharing a reference object does not imply the same spatial or temporal
    # relation. Preserve explicit prepositions on both sides of the bridge.
    for occurrences in labels.values():
        if len(occurrences) == 2:
            (a, left), (b, right) = occurrences
            if clauses[a].line != clauses[b].line and not (left and right and left != right):
                graph.add_edge(a, b)
    if len(targets) != 1:
        return ()
    _contrast_edges(graph, clauses, targets)
    finish = targets.pop()
    component = nx.node_connected_component(graph, finish)
    candidates = component & starts
    if not candidates or component & others:
        return ()
    if finish in candidates:
        return (clauses[finish].line,)
    if len(candidates) != 1 or not nx.is_tree(graph.subgraph(component)):
        return ()
    path = nx.shortest_path(graph, candidates.pop(), finish)
    lines = tuple(clauses[i].line for i in path)
    return lines if len(set(lines)) == len(lines) else ()
