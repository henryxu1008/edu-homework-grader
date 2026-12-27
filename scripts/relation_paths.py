"""Directed, line-cited role paths over frozen spaCy and VerbNet observations.

Only entity mentions with identical restrictive modifiers can join across
events. A unique incoming reason is required at every hop, even when the
competing actor or destination occurs outside the requested citations.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import networkx as nx

from edu_grader.reading import _NEGATION
from edu_grader.reading_nli import _DENIAL, _UNCERTAIN
from event_evidence import locate
from relation_witness import _MODAL

Span = tuple[int, int]
GOALS = {"to", "into", "onto", "at"}
LOCATIONS = {"in", "on", "at"}


@dataclass(frozen=True)
class Edge:
    line: int
    role: str
    predicate: str
    classes: tuple[str, ...]
    # Character coordinates in the original document, excluding punctuation.
    source: Span
    verb: Span
    target: Span
    sentence: Span


@dataclass(frozen=True)
class Reading:
    path: tuple[Edge, ...]
    item: str
    determiner: str
    owner: str


class Document:
    def __init__(self, text, tokens, frames):
        self.text, self.tokens, self.frames = text, tokens, frames
        self.children = defaultdict(list)
        self.sentences = defaultdict(list)
        for i, t in enumerate(tokens):
            if t["head"] != i:
                self.children[t["head"]].append(i)
            self.sentences[t["sent"]].append(i)

    def span(self, ids):
        return self.tokens[min(ids)]["start"], self.tokens[max(ids)]["end"]

    def literal(self, span):
        return self.text[slice(*span)]

    def find(self, head, deps):
        return [i for i in self.children[head] if self.tokens[i]["dep"] in deps]

    def one(self, head, dep):
        matches = self.find(head, {dep})
        return matches[0] if len(matches) == 1 else None

    def mention(self, i):
        if i is None or self.tokens[i]["pos"] not in ("NOUN", "PROPN"):
            return None
        if self.find(i, {"conj", "cc", "poss", "relcl", "acl", "appos", "neg"}):
            return None
        # Use the original surface: lemmatizing comparatives or dropping a
        # modifier can collapse physically different sites to a single node.
        words = [i, *self.find(i, {"amod", "compound", "nummod", "flat"})]
        return self.span(words)

    def prep(self, head, markers, dep="prep"):
        options = [
            p for p in self.find(head, {dep}) if self.tokens[p]["lemma"] in markers
        ]
        if len(options) != 1 or self.find(options[0], {"conj", "cc"}):
            return None
        return self.one(options[0], "pobj")

    def asserted(self, ids):
        text = self.literal(self.span(ids)).casefold()
        return not (
            any(p.search(text) for p in (_NEGATION, _UNCERTAIN, _DENIAL, _MODAL))
            or any(
                self.tokens[i]["dep"] in {"neg", "ccomp", "xcomp", "relcl"} for i in ids
            )
        )

    def edges(self, line, ids, *, lexical=True):
        sentence = self.span(ids)
        for v in ids:
            t = self.tokens[v]
            if t["pos"] != "VERB" or t["dep"] not in ("ROOT", "conj", "advcl"):
                continue
            roles = self.frames.get(t["lemma"], {})
            if not roles:
                continue

            def edge(role, a, b):
                if a and b and role in roles:
                    yield Edge(
                        line,
                        role,
                        t["lemma"],
                        tuple(roles[role]),
                        a,
                        self.span([v]),
                        b,
                        sentence,
                    )

            subject = self.one(v, "nsubj")
            obj = self.one(v, "dobj")
            passive = self.one(v, "nsubjpass")
            actor = self.mention(subject)
            theme = self.mention(obj)
            dest = self.mention(self.prep(v, GOALS))
            if passive is not None:
                agent = self.mention(self.prep(v, {"by"}, "agent"))
                patient = self.mention(passive)
                yield from edge("agent_theme", agent, patient)
                yield from edge("agent_theme_goal", patient, dest)
                continue
            if subject is None or not actor:
                continue
            if obj is not None:
                number = self.one(obj, "nummod")
                if number is not None:
                    amount = self.span([number, obj])
                    location = self.mention(self.prep(subject, LOCATIONS))
                    if not self.find(obj, {"cc", "conj", "prep"}):
                        if len(self.find(subject, {"prep"})) == 1:
                            yield from edge("measurement", location, amount)
                        elif not self.find(subject, {"prep"}):
                            yield from edge("contents", actor, amount)
                    continue
                yield from edge("agent_theme", actor, theme)
                yield from edge("agent_theme_goal", theme, dest)
                yield from edge("theme_direct_goal", actor, theme)
            else:
                yield from edge("theme_goal", actor, dest)
                if lexical and self.prep(v, {"into", "onto"}) is not None:
                    yield from edge("directed_location", actor, dest)
                # Ellipsis is licensed only by an overt parallel predicate
                # and a coordinated nominal with its own destination.
                if dest:
                    for peer in self.find(v, {"conj"}):
                        if ["conj:and", v] in self.tokens[peer]["extra"]:
                            yield from edge(
                                "theme_goal",
                                self.mention(peer),
                                self.mention(self.prep(peer, GOALS)),
                            )

    def reading(self, path):
        end = path[-1]
        verb = next(i for i, t in enumerate(self.tokens) if t["start"] == end.verb[0])
        subject = self.one(verb, "nsubj")
        item = self.literal(self.mention(subject))
        det = self.one(subject, "det")
        return Reading(
            tuple(path),
            item.casefold(),
            self.tokens[det]["lemma"] if det is not None else "",
            self.literal(path[0].source).casefold(),
        )

    def answer(self, owner, quote, citation):
        """Bind the value, predicate and owner to one fully cited clause."""
        # A second statement about the same participant could contradict
        # this one. Never resolve competing assertions by the chosen quote.
        if not locate(self.text.casefold(), owner.casefold()):
            return None
        q, c = locate(self.text, quote), locate(self.text, citation)
        if not q or not c or not c[0] <= q[0] < q[1] <= c[1]:
            return None
        candidates = []
        for line, ids in self.sentences.items():
            if not self.asserted(ids):
                return None
            for v in ids:
                t = self.tokens[v]
                classes = self.frames.get(t["lemma"], {}).get("measurement")
                if t["dep"] not in ("ROOT", "conj") or not classes:
                    continue
                subject, obj = self.one(v, "nsubj"), self.one(v, "dobj")
                num = self.one(obj, "nummod")
                actor = self.mention(self.prep(subject, {"for"}))
                if (
                    not actor
                    or not self.mention(subject)
                    or num is None
                    or len(self.find(subject, {"prep"})) != 1
                    or self.find(obj, {"conj", "cc", "prep"})
                    or self.literal(actor).casefold() != owner.casefold()
                ):
                    continue
                amount = self.span([num, obj])
                # A cropped quote must not drop operators or other modifiers.
                peers = self.find(v, {"conj"})
                independent = peers and all(
                    self.one(p, "nsubj") is not None for p in peers
                )
                branch, stack = [], [v]
                while stack:
                    head = stack.pop()
                    branch.append(head)
                    for child in self.children[head]:
                        dep = self.tokens[child]["dep"]
                        if dep == "punct":
                            continue
                        if head == v and dep in {"conj", "cc"} and independent:
                            continue
                        stack.append(child)
                if q[0] <= amount[0] and amount[1] <= q[1] and self.span(branch) == c:
                    candidates.append(
                        Edge(
                            line,
                            "answer",
                            t["lemma"],
                            tuple(classes),
                            actor,
                            self.span([v]),
                            amount,
                            c,
                        )
                    )
        return self.reading(candidates) if len(candidates) == 1 else None


def link(docs, owner, anchor, *, lexical=True):
    """Return a unique ownership proof, following only licensed argument flow."""
    graph = nx.MultiDiGraph()
    matches = [(doc, span) for doc in docs if (span := locate(doc.text, anchor))]
    if len(matches) != 1 or sum(doc.text.count(anchor) for doc in docs) != 1:
        return None
    target_doc, (start, end) = matches[0]
    terminals = []
    line = 0
    for doc in docs:
        for ids in doc.sentences.values():
            if not doc.asserted(ids):
                # Never let removal of a qualified claim hide a competitor.
                return None
            # A dropped argument must never make the remaining path unique.
            # Coordinated full clauses have separate roles. Unsplit noun
            # groups and possessive references still need entity resolution.
            if any(
                doc.tokens[i]["dep"] == "poss"
                or (
                    doc.tokens[i]["dep"] == "conj"
                    and doc.tokens[i]["pos"] in {"NOUN", "PROPN"}
                    and doc.tokens[doc.tokens[i]["head"]]["pos"] != "VERB"
                )
                for i in ids
            ):
                return None
            for e in doc.edges(line, ids, lexical=lexical):
                a, b = (doc.literal(s).casefold() for s in (e.source, e.target))
                if e.role == "agent_theme":
                    graph.add_edge(("actor", a), ("theme", b), proof=e)
                elif e.role in {"measurement", "contents"}:
                    graph.add_edge(("goal", a), ("value", b), proof=e)
                    if (
                        doc is target_doc
                        and start <= e.target[0]
                        and e.target[1] <= end
                    ):
                        terminals.append((("goal", a), e))
                else:
                    graph.add_edge(("theme", a), ("goal", b), proof=e)
            line += 1
    if len(terminals) != 1:
        return None
    node, last = terminals[0]
    backward = [last]
    while node[0] != "actor":
        if node not in graph or graph.in_degree(node) != 1:
            return None
        if node[0] == "goal" and graph.out_degree(node) != 1:
            return None
        if node[0] == "theme":
            # An initial placement can precede a later destination. Two
            # competing paths from the same argument slot cannot be resolved.
            for _, goal, data in graph.out_edges(node, data=True):
                step = data["proof"]
                if step != backward[-1] and (
                    step.role != "agent_theme_goal" or graph.out_degree(goal) > 0
                ):
                    return None
        node, _, data = next(iter(graph.in_edges(node, data=True)))
        backward.append(data["proof"])
    if node[1] != owner.casefold():
        return None
    path = tuple(reversed(backward))
    final = target_doc.reading((last,))
    return Reading(path, final.item, final.determiner, node[1])
