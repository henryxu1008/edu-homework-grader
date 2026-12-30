"""Question-only scopes. A potential contrast never licenses a numerical proof."""

from __future__ import annotations

from dataclasses import dataclass
import networkx as nx

from capture_multifact_syntax import _validate
from kernel_graph import Frame, _query, timed
from kernel_views import _augment, _typed, factor
from operand_evidence import _operator
from path_frames import _tokens
from relation_paths import Document
from triad_question import focus

SCHEMA = "reading-scopes-v1"


@dataclass(frozen=True)
class Variable:
    focus: int | None
    predicate: int | None
    baseline: int | None
    denominator: int | None
    scope: tuple[int, ...]
    governor: int
    focus_span: tuple[int, int] | None
    role: str | None
    marker: int | None
    frame: Frame | None


@dataclass(frozen=True)
class Plan:
    kind: str
    slots: tuple[Variable, ...]
    licensed: bool


def _only(values):
    unique = set(values)
    return next(iter(unique)) if len(unique) == 1 else None


def _head(doc, span):
    if not span:
        return None
    ids = set(_tokens(doc, span))
    return _only(
        i for i in ids if doc.tokens[i]["head"] not in ids or doc.tokens[i]["head"] == i
    )


def _tree(doc):
    g = nx.DiGraph()
    g.add_nodes_from(range(len(doc.tokens)))
    g.add_edges_from((t["head"], i) for i, t in enumerate(doc.tokens) if i != t["head"])
    return g


def _view(doc, scope, root, rewire=None):
    """Mask outside tokens without changing global character coordinates."""
    ids = sorted(scope)
    index = {i: j for j, i in enumerate(ids)}
    chars = [" "] * len(doc.text)
    tokens = []
    for i in ids:
        t = doc.tokens[i]
        if i == root:
            head, dep = i, "ROOT"
        elif i in (rewire or {}):
            head, dep = rewire[i]
        else:
            head, dep = t["head"], t["dep"]
        if head not in scope:
            return None
        chars[t["start"] : t["end"]] = doc.text[t["start"] : t["end"]]
        tokens.append(dict(t, extra=[], sent=0, head=index[head], dep=dep))
    text = "".join(chars)
    _validate(text, tokens, enhanced=False)
    return Document(text, tokens, doc.frames)


def _pivot(doc, root, scope):
    t = doc.tokens
    if t[root]["lemma"] != "be":
        return root
    # An explicit relational complement may be attached below an adjective.
    operators = [i for i in scope if _operator(doc, i)[1]]
    if operators:
        return _only(operators)
    complements = [
        i
        for i in doc.find(root, {"acomp", "attr", "advmod", "prep"})
        if i in scope and t[i]["lemma"] not in ("what", "how", "where", "when", "who")
    ]
    if len(complements) == 1:
        return complements[0]
    return _only(i for i in doc.find(root, {"nsubj"}) if i in scope)


def _relations(doc, scope):
    """Candidate reference and per-unit heads. Never used to fill a frame."""
    reference, denominator = set(), set()
    for i in sorted(scope):
        token = doc.tokens[i]
        if token["dep"] != "prep":
            continue
        obj = doc.one(i, "pobj")
        if obj not in scope:
            continue
        parent = doc.tokens[token["head"]]
        if token["lemma"] == "per":
            denominator.add(obj)
        if (
            _operator(doc, i)[1]
            or token["lemma"] in ("than", "against")
            or parent["lemma"] in ("compare", "relative")
            and token["lemma"] in ("to", "with")
        ):
            reference.add(obj)
    return _only(reference), _only(denominator)


def _slot(doc, root, scope, span, view):
    t = doc.tokens
    if span is None:
        subject = _only(i for i in doc.find(root, {"nsubj", "nsubjpass"}) if i in scope)
        if subject is not None:
            span = doc.mention(subject) or doc.span([subject])
    key = _head(doc, span)
    predicate = _pivot(doc, root, scope)
    base, per = _relations(doc, scope)
    marker = _only(
        i
        for i in scope
        if t[i]["lemma"]
        in ("how", "what", "where", "which", "who", "when", "why", "whom", "whose")
    )
    frame = None
    if view is not None and marker is not None:
        v, edges = factor(view)
        frame = _typed(doc, _augment(timed(v, _query(v)), edges))
    role = None
    if key is not None:
        rel = t[key]
        while rel["dep"] == "conj":
            rel = t[rel["head"]]
        role = rel["dep"]
    return Variable(
        key, predicate, base, per, tuple(sorted(scope)), root, span, role, marker, frame
    )


def _plan(kind, slots, allow):
    slots = tuple(slots)
    return Plan(kind, slots, bool(allow and slots and all(s.frame for s in slots)))


def plan(doc: Document):
    _validate(doc.text, doc.tokens, enhanced=True)
    if len(doc.sentences) != 1:
        return Plan("multiple_sentences", (), False)
    t = doc.tokens
    (root,) = [i for i, x in enumerate(t) if x["dep"] == "ROOT"]
    nodes = set(range(len(t)))
    joints = [i for i, x in enumerate(t) if x["dep"] == "conj"]
    if not joints:
        return _plan("single", [_slot(doc, root, nodes, None, doc)], True)
    # Multiple alternatives and nested conjunctions stay visible as unresolved.
    pair = focus(doc)
    if len(joints) != 1:
        return _plan(
            "nested", [_slot(doc, root, nodes, s, None) for s in pair or ()], False
        )
    second = joints[0]
    first = t[second]["head"]
    cc = doc.one(first, "cc")
    if (
        cc is None
        or t[cc]["lemma"] != "and"
        or not first < cc < second
        or ["conj:and", first] not in t[second]["extra"]
    ):
        return Plan("ambiguous_coordination", (), False)
    graph = _tree(doc)
    right = nx.descendants(graph, second) | {second}
    last = len(t) - 1
    if t[last]["dep"] != "punct" or doc.literal(doc.span([last])) != "?":
        last = None
    shared = {last} if last is not None else set()
    omit = {cc}
    if t[cc - 1]["dep"] == "punct" and doc.literal(doc.span([cc - 1])) == ",":
        omit.add(cc - 1)
    if first == root and t[second]["pos"] in {"AUX", "VERB"}:
        # Only complete interrogatives can license an independent clause.
        scopes = (nodes - right - omit | shared, right | shared)
        if any(i >= cc for i in scopes[0] - shared) or any(
            i <= cc for i in scopes[1] - shared
        ):
            return Plan("crossed_attachment", (), False)
        result = []
        for i, (r, scope) in enumerate(zip((root, second), scopes, strict=True)):
            view = (
                _view(doc, scope, r, {last: (r, "punct")}) if last is not None else None
            )
            span = pair[i] if pair and set(_tokens(doc, pair[i])) <= scope else None
            result.append(_slot(doc, r, scope, span, view))
        return _plan("clauses", result, True)
    if not pair:
        return Plan("unresolved_contrast", (), False)
    # A joint subject is ambiguous without explicit distributivity. Preserve
    # its two candidate scopes but do not infer two requested quantities.
    left = nx.descendants(graph, first) | {first}
    if any(i >= cc for i in left - right - omit - shared) or any(
        i <= cc for i in right - shared
    ):
        return Plan("crossed_attachment", (), False)
    common = nodes - left | shared
    each = {
        i
        for i in common
        if t[i]["lemma"] == "each"
        and t[i]["head"] == root
        and t[i]["dep"] in {"dep", "advmod", "appos"}
        and not doc.children[i]
    }
    allow = (
        len(each) == 1
        and t[first]["dep"] == "nsubj"
        and t[first]["head"] == root
        and t[first]["pos"] in ("PROPN", "NOUN")
        and t[second]["pos"] in ("PROPN", "NOUN")
    )
    result = []
    for i, branch in enumerate((left - right - omit, right)):
        scope = (common | branch) - each
        if not set(_tokens(doc, pair[i])) <= scope:
            return Plan("crossed_contrast", (), False)
        view = _view(doc, scope, root, {second: (root, "nsubj")}) if allow else None
        result.append(_slot(doc, root, scope, pair[i], view))
    return _plan("distributive" if allow else "contrast", result, allow)
