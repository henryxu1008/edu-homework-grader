"""Independent role hypotheses and path audit. No slot or label by word order."""

from dataclasses import asdict
from edu_grader.reading_assignment import assign
from path_graph import aligned
from scope_query import _head
from triad_match import digest


def roles(doc, verb, focus, vocabulary, scope=None):
    """Project only an attested active core NP order. Preserve polysemy."""
    if verb is None or focus is None or doc.tokens[verb]["pos"] != "VERB":
        return []
    in_scope = set(
        scope if scope is not None else doc.sentences[doc.tokens[verb]["sent"]]
    )

    def arguments(deps):
        return [i for i in doc.find(verb, deps) if i in in_scope]

    actors = arguments({"nsubj"})
    recipients = arguments({"dative", "iobj"})
    objects = arguments({"dobj", "obj"})
    if (
        len(actors) != 1
        or len(recipients) > 1
        or len(objects) > 1
        or arguments({"nsubjpass", "agent", "xcomp", "ccomp", "auxpass", "prt", "oprd"})
        or any(doc.tokens[i]["pos"] == "ADP" for i in recipients)
    ):
        return []
    ordered = actors + recipients + objects
    if focus not in ordered:
        return []
    pos = ordered.index(focus)
    return [
        dict(frame=entry[0], role=entry[1 + pos], arguments=entry[1:])
        for entry in vocabulary.get(doc.tokens[verb]["lemma"].casefold(), [])
        if len(entry) == len(ordered) + 1
    ]


def _cues(doc, slot):
    """Keep every unresolved qualifier and its original position."""
    result = []
    for i in slot.scope:
        t = doc.tokens[i]
        if i == slot.governor or t["dep"] in ("punct", "cc"):
            continue
        if t["head"] == slot.governor or t["dep"] in ("prep", "relcl", "neg", "poss"):
            result.append(dict(edge=t["dep"], head=t["head"], span=doc.span([i])))
    return result


def unit_candidate(doc, slot):
    """Suggest a quantified unit; never supply a missing denominator to a proof."""
    if slot.denominator is not None:
        return dict(
            head=slot.denominator, method="explicit", span=doc.span([slot.denominator])
        )
    candidates = {}
    for i in slot.scope:
        t = doc.tokens[i]
        parent = t["head"]
        if parent not in slot.scope or doc.tokens[parent]["pos"] != "NOUN":
            continue
        if (
            (t["dep"] == "det" and t["lemma"] in {"each", "every"})
            or (t["dep"] == "nummod" and t["lemma"] in {"one", "1"})
            or (t["dep"] == "amod" and t["lemma"] == "single")
        ):
            candidates[parent] = dict(
                head=parent,
                method="quantified_np",
                cue=doc.span([i]),
                span=doc.span([parent]),
            )
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def hypotheses(q, query, vocabulary):
    result = []
    for slot in query.slots:
        key = slot.focus
        if key is not None and q.tokens[key]["dep"] == "conj":
            parent = q.tokens[key]["head"]
            if parent not in slot.scope and q.tokens[parent]["head"] == slot.governor:
                key = parent
        scope = set(slot.scope)
        if key is not None:
            scope.add(key)
        result.append(
            dict(
                qualifiers=_cues(q, slot),
                unit_candidate=unit_candidate(q, slot),
                frames=roles(q, slot.governor, key, vocabulary, scope),
                citations={
                    f: q.span([i]) if i is not None else None
                    for f, i in (
                        (field, getattr(slot, field))
                        for field in (
                            "focus",
                            "predicate",
                            "baseline",
                            "denominator",
                            "marker",
                        )
                    )
                },
            )
        )
    return result


def _endpoint(doc, pivot, subject, vocabulary):
    if not all(aligned(doc, x) for x in (pivot, subject)):
        raise ValueError("Misaligned endpoint")
    return roles(doc, _head(doc, pivot), _head(doc, subject), vocabulary)


def route_audit(q, s, a, question, previous, vocabulary):
    """Use v16 as an independent retrieval channel, never as the answer key."""
    for doc, field in ((q, "question"), (s, "source"), (a, "answer")):
        if previous["graph"][field + "_sha256"] != digest(doc.text):
            raise ValueError("Mismatched v16 documents")
    paths = previous["paths"]
    # Align on the full question mention, never on the old point ordinal.
    edges = [
        [
            1
            if slot["focus_span"]
            and tuple(slot["focus_span"]) == tuple(p["question_focus"])
            else None
            for p in paths
        ]
        for slot in question["query"]["slots"]
    ]
    bindings = assign(edges)
    result = []
    for j, m in enumerate(bindings):
        item = dict(
            variable=j, match=asdict(m), source=False, answer=False, common_roles=[]
        )
        result.append(item)
        if m.index is None:
            continue
        p = paths[m.index]
        item.update(source=p["path_present"], answer=p["response_present"])
        if not p.get("source_endpoint"):
            continue
        (head,) = [x for x in previous["heads"] if x and x["side"] == p["side"]]
        if not p["source_predicate"] or not head["predicate"]:
            continue
        if not aligned(s, p["source_anchor"]) or not aligned(a, head["number"]):
            raise ValueError("Missing amount citation")
        source = _endpoint(s, p["source_predicate"], p["source_endpoint"], vocabulary)
        answer = _endpoint(a, head["predicate"], head["owner"], vocabulary)
        groups = [question["evidence"][j]["frames"], source, answer]
        shared = set.intersection(
            *({(e["frame"], e["role"]) for e in group} for group in groups)
        )
        item.update(
            source_roles=source,
            answer_roles=answer,
            source_anchor=p["source_anchor"],
            answer_anchor=head["number"],
            common_roles=sorted(shared),
        )
    return result
