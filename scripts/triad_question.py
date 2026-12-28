"""Question-only candidate mentions. A coordination does not establish ownership."""

from capture_multifact_syntax import _validate
from relation_paths import Document, Span

_NOMINAL = {"NOUN", "PROPN", "ADJ"}
_MODIFIERS = {"amod", "compound", "flat", "nummod"}
_QUALIFIERS = {"prep", "acl", "relcl"}


def _query(doc, i):
    """Shared interrogative modifiers are evidence of parallelism, not names."""
    return {
        j
        for j in doc.find(i, {"amod"})
        if any(doc.tokens[k]["pos"] == "SCONJ" for k in doc.find(j, {"advmod"}))
    }


def _phrase(doc, head):
    # Include restrictive modifiers recursively, never the other conjunct or
    # a shared noun after two coordinated adjectives.
    ids, pending = set(), [head]
    while pending:
        i = pending.pop()
        ids.add(i)
        pending.extend(set(doc.find(i, _MODIFIERS)) - _query(doc, i))
    if len(ids) != max(ids) - min(ids) + 1:
        return None
    return doc.span(ids)


def _roles(doc, head):
    """Only explicit dependents. Propagated subjects cannot prove a contrast."""
    roles = {}
    for i in doc.find(head, {"nsubj", "nsubjpass", "dobj", "attr"} | _QUALIFIERS):
        t = doc.tokens[i]
        if t["pos"] == "ADJ" and doc.find(i, {"advmod"}):
            continue
        key = (t["dep"], t["lemma"] if t["dep"] in _QUALIFIERS else "")
        roles.setdefault(key, []).append(i)
    return roles


def _contrasts(doc, left, right):
    a, b = doc.tokens[left], doc.tokens[right]
    if a["pos"] == b["pos"] == "ADP":
        x, y = doc.one(left, "pobj"), doc.one(right, "pobj")
        if a["lemma"] == b["lemma"] and x is not None and y is not None:
            yield from _contrasts(doc, x, y)
        return
    if a["pos"] in _NOMINAL and b["pos"] in _NOMINAL:
        x, y = _phrase(doc, left), _phrase(doc, right)
        if not x or not y or x[1] > y[0]:
            return
        if doc.literal(x).casefold() != doc.literal(y).casefold():
            yield x, y
            return
    # A coordinated nominal can stand in for a clause with a gapped verb.
    # Require a shared, overt query modifier on both nominal heads.
    if a["pos"] in {"VERB", "AUX"} and b["pos"] in _NOMINAL:
        modifiers = {doc.tokens[j]["lemma"] for j in _query(doc, right)}
        for i in doc.find(left, {"nsubj", "nsubjpass", "dobj", "attr"}):
            if any(doc.tokens[j]["lemma"] in modifiers for j in _query(doc, i)):
                yield from _contrasts(doc, i, right)
    # Parallel clauses and repeated or elided heads can contrast in a
    # dependent, e.g. two measurements with different locations.
    first, second = _roles(doc, left), _roles(doc, right)
    for key in first.keys() & second.keys():
        if len(first[key]) == len(second[key]) == 1:
            yield from _contrasts(doc, first[key][0], second[key][0])


def focus(doc: Document) -> tuple[Span, Span] | None:
    """Return one ordered literal pair, or abstain on competing contrasts."""
    if not doc.tokens:
        return None
    _validate(doc.text, doc.tokens, enhanced=True)
    joints = []
    for i, t in enumerate(doc.tokens):
        head = t["head"]
        if t["dep"] != "conj" or ["conj:and", head] not in t["extra"]:
            continue
        marker = doc.one(head, "cc")
        if (
            marker is None
            or not head < marker < i
            or doc.tokens[marker]["lemma"] != "and"
            or doc.one(head, "conj") != i
        ):
            return None
        joints.append((head, i))
    if len(joints) != 1:
        return None
    pairs = list(_contrasts(doc, *joints[0]))
    return pairs[0] if len(pairs) == 1 else None
