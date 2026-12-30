"""Multi-variable binding over cited event frames. Never import labels or grades."""

from dataclasses import asdict
from capture_multifact_syntax import _validate
from edu_grader.reading_assignment import assign
from kernel_graph import _orient, decide
from kernel_views import assertion, _typed
from scope_query import SCHEMA, plan, _view
from triad_match import digest


def assertions(doc):
    """Parse each sentence independently with document-global citations."""
    _validate(doc.text, doc.tokens, enhanced=True)
    frames = []
    gaps = []
    for ids in doc.sentences.values():
        (root,) = [i for i in ids if doc.tokens[i]["dep"] == "ROOT"]
        sentence = _view(doc, set(ids), root)
        local, missing = assertion(sentence)
        frames.extend(_typed(doc, f) for f in local)
        gaps.extend(missing)
    return frames, gaps


def _map(slots, frames):
    # A candidate edge must not depend on the desired magnitude or answer order.
    scores = [
        [1 if s.frame and _orient(s.frame, f) else None for f in frames] for s in slots
    ]
    return assign(scores)


def _distinct_items(a, b):
    # A recipient, place or adjective may narrow the same count. Independent
    # assignment to a different slot alone cannot rule out a competing total.
    def noun(frame):
        return next(
            (
                x.identity[-1]
                for x in frame.arguments
                if x.role == "item"
                and frame.kind == "count"
                and len(x.identity) > 1
                and "<PROPN>" not in x.identity
            ),
            None,
        )

    x, y = noun(a), noun(b)
    return bool(x and y and x != y)


def verify(query, passage, response):
    sources, missing = passage
    answers, gaps = response
    left = _map(query.slots, sources)
    right = _map(query.slots, answers)
    assigned = {edge.index for edge in left if edge.index is not None}
    bindings = []
    for i, (slot, src, ans) in enumerate(zip(query.slots, left, right, strict=True)):
        state, reason = "insufficient", "unbound_variable"
        if query.licensed and src.index is not None and ans.index is not None:
            # Preserve v16's rejection of competing subevents, even when
            # one assignment of the observed values would be convenient.
            remaining = [
                f
                for j, f in enumerate(sources)
                if j == src.index
                or j not in assigned
                or not _distinct_items(sources[src.index], f)
            ]
            state, reason = decide(slot.frame, remaining, [answers[ans.index]])
        bindings.append(
            dict(
                variable=i,
                source=asdict(src),
                answer=asdict(ans),
                local_state=state,
                local_reason=reason,
            )
        )

    def finish(reason, state="insufficient"):
        return dict(
            state=state, reason=reason, bindings=bindings, action="teacher_review"
        )

    if not query.licensed or not query.slots:
        return finish("question_unproven")
    if missing:
        return finish("source_incomplete")
    if gaps:
        return finish("answer_incomplete")
    if len(answers) != len(query.slots):
        return finish("answer_cardinality")
    for title, assignments in (("source", left), ("answer", right)):
        for status in ("ambiguous", "unmatched"):
            if any(x.state == status for x in assignments):
                return finish(title + "_" + status)
    states = {r["local_state"] for r in bindings}
    if "insufficient" in states:
        return finish("incomplete_relation")
    if "conflict" in states:
        return finish("different_value_or_direction", "conflict")
    return finish("complete_alignment", "equivalent")


def trace(q, s, a):
    query, passage = plan(q), assertions(s)
    response = assertions(a)
    return dict(
        schema=SCHEMA,
        question_sha256=digest(q.text),
        source_sha256=digest(s.text),
        answer_sha256=digest(a.text),
        query=asdict(query),
        source=[asdict(f) for f in passage[0]],
        source_gaps=passage[1],
        answer=[asdict(f) for f in response[0]],
        answer_gaps=response[1],
        **verify(query, passage, response),
    )
