"""Offline extension of frozen v13 role graphs, without changing the old replay."""

from __future__ import annotations

import json
from itertools import permutations

import networkx as nx
from edu_grader.reading_nli import _UNCERTAIN, _DENIAL
from relation_witness import _MODAL

from path_facts import EvidencePath, SourceFact, context, facts, _observation
from path_frames import Arg, Frame, _branch, _tokens, dependency
from path_graph import (
    Join,
    Route,
    aligned,
    build_graph,
    inside,
    owner_terms,
    _incompatible,
)
from triad_claims import _clauses


def _conjunction(doc, pivot):
    marker = doc.one(pivot, "cc")
    return marker is not None and doc.tokens[marker]["lemma"].casefold() == "and"


def complete_roles(doc):
    """Project independently asserted clauses and parallel nominal ellipses.

    Only a confirmed enhanced coordination can inherit a predicate. The two
    overt arguments must belong to that conjunct, never to its sibling.
    """
    original = [
        f
        for f in dependency(doc)
        if (f.origin != "ellipsis" or _conjunction(doc, _tokens(doc, f.predicate)[0]))
        and "?" not in doc.literal(doc.span(doc.sentences[f.line - 1]))
    ]
    yield from original
    for line, ids in doc.sentences.items():
        if not doc.asserted(ids):
            # Reuse the answer splitter, which requires explicit local heads.
            # Do not undo global modality, contrast, or clausal embedding.
            clauses = list(_clauses(doc, ids))
            raw = doc.literal(doc.span(ids)).casefold()
            if "?" in raw or any(p.search(raw) for p in (_UNCERTAIN, _DENIAL, _MODAL)):
                continue
            if (
                len(clauses) < 2
                or len(clauses) != 1 + sum(doc.tokens[i]["dep"] == "cc" for i in ids)
                or any(
                    doc.tokens[i]["dep"] in {"aux", "auxpass", "ccomp", "xcomp", "mark"}
                    for i in ids
                )
            ):
                continue
            for clause, _ in clauses:
                yield from dependency(clause)
            continue
        for frame in original:
            if frame.line != line + 1 or frame.origin != "syntax":
                continue
            (pivot,) = _tokens(doc, frame.predicate)
            if not _conjunction(doc, pivot):
                continue
            for peer in doc.find(pivot, {"conj"}):
                t = doc.tokens[peer]
                if t["pos"] in {"VERB", "AUX"} or ["conj:and", pivot] not in t["extra"]:
                    continue
                if any(
                    a.origin == "ellipsis"
                    and a.predicate == frame.predicate
                    and any(inside(doc.span([peer]), u.span) for u in a.args)
                    for a in original
                ):
                    continue
                subj = doc.one(peer, "nsubj")
                prep = doc.one(peer, "prep")
                if (
                    subj is not None
                    and doc.one(pivot, "nsubj") is not None
                    and doc.one(pivot, "dobj") is not None
                ):
                    left, right = _branch(doc, subj), _branch(doc, peer, {subj})
                    roles = "nsubj", "dobj"
                elif (
                    prep is not None
                    and doc.one(prep, "pobj") is not None
                    and any(
                        doc.tokens[p]["lemma"] == doc.tokens[prep]["lemma"]
                        for p in doc.find(pivot, {"prep"})
                    )
                ):
                    left, right = _branch(doc, peer, {prep}), _branch(doc, prep)
                    roles = "conj:and", "prep"
                else:
                    continue
                if (
                    left
                    and right
                    and left[1] <= right[0]
                    and not any(
                        doc.tokens[i]["dep"] in {"nummod", "neg"}
                        for i in _tokens(doc, left)
                    )
                ):
                    yield Frame(
                        line + 1,
                        frame.predicate,
                        (Arg(left, roles[0]), Arg(right, roles[1])),
                        "ellipsis",
                    )


def _labels(doc, span):
    # Adjectives, noun modifiers, and independent nominals can name an
    # attribute. Numerals and measurements cannot select a route.
    return {
        doc.tokens[i]["lemma"].casefold(): doc.span([i])
        for i in _tokens(doc, span)
        if doc.tokens[i]["pos"] in {"NOUN", "PROPN", "ADJ", "ADV"}
        and doc.tokens[i]["dep"] != "nummod"
    }


def _bridge(doc, left, right, lexicon, links):
    a, b = _labels(doc, left), _labels(doc, right)
    # Relations point to mentions, not whole interchangeable clusters.
    candidates = [
        e
        for e in links
        if e.label in {"refers_to", "same_as"}
        and (
            (inside(e.head, right) and inside(e.tail, left))
            or (e.label == "same_as" and inside(e.tail, right) and inside(e.head, left))
        )
    ]
    if len(candidates) == 1 and not _incompatible(doc, left, right):
        e = candidates[0]
        mentions = tuple(sorted((e.head, e.tail)))
        if all(aligned(doc, s) for s in mentions) and not any(
            other != e
            and other.label in {"same_as", "refers_to"}
            and any(
                inside(s, mentions[1]) or inside(mentions[1], s)
                for s in (other.head, other.tail)
            )
            for other in links
        ):
            return Join("model_reference", (e.label,), mentions)
    # Model suggestions and overlapping attributes may not override a
    # conflicting restriction on two mentions of the same head.
    heads = [
        {
            doc.tokens[i]["lemma"].casefold()
            for i in _tokens(doc, span)
            if doc.tokens[i]["pos"] in {"NOUN", "PROPN"}
            and doc.tokens[i]["dep"] != "compound"
        }
        for span in (left, right)
    ]
    if heads[0] & heads[1] and _incompatible(doc, left, right):
        return None
    pairs = [(x, y) for x in a for y in b if x == y or tuple(sorted((x, y))) in lexicon]
    if len(pairs) != 1:
        return None
    x, y = pairs[0]
    # A repeated head with incompatible modifiers does not prove a bridge.
    # Require the shared descriptor to have a modifier or standalone role.
    if len(a) > 1 and len(b) > 1:

        def head(span):
            (i,) = _tokens(doc, span)
            return doc.tokens[i]["dep"] in {
                "nsubj",
                "nsubjpass",
                "dobj",
                "attr",
                "pobj",
            }

        if head(a[x]) and head(b[y]):
            return None
    return Join("descriptor" if x == y else "wordnet", (x, y), (a[x], b[y]))


def _best(graph, starts, ends, numbers):
    """DAG dynamic program. Two distinct event histories suffice to abstain.

    Once histories meet at a node they have exactly the same continuations.
    Keep the best surface realization of each, never enumerate all paths.
    """
    histories = {}
    offers = {}
    for node in nx.topological_sort(graph):
        options = {}
        width = node.source[1] - node.source[0] + node.target[1] - node.target[0]
        marker = ((node.line, node.predicate),)
        if node in starts and node not in ends:
            options[marker] = ((0, -width, (node,)), ())
        for parent in graph.predecessors(node):
            edge = graph[parent][node]["evidence"]
            novel = edge.method not in {"lemma", "bridge", "coref"}
            for prefix, ((cost, size, path), joins) in histories[parent].items():
                key = prefix + marker
                rank = (cost + novel, size - width, path + (node,))
                if key not in options or rank < options[key][0]:
                    options[key] = rank, joins + (edge,)
            if len(options) > 1:
                break
        histories[node] = dict(list(options.items())[:2])
        if node in ends:
            number = numbers[node.target][0]
            for identity, (rank, joins) in histories[node].items():
                key = identity, number
                if key not in offers or rank < offers[key][0]:
                    offers[key] = rank, Route(rank[2], joins, number)
            if len(offers) > 1:
                return None
    return next(iter(offers.values()))[1] if offers else None


def _offers(doc, owners, frames, clusters, lexicon, links):
    sig = owner_terms(doc, owners)
    graph, roots, participants, numbers = build_graph(doc, frames, clusters, sig)
    # Propose bridges only between grounded roles in different events.
    for u, v in permutations(graph, 2):
        if u.line >= v.line or numbers[u.target] or graph.has_edge(u, v):
            continue
        edge = _bridge(doc, u.target, v.source, lexicon, links)
        if edge:
            graph.add_edge(u, v, evidence=edge)
    results = []
    for slot in (0, 1):
        allowed = {s for s in graph if not participants[s] & sig[1 - slot]}
        subgraph = graph.subgraph(allowed)
        ends = {s for s in allowed if len(numbers[s.target]) == 1}
        route = _best(subgraph, roots[slot] & allowed, ends, numbers)
        if not route:
            return None
        results.append(route)
    return results


def _parallel(doc, a, b):
    """Two different initial participants must independently reach two terminals.

    A new descriptive bridge requires parallel, distinguishable event arguments.
    It remains a relation hypothesis, never a proof of entity identity.
    """
    if len(a.steps) != len(b.steps) or a.number == b.number:
        return False
    for x, y in zip(a.steps, b.steps, strict=True):
        if any(
            inside(u, v) or inside(v, u)
            for u, v in ((x.source, y.source), (x.target, y.target))
        ):
            return False
    for i, (x, y) in enumerate(zip(a.joins, b.joins, strict=True)):
        if {x.method, y.method} <= {"lemma", "bridge", "coref"}:
            continue
        if (
            "model_reference" not in {x.method, y.method}
            and set(x.terms) & set(y.terms)
        ) or set(x.mentions) & set(y.mentions):
            return False
        # Punctuation alone cannot license two different event types.
        u, v = a.steps[i], b.steps[i]
        if doc.literal(u.predicate).casefold() != doc.literal(v.predicate).casefold():
            return False
        for left, right in (
            (u.target, v.target),
            (a.steps[i + 1].source, b.steps[i + 1].source),
        ):
            la, lb = set(_labels(doc, left)), set(_labels(doc, right))
            if not la - lb or not lb - la:
                return False
    return True


def extend(question, doc, owners, frames, clusters, lexicon, links):
    rows = facts(question, doc, owners, frames, clusters)
    if all(r["path"] for r in rows) or any(
        r["retrieval"] not in {"retrieved", "missing"} for r in rows
    ):
        return rows
    pair = _offers(doc, owners, frames, clusters, lexicon, links)
    if not pair or not _parallel(doc, *pair):
        return rows
    if any(
        row["path"] and tuple(row["path"]["observation"]["anchor"]) != r.number
        for row, r in zip(rows, pair, strict=True)
    ):
        return rows
    for row, route in zip(rows, pair, strict=True):
        if row["path"]:
            continue
        path = EvidencePath(
            steps=route.steps,
            joins=route.joins,
            context=context(doc, route, clusters),
            observation=_observation(doc, route),
        )
        row.update(path=path.model_dump(mode="json"), retrieval="retrieved")
        SourceFact.model_validate_json(json.dumps(row))
    return rows
