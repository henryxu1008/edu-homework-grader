"""Cited relative measures, separate from claims about event equivalence."""

from edu_grader.reading_quantities import inspect_quantities
from event_evidence import locate
from operand_evidence import _operator
from path_frames import _tokens
from path_graph import _numbers, inside
from relation_math import Fact, compare


def relative(doc, predicate, argument, anchor):
    """Bind a numeric modifier, its unit, operator and explicit nominal baseline.

    A measurement can be attached to the preposition or govern it. Retain
    the same predicate boundary and decline implicit or pronominal baselines.
    """
    words = _tokens(doc, argument)
    pivot = _tokens(doc, predicate)
    number = _tokens(doc, anchor)
    if (
        len(pivot) != 1
        or len(number) != 1
        or not words
        or doc.span(words) != tuple(argument)
    ):
        return None
    verb, num = pivot[0], number[0]
    tokens = doc.tokens
    ids = doc.sentences[tokens[verb]["sent"]]
    if (
        not doc.asserted(ids)
        or any(i not in ids for i in words)
        or not inside(anchor, argument)
    ):
        return None
    if _numbers(doc, words) != (tuple(anchor),) or tokens[num]["dep"] != "nummod":
        return None
    unit = tokens[num]["head"]
    if (
        unit not in words
        or tokens[unit]["pos"] != "NOUN"
        or unit != num + 1
        or words[0] != num
    ):
        return None
    head = tokens[unit]["head"]
    op = head if tokens[head]["dep"] == "prep" else doc.one(unit, "prep")
    if op is None or op not in words or tokens[op]["dep"] != "prep" or op != unit + 1:
        return None
    parent = tokens[op]["head"] if head == op else head
    if parent != verb and not (
        tokens[parent]["dep"] == "prep" and tokens[parent]["head"] == verb
    ):
        return None
    axes, direction, ref = _operator(doc, op)
    baseline = doc.mention(ref)
    if not baseline or not direction or len(axes) != 1 or baseline[1] != argument[1]:
        return None
    if any(
        i > op and not inside(doc.span([i]), baseline) and tokens[i]["dep"] != "det"
        for i in words
    ):
        return None
    amount = doc.span([num, unit])
    raw = doc.literal(amount)
    result = inspect_quantities(raw, raw)
    if result.result != "equivalent" or len(result.actual) != 1:
        return None
    item = result.actual[0]
    if item.kind != "measure" or item.per or item.value <= 0:
        return None
    return dict(
        quantity=amount,
        operator=doc.span([op]),
        baseline=baseline,
        axis=axes[0],
        unit=item.unit,
        signed=str(item.value * direction),
    )


def probe(question, focus, source, path, answer, frames, role):
    """Test just the relative measure. Never promote its result to a grade."""
    if not path or not role:
        return None
    last = path["steps"][-1]
    a = relative(
        source, last["predicate"], last["target"], path["observation"]["anchor"]
    )
    b = relative(
        answer, frames[role["frame"]].predicate, role["argument"], role["anchor"]
    )
    if not (a and b):
        return None
    reference = source.literal(a["baseline"]).casefold()
    if reference != answer.literal(b["baseline"]).casefold():
        return None
    mention = locate(question.text.casefold(), reference)
    if (
        not mention
        or question.literal(mention).casefold() != reference
        or inside(mention, focus)
    ):
        return None

    def fact(item):
        return Fact(
            kind="delta",
            owner=question.literal(focus).casefold(),
            predicate=item["axis"],
            item=item["unit"],
            comparator=reference,
            unit=item["unit"],
            value=item["signed"],
        )

    state = compare(fact(a), fact(b))
    return dict(
        source=a,
        answer=b,
        question_reference=mention,
        comparison={
            "supported": "equal",
            "conflict": "different",
            "insufficient": "unknown",
        }[state],
    )
