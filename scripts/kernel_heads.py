"""Cited predicate heads on existing v15 role candidates. No authority to grade."""

from __future__ import annotations
from operand_evidence import _operator
from path_frames import _tokens
from path_graph import inside
from relation_paths import LOCATIONS


def ancestors(doc, i):
    while True:
        yield i
        parent = doc.tokens[i]["head"]
        if parent == i:
            return
        i = parent


def sense(doc, i, senses):
    t = doc.tokens[i]
    return senses.get(
        ("v." if t["pos"] == "VERB" else "n.") + t["lemma"].casefold(), {}
    )


def semantic_head(doc, verb, number, owner, scope):
    """Promote the predicative complement of a copula, preserving its governor."""
    tokens = doc.tokens
    if tokens[verb]["lemma"] != "be":
        return verb
    # Dependency head of a measure phrase is often its unit. Its governor
    # can instead be the relation (preposition, comparative, adverb).
    chain = list(ancestors(doc, number))
    for i in chain[1:]:
        if i == verb or i not in scope:
            break
        if tokens[i]["pos"] in {"ADP", "ADJ", "ADV"} and tokens[i]["dep"] in {
            "acomp",
            "prep",
            "advmod",
            "conj",
        }:
            return i
    for i in ancestors(doc, owner):
        if i == verb or i not in scope:
            break
        if (
            tokens[i]["dep"] == "prep"
            and tokens[i]["head"] in chain
            and tokens[i]["head"] != verb
        ):
            return i
    options = set(doc.find(verb, {"acomp", "attr", "oprd"})) & scope
    if len(options) == 1:
        return next(iter(options))
    return None


def participant(doc, owner, verb, head, senses):
    """Keep the dependency and the proposed semantic role separate."""
    t = doc.tokens
    if sense(doc, owner, senses).get("domain") == "noun.time":
        return "time"
    for i in ancestors(doc, owner):
        dep = t[i]["dep"]
        if i == verb:
            break
        if dep in {"dobj", "obj", "nsubjpass"}:
            return "patient"
        if dep == "dative" or (dep == "prep" and t[i]["lemma"] == "for"):
            return "recipient"
        if dep == "agent":
            return "actor"
        if dep == "prep":
            if (
                t[i]["lemma"] == "than"
                or i == head
                and t[verb]["lemma"] == "be"
                and _operator(doc, i)[1]
            ):
                return "reference"
            if (
                t[i]["lemma"] in LOCATIONS
                or sense(doc, owner, senses).get("domain") == "noun.location"
            ):
                return "location"
            if t[i]["head"] == verb and t[verb]["lemma"] == "be" and dep == "prep":
                return "location"
            return None
        if dep == "nsubj":
            roles = doc.frames.get(t[verb]["lemma"], {})
            if (
                t[verb]["lemma"] == "be"
                or "measurement" in roles
                or "contents" in roles
            ):
                return "attribute_holder"
            return "actor"
    return None


def propose(doc, projection, link, senses, probe=None):
    """Describe one located answer span. No inferred unit or missing participant."""
    (owner,) = _tokens(doc, link["owner"])
    (verb,) = _tokens(doc, link["predicate"])
    (cell,) = [s for s in projection["scopes"] if owner in s["members"]]
    scope = set(cell["members"])
    ns = _tokens(doc, link["number"])
    anchors = [i for i in ns if doc.tokens[i]["head"] not in ns]
    if len(anchors) != 1 or not set(ns) <= scope:
        return None
    n = anchors[0]
    head = semantic_head(doc, verb, n, owner, scope)
    measure = doc.tokens[n]["head"]
    if (
        measure not in scope
        or doc.tokens[n]["dep"] != "nummod"
        or doc.tokens[measure]["pos"] != "NOUN"
    ):
        measure = None
    role = participant(doc, owner, verb, head, senses)
    sign = base = None
    axes = ()
    if head is not None:
        axes, direction, ref = _operator(doc, head)
        if direction and ref is not None and ref in scope:
            if role == "reference":
                ref = doc.one(verb, "nsubj")
                direction = -direction
            if ref in scope and doc.tokens[ref]["pos"] in {"NOUN", "PROPN"}:
                sign, base = direction, doc.span([ref])
    # A model observation may corroborate, never manufacture, a local relation.
    corroboration = []
    for frame in (probe or {}).get("frames", []):
        if tuple(frame["predicate"]) != tuple(link["predicate"]):
            continue
        for a in frame["args"]:
            for b in frame["args"]:
                if (
                    inside(link["owner"], a["span"])
                    and inside(link["number"], b["span"])
                    and (a["span"][1] <= b["span"][0] or b["span"][1] <= a["span"][0])
                ):
                    corroboration.append((a["role"], b["role"]))
    return dict(
        side=link["side"],
        owner=link["owner"],
        number=link["number"],
        governor=link["predicate"],
        predicate=doc.span([head]) if head is not None else None,
        role=role,
        measure=doc.span([measure]) if measure is not None else None,
        sign=sign,
        base=base,
        axes=axes,
        wordnet=sense(doc, verb, senses),
        verbnet=doc.frames.get(doc.tokens[verb]["lemma"], {}),
        propbank=corroboration,
    )
