"""Post-reveal development view. Preserve the first pass and original offsets."""

from __future__ import annotations
from dataclasses import replace, asdict
from capture_multifact_syntax import _validate
from edu_grader.reading_quantities import _SPELLED, inspect_quantities
from kernel_graph import (
    Argument,
    Document,
    _nominal,
    _query,
    segments,
    timed,
    decide,
    SCHEMA,
)
from path_frames import _tokens
from triad_match import digest


def compound(doc):
    """Contract only complete, validated cardinal subtrees with one external head."""
    _validate(doc.text, doc.tokens, enhanced=True)
    text = doc.text.lower()
    if len(text) != len(doc.text):
        return doc
    tokens = doc.tokens
    replacement = {}
    for m in _SPELLED.finditer(text):
        ids = _tokens(doc, m.span())
        if len(ids) < 2 or doc.span(ids) != m.span():
            continue
        roots = [i for i in ids if tokens[i]["head"] not in ids]
        if len(roots) != 1 or tokens[roots[0]]["dep"] != "nummod":
            continue
        if any(
            tokens[j]["pos"] != "NUM" and doc.literal(doc.span([j])) != "-" for j in ids
        ):
            continue
        if any(
            tokens[j]["dep"] not in {"nummod", "compound", "punct"}
            or any(c not in ids for c in doc.children[j])
            for j in ids
        ):
            continue
        raw = m[0]
        number = inspect_quantities(raw, raw)
        if (
            number.result != "equivalent"
            or len(number.actual) != 1
            or number.actual[0].kind != "count"
        ):
            continue
        root = roots[0]
        for j in ids:
            replacement[j] = (root, m.span())
    if not replacement:
        return doc
    filtered = []
    for i, t in enumerate(tokens):
        if i in replacement:
            root, (start, end) = replacement[i]
            if root != i:
                continue
            t = dict(t, start=start, end=end, lemma=text[start:end])
        filtered.append((i, t))
    return _reindex(doc, filtered, doc.text)


def _reindex(doc, filtered, text):
    # Basic dependencies only; never transfer an enhanced arc to a new token.
    index = {i: n for n, (i, _) in enumerate(filtered)}
    ts = [dict(t, head=index[t["head"]], extra=[]) for _, t in filtered]
    _validate(text, ts, enhanced=False)
    return Document(text, ts, doc.frames)


def factor(doc):
    """Factor a governed named oblique into an obligatory, typed event edge.

    The internal residual clause is used only to parse the remaining roles.
    All three graphs must independently supply exactly the same adjunct.
    """
    if len(doc.sentences) != 1:
        return doc, ()
    tokens = doc.tokens
    (root,) = [i for i, t in enumerate(tokens) if t["dep"] == "ROOT"]
    if tokens[root]["pos"] != "VERB":
        return doc, ()
    options = doc.find(root, {"prep"})
    if len(options) != 1:
        return doc, ()
    p = options[0]
    dep = doc.one(p, "pobj")
    marker = tokens[p]["lemma"]
    if (
        dep is None
        or tokens[p]["pos"] != "ADP"
        or tokens[dep]["pos"] != "PROPN"
        or marker in {"per", "to", "of", "by"}
        or doc.children[p] != [dep]
    ):
        return doc, ()
    span = doc.mention(dep)
    if not span:
        return doc, ()
    ids = _tokens(doc, span)
    if ids[0] != p + 1 or any(
        tokens[i]["pos"] != "PROPN" or any(c not in ids for c in doc.children[i])
        for i in ids
    ):
        return doc, ()
    whole = doc.span([p, *ids])
    arg = Argument("oblique:" + marker, _nominal(doc, span), whole)
    hidden = {p, *ids}
    filtered = [(i, t) for i, t in enumerate(tokens) if i not in hidden]
    text = doc.text[: whole[0]] + " " * (whole[1] - whole[0]) + doc.text[whole[1] :]
    return _reindex(doc, filtered, text), (arg,)


def _augment(frame, args):
    if not frame or not args:
        return frame
    if any(
        a.span[0] < b.span[1] and b.span[0] < a.span[1]
        for a in frame.arguments
        for b in args
    ):
        return None
    return replace(frame, arguments=frame.arguments + args)


def assertion(doc):
    view, args = factor(compound(doc))
    parsed, gaps = segments(view)
    if not args:
        return parsed, gaps
    if gaps or len(parsed) != 1:
        return (), [doc.span(doc.sentences[0])]
    result = _augment(parsed[0], args)
    return ((result,), []) if result else ((), [doc.span(doc.sentences[0])])


def _typed(doc, frame):
    """Do not let case folding turn a proper name into a common noun."""
    if not frame:
        return None
    args = []
    for arg in frame.arguments:
        names = tuple(
            doc.tokens[i]["lemma"].casefold()
            for i in _tokens(doc, arg.span)
            if doc.tokens[i]["pos"] == "PROPN"
        )
        if names:
            arg = replace(arg, identity=(*arg.identity, "<PROPN>", *names))
        args.append(arg)
    return replace(frame, arguments=tuple(args))


def project(q, s, a):
    question, edges = factor(compound(q))
    query = _augment(timed(question, _query(question)), edges)
    passage, missing = assertion(s)
    response, gaps = assertion(a)
    query = _typed(q, query)
    passage = tuple(_typed(s, f) for f in passage)
    response = tuple(_typed(a, f) for f in response)
    state, reason = decide(query, () if missing else passage, () if gaps else response)
    return dict(
        schema=SCHEMA,
        action="teacher_review",
        question_sha256=digest(q.text),
        source_sha256=digest(s.text),
        answer_sha256=digest(a.text),
        question=asdict(query) if query else None,
        source=list(map(asdict, passage)),
        answer=list(map(asdict, response)),
        source_gaps=missing,
        answer_gaps=gaps,
        state=state,
        reason=reason,
    )
