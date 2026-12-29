"""Partial, per-side evidence on multi-event questions, independent of grades.

A path is evidence of where to look. Even agreement of both endpoint lemmas
does not certify the intermediate events or allow skipping missing facts.
"""

from path_frames import _tokens
from path_graph import aligned
from kernel_heads import ancestors, semantic_head, participant
from triad_match import digest, _name
from triad_question import focus


def _root(doc, span):
    ids = _tokens(doc, span)
    roots = [
        i for i in ids if doc.tokens[i]["head"] not in ids or doc.tokens[i]["head"] == i
    ]
    return roots[0] if len(roots) == 1 else None


def _lemma(doc, i):
    return doc.tokens[i]["lemma"].casefold() if i is not None else None


def _intent(doc, owner):
    if owner is None:
        return None, None
    tokens = doc.tokens
    v = next(
        (i for i in ancestors(doc, owner) if tokens[i]["pos"] in {"VERB", "AUX"}), None
    )
    if v is None or _lemma(doc, v) != "be":
        return v, v
    candidates = [
        i
        for i in doc.find(v, {"acomp", "attr", "advmod", "prep"})
        if tokens[i]["pos"] in {"ADJ", "ADV", "ADP", "NOUN"}
        and any(tokens[j]["dep"] == "advmod" for j in doc.children[i])
    ]
    return v, candidates[0] if len(candidates) == 1 else None


def audit_routes(q, s, a, record, projection, heads, senses):
    if any(
        digest(doc.text) != m[field + "_sha256"]
        for doc, m, field in (
            (q, record, "question"),
            (q, projection, "question"),
            (s, record, "source"),
            (a, projection, "answer"),
        )
    ):
        raise ValueError("Crossed evidence")
    pair = focus(q)
    if not pair:
        return []
    if pair != tuple(map(tuple, projection["focus"])) or pair != tuple(
        tuple(t["focus"]) for t in record["targets"]
    ):
        raise ValueError("Inconsistent focus")
    audits = []
    for j, span in enumerate(pair):
        owner = _root(q, span)
        governor, pivot = _intent(q, owner)
        target = record["targets"][j]
        p = target["path"] and target["path"]["path"]
        right = next((x for x in heads if x and x["side"] == j), None)
        entry = dict(
            side=j,
            question_focus=span,
            question_predicate=q.span([pivot]) if pivot is not None else None,
            question_role=participant(q, owner, governor, pivot, senses)
            if owner is not None and governor is not None
            else None,
            path_present=bool(p),
            response_present=bool(right),
            action="teacher_review",
        )
        audits.append(entry)
        if not p or not right:
            continue
        end = p["steps"][-1]
        anchor = p["observation"]["anchor"]
        if not all(aligned(s, x) for x in (end["predicate"], end["source"], anchor)):
            raise ValueError("Missing path endpoint")
        sv = _root(s, end["predicate"])
        sn = _root(s, anchor)
        so = _root(s, end["source"])
        if None in (sv, sn, so):
            continue
        ids = s.sentences[s.tokens[sv]["sent"]]
        if sn not in ids or so not in ids:
            raise ValueError("Crossed event arguments")
        sh = semantic_head(s, sv, sn, so, set(ids))
        ah = _root(a, right["predicate"]) if right["predicate"] else None
        words = [_lemma(q, pivot), _lemma(s, sh), _lemma(a, ah)]
        same = bool(words[1] and words[1] == words[2])
        signatures = [
            entry["question_role"],
            participant(s, so, sv, sh, senses),
            right["role"],
        ]
        entry.update(
            source_predicate=s.span([sh]) if sh is not None else None,
            source_endpoint=end["source"],
            source_anchor=anchor,
            hops=len(p["steps"]),
            join_methods=[x["method"] for x in p["joins"]],
            role_candidates=signatures,
            predicate_lemmas=words,
            endpoint_predicate=same,
            three_predicates=bool(same and words[0] == words[1]),
            three_roles=bool(all(signatures) and len(set(signatures)) == 1),
            question_answer_name=_name(q, span) == _name(a, right["owner"]),
        )
    return audits
