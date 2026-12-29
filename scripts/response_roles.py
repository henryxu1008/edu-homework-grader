"""Answer-only scopes and one-to-one role locations. Never a score or entailment.

Project an enhanced dependency tree into independent local components. Missing
arguments cannot be borrowed. Only an overt predicate can be shared, and its
location and the edge which licenses that sharing must remain in the trace.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
import networkx as nx
from capture_multifact_syntax import _validate
from edu_grader.reading_assignment import assign
from edu_grader.reading_quantities import _SPELLED, _NUMBER, _FRACTION, _PART
from path_frames import _tokens
from path_graph import _terms, inside
from relation_paths import Document, Span
from triad_match import digest
from triad_question import focus

SCHEMA = "reading-response-v1"


@dataclass(frozen=True)
class Scope:
    predicate: Span
    shared_from: Span | None
    members: tuple[int, ...]
    numbers: tuple[Span, ...]
    sentence: Span
    pivot: int
    parent: int | None


def quantities(doc):
    """Cite original spans, including compound words, without evaluating the values."""
    text = doc.text.lower()
    if len(text) != len(doc.text):
        return ()
    found = []
    for pattern in (_FRACTION, _SPELLED, _NUMBER):
        for m in pattern.finditer(text):
            span = m.span()
            ids = _tokens(doc, span)
            if not ids or doc.span(ids) != span or any(inside(span, s) for s in found):
                continue
            # Do not absorb two coordinated standalone numbers as one numeral.
            if " and " in m[0] and not any(
                doc.tokens[j]["dep"] == "compound" for j in ids
            ):
                continue
            if pattern == _SPELLED and not any(
                doc.tokens[i]["pos"] == "NUM" for i in ids
            ):
                continue
            found.append(span)
    for i, t in enumerate(doc.tokens):
        if (
            t["lemma"] in _PART
            and (det := doc.one(i, "det")) is not None
            and det + 1 == i
        ):
            found.append(doc.span([det, i]))
    return tuple(sorted(set(found)))


def _scopes(doc, ids, numbers):
    if not doc.asserted(ids) or "?" in doc.literal(doc.span(ids)):
        return
    graph = nx.DiGraph()
    graph.add_nodes_from(ids)
    boundary = {}
    tokens = doc.tokens
    for i in ids:
        t = tokens[i]
        head = t["head"]
        if t["dep"] == "conj" and not any(
            inside(doc.span([i, head]), n) for n in numbers
        ):
            if ["conj:and", head] not in t["extra"]:
                return
            boundary[i] = head
        elif t["dep"] == "advcl":
            boundary[i] = head
        elif i != head:
            graph.add_edge(head, i)
    for group in nx.weakly_connected_components(graph):
        (pivot,) = (i for i in group if not graph.in_degree(i))
        event = pivot
        shared = None
        if tokens[pivot]["pos"] not in {"VERB", "AUX"}:
            # Only one enhanced conjunct hop. Its overt sibling supplies
            # the event; never copy a unit, argument, baseline or amount.
            if pivot not in boundary or tokens[pivot]["dep"] != "conj":
                continue
            peer = boundary[pivot]
            if doc.one(peer, "cc") is None:
                continue
            shared = doc.span([peer])
            while tokens[event]["pos"] not in {"VERB", "AUX"}:
                head = tokens[event]["head"]
                if head == event or (event != pivot and event in boundary):
                    break
                event = head
            if tokens[event]["pos"] not in {"VERB", "AUX"}:
                continue
        local = tuple(n for n in numbers if set(_tokens(doc, n)) <= group)
        yield Scope(
            doc.span([event]),
            shared,
            tuple(sorted(group)),
            local,
            doc.span(ids),
            pivot,
            boundary.get(pivot),
        )


def components(doc: Document):
    _validate(doc.text, doc.tokens, enhanced=True)
    numbers = quantities(doc)
    return tuple(
        scope for ids in doc.sentences.values() for scope in _scopes(doc, ids, numbers)
    )


def _mentions(doc, signatures):
    """Each occurrence needs a distinct contrastive lemma, not a common head."""
    for i, t in enumerate(doc.tokens):
        span = doc.span([i])
        terms = _terms(doc, span)
        for side, key in enumerate(signatures):
            if terms & key:
                yield side, i


def _edge(doc, scope, owner):
    # A count attached to the identifying nominal is a qualifier, not
    # independent evidence of the value requested about that nominal.
    tokens = doc.tokens
    choices = []
    for n in scope.numbers:
        ids = _tokens(doc, n)
        if not any(
            tokens[i]["dep"] == "nummod" and tokens[i]["head"] == owner for i in ids
        ):
            choices.append(n)
    if len(choices) != 1:
        return None
    n = choices[0]
    graph = nx.Graph()
    graph.add_nodes_from(scope.members)
    graph.add_edges_from(
        (i, tokens[i]["head"])
        for i in scope.members
        if tokens[i]["head"] in scope.members and i != tokens[i]["head"]
    )
    route = nx.shortest_path(graph, owner, _tokens(doc, n)[0])
    return dict(
        owner=doc.span([owner]),
        number=n,
        predicate=scope.predicate,
        shared_from=scope.shared_from,
        sentence=scope.sentence,
        route=[dict(span=doc.span([i]), dep=tokens[i]["dep"]) for i in route],
    )


def bind(doc, scopes, signatures, *, share=True):
    """Abstain on rival mentions, orphan quantities and repeated owners."""
    mentions = list(_mentions(doc, signatures))
    links = []
    for s in scopes:
        local = [(side, i) for side, i in mentions if i in s.members]
        if len(local) != 1:
            links.append(None)
            continue
        side, i = local[0]
        observation = _edge(doc, s, i)
        links.append(dict(side=side, **observation) if observation else None)
    for k, s in enumerate(scopes):
        if s.shared_from and links[k]:
            # A second number in an unrelated list cannot inherit a verb.
            if not share or not any(
                s.parent in other.members
                and not other.shared_from
                and other.predicate == s.predicate
                and links[j]
                and links[j]["side"] != links[k]["side"]
                for j, other in enumerate(scopes)
            ):
                links[k] = None
    # Never resolve a tie by selecting the right quantity from the source.
    covered = {i for s in scopes for i in s.members}
    unplaced = {doc.tokens[i]["sent"] for _, i in mentions if i not in covered}
    unplaced.update(
        doc.tokens[i]["sent"]
        for n in quantities(doc)
        for i in _tokens(doc, n)
        if i not in covered
    )
    scores = [
        [1 if link and link["side"] == i else None for link in links]
        for i in range(len(signatures))
    ]
    result = []
    for side, m in enumerate(assign(scores)):
        link = links[m.index] if m.index is not None else None
        if link:
            if (
                doc.tokens[scopes[m.index].pivot]["sent"] in unplaced
                or sum(j == side for j, _ in mentions) != 1
            ):
                link = None
            elif any(
                s.sentence == link["sentence"]
                and not other
                and (s.numbers or any(i in s.members for _, i in mentions))
                for s, other in zip(scopes, links, strict=True)
            ):
                link = None
        result.append(link)
    return result


def _role_path(doc, owner, stop):
    """A local role relative to a conjunct head; keep preposition identity."""
    (i,) = _tokens(doc, owner)
    role = []
    while i != stop:
        t = doc.tokens[i]
        if i == t["head"]:
            return None
        role.append((t["dep"], t["lemma"] if t["pos"] == "ADP" else ""))
        i = t["head"]
    return role


def _parallel(doc, scopes, links, link):
    if not link or not link["shared_from"]:
        return link
    (peer,) = _tokens(doc, link["shared_from"])
    (owner,) = _tokens(doc, link["owner"])
    sibling = next(
        (
            x
            for x in links
            if x and not x["shared_from"] and x["predicate"] == link["predicate"]
        ),
        None,
    )
    if sibling is None:
        return None
    scope = next(s for s in scopes if owner in s.members)
    role = _role_path(doc, link["owner"], scope.pivot)
    if role is None or _role_path(doc, sibling["owner"], peer) != role:
        return None
    return link


def project(question: Document, answer: Document):
    scopes = components(answer)
    pair = focus(question) or ()
    links = []
    if pair:
        left, right = (_terms(question, p) for p in pair)
        keys = (left - right, right - left)
        if all(keys):
            links = bind(answer, scopes, keys)
    return dict(
        version=SCHEMA,
        action="teacher_review",
        question_sha256=digest(question.text),
        answer_sha256=digest(answer.text),
        focus=pair,
        scopes=list(map(asdict, scopes)),
        locations=links,
        links=[_parallel(answer, scopes, links, link) for link in links],
    )
