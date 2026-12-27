"""Verify one aligned measurement with literal evidence on both sides.

A disagreement between a parsed number and its own text is an extraction
failure. Only a disagreement between two established facts is a conflict.
"""

from dataclasses import asdict

from edu_grader.reading import _NEGATION
from edu_grader.reading_alignment import _MEASURED
from edu_grader.reading_nli import _DENIAL, _UNCERTAIN
from event_evidence import locate
from relation_math import Fact, compare
from relation_paths import Document, link
from relation_witness import verify_value


def _scope(question: Document, reading, student):
    if (
        len(question.sentences) != 1
        or any(
            signal.search(question.text.casefold())
            for signal in (_NEGATION, _DENIAL, _UNCERTAIN)
        )
        or any(t["dep"] == "neg" for t in question.tokens)
    ):
        return None
    owner = locate(question.text.casefold(), reading.owner)
    item = locate(question.text.casefold(), reading.item)
    if not owner or not item or reading.item != student.item:
        return None
    # A name in the prompt may be a distractor. Require the argument
    # of the measured noun or of its governing predicate.
    matching = [
        i
        for i, t in enumerate(question.tokens)
        if t["dep"] == "pobj" and question.mention(i) == owner
    ]
    if len(matching) != 1:
        return None
    marker = question.tokens[matching[0]]["head"]
    prep = question.tokens[marker]
    if prep["lemma"] != "for":
        return None
    if prep["dep"] == "conj":
        prep = question.tokens[prep["head"]]
    parent = prep["head"]
    root = next(i for i, t in enumerate(question.tokens) if t["dep"] == "ROOT")
    subject = question.one(root, "nsubj")
    if subject is None:
        return None
    verb = reading.path[-1].predicate
    # The question identifies the basis when a bare answer uses an article.
    basis = [
        question.mention(question.one(i, "pobj"))
        for i, t in enumerate(question.tokens)
        if t["lemma"] == "per"
    ]
    if reading.determiner == "each":
        # A nominal property is the subject of the question, and the basis
        # belongs to this property, not to an embedded descriptive phrase.
        if (
            basis != [item]
            or student.determiner not in {"a", "an", "each"}
            or question.tokens[root]["lemma"] != "be"
            or parent not in {subject, root}
            or question.mention(question.prep(subject, {"per"})) != item
            or not _MEASURED.fullmatch(verb)
            or not _MEASURED.fullmatch(question.tokens[subject]["lemma"])
        ):
            return None
    elif (
        basis
        or student.determiner == "each"
        or parent != subject
        or question.mention(subject) != item
        or question.tokens[root]["lemma"] != verb
    ):
        return None
    return dict(
        owner=owner,
        item=item,
        basis=basis,
        marker=question.span([marker]),
        predicate=question.span([root]),
        subject=question.span([subject]),
    )


def _fact(observation, reading):
    return Fact(
        kind=observation[2],
        owner=reading.owner,
        item=reading.item,
        predicate=reading.path[-1].predicate,
        unit=observation[3],
        value=observation[5],
    )


def _gap(owner, left, right):
    """Report the first missing binding, including fields absent from v11."""
    if not owner:
        return "missing_owner"
    for p in (left, right):
        if len(p) != 6 or not p[1]:
            return "missing_span"
        if p[0].casefold() != owner.casefold():
            return "owner_disagreement"
    if left[2] != right[2]:
        return "operation_disagreement"
    if left[2] != "measure":
        # The legacy six fields have no independent spans for the counted
        # item, numerator, denominator or ordered arguments. Do not promote
        # a free-form unit or a model's inferred base into those roles.
        return "unbound_" + left[2]
    if left[4] or right[4]:
        return "unresolved_basis"
    return None


def verify(question, sources, answer, owner, citations, answer_quote, left, right):
    """Use no gold status, historical result, or unobserved role as an input."""
    result = {"state": "insufficient"}
    if gap := _gap(owner, left, right):
        return result | {"reason": gap}
    source = link(sources, owner, left[1])
    if not source:
        return result | {"reason": "no_unique_source"}
    result["source"] = asdict(source)
    lines = [
        doc.literal(doc.span(ids)) for doc in sources for ids in doc.sentences.values()
    ]
    required = [lines[e.line] for e in source.path]
    if not all(line in citations and lines.count(line) == 1 for line in required):
        return result | {"reason": "incomplete_citation"}
    student = answer.answer(owner, right[1], answer_quote)
    if not student:
        return result | {"reason": "no_unique_answer"}
    result["answer"] = asdict(student)
    scope = _scope(question, source, student)
    if not scope:
        return result | {"reason": "question_scope"}
    result["question"] = scope
    a, b = _fact(left, source), _fact(right, student)
    checks = [
        verify_value(
            text,
            observation[1],
            fact,
            measured_subject=fact.item if r.determiner == "each" else "",
        )
        for text, observation, fact, r in (
            (required[-1], left, a, source),
            (answer_quote, right, b, student),
        )
    ]
    result.update(witnesses=checks, facts=[a.model_dump(), b.model_dump()])
    if checks != ["supported", "supported"]:
        return result | {"reason": "unverified_extraction"}
    state = compare(a, b)
    return result | {
        "state": state,
        "reason": "aligned" if state != "insufficient" else "incomparable",
    }
