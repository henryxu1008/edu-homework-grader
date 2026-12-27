"""Owner-to-quantity candidate retrieval, never a grading decision."""

from __future__ import annotations

from dataclasses import dataclass
from collections import Counter, defaultdict
from itertools import permutations
import re

import networkx as nx

from edu_grader.reading_quantities import _DENOMINATORS, _PART
from path_frames import Arg, Frame, _BOUNDARY, _tokens
from relation_paths import Document, Span


@dataclass(frozen=True, order=True)
class Step:
    line: int
    predicate: Span
    source: Span
    target: Span
    incoming: str
    outgoing: str
    origin: str
    remaining: tuple[Arg, ...]
    discarded: int


@dataclass(frozen=True)
class Join:
    method: str
    terms: tuple[str, ...] = ()
    mentions: tuple[Span, ...] = ()


@dataclass(frozen=True)
class Route:
    steps: tuple[Step, ...]
    joins: tuple[Join, ...]
    number: Span


def inside(inner, outer):
    return outer[0] <= inner[0] < inner[1] <= outer[1]


def _terms(doc, span):
    return _lemmas(doc, _tokens(doc, span))


def _lemmas(doc, indices):
    return frozenset(
        t["lemma"].casefold()
        for t in (doc.tokens[i] for i in indices)
        if t["pos"] in {"NOUN", "PROPN", "ADJ", "ADV"} and t["dep"] != "neg"
    )


def _numbers(doc, indices):
    # Only select quantities by grammatical position, never by their value.
    positions = []
    for i in indices:
        t = doc.tokens[i]
        # A standalone numeral can be a nominal substitute. Fractions with
        # an article lack a numeric modifier. Count each fraction once.
        if t["dep"] == "nummod" or (
            t["lemma"] in (*_DENOMINATORS, *_PART)
            and t["pos"] == "NOUN"
            and doc.one(i, "det") is not None
            and not doc.find(i, {"nummod"})
        ):
            positions.append(doc.span([i]))
    return tuple(positions)


def aligned(doc, span):
    if len(span) != 2 or not 0 <= span[0] < span[1] <= len(doc.text):
        return False
    indices = _tokens(doc, span)
    return bool(
        indices
        and doc.span(indices) == tuple(span)
        and doc.tokens[indices[0]]["sent"] == doc.tokens[indices[-1]]["sent"]
    )


def independent_clusters(doc, clusters):
    occurrences = Counter(tuple(span) for group in clusters for span in group)
    for group in clusters:
        if group and all(
            occurrences[tuple(span)] == 1 and aligned(doc, span) for span in group
        ):
            yield group


def _cluster_links(doc, clusters):
    # Entire clusters, including nominal mentions, are hypotheses. Never
    # transitively rewrite entities through a many-way cluster.
    links = []
    for group in independent_clusters(doc, clusters):
        if len(group) != 2:
            continue
        a, b = sorted(tuple(pair) for pair in group)
        if a[1] > b[0]:
            continue
        ia, ib = (_tokens(doc, span) for span in (a, b))
        if doc.tokens[ia[-1]]["sent"] >= doc.tokens[ib[0]]["sent"]:
            continue
        if not any(doc.tokens[i]["pos"] in {"NOUN", "PROPN"} for i in ia):
            continue
        links.append((a, b))
    return links


def _roles(frames: list[Frame]):
    # Within an event, retain traversal direction and both argument names.
    # A role pair alone does not imply ownership.
    for frame in frames:
        for u, v in permutations(frame.args, 2):
            if u.span[0] < v.span[1] and v.span[0] < u.span[1]:
                continue
            yield Step(
                frame.line,
                frame.predicate,
                u.span,
                v.span,
                u.role,
                v.role,
                frame.origin,
                tuple(a for a in frame.args if a not in (u, v)),
                frame.discarded,
            )


def _join(left, right, terms, clusters, shared):
    overlap = (terms[left] & terms[right]) - shared
    if overlap:
        return Join(
            "lemma" if terms[left] == terms[right] else "bridge", tuple(sorted(overlap))
        )
    links = [(a, b) for a, b in clusters if inside(a, left) and inside(b, right)]
    if len(links) == 1:
        return Join("coref", mentions=links[0])
    return None


def scoped_measurement(step, subject):
    """A temporal or spatial scope is distinct from the measured participant.

    Preserve all three arguments. Require a separate PropBank theme bound to
    the grammatical subject. Never infer a missing participant, traverse an
    agent, or transfer this argument structure to a different predicate.
    """
    if (
        step.discarded
        or step.origin != "propbank"
        or step.incoming not in {"ARG-M-LOC", "ARG-M-TMP"}
    ):
        return False
    rest = step.remaining
    if (
        not re.fullmatch(r"ARG-\d+", step.outgoing)
        or step.outgoing in {"ARG-0", "ARG-1"}
        or any(a.role in {"ARG-0", step.outgoing, step.incoming} for a in rest)
    ):
        return False
    themes = [a.span for a in rest if a.role == "ARG-1"]
    return (
        len(themes) == 1
        and inside(subject, themes[0])
        and all(
            s[1] <= themes[0][0] or themes[0][1] <= s[0]
            for s in (step.source, step.target)
        )
    )


def _scope(doc, pivot):
    """Include predicate dependents omitted from generated argument lists."""
    remaining = [pivot]
    seen = set()
    while remaining:
        i = remaining.pop()
        if i in seen:
            continue
        seen.add(i)
        for j in doc.children[i]:
            token = doc.tokens[j]
            if token["dep"] not in _BOUNDARY or (
                token["dep"] == "conj"
                and token["pos"] not in {"VERB", "AUX"}
                and ["conj:and", pivot] not in token["extra"]
            ):
                remaining.append(j)
    return _lemmas(doc, seen), _numbers(doc, seen)


def build_graph(doc, frames, clusters, signatures):
    roles = list(_roles(frames))
    terms = {span: _terms(doc, span) for s in roles for span in (s.source, s.target)}
    quantities = {span: _numbers(doc, _tokens(doc, span)) for span in terms}
    measured = {s.predicate for s in roles if quantities[s.target]}
    roots = [set(), set()]
    graph = nx.DiGraph()
    participants = {}
    scopes = {}
    for step in roles:
        if quantities[step.source] or (
            step.predicate in measured and not quantities[step.target]
        ):
            continue
        # A traversal through an adjunct may omit the explicit actor, even
        # when a partial SRL frame never mentions the competing subject.
        terms_here = terms[step.source] | terms[step.target]
        if step.origin != "ellipsis":
            (pivot,) = _tokens(doc, step.predicate)
            if pivot not in scopes:
                scopes[pivot] = _scope(doc, pivot)
            related, anchors = scopes[pivot]
            terms_here |= related
            if quantities[step.target] and any(
                not inside(n, step.target) for n in anchors
            ):
                continue
            subjects = doc.find(pivot, {"nsubj", "nsubjpass"})
            # Do not traverse backwards to an active subject. A measured
            # event must also retain its subject, even outside both slots.
            if any(
                (
                    inside(doc.span([i]), step.target)
                    and doc.tokens[i]["dep"] == "nsubj"
                    and not quantities[step.target]
                )
                or (
                    quantities[step.target]
                    and not scoped_measurement(step, doc.span([i]))
                    and not any(
                        inside(doc.span([i]), span)
                        for span in (step.source, step.target)
                    )
                )
                for i in subjects
            ):
                continue
        participants[step] = terms_here
        graph.add_node(step)
        for slot in (0, 1):
            if terms[step.source] & signatures[slot] and not (
                participants[step] & signatures[1 - slot]
            ):
                roots[slot].add(step)
    links = _cluster_links(doc, clusters)
    # A head repeated within a sentence cannot by itself disambiguate
    # sibling participants (or distinguish two parallel event objects).
    repeated = {}
    for line, ids in doc.sentences.items():
        words = [doc.tokens[i]["lemma"].casefold() for i in ids]
        repeated[line + 1] = {
            word for word, count in Counter(words).items() if count > 1
        }
    for prior, later in permutations(graph.nodes, 2):
        if prior.line >= later.line or quantities[prior.target]:
            continue
        if _incompatible(doc, prior.target, later.source):
            continue
        evidence = _join(
            prior.target,
            later.source,
            terms,
            links,
            repeated[prior.line] | repeated[later.line],
        )
        if evidence:
            graph.add_edge(prior, later, evidence=evidence)
    return graph, roots, participants, quantities


def _route(doc, frames, clusters, signatures):
    graph, roots, participants, quantities = build_graph(
        doc, frames, clusters, signatures
    )
    # Edges strictly advance the sentence index. Set semantics avoid counting
    # two parses of one predicate as independent paths.
    paths = {}
    for step in nx.topological_sort(graph):
        parents = [(p, graph[p][step]["evidence"]) for p in graph.predecessors(step)]
        options = {
            (slot, (step,), ()) for slot, starts in enumerate(roots) if step in starts
        }
        for parent, evidence in parents:
            for slot, route, joins in paths[parent]:
                if participants[step] & signatures[1 - slot]:
                    continue
                options.add((slot, route + (step,), joins + (evidence,)))
        if len(options) > 256:
            return {}, "overflow"
        paths[step] = options
    offers = {}
    for end, candidates in paths.items():
        if len(quantities[end.target]) != 1:
            continue
        number = quantities[end.target][0]
        for slot, route, joins in candidates:
            if not joins:
                continue
            witness = Route(route, joins, number)
            identity = tuple((s.line, s.predicate) for s in route)
            # Favour literal joins, then more complete grounded spans. Both
            # operands must still have exactly one distinct destination.
            priority = (
                sum(j.method != "lemma" for j in joins),
                len(route),
                -sum(
                    s.target[1] - s.target[0] + s.source[1] - s.source[0] for s in route
                ),
            )
            key = (slot, number, identity)
            if key not in offers or (priority, route) < (
                offers[key][0],
                offers[key][1].steps,
            ):
                offers[key] = (priority, witness)
    return offers, "ok"


def _incompatible(doc, left, right):
    # Compare every restrictive modifier, including those omitted by a
    # cropped SRL span. An adjective alone cannot unify two different nouns.
    def modifiers(span):
        result = defaultdict(set)
        for i in _tokens(doc, span):
            t = doc.tokens[i]
            if t["pos"] in {"NOUN", "PROPN"}:
                result[t["lemma"].casefold()].update(
                    doc.tokens[j]["lemma"].casefold()
                    for j in doc.find(i, {"amod", "compound"})
                )
        heads = {
            doc.tokens[i]["lemma"].casefold()
            for i in _tokens(doc, span)
            if doc.tokens[i]["pos"] in {"NOUN", "PROPN"}
            and doc.tokens[i]["dep"] != "compound"
        }
        return result, heads

    (a, ha), (b, hb) = modifiers(left), modifiers(right)
    common = a.keys() & b.keys()
    return bool(a and b and not common.intersection(ha | hb)) or any(
        a[h] and b[h] and a[h] != b[h] for h in common
    )


def owner_terms(doc, owners):
    words = [set(re.findall(r"\w+", s.casefold())) for s in owners]
    for group in words:
        group.update(
            {
                t["lemma"].casefold()
                for i, t in enumerate(doc.tokens)
                if doc.literal(doc.span([i])).casefold() in group
            }
        )
    return (words[0] - words[1], words[1] - words[0])


def propose(doc: Document, owners, frames, clusters):
    """No labels, reference amounts, answers or citations are available here."""
    signatures = owner_terms(doc, owners)
    offers, status = _route(doc, frames, clusters, signatures)
    for slot in (0, 1):
        choices = [(key, value) for key, value in offers.items() if key[0] == slot]
        if not choices:
            yield None, "missing" if status == "ok" else status
            continue
        if len({k[1] for k, v in choices}) != 1:
            yield None, "multiple_values"
            continue
        number = choices[0][0][1]
        if any(k[1] == number and k[0] != slot for k in offers):
            yield None, "competing_owner"
            continue
        if len(choices) > 1:
            yield None, "multiple_paths"
            continue
        yield choices[0][1][1], "retrieved"
